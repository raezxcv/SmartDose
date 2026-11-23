"""Offline schedule normalization research prototype, not a dispenser service.

Inputs are synthetic/already-obtained data; this module performs no I/O and is
not connected to Firebase, the Pi gateway, or an ESP32. A returned value is NOT
authorized, fresh, safe for NVS, or sufficient to permit any dose. In
particular, it does not check current ownership, configuration, source
authenticity, clock correctness, concurrent edits, or completeness of an
external transport; its caller-supplied transport flags are merely assertions.
"""
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
import re

_TIME = re.compile(r'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?Z$')
_FREQ = {'daily': 1, 'weekly': 2, 'once': 3}
_OFFSET = 8 * 3600
_MAX_TIME = 0xFFFFFFFF - _OFFSET
_PROJECT = re.compile(r'^[A-Za-z0-9_-]{1,128}$')
_FIELDS = frozenset(('patientUid', 'deviceId', 'compCode', 'compartment', 'medicationName',
                     'dosage', 'frequency', 'isActive', 'scheduledTime'))


@dataclass(frozen=True)
class NormalizedRow:
    identifier: str
    slot: int
    frequency: int
    start_utc: int
    dispatched_day: int
    medication_hash: int
    update_time: str


@dataclass(frozen=True)
class NormalizedSnapshot:
    owner: str
    device: str
    synced_utc: int
    rows: tuple
    assurance: str = 'unverified-offline-prototype'


def _text(value, maximum, *, allow_empty=False):
    if not isinstance(value, str) or (not value and not allow_empty):
        raise ValueError('missing text')
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError('control character')
    try:
        encoded = value.encode('utf-8', errors='strict')
    except UnicodeEncodeError as exc:
        raise ValueError('invalid text encoding') from exc
    if len(encoded) > maximum:
        raise ValueError('text exceeds device byte limit')
    return value


def _timestamp(value):
    if not isinstance(value, str) or len(value) > 39 or not _TIME.fullmatch(value):
        raise ValueError('timestamp must be an unambiguous UTC timestamp')
    try:
        return int(datetime.fromisoformat(value[:-1] + '+00:00').timestamp())
    except (ValueError, OverflowError, OSError) as exc:
        raise ValueError('invalid timestamp') from exc


def _typed(fields, key, kind, *, optional=False):
    if optional and key not in fields:
        return ''
    item = fields.get(key)
    if not isinstance(item, dict) or set(item) != {kind}:
        raise ValueError('missing or malformed typed field')
    return item[kind]


def _slot(value):
    _text(value, 80)
    if value.startswith('Compartment '):
        value = value[12:]
    elif value.startswith('C'):
        value = value[1:]
    if not value or any(c < '0' or c > '9' for c in value):
        raise ValueError('invalid compartment')
    # Firmware rejects as soon as the numeric prefix exceeds 10.
    number = 0
    for character in value:
        number = number * 10 + ord(character) - ord('0')
        if number > 10:
            raise ValueError('invalid compartment')
    if number < 1:
        raise ValueError('invalid compartment')
    return number


def _medication_hash(name, dosage):
    value = 2166136261
    for item in (name, dosage):
        for byte in item.encode('utf-8'):
            value = ((value ^ byte) * 16777619) & 0xFFFFFFFF
        value = ((value ^ 0xFF) * 16777619) & 0xFFFFFFFF
    return value


