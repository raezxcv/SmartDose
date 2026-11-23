"""Run the actual pre-sleep RTC scheduler function against offline host stubs.

No ESP, network, Firebase, Pi, medication, or real motor is accessed.
The simulation exercises the local scheduler only; it is not an end-to-end test.
"""
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_config_probe_static import function_source

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'SmartDose_Pi_Gateway' / 'SmartDose_Pi_Gateway.ino'
HARNESS = ROOT / 'diagnostics' / 'pre_sleep_rtc_harness.cpp'
ZIG = ROOT / '.tools' / 'ziglang' / 'ziglang' / 'zig.exe'


class PreSleepRtcTests(unittest.TestCase):
    def test_actual_rtc_gate_with_simulated_state(self):
        self.assertTrue(HARNESS.is_file(), 'isolated host harness must exist')
        self.assertTrue(ZIG.is_file(), 'host C++ compiler is unavailable')
        source = function_source(SOURCE.read_text(encoding='utf8'), 'checkOfflineSchedules')
        text = HARNESS.read_text(encoding='utf8')
        marker = '// ACTUAL_FIRMWARE_FUNCTION'
        self.assertEqual(1, text.count(marker))
        text = text.replace(marker, source)
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            generated = directory / 'rtc_test.cpp'
            executable = directory / 'rtc_test.exe'
            generated.write_text(text, encoding='utf8')
            subprocess.run([str(ZIG), 'c++', '-std=c++17', str(generated), '-o', str(executable)],
                           check=True, capture_output=True, timeout=60)
            result = subprocess.run([str(executable)], check=True, capture_output=True, text=True, timeout=10)
            self.assertIn('RTC scheduler branch tests passed', result.stdout)


if __name__ == '__main__':
    unittest.main()
