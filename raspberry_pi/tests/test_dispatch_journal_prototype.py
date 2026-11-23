"""Offline tests only: no Firebase, network, or actuator access."""
import importlib.util
import sys
from pathlib import Path
import tempfile
import unittest
import concurrent.futures
import subprocess
from contextlib import closing

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'prototypes'))


class JournalPrototypeTests(unittest.TestCase):
    def test_durable_claim_cannot_be_replayed_after_restart(self):
        spec = importlib.util.find_spec('dispatch_journal')
        self.assertIsNotNone(spec, 'dispatch journal module must exist')
        import dispatch_journal as journal
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'journal.sqlite3'
            journal.initialize(path)
            first = journal.DispatchJournal(path)
            token = first.start('command-1', 'patient-1', 'device-1', 7, 1, '0' * 64)
            self.assertTrue(token)
            restarted = journal.DispatchJournal(path)
            self.assertIsNone(restarted.start('command-1', 'patient-1', 'device-1', 7, 1, '0' * 64))
            self.assertEqual('started', restarted.status('command-1'))

    def test_concurrent_claims_only_one_wins(self):
        import dispatch_journal as journal
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'journal.sqlite3'
            journal.initialize(path)
            def claim(_):
                return journal.DispatchJournal(path).start('cmd', 'patient', 'device', 10, 1, '0' * 64)
            with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
                claims = list(pool.map(claim, range(30)))
            self.assertEqual(1, sum(token is not None for token in claims))

    def test_a_new_process_cannot_replay_started_claim(self):
        import dispatch_journal as journal
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'journal.sqlite3'
            journal.initialize(path)
            journal.DispatchJournal(path).start('cmd', 'patient', 'device', 7, 1, '0' * 64)
            script = ('import sys; sys.path.insert(0,sys.argv[1]); '
                      'from dispatch_journal import DispatchJournal; '
                      "j=DispatchJournal(sys.argv[2]); "
                      "assert j.status('cmd') == 'started'; "
                      "assert j.start('cmd','patient','device',7,1,'0'*64) is None")
            subprocess.run([sys.executable, '-c', script,
                            str(Path(__file__).resolve().parents[1] / 'prototypes'), str(path)],
                           check=True, capture_output=True)

    def test_command_id_is_bound_to_patient_device_and_dose(self):
        import dispatch_journal as journal
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'journal.sqlite3'
            journal.initialize(path)
            j = journal.DispatchJournal(path)
            j.start('cmd', 'patient', 'device', 7, 1, '0' * 64)
            for patient, device, slot in [('other', 'device', 7), ('patient', 'other', 7),
                                          ('patient', 'device', 8)]:
                with self.subTest(patient=patient, device=device, slot=slot):
                    with self.assertRaises(journal.IdentityConflict):
                        j.start('cmd', patient, device, slot, 1, '0' * 64)
            self.assertEqual('started', j.status('cmd'))

    def test_uncertain_and_aborted_are_distinct_and_never_replayed(self):
        import dispatch_journal as journal
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'journal.sqlite3'
            journal.initialize(path)
            j = journal.DispatchJournal(path)
            for result in ('uncertain', 'aborted', 'success', 'failed'):
                device = 'device-' + result
                token = j.start(result, 'patient', device, 7, 1, '0' * 64)
                j.finish(result, 'patient', device, token, result)
                self.assertEqual(result, j.status(result))
                self.assertIsNone(j.start(result, 'patient', device, 7, 1, '0' * 64))
                with self.assertRaises(journal.TransitionError):
                    j.finish(result, 'patient', device, token, 'success')
                self.assertEqual(result, journal.DispatchJournal(path).status(result))

    def test_invalid_identity_cannot_finish_or_change_started_claim(self):
        import dispatch_journal as journal
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'journal.sqlite3'
            journal.initialize(path)
            j = journal.DispatchJournal(path)
            token = j.start('cmd', 'patient', 'device', 7, 1, '0' * 64)
            for patient, device, attempted_token in [('bad', 'device', token),
                                                      ('patient', 'bad', token),
                                                      ('patient', 'device', 'bad')]:
                with self.assertRaises(journal.TransitionError):
                    j.finish('cmd', patient, device, attempted_token, 'success')
            self.assertEqual('started', j.status('cmd'))

    def test_missing_corrupt_and_existing_journal_do_not_reset_history(self):
        import dispatch_journal as journal
        import sqlite3
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'journal.sqlite3'
            with self.assertRaises(sqlite3.Error):
                journal.DispatchJournal(path)
            self.assertFalse(path.exists())
            journal.initialize(path)
            j = journal.DispatchJournal(path)
            j.start('cmd', 'patient', 'device', 7, 1, '0' * 64)
            with self.assertRaises(FileExistsError):
                journal.initialize(path)
            self.assertEqual('started', journal.DispatchJournal(path).status('cmd'))
            path.write_bytes(b'corrupt')
            with self.assertRaises(sqlite3.Error):
                journal.DispatchJournal(path)

    def test_invalid_dose_and_identifiers_fail_closed(self):
        import dispatch_journal as journal
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'journal.sqlite3'
            journal.initialize(path)
            j = journal.DispatchJournal(path)
            for command, slot, quantity in [('', 1, 1), ('cmd', 0, 1), ('cmd', 11, 1),
                                             ('cmd', 1, 2), ('cmd', True, 1), ('cmd', 1, True)]:
                with self.assertRaises(ValueError):
                    j.start(command, 'patient', 'device', slot, quantity, '0' * 64)
            self.assertIsNone(j.status('cmd'))

    def test_same_command_id_with_changed_canonical_payload_is_rejected(self):
        import dispatch_journal as journal
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'journal.sqlite3'
            journal.initialize(path)
            j = journal.DispatchJournal(path)
            original = 'a' * 64
            changed = 'b' * 64
            j.start('cmd', 'patient', 'device', 7, 1, original)
            with self.assertRaises(journal.IdentityConflict):
                j.start('cmd', 'patient', 'device', 7, 1, changed)
            self.assertIsNone(j.start('cmd', 'patient', 'device', 7, 1, original))

    def test_payload_digest_is_mandatory_and_validated(self):
        import dispatch_journal as journal
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'journal.sqlite3'
            journal.initialize(path)
            j = journal.DispatchJournal(path)
            for digest in ('', 'z' * 64, '0' * 63, 'A' * 64, None):
                with self.assertRaises(ValueError):
                    j.start('cmd', 'patient', 'device', 7, 1, digest)
            self.assertIsNone(j.status('cmd'))

    def test_database_write_failure_never_returns_a_claim(self):
        import dispatch_journal as journal
        import sqlite3
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'journal.sqlite3'
            journal.initialize(path)
            j = journal.DispatchJournal(path)
            with closing(sqlite3.connect(path)) as connection:
                connection.execute("CREATE TRIGGER reject_write BEFORE INSERT ON dispatches "
                                   "BEGIN SELECT RAISE(FAIL, 'disk failure simulation'); END")
                connection.commit()
            with self.assertRaises(sqlite3.DatabaseError):
                j.start('cmd', 'patient', 'device', 7, 1, '0' * 64)
            self.assertIsNone(j.status('cmd'))

    def test_device_with_started_claim_blocks_different_command_even_after_restart(self):
        import dispatch_journal as journal
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'journal.sqlite3'
            journal.initialize(path)
            journal.DispatchJournal(path).start('cmd1', 'patient', 'device', 7, 1, '0' * 64)
            restarted = journal.DispatchJournal(path)
            with self.assertRaises(journal.DeviceHold):
                restarted.start('cmd2', 'patient', 'device', 8, 1, '1' * 64)
            self.assertIsNone(restarted.status('cmd2'))
            self.assertIsNotNone(restarted.start('cmd-other', 'patient', 'other-device', 8, 1, '1' * 64))

    def test_failed_and_uncertain_remain_held_and_known_terminals_release(self):
        import dispatch_journal as journal
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'journal.sqlite3'
            journal.initialize(path)
            j = journal.DispatchJournal(path)
            token = j.start('uncertain', 'patient', 'held-device', 7, 1, '0' * 64)
            j.finish('uncertain', 'patient', 'held-device', token, 'uncertain')
            restarted = journal.DispatchJournal(path)
            with self.assertRaises(journal.DeviceHold):
                restarted.start('different', 'patient', 'held-device', 7, 1, '1' * 64)
            with self.assertRaises(journal.TransitionError):
                restarted.finish('uncertain', 'patient', 'held-device', token, 'aborted')
            failed = j.start('failed', 'patient', 'failed-device', 7, 1, '0' * 64)
            j.finish('failed', 'patient', 'failed-device', failed, 'failed')
            with self.assertRaises(journal.DeviceHold):
                journal.DispatchJournal(path).start('different', 'patient', 'failed-device', 7, 1, '1' * 64)
            for result in ('success', 'aborted'):
                device = 'device-' + result
                token = j.start('first-' + result, 'patient', device, 7, 1, '0' * 64)
                j.finish('first-' + result, 'patient', device, token, result)
                self.assertIsNotNone(restarted.start('second-' + result, 'patient', device, 7, 1, '1' * 64))

    def test_concurrent_different_commands_on_one_device_only_one_wins(self):
        import dispatch_journal as journal
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'journal.sqlite3'
            journal.initialize(path)
            def claim(index):
                try:
                    return journal.DispatchJournal(path).start('cmd' + str(index), 'patient', 'device', 7, 1, '0' * 64)
                except journal.DeviceHold:
                    return None
            with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
                claims = list(pool.map(claim, range(30)))
            self.assertEqual(1, sum(token is not None for token in claims))

    def test_identifiers_are_bounded_in_utf8_bytes_and_reject_invalid_unicode(self):
        import dispatch_journal as journal
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'journal.sqlite3'
            journal.initialize(path)
            j = journal.DispatchJournal(path)
            # 64 two-byte characters exactly fill a 128-byte identifier.
            valid = '\u00e9' * 64
            self.assertIsNotNone(j.start(valid, 'patient', 'device-a', 1, 1, '0' * 64))
            self.assertEqual('started', j.status(valid))
            for invalid in ('\u00e9' * 65, '\ud800'):
                with self.subTest(invalid=repr(invalid)):
                    with self.assertRaises(ValueError):
                        j.start(invalid, 'patient', 'device-b', 1, 1, '0' * 64)

    def test_old_journal_schema_is_not_silently_opened(self):
        import dispatch_journal as journal
        import sqlite3
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'old.sqlite3'
            with closing(sqlite3.connect(path)) as connection:
                connection.execute('CREATE TABLE journal_meta (version INTEGER NOT NULL)')
                connection.execute('INSERT INTO journal_meta VALUES (1)')
                connection.execute('''CREATE TABLE dispatches (
                  command_id TEXT PRIMARY KEY, patient_id TEXT, device_id TEXT,
                  slot INTEGER, quantity INTEGER, payload_digest TEXT, token TEXT, status TEXT)''')
                connection.commit()
            with self.assertRaises(sqlite3.DatabaseError):
                journal.DispatchJournal(path)


if __name__ == '__main__':
    unittest.main()
