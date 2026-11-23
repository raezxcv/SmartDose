"""Offline tests for the narrowly scoped owner projection experiment."""
import sys
import unittest
from pathlib import Path
import subprocess
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from owner_mask_candidate import derive
from test_config_probe_static import function_source

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / '.tools/SmartDose_Pi_OnlineComplete/SmartDose_Pi_OnlineComplete.ino'


class OwnerMaskTests(unittest.TestCase):
    def test_projection_changes_only_one_owner_fetch(self):
        source = BASE.read_text(encoding='utf-8')
        candidate = derive(source)
        before = function_source(source, 'fetchPatientUid')
        after = function_source(candidate, 'fetchPatientUid')
        self.assertEqual(candidate, source.replace(before, after, 1))
        self.assertIn('?mask.fieldPaths=patientUid', after)
        self.assertIn('DynamicJsonDocument document(2048)', after)
        self.assertEqual(function_source(source, 'verifyHardwareAccess'),
                         function_source(candidate, 'verifyHardwareAccess'))
        for name in ('checkAndExecuteDueSchedules', 'processHardwareRequest',
                     'executeDispenseCycle', 'firestoreGet'):
            self.assertEqual(function_source(source, name), function_source(candidate, name))

    def test_source_drift_is_rejected(self):
        source = BASE.read_text(encoding='utf-8')
        changed = source.replace('DynamicJsonDocument document(4096);\n  if (!firestoreGet("devices/" + DEVICE_ID, document))',
                                 'DynamicJsonDocument document(3000);\n  if (!firestoreGet("devices/" + DEVICE_ID, document))', 1)
        with self.assertRaises(ValueError):
            derive(changed)

    def test_real_32_bit_owner_verification_fails_closed(self):
        source = derive(BASE.read_text(encoding='utf-8'))
        functions = '\n\n'.join(function_source(source, name) for name in
                                ('fsString', 'fetchPatientUid', 'verifyHardwareAccess'))
        # The host uses std::string in place of Arduino String; this method is
        # the sole spelling difference in the extracted function.
        functions = functions.replace('owner.isEmpty()', 'owner.empty()')
        suffix = r'''
void expect(bool v, const char* why) { if (!v) { std::fprintf(stderr,"FAIL: %s\n", why); std::exit(1); } }
int main() {
  accessResponse = R"({"patientUid":"same-owner"})";
  documentResponse = R"({"fields":{"patientUid":{"stringValue":"same-owner"}}})";
  expect(verifyHardwareAccess(), "matching owner succeeds");
  expect(requestedPath == "devices/SD-TEST?mask.fieldPaths=patientUid", "only projected URL requested");
  expect(trustedPatientUid == "same-owner" && hardwareAccessReady, "only matched owner trusted");
  documentResponse = R"({"fields":{"patientUid":{"stringValue":"other-owner"}}})";
  expect(!verifyHardwareAccess() && !hardwareAccessReady && trustedPatientUid.empty(), "mismatch closed");
  documentResponse = R"({"fields":{}})";
  expect(!verifyHardwareAccess() && !hardwareAccessReady, "missing owner closed");
  accessResponse = R"({"patientUid":""})";
  expect(!verifyHardwareAccess() && !hardwareAccessReady, "empty access owner closed");
  accessResponse = R"({"patientUid":"same-owner"})";
  firestoreOk = false;
  expect(!verifyHardwareAccess() && !hardwareAccessReady, "device read failure closed");
  firestoreOk = true; rtdbOk = false;
  expect(!verifyHardwareAccess() && !hardwareAccessReady, "access read failure closed");
  std::puts("actual projected owner-verification functions passed");
}
'''
        prefix = (ROOT / 'diagnostics/owner_mask_native_prefix.cpp').read_text(encoding='utf-8')
        zig = ROOT / '.tools/ziglang/ziglang/zig.exe'
        includes = ROOT / '.tools/arduino-user/libraries/ArduinoJson/src'
        with tempfile.TemporaryDirectory() as directory:
            cpp = Path(directory) / 'owner.cpp'
            exe = Path(directory) / 'owner.exe'
            cpp.write_text(prefix + '\n' + functions + '\n' + suffix, encoding='utf-8')
            subprocess.run([str(zig), 'c++', '-target', 'x86-windows-gnu', '-std=c++17',
                            '-I', str(includes), str(cpp), '-o', str(exe)], check=True,
                           capture_output=True, timeout=60)
            result = subprocess.run([str(exe)], check=True, capture_output=True,
                                    text=True, timeout=15)
            self.assertIn('actual projected owner-verification functions passed', result.stdout)


if __name__ == '__main__':
    unittest.main()
