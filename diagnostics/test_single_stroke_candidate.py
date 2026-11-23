"""Exercise the isolated candidate with fake sensors and no hardware access."""
import shutil
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from derive_single_stroke_candidate import DEST, ROOT, SOURCE, derive
from test_config_probe_static import function_source


class SingleStrokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = SOURCE.read_text(encoding='utf-8')
        cls.candidate = DEST.read_text(encoding='utf-8')

    def test_only_c1_angle_changes_from_working_calibration(self):
        baseline = (ROOT / 'SmartDose1.6.ino').read_text(encoding='utf-8')
        def values(source, name):
            match = re.search(r'const int ' + name + r'\[11\]\s*=\s*\{([^}]*)\}', source)
            self.assertIsNotNone(match, name)
            numbers = re.sub(r'//[^\n]*', '', match.group(1)).split(',')
            result = [int(number.strip()) for number in numbers]
            self.assertEqual(len(result), 11)
            return result
        angles = values(baseline, 'slotDispenseAngles')
        self.assertEqual(angles[1], 145)
        angles[1] = 147
        self.assertEqual(values(self.candidate, 'slotDispenseAngles'), angles)
        self.assertEqual(values(self.candidate, 'compartmentSteps'), values(baseline, 'compartmentSteps'))

    def test_source_and_scope(self):
        self.assertEqual(self.candidate, derive(self.base))
        # The C1 release angle and build marker are the only differences
        # permitted outside these functions.
        old, new = self.base, self.candidate
        old_buttons = function_source(old, 'handleButtons')
        new_buttons = function_source(new, 'handleButtons')
        self.assertEqual(old_buttons.replace('else if (pressed[3]) dispState = DISP_SELECT_QTY;',
                                            '''else if (pressed[3]) {
          dispenseQty = 1;
          dispState = DISP_SELECT_QTY;
        }'''), new_buttons)
        for name in ('executeDispenseCycle', 'cloudWriteDispensingEvent', 'handleButtons'):
            old = old.replace(function_source(old, name), name, 1)
            new = new.replace(function_source(new, name), name, 1)
        old = old.replace("  145,  // C1 - preserve the current working sketch's calibration",
                          "  147,  // C1")
        self.assertEqual(old, new.replace('"ONE STROKE V3"', '"PRECON V1"'))
        self.assertNotIn('wiggleDispenseServo(', function_source(self.candidate, 'executeDispenseCycle'))
        self.assertIn('localAutomaticPaused = localPreferences.getBool("autoHold", false);',
                      function_source(self.candidate, 'loadWorkflowScheduleState'))

    def test_motion(self):
        diag = Path(__file__).resolve().parent
        compiler = next((ROOT / '.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'))
        proof = (diag / 'online_only/gateway_proof.h').read_text()
        proof = proof[proof.index('namespace online_only'):]
        funcs = [function_source(self.candidate, name) for name in
                 ('moveToSlot', 'parseScheduleSlot', 'persistAutomaticPause', 'executeDispenseCycle', 'handleButtons')]
        baseline = (ROOT / 'SmartDose1.6.ino').read_text(encoding='utf-8')
        def calibration(source, name):
            found = re.search(r'const int ' + name + r'\b[^;]*;', source)
            self.assertIsNotNone(found, name)
            return found.group()
        calibration_code = [calibration(self.candidate, name) for name in
                            ('compartmentSteps', 'slotDispenseAngles', 'DIR_PIN', 'ENABLE_PIN',
                             'STEP_DELAY_US', 'GATE_CLOSED', 'GATE_OPEN')]
        calibration_code.extend(calibration(baseline, old).replace(old, new, 1) for old, new in
                                [('compartmentSteps', 'baselineSteps'), ('slotDispenseAngles', 'baselineDispenseAngles')])
        harness = (diag / 'single_stroke_harness.cpp').read_text().replace(
            '// ACTUAL_FUNCTIONS', '\n'.join([proof, *funcs])).replace(
            '// ACTUAL_CALIBRATION', '\n'.join(calibration_code))
        runner = """
          const wasm = new WebAssembly.Module(require('fs').readFileSync(process.argv[1]));
          for(let n = 1; n <= 12; ++n) {
            const instance = new WebAssembly.Instance(wasm);
            const result = instance.exports.run_test(n);
            if (result) throw Error('scenario ' + n + ' failed assertion ' + result);
          }
          for (let slot = 1; slot <= 10; ++slot) {
            for (const exitPrevious of [0, 1]) {
              const hw = new WebAssembly.Instance(wasm).exports;
              const result = hw.run_manual_menu(slot, exitPrevious);
              if (result) throw Error('manual menu C' + slot + ', previous ' +
                                      (exitPrevious ? 'cancelled' : 'dispensed') + ', assertion ' + result);
            }
            for (const hasEdge of [1, 0]) {
              let manual;
              for (const source of [0, 1, 2]) {
                const hw = new WebAssembly.Instance(wasm).exports;
                const result = hw.run_slot(slot, source, hasEdge);
                if (result) throw Error('slot ' + slot + ', source ' + source + ', edge ' + hasEdge +
                                        ', assertion ' + result);
                const trace = Array.from({length: hw.motion_trace_length()}, (_, i) => hw.motion_trace_entry(i));
                if (source === 0) manual = trace;
                else if (trace.join(',') !== manual.join(',')) throw Error('Actuator sequence differs on C' + slot);
              }
            }
          }
        """
        with tempfile.TemporaryDirectory() as tmp:
            cpp, wasm = [Path(tmp) / name for name in ('single.cpp', 'single.wasm')]
            cpp.write_text(harness, encoding='utf-8')
            build = subprocess.run([str(compiler), '--target=wasm32-unknown-unknown', '-nostdlib',
                                    '-std=c++17', '-fno-exceptions', '-fno-rtti', '-fno-stack-protector',
                                    '-Wl,--no-entry', '-Wl,--export=run_test', '-Wl,--export=run_slot',
                                    '-Wl,--export=run_manual_menu',
                                    '-Wl,--export=motion_trace_length', '-Wl,--export=motion_trace_entry',
                                    str(cpp), '-o', str(wasm)],
                                   text=True, capture_output=True, timeout=45)
            self.assertEqual(build.returncode, 0, build.stderr)
            run = subprocess.run([shutil.which('node') or 'node', '-e', runner, str(wasm)],
                                 text=True, capture_output=True, timeout=15)
            self.assertEqual(run.returncode, 0, run.stderr)

    def test_slot_and_trigger_at_entry_points(self):
        buttons = function_source(self.candidate, 'handleButtons')
        self.assertIn('executeDispenseCycle(selectedSlot, dispenseQty, "manual", "")', buttons)
        self.assertIn('selectedSlot = selectedSlot % 10 + 1', buttons)
        command = function_source(self.candidate, 'checkHardwareCommands')
        self.assertIn('request.slot = command["slot"].as<int>();', command)
        self.assertIn('request.slot < 1 || request.slot > 10', command)
        self.assertIn('request.kind == HW_EMERGENCY && request.quantity != 1', command)
        schedule = function_source(self.candidate, 'checkAndExecuteDueSchedules')
        self.assertIn('request.kind = HW_SCHEDULE; request.slot = scheduled.slot; request.quantity = 1;', schedule)
        dispatch = function_source(self.candidate, 'processHardwareRequest')
        self.assertIn('executeDispenseCycle(request.slot, request.quantity,', dispatch)
        self.assertIn('request.kind == HW_SCHEDULE ? "scheduled" : request.kind == HW_EMERGENCY ? "emergency" : "app"', dispatch)
        self.assertEqual(self.candidate.count('executeDispenseCycle('), 4)  # definition, prototype, two callers


if __name__ == '__main__':
    unittest.main()