def normalize(query_rows, dispatched, *, project, owner, device, synced_utc,
              dispatch_day, query_complete, dispatch_read_complete):
    """Return an unverified snapshot or raise; never infer safety from success.

    The caller must supply explicit query/RTDB transport-completeness flags and
    the day for which the RTDB data was fetched. RTDB JSON null represents an
    empty value only when `dispatch_read_complete` is explicitly true. Even a
    valid response is not an atomic cross-service snapshot.
    """
    if query_complete is not True or dispatch_read_complete is not True:
        raise ValueError('incomplete transport')
    if not isinstance(project, str) or not _PROJECT.fullmatch(project):
        raise ValueError('invalid project')
    _text(owner, 128)
    _text(device, 32)
    if '/' in owner or '/' in device:
        raise ValueError('invalid identity')
    if type(synced_utc) is not int or not 1700000000 <= synced_utc <= _MAX_TIME:
        raise ValueError('invalid synchronization time')
    expected_day = datetime.fromtimestamp(synced_utc, tz=timezone.utc) + timedelta(seconds=_OFFSET)
    if dispatch_day != expected_day.date().isoformat():
        raise ValueError('dispatch data must match synchronization day')
    if dispatched is None:
        dispatched = {}
    if not isinstance(dispatched, dict):
        raise ValueError('invalid dispatch response')
    for identifier, state in dispatched.items():
        _text(identifier, 128)
        if '/' in identifier or type(state) is not bool:
            raise ValueError('invalid dispatch entry')
    if not isinstance(query_rows, list) or not query_rows:
        raise ValueError('missing query response')

    prefix = f'projects/{project}/databases/(default)/documents/schedules/'
    seen = set()
    rows = []
    for entry in query_rows:
        if not isinstance(entry, dict) or not entry or set(entry) - {'document', 'readTime'}:
            raise ValueError('unexpected query row')
        if 'readTime' in entry:
            _timestamp(entry['readTime'])
        if 'document' not in entry:
            if set(entry) != {'readTime'}:
                raise ValueError('invalid query metadata')
            continue
        document = entry['document']
        if not isinstance(document, dict) or set(document) - {'name', 'fields', 'updateTime', 'createTime'}:
            raise ValueError('malformed schedule document')
        name = document.get('name')
        if not isinstance(name, str) or not name.startswith(prefix):
            raise ValueError('unexpected schedule path')
        identifier = _text(name[len(prefix):], 128)
        if '/' in identifier or identifier in seen:
            raise ValueError('invalid or duplicate schedule id')
        seen.add(identifier)
        if len(seen) > 50:
            raise ValueError('schedule limit exceeded')
        _timestamp(document.get('updateTime'))
        if 'createTime' in document:
            _timestamp(document['createTime'])
        fields = document.get('fields')
        if not isinstance(fields, dict) or set(fields) - _FIELDS:
            raise ValueError('invalid projected fields')
        patient = _text(_typed(fields, 'patientUid', 'stringValue'), 128)
        actual_device = _text(_typed(fields, 'deviceId', 'stringValue'), 128)
        if patient != owner or actual_device != device:
            raise ValueError('ownership mismatch')
        if _typed(fields, 'isActive', 'booleanValue') is not True:
            raise ValueError('schedule is not active')
        comp_code = _text(_typed(fields, 'compCode', 'stringValue', optional=True), 80, allow_empty=True)
        compartment = _text(_typed(fields, 'compartment', 'stringValue', optional=True), 80, allow_empty=True)
        slot = _slot(comp_code or compartment)
        medication = _text(_typed(fields, 'medicationName', 'stringValue'), 80)
        dosage = _text(_typed(fields, 'dosage', 'stringValue'), 80)
        frequency = _text(_typed(fields, 'frequency', 'stringValue'), 15).lower()
        if frequency not in _FREQ:
            raise ValueError('unsupported automatic frequency')
        start = _timestamp(_typed(fields, 'scheduledTime', 'timestampValue'))
        if not 1700000000 <= start <= _MAX_TIME:
            raise ValueError('schedule outside device time range')
        local_day = (synced_utc + _OFFSET) // 86400 if dispatched.get(identifier) is True else 0
        rows.append(NormalizedRow(identifier, slot, _FREQ[frequency], start, local_day,
                                  _medication_hash(medication, dosage), document['updateTime']))
    return NormalizedSnapshot(owner, device, synced_utc, tuple(rows))
