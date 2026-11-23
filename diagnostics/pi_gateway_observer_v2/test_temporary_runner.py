import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import os

SPEC = importlib.util.spec_from_file_location('temp_runner', Path(__file__).with_name('temporary_runner.py'))
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


class FakeController:
    def __init__(self, settings):
        self.settings = settings
        self.calls = []
        self.fail_diagnostic_restart = False
        self.changed_after_restore = False
        self.events = ['[gateway-diag] esp response batch_get 200', 'secret should never be printed']

    def show(self):
        if self.changed_after_restore and self.calls.count('restart') >= 2:
            return {**self.settings, 'ExecStart':'{ path=/bin/other ; argv[]=/bin/other ; }'}
        return self.settings
    def reload(self): self.calls.append('reload')
    def restart(self):
        self.calls.append('restart')
        if self.fail_diagnostic_restart and self.calls.count('restart') == 1:
            raise RuntimeError('diagnostic startup failed')
    def active(self): return True
    def diagnostics(self, since): return self.events


class TemporaryRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        repo = Path(__file__).resolve().parents[2]
        self.gateway = repo / 'raspberry_pi/gateway_proxy.py'
        self.unit = repo / 'raspberry_pi/smartdose-firebase-gateway.service'
        self.wrapper = Path(__file__).with_name('gateway_diagnostic.py')
        self.temp_wrapper = base / 'runtime-wrapper.py'
        self.dropin = base / 'unit.d/97-smartdose-temporary-diagnostic.conf'
        self.paths = runner.Paths(self.gateway, self.unit, self.wrapper, self.temp_wrapper, self.dropin)
        self.settings = runner.expected_settings()
        self.ctl = FakeController(self.settings)
        self.output = []

    def execute(self):
        return runner.run_session(self.paths, self.ctl, self.output.append, lambda _: None, lambda: 1000)

    def test_success_restores_service_and_emits_only_allowed_events(self):
        self.assertEqual(self.execute(), 0)
        self.assertFalse(self.temp_wrapper.exists())
        self.assertFalse(self.dropin.exists())
        self.assertEqual(self.ctl.calls, ['reload', 'restart', 'reload', 'restart'])
        self.assertIn('[gateway-diag] esp response batch_get 200', self.output)
        self.assertNotIn('secret should never be printed', self.output)

    def test_refuses_unexpected_systemd_dropin_without_changes(self):
        self.ctl.settings = {**self.settings, 'DropInPaths': '/tmp/unknown.conf'}
        self.assertNotEqual(self.execute(), 0)
        self.assertEqual(self.ctl.calls, [])
        self.assertFalse(self.dropin.exists())

    def test_refuses_changed_execstart_without_changes(self):
        self.ctl.settings = {**self.settings, 'ExecStart': '{ path=/bin/other ; argv[]=/bin/other ; }'}
        self.assertNotEqual(self.execute(), 0)
        self.assertEqual(self.ctl.calls, [])

    def test_refuses_existing_target_without_overwriting(self):
        self.temp_wrapper.write_text('leave alone', encoding='utf-8')
        self.assertNotEqual(self.execute(), 0)
        self.assertEqual(self.temp_wrapper.read_text(encoding='utf-8'), 'leave alone')
        self.assertEqual(self.ctl.calls, [])

    def test_restart_failure_removes_only_own_files_and_restores(self):
        self.ctl.fail_diagnostic_restart = True
        self.assertNotEqual(self.execute(), 0)
        self.assertFalse(self.temp_wrapper.exists())
        self.assertFalse(self.dropin.exists())
        self.assertEqual(self.ctl.calls, ['reload', 'restart', 'reload', 'restart'])

    def test_never_claims_restored_when_service_configuration_changed(self):
        self.ctl.changed_after_restore = True
        self.assertNotEqual(self.execute(), 0)
        self.assertIn('Gateway restoration is not confirmed. Stop and contact support.', self.output)
        self.assertNotIn('Original gateway service restored and active.', self.output)

    def test_interruption_restores_original_service(self):
        def interrupted(_): raise KeyboardInterrupt()
        result = runner.run_session(self.paths, self.ctl, self.output.append, interrupted, lambda: 1000)
        self.assertNotEqual(result, 0)
        self.assertFalse(self.temp_wrapper.exists())
        self.assertFalse(self.dropin.exists())
        self.assertEqual(self.ctl.calls, ['reload', 'restart', 'reload', 'restart'])
        self.assertIn('Original gateway service restored and active.', self.output)

    def test_unknown_gateway_hash_fails_before_changes(self):
        bad_gateway = Path(self.temp.name) / 'gateway.py'
        bad_gateway.write_text('unknown', encoding='utf-8')
        self.paths = runner.Paths(bad_gateway, self.unit, self.wrapper, self.temp_wrapper, self.dropin)
        self.assertNotEqual(self.execute(), 0)
        self.assertEqual(self.ctl.calls, [])

    def test_dropin_write_failure_does_not_restart_unchanged_gateway(self):
        original = runner.create_new
        def create(path, content, created):
            if path == self.dropin:
                raise OSError('simulated')
            return original(path, content, created)
        with patch.object(runner, 'create_new', side_effect=create):
            self.assertNotEqual(self.execute(), 0)
        self.assertFalse(self.temp_wrapper.exists())
        self.assertEqual(self.ctl.calls, [])

    def test_partial_dropin_write_is_removed_and_original_service_restored(self):
        original = runner.create_new
        def create(path, content, created):
            if path != self.dropin:
                return original(path, content, created)
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
            file_stat = os.fstat(fd)
            created.append((path, content, file_stat.st_dev, file_stat.st_ino))
            os.write(fd, content[:8])
            os.close(fd)
            raise OSError('simulated partial write')
        with patch.object(runner, 'create_new', side_effect=create):
            self.assertNotEqual(self.execute(), 0)
        self.assertFalse(self.dropin.exists())
        self.assertFalse(self.temp_wrapper.exists())
        self.assertEqual(self.ctl.calls, ['reload', 'restart'])
        self.assertIn('Original gateway service restored and active.', self.output)

    def test_replaced_dropin_is_preserved_and_restoration_unconfirmed(self):
        def replace(_):
            self.dropin.rename(self.dropin.with_suffix('.original'))
            self.dropin.write_bytes(runner.DROPIN_CONTENT)
        result = runner.run_session(self.paths, self.ctl, self.output.append, replace, lambda: 1000)
        self.assertNotEqual(result, 0)
        self.assertTrue(self.dropin.exists())
        self.assertEqual(self.dropin.read_bytes(), runner.DROPIN_CONTENT)
        self.assertIn('Gateway restoration is not confirmed. Stop and contact support.', self.output)
        self.assertEqual(self.ctl.calls, ['reload', 'restart'])

    def test_signal_is_unblocked_only_after_new_file_identity_recorded(self):
        created = []
        calls = []
        def mask(operation, signals):
            calls.append((operation, len(created)))
            return set()
        with patch.object(runner.signal, 'pthread_sigmask', mask, create=True), \
             patch.object(runner.signal, 'SIG_BLOCK', 100, create=True), \
             patch.object(runner.signal, 'SIG_SETMASK', 101, create=True):
            runner.create_new(self.temp_wrapper, b'abc', created)
        self.assertEqual(calls, [(100, 0), (101, 1)])

    def test_unsafe_journal_lines_are_not_shown(self):
        self.ctl.events = ['[gateway-diag] esp response batch_get 200 secret', '[gateway-diag] other response other 200', 'credential']
        self.assertEqual(self.execute(), 0)
        self.assertIn('[gateway-diag] other response other 200', self.output)
        self.assertFalse(any('secret' in x or 'credential' in x for x in self.output))


if __name__ == '__main__': unittest.main()
