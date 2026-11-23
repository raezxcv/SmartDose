"""Simulate the calibrated release cycle from the sketch used for packaging."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_config_probe_static import function_source


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DEFAULT = ROOT / '.tools/SmartDose_Pi_CalibratedWiggle/SmartDose_Pi_CalibratedWiggle.ino'
SKETCH = Path(os.environ.get('SMARTDOSE_WIGGLE_TEST_SKETCH', DEFAULT))


class CalibratedWiggleTests(unittest.TestCase):
    sketch = SKETCH
    runner_args = ()
    expected_scenarios = 500

    def test_shared_cycle_calls_calibrated_wiggle(self):
        source = self.sketch.read_text(encoding='utf-8')
        cycle = function_source(source, 'executeDispenseCycle')
        self.assertTrue(re.search(r'wiggleDispenseServo\s*\(', cycle),
                        'The release cycle does not invoke calibrated vibration')
        manual = function_source(source, 'handleButtons')
        dispatch = function_source(source, 'processHardwareRequest')
        schedules = function_source(source, 'checkAndExecuteDueSchedules')
        self.assertIn('executeDispenseCycle(selectedSlot, dispenseQty, "manual", "")', manual)
        self.assertIn('executeDispenseCycle(request.slot, request.quantity,', dispatch)
        self.assertIn('request.kind == HW_SCHEDULE ? "scheduled" : request.kind == HW_EMERGENCY ? "emergency" : "app"', dispatch)
        self.assertIn('request.kind = HW_SCHEDULE; request.slot = scheduled.slot;', schedules)

    def test_motion_at_servo_pins(self):
        source = self.sketch.read_text(encoding='utf-8')
        harness = (HERE / 'calibrated_wiggle_harness.cpp').read_text(encoding='utf-8')
        constants = []
        for name in ('slotDispenseAngles', 'GATE_CLOSED', 'GATE_OPEN', 'WIGGLE_MIN_DEG',
                     'WIGGLE_MAX_DEG', 'WIGGLE_STEP_MS', 'WIGGLE_CYCLES'):
            found = re.search(r'const int ' + name + r'\b[^;]*;', source)
            self.assertIsNotNone(found, name)
            constants.append(found[0])
        proof = (HERE / 'online_only/gateway_proof.h').read_text()
        functions = [proof[proof.index('namespace online_only'):]]
        functions.extend(function_source(source, name) for name in
                         ('onPillDrop', 'persistAutomaticPause', 'smoothServoMove',
                          'wiggleDispenseServo', 'executeDispenseCycle'))
        cpp_source = harness.replace('// ACTUAL_CONSTANTS', '\n'.join(constants))
        cpp_source = cpp_source.replace('// ACTUAL_FUNCTIONS', '\n'.join(functions))
        local = next((ROOT / '.tools/android-sdk/ndk').glob(
            '*/toolchains/llvm/prebuilt/*/bin/clang++.exe'), None)
        compiler = str(local) if local else shutil.which('clang++')
        self.assertIsNotNone(compiler, 'A clang++ compiler with the wasm32 target is required')
        exports = ('pulse', 'init', 'run', 'quantity', 'outcome', 'verified', 'slotAtRelease',
                   'stock', 'paused', 'armed')
        with tempfile.TemporaryDirectory() as tmp:
            cpp, wasm = Path(tmp) / 'cycle.cpp', Path(tmp) / 'cycle.wasm'
            cpp.write_text(cpp_source, encoding='utf-8')
            build = subprocess.run([compiler, '--target=wasm32-unknown-unknown', '-nostdlib',
                                    '-std=c++17', '-fno-exceptions', '-fno-rtti', '-fno-stack-protector',
                                    '-Wl,--no-entry', '-Wl,--allow-undefined',
                                    *['-Wl,--export=' + symbol for symbol in exports],
                                    str(cpp), '-o', str(wasm)], capture_output=True, text=True, timeout=45)
            self.assertEqual(build.returncode, 0, build.stderr)
            result = subprocess.run([shutil.which('node') or 'node', str(HERE / 'calibrated_wiggle_runner.cjs'),
                                     str(wasm), *self.runner_args], capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f'{self.expected_scenarios} calibrated motion scenarios passed', result.stdout)


if __name__ == '__main__':
    unittest.main()
