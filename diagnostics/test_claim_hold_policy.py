"""Synthetic reboot/unknown-outcome tests; no real I/O."""
import unittest
from claim_hold_policy import ClaimHold, Record


class Storage:
    def __init__(self): self.row = ('clear', None); self.fail = False
    def read(self):
        if self.fail: raise OSError()
        return self.row
    def write(self, kind, record):
        if self.fail: raise OSError()
        self.row = (kind, record)


class HoldTests(unittest.TestCase):
    def setUp(self):
        self.store = Storage(); self.hold = ClaimHold(self.store); self.hold.boot()
        self.record = Record('device', 'owner', 'command')

    def test_intent_is_durable_before_cas_and_survives_reboot(self):
        self.assertTrue(self.hold.begin(self.record))
        self.assertEqual(self.store.row, ('intent', self.record))
        self.assertFalse(self.hold.allow_new_automatic_work)
        restarted = ClaimHold(self.store); restarted.boot()
        self.assertFalse(restarted.allow_new_automatic_work)
        self.assertFalse(restarted.begin(Record('device', 'owner', 'other')))

    def test_ambiguous_claim_cannot_start_another(self):
        self.assertTrue(self.hold.begin(self.record)); self.hold.claim_unknown()
        self.assertFalse(self.hold.begin(Record('device', 'owner', 'next')))
        self.assertFalse(self.hold.allow_new_automatic_work)

    def test_resolution_needs_exact_record_and_all_evidence(self):
        self.assertTrue(self.hold.begin(self.record)); self.hold.claim_unknown()
        flags = dict(exact_terminal_verified=True, other_processing_absent=True, physical_outcome_checked=True)
        self.assertFalse(self.hold.resolve(Record('device', 'owner', 'other'), **flags))
        for key in flags:
            changed = dict(flags); changed[key] = False
            self.assertFalse(self.hold.resolve(self.record, **changed))
        self.assertTrue(self.hold.resolve(self.record, **flags))
        self.assertTrue(self.hold.allow_new_automatic_work)
        restarted = ClaimHold(self.store); restarted.boot()
        self.assertTrue(restarted.allow_new_automatic_work)

    def test_io_error_and_corruption_hold(self):
        self.store.fail = True
        self.assertFalse(self.hold.begin(self.record))
        self.assertFalse(self.hold.allow_new_automatic_work)
        restarted = ClaimHold(self.store); restarted.boot()
        self.assertFalse(restarted.allow_new_automatic_work)
        self.store.fail = False; self.store.row = ('garbled', None)
        restarted.boot(); self.assertFalse(restarted.allow_new_automatic_work)

    def test_uncertain_clear_does_not_release_in_memory(self):
        self.assertTrue(self.hold.begin(self.record)); self.hold.claim_unknown()
        self.store.fail = True
        self.assertFalse(self.hold.resolve(self.record, exact_terminal_verified=True,
            other_processing_absent=True, physical_outcome_checked=True))
        self.assertFalse(self.hold.allow_new_automatic_work)
