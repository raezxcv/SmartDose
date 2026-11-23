"""Verify the no-sleep firmware against the dispenser's working mechanical calibration."""
import os
import re
import unittest
from pathlib import Path

import test_calibrated_wiggle_candidate as motion
from test_config_probe_static import function_source


REFERENCE = motion.ROOT / 'SmartDose_Pi_Scheduler_Fix/SmartDose_Pi_Scheduler_Fix.ino'
DEFAULT = motion.ROOT / '.tools/SmartDose_Pi_CalibratedRelease/SmartDose_Pi_CalibratedRelease.ino'


def calibration_array(source, name):
    match = re.search(r'const int ' + name + r'\[11\] = \{([^}]+)\};', source)
    values = re.sub(r'//[^\n]*', '', match[1])
    return [int(value) for value in values.split(',')]


class CalibratedReleaseTests(motion.CalibratedWiggleTests):
    sketch = Path(os.environ.get('SMARTDOSE_RELEASE_TEST_SKETCH', DEFAULT))
    runner_args = ('--scheduler-calibration',)
    expected_scenarios = 580

    def test_carousel_and_servo_match_working_scheduler_sketch(self):
        source = self.sketch.read_text(encoding='utf-8')
        reference = REFERENCE.read_text(encoding='utf-8')
        for name in ('slotDispenseAngles', 'compartmentSteps'):
            with self.subTest(name=name):
                self.assertEqual(calibration_array(source, name), calibration_array(reference, name))
        for name in ('moveToSlot', 'homeCarousel', 'smoothServoMove'):
            with self.subTest(name=name):
                self.assertEqual(function_source(source, name), function_source(reference, name))

    def test_no_standby_and_preserve_online_scheduling_and_command_handling(self):
        source = self.sketch.read_text(encoding='utf-8')
        baseline = motion.DEFAULT.read_text(encoding='utf-8')
        for term in ('StandbyPolicy.h', 'standbyActionsAllowed', 'sleepMode'):
            self.assertNotIn(term, source)
        for name in ('handleButtons', 'checkHardwareCommands', 'processHardwareRequest',
                     'checkAndExecuteDueSchedules', 'checkOfflineSchedules'):
            with self.subTest(name=name):
                self.assertEqual(function_source(source, name), function_source(baseline, name))
        self.assertNotIn('executeDispenseCycle', function_source(source, 'checkOfflineSchedules'))
        self.assertIn('rtdbPutScheduleMarker', function_source(source, 'checkAndExecuteDueSchedules'))


if __name__ == '__main__':
    unittest.main()
