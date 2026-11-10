#!/usr/bin/env python3
"""Check the integrated calibration against the supplied hardware sketch."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / 'SmartDose.ino').read_text(encoding='utf-8-sig')
CALIBRATED = (ROOT / 'updatedworking hardwarecalibrated.ino').read_text(encoding='utf-8-sig')


def array(source, name):
    body = re.search(r'const int ' + name + r'\[11\]\s*=\s*\{(.*?)\}', source, re.S).group(1)
    body = re.sub(r'//[^\n]*', '', body)
    return [int(x) for x in re.findall(r'\b\d+\b', body)]


class CalibrationTests(unittest.TestCase):
    def test_calibrated_positions_and_angles(self):
        for name in ('compartmentSteps', 'slotDispenseAngles'):
            self.assertEqual(array(SOURCE, name), array(CALIBRATED, name), name)
        for name in ('GATE_CLOSED', 'GATE_OPEN', 'WIGGLE_MIN_DEG', 'WIGGLE_MAX_DEG',
                     'WIGGLE_STEP_MS', 'STEP_DELAY_US',
                     'SERVO1_PIN', 'SERVO2_PIN', 'STEP_PIN', 'DIR_PIN', 'ENABLE_PIN',
                     'HALL_PIN', 'LDR_PIN', 'BUZZER_PIN'):
            pattern = r'const int ' + name + r'\s*=\s*(\d+)'
            self.assertEqual(re.search(pattern, SOURCE).group(1), re.search(pattern, CALIBRATED).group(1))

    def test_seven_wiggles_and_startup_homing(self):
        self.assertTrue(bool(re.search(r'const int WIGGLE_CYCLES\s*=\s*7\s*;', SOURCE)))
        setup = SOURCE.split('void setup() {', 1)[1].split('\nvoid loop()', 1)[0]
        self.assertTrue('homeCarousel()' in setup)

    def test_emergency_uses_the_requested_slot(self):
        command = SOURCE.split('void checkHardwareCommands() {', 1)[1].split('\nvoid ', 1)[0]
        self.assertFalse('type == "emergency" ? 1 : command["slot"]' in command)
        self.assertTrue('request.slot = command["slot"]' in command)
        self.assertTrue('id.startsWith("emergency_")' in command)

    def test_buzzer_and_safety_guards(self):
        self.assertTrue(bool(re.search(r'const int BUZZER_PIN\s*=\s*12', SOURCE)))
        for text in ('tone(BUZZER_PIN, 1046, 100)',
                     'Pill drop not confirmed after 2 attempts',
                     'Hall homing failed; no dispense performed',
                     'Insufficient locally recorded stock'):
            self.assertTrue(text in SOURCE, text)


if __name__ == '__main__':
    unittest.main()
