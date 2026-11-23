"""Deterministic offline model of ambiguous RTDB command claims.

This is not the firmware and it does not access Firebase or actuators. It
demonstrates why returning on failure is useful but is not a durable hold.
"""
import unittest


def scan_return_on_failure(ids, has_processing, claim):
    if has_processing():
        return None
    for command_id in ids:
        if not claim(command_id):
            return None
        return command_id
    return None


class DurableStore:
    def __init__(self):
        self.unresolved = False


def scan_with_preclaim_hold(ids, store, has_processing, claim):
    if store.unresolved or has_processing() or not ids:
        return None
    # This models a successfully committed pre-dispatch marker, not actual NVS.
    store.unresolved = True
    if not claim(ids[0]):
        return None
    return ids[0]


class ClaimFailureModelTests(unittest.TestCase):
    def test_failure_returns_before_later_id_in_same_scan(self):
        calls = []
        def claim(command_id):
            calls.append(command_id)
            return False
        self.assertIsNone(scan_return_on_failure(['first', 'second'], lambda: False, claim))
        self.assertEqual(calls, ['first'])

    def test_return_alone_does_not_close_cross_poll_late_commit_race(self):
        calls = []
        def first_claim(command_id):
            calls.append(command_id)
            return False  # request timed out but may still commit remotely
        scan_return_on_failure(['first', 'second'], lambda: False, first_claim)
        # A later scan can see no processing *before* the first PUT commits.
        selected = scan_return_on_failure(['second'], lambda: False, lambda command_id: True)
        self.assertEqual(selected, 'second')  # counterexample, not safe behavior
        self.assertEqual(calls, ['first'])

    def test_preclaim_hold_blocks_next_scan_and_restart_in_model(self):
        store = DurableStore()
        calls = []
        def delayed_claim(command_id):
            calls.append(command_id)
            return False
        self.assertIsNone(scan_with_preclaim_hold(['first'], store, lambda: False, delayed_claim))
        # The same store object represents a previously durable record after reboot.
        self.assertIsNone(scan_with_preclaim_hold(['second'], store, lambda: False, delayed_claim))
        self.assertEqual(calls, ['first'])

    def test_processing_blocks_all_new_claims(self):
        calls = []
        self.assertIsNone(scan_return_on_failure(['first'], lambda: True, lambda x: calls.append(x)))
        self.assertEqual(calls, [])


if __name__ == '__main__':
    unittest.main()
