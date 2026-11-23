"""Offline command-claim journal prototype; no network or hardware I/O.

The caller must durably call start *before* any physical dispatch. A started
entry is deliberately never replayable, including after a crash before sending.
The calling system must independently authenticate the source and provide a
stable command ID. This module is not connected to the live Pi gateway.
"""
from pathlib import Path
from contextlib import closing
import os
import secrets
import sqlite3


class IdentityConflict(ValueError):
    """An existing command ID was reused with different command details."""


class TransitionError(ValueError):
    """A requested transition was unauthorized or not permitted."""


class DeviceHold(TransitionError):
    """This device already has an unresolved dispatch."""


def _text(value):
    if (not isinstance(value, str) or not value or
            any(ord(character) < 32 or ord(character) == 127 for character in value)):
        raise ValueError('invalid identifier')
    try:
        encoded = value.encode('utf-8', errors='strict')
    except UnicodeEncodeError as exc:
        raise ValueError('invalid identifier encoding') from exc
    if len(encoded) > 128:
        raise ValueError('identifier exceeds 128 UTF-8 bytes')
    return value


def _connect(path):
    # mode=rw is intentional: opening a missing file must never reset history.
    connection = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=rw',
                                 uri=True, timeout=5, isolation_level=None)
    try:
        connection.execute('PRAGMA synchronous=FULL')
        connection.execute('PRAGMA busy_timeout=5000')
    except Exception:
        connection.close()
        raise
    return connection


def initialize(path):
    """Create a new journal exactly once; never replace an existing journal."""
    path = Path(path)
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(descriptor)
    with closing(_connect(path)) as connection:
        connection.execute('PRAGMA journal_mode=DELETE')
        connection.execute('BEGIN IMMEDIATE')
        try:
            connection.execute('CREATE TABLE journal_meta (version INTEGER NOT NULL CHECK(version = 2))')
            connection.execute('INSERT INTO journal_meta VALUES (2)')
            connection.execute('''CREATE TABLE dispatches (
                command_id TEXT PRIMARY KEY NOT NULL,
                patient_id TEXT NOT NULL,
                device_id TEXT NOT NULL,
                slot INTEGER NOT NULL CHECK(slot BETWEEN 1 AND 10),
                quantity INTEGER NOT NULL CHECK(quantity = 1),
                payload_digest TEXT NOT NULL,
                token TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('started', 'success', 'failed', 'aborted', 'uncertain'))
            )''')
            connection.execute("CREATE UNIQUE INDEX unresolved_device ON dispatches(device_id) "
                               "WHERE status IN ('started', 'uncertain', 'failed')")
            connection.commit()
        except Exception:
            connection.rollback()
            raise


class DispatchJournal:
    def __init__(self, path):
        self._path = Path(path)
        with closing(_connect(self._path)) as connection:
            rows = connection.execute('SELECT version FROM journal_meta').fetchall()
            if rows != [(2,)]:
                raise sqlite3.DatabaseError('invalid journal metadata')
            connection.execute('SELECT command_id, patient_id, device_id, slot, quantity, payload_digest, token, status FROM dispatches LIMIT 0')
            if connection.execute('PRAGMA quick_check').fetchone() != ('ok',):
                raise sqlite3.DatabaseError('journal integrity check failed')

    def start(self, command_id, patient_id, device_id, slot, quantity, payload_digest):
        """Return a new claim token, or None for an identical existing command.

        The claim is committed before the token is returned. The token is never
        returned again after any interruption, even if no dispatch occurred.
        """
        if (not isinstance(payload_digest, str) or len(payload_digest) != 64 or
                any(c not in '0123456789abcdef' for c in payload_digest)):
            raise ValueError('invalid payload digest')
        details = (_text(patient_id), _text(device_id), slot, quantity, payload_digest)
        command_id = _text(command_id)
        if type(slot) is not int or not 1 <= slot <= 10 or type(quantity) is not int or quantity != 1:
            raise ValueError('invalid dose')
        with closing(_connect(self._path)) as connection:
            connection.execute('BEGIN IMMEDIATE')
            row = connection.execute(
                'SELECT patient_id, device_id, slot, quantity, payload_digest FROM dispatches WHERE command_id=?',
                (command_id,)).fetchone()
            if row is not None:
                if row != details:
                    raise IdentityConflict('command identifier reused with different details')
                connection.commit()
                return None
            held = connection.execute("SELECT 1 FROM dispatches WHERE device_id=? "
                                      "AND status IN ('started', 'uncertain', 'failed') LIMIT 1", (device_id,)).fetchone()
            if held:
                raise DeviceHold('device has an unresolved dispatch')
            token = secrets.token_hex(16)
            connection.execute('INSERT INTO dispatches VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                               (command_id, *details, token, 'started'))
            connection.commit()
            return token

    def finish(self, command_id, patient_id, device_id, token, result):
        """Record an immutable outcome.

        `aborted` is a caller assertion that no physical actuation occurred;
        `success` is a caller assertion the matched physical outcome is
        accounted for. Only those outcomes release the device hold. `failed`
        or `uncertain` continues to hold the device because a pill might have
        been released. The journal cannot verify the assertions itself.
        Every command remains closed to automatic retry.
        """
        command_id, patient_id, device_id, token = map(_text, (command_id, patient_id, device_id, token))
        if result not in ('success', 'failed', 'aborted', 'uncertain'):
            raise ValueError('invalid terminal result')
        with closing(_connect(self._path)) as connection:
            connection.execute('BEGIN IMMEDIATE')
            row = connection.execute('SELECT patient_id, device_id, token, status FROM dispatches WHERE command_id=?',
                                     (command_id,)).fetchone()
            if row is None or row[:3] != (patient_id, device_id, token) or row[3] != 'started':
                raise TransitionError('claim missing, mismatched, or already terminal')
            connection.execute('UPDATE dispatches SET status=? WHERE command_id=?', (result, command_id))
            connection.commit()

    def status(self, command_id):
        with closing(_connect(self._path)) as connection:
            row = connection.execute('SELECT status FROM dispatches WHERE command_id=?', (_text(command_id),)).fetchone()
            return row[0] if row else None
