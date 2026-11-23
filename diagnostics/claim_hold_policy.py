"""Experimental isolated state model; not connected to ESP32 or Firebase.

The real firmware must implement atomic NVS persistence on its hardware task,
an acknowledged inter-task barrier, authenticated reconciliation and a user
recovery UI. This model assumes a single writer and atomic durable records.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Record:
    device: str
    owner: str
    command: str


def valid(record):
    return (isinstance(record, Record) and all(isinstance(v, str) and 0 < len(v) <= 128
            and '\x00' not in v for v in (record.device, record.owner, record.command)))


class ClaimHold:
    def __init__(self, storage):
        self.storage = storage
        self.state = 'unchecked'
        self.record = None

    def boot(self):
        """Unreadable or corrupt persisted state requires operator recovery."""
        self.state, self.record = 'held-unknown', None
        try:
            kind, record = self.storage.read()
        except Exception:
            return
        if kind == 'clear' and record is None:
            self.state = 'ready'
        elif kind == 'intent' and valid(record):
            self.state, self.record = 'held-reconcile', record

    def begin(self, record):
        """Must run and durably acknowledge before sending any CAS request."""
        if self.state != 'ready' or not valid(record): return False
        self.state, self.record = 'held-unknown', record
        try:
            self.storage.write('intent', record)
            if self.storage.read() != ('intent', record): return False
        except Exception:
            return False
        self.state = 'in-flight'
        return True

    def claim_unknown(self):
        if self.state == 'in-flight': self.state = 'held-reconcile'

    def resolve(self, record, *, exact_terminal_verified, other_processing_absent,
                physical_outcome_checked):
        """Evidence booleans represent independently implemented caller checks."""
        if (self.state not in ('held-reconcile', 'in-flight') or record != self.record
                or not exact_terminal_verified or not other_processing_absent
                or not physical_outcome_checked): return False
        self.state = 'held-unknown'
        try:
            self.storage.write('clear', None)
            if self.storage.read() != ('clear', None): return False
        except Exception:
            return False
        self.state, self.record = 'ready', None
        return True

    @property
    def allow_new_automatic_work(self):
        return self.state == 'ready'
