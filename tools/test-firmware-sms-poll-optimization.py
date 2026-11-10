"""Regression checks for the separate Pi-assisted firmware SMS poll."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / 'SmartDose_Pi_Assisted/SmartDose_Pi_Assisted.ino').read_text(encoding='utf-8-sig')


def function_body(signature):
    marker = signature + ' {'
    if marker not in SOURCE:
        raise AssertionError('Missing required function: ' + signature)
    start = SOURCE.index(marker) + len(marker)
    depth = 1
    for end in range(start, len(SOURCE)):
        depth += (SOURCE[end] == '{') - (SOURCE[end] == '}')
        if not depth:
            return SOURCE[start:end]
    raise AssertionError('Function body did not close')


class SmsPollOptimizationTests(unittest.TestCase):
    def test_empty_queue_is_checked_before_caregiver_lookup(self):
        process = function_body('void processSmsQueue()')
        self.assertIn('cloudFindPendingSms(', process)
        self.assertLess(process.index('cloudFindPendingSms('), process.index('cloudReadCaregiverContacts('))
        self.assertRegex(process, r'if\s*\(!cloudFindPendingSms\([^;]+\)\)\s*return\s*;')

    def test_queue_json_is_released_before_caregiver_lookup(self):
        find = function_body('bool cloudFindPendingSms(const String& owner, PendingCloudSms& candidate)')
        process = function_body('void processSmsQueue()')
        self.assertIn('DynamicJsonDocument response(16384)', find)
        self.assertIn('cloudRunQuery("sms_queue", owner, response, "pending", false)', find)
        self.assertNotIn('cloudReadCaregiverContacts(', find)
        self.assertNotIn('DynamicJsonDocument response', process)
        self.assertIn('fsString(fields, "patientUid") != owner', find)
        self.assertIn('fsString(fields, "status") != "pending"', find)
        self.assertIn('assigned != DEVICE_ID', find)

    def test_current_caregiver_and_exact_version_are_checked_before_send(self):
        process = function_body('void processSmsQueue()')
        self.assertIn('cloudFindPendingSms(', process)
        self.assertLess(process.index('verifyHardwareAccess('), process.index('cloudFindPendingSms('))
        self.assertLess(process.index('cloudReadCaregiverContacts('), process.index('caregiverPhoneAllowed('))
        self.assertLess(process.index('caregiverPhoneAllowed('), process.index('cloudCommitSmsState('))
        self.assertLess(process.index('cloudCommitSmsState('), process.index('xQueueSend('))
        self.assertIn('candidate.updateTime', process)
        self.assertIn('cloudHasSmsResult = true', process)

    def test_prior_features_and_calibration_remain(self):
        self.assertIsNotNone(re.search(r'FIRMWARE_VERSION\s*=\s*"v3\.4\.32"', SOURCE), 'candidate firmware version is not v3.4.32')
        angles = re.search(r'const\s+int\s+slotDispenseAngles\s*\[[^]]+\]\s*=\s*\{([^}]*)\}', SOURCE, re.S)
        self.assertIsNotNone(angles)
        numbers = [int(x) for x in re.findall(r'\b\d+\b', re.sub(r'//[^\n]*', '', angles.group(1)))]
        self.assertEqual(numbers[1], 145)
        self.assertIn('resumeSchedulesAfterReview()', SOURCE)
        self.assertIn('wiggleDispenseServo(180, slot)', SOURCE)


if __name__ == '__main__':
    unittest.main()
