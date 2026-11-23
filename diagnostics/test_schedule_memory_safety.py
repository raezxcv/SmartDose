"""Isolated schedule-memory candidate safety checks; not a hardware test."""
from pathlib import Path
import os
import re
import unittest
from test_config_probe_static import function_source

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'SmartDose_Pi_ConfigProbeV2/SmartDose_Pi_ConfigProbeV2.ino'
NEW = Path(os.environ.get('SMARTDOSE_SCHEDULE_CANDIDATE', str(ROOT / 'SmartDose_Pi_ScheduleMemoryCandidate/SmartDose_Pi_ScheduleMemoryCandidate.ino')))

class ScheduleMemorySafety(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = BASE.read_text(encoding='utf8')
        cls.new = NEW.read_text(encoding='utf8')

    def test_safety_decisions_and_sms_are_unchanged(self):
        for name in ('homeCarousel', 'moveToSlot', 'executeDispenseCycle', 'executeRefillCycle',
                     'handleButtons', 'processHardwareRequest', 'checkHardwareCommands',
                     'checkOfflineSchedules', 'queueOfflineScheduleCache', 'verifyHardwareAccess',
                     'readCloudSchedule', 'scheduleMatchesConfiguration', 'sameScheduleVersion',
                     'scheduleWindowOpen', 'cloudFindPendingSms', 'claimLocalSchedule'):
            with self.subTest(name=name):
                self.assertEqual(function_source(self.old, name), function_source(self.new, name))

    def test_scheduler_diff_is_limited_to_pool_lifetime_and_cache_order(self):
        old = function_source(self.old, 'checkAndExecuteDueSchedules')
        new = function_source(self.new, 'checkAndExecuteDueSchedules')
        old_start = old.index('  DynamicJsonDocument schedules(49152);')
        old_end = old.index('  DateTime now(', old_start)
        new_start = new.index('  DynamicJsonDocument schedules(0);')
        new_end = new.index('  DateTime now(', new_start)
        self.assertEqual(old[:old_start], new[:new_start])
        self.assertEqual(old[old_end:], new[new_end:])
        pre = new[new_start:new_end]
        self.assertIn('cloudRunQuery("schedules", owner, schedules, nullptr, true, 49152)', pre)
        self.assertLess(pre.index('schedules.shrinkToFit()'), pre.index('queueOfflineScheduleCache(schedules, owner)'))

    def test_preexisting_sms_capacity_and_call_remain_unchanged(self):
        sms = function_source(self.new, 'cloudFindPendingSms')
        self.assertIn('DynamicJsonDocument response(16384)', sms)
        self.assertIn('cloudRunQuery("sms_queue", owner, response, "pending", false)', sms)
        self.assertRegex(self.new, r'size_t deferredCapacity\s*=\s*0')

    def test_network_and_dose_claim_order_unchanged(self):
        for source in (self.old, self.new):
            sched = function_source(source, 'checkAndExecuteDueSchedules')
            names = ['downloadCloudConfigChecked(', 'sameScheduleVersion(',
                     'verifyHardwareAccess()', 'scheduleWindowOpen(today, readyDay',
                     'rtdbPut(dedupPath, "true")', 'scheduleWindowOpen(today, queueDay',
                     'xQueueSend(hardwareRequestQueue']
            position = 0
            for item in names:
                position = sched.index(item, position) + len(item)

if __name__ == '__main__':
    unittest.main()
