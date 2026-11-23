"""Compare isolated M2 with M1. No hardware, patient data, or cloud access."""
from pathlib import Path
import unittest
from test_config_probe_static import function_source

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'SmartDose_Pi_CombinedMemoryCandidate/SmartDose_Pi_CombinedMemoryCandidate.ino'
CANDIDATE = ROOT / 'SmartDose_Pi_BoundedMemoryCandidate/SmartDose_Pi_BoundedMemoryCandidate.ino'


class BoundedMemorySafety(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = BASE.read_text(encoding='utf8')
        cls.candidate = CANDIDATE.read_text(encoding='utf8')

    def test_safety_and_schedule_routines_are_unchanged(self):
        for name in ('acceptCloudCompartment', 'completeCloudCompartmentSet',
                     'verifyHardwareAccess', 'downloadCloudConfigChecked',
                     'cloudRunQuery', 'checkAndExecuteDueSchedules',
                     'queueOfflineScheduleCache', 'claimLocalSchedule',
                     'checkOfflineSchedules', 'claimHardwareCommand',
                     'checkHardwareCommands', 'processHardwareRequest',
                     'executeDispenseCycle', 'executeRefillCycle',
                     'homeCarousel', 'moveToSlot'):
            with self.subTest(name=name):
                self.assertEqual(function_source(self.base, name),
                                 function_source(self.candidate, name))

    def test_batch_is_single_request_and_rejects_failed_parse(self):
        fn = function_source(self.candidate, 'cloudReadCompartmentBatch')
        self.assertEqual(fn.count('http.POST(body)'), 1)
        self.assertEqual(fn.count('deserializeJson(response, http.getStream())'), 1)
        self.assertIn('DynamicJsonDocument(16384)', fn)
        self.assertIn('DynamicJsonDocument(12288)', fn)
        self.assertIn('allocated = response.capacity() >= 12288', fn)
        self.assertIn('!parseError && !response.overflowed()', fn)
        self.assertIn('documents.size() != 10 || mask.size() != 6', fn)
        self.assertIn('http.end()', fn)

    def test_diagnostic_is_distinct_and_tracks_byte_capable_heap(self):
        self.assertIn('MEMFIX M2', self.candidate)
        self.assertIn('POOL:', self.candidate)
        self.assertIn('heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT)', self.candidate)
        self.assertIn('heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT)', self.candidate)
        self.assertNotIn('setInsecure()', self.candidate)


if __name__ == '__main__':
    unittest.main()
