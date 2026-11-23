"""Offline guard checks for the isolated memory candidate (not hardware tests)."""
from pathlib import Path
import os
import re
import unittest
from test_config_probe_static import function_source

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'SmartDose_Pi_ConfigProbeV2' / 'SmartDose_Pi_ConfigProbeV2.ino'
CANDIDATE = Path(os.environ.get('SMARTDOSE_MEMORY_CANDIDATE', str(ROOT / 'SmartDose_Pi_MemoryCandidate' / 'SmartDose_Pi_MemoryCandidate.ino')))
SCHEDULE = ROOT / 'SmartDose_Pi_ScheduleMemoryCandidate' / 'SmartDose_Pi_ScheduleMemoryCandidate.ino'


class MemoryCandidateChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = BASE.read_text(encoding='utf8')
        cls.new = CANDIDATE.read_text(encoding='utf8') if CANDIDATE.exists() else ''

    def test_medication_safety_decisions_are_unchanged(self):
        for name in ('homeCarousel', 'moveToSlot', 'executeDispenseCycle', 'executeRefillCycle',
                     'processHardwareRequest', 'checkOfflineSchedules',
                     'checkHardwareCommands', 'handleButtons', 'triggerEmergencySOS',
                     'serviceLocalEmergencyButton', 'verifyHardwareAccess', 'acceptCloudCompartment',
                     'completeCloudCompartmentSet', 'beginTlsRequest', 'beginFirebaseRequest'):
            with self.subTest(name=name):
                self.assertEqual(function_source(self.new, name), function_source(self.base, name))
        expected = SCHEDULE.read_text(encoding='utf8') if os.environ.get('SMARTDOSE_MEMORY_COMBINED') == '1' else self.base
        self.assertEqual(function_source(self.new, 'checkAndExecuteDueSchedules'), function_source(expected, 'checkAndExecuteDueSchedules'))

    def test_full_response_pool_is_deferred_until_http_success(self):
        caller = function_source(self.new, 'downloadCloudConfigChecked')
        batch = function_source(self.new, 'cloudReadCompartmentBatch')
        self.assertIn('DynamicJsonDocument documents(0)', caller)
        self.assertNotIn('DynamicJsonDocument documents(24576)', caller)
        self.assertRegex(batch, r'cloudReadCompartmentBatch\(DynamicJsonDocument& response\)')
        self.assertLess(batch.index('http.POST(body)'), batch.index('response = DynamicJsonDocument(24576)'))
        self.assertLess(batch.index('if (code == 200)'), batch.index('response = DynamicJsonDocument(24576)'))
        self.assertLess(batch.index('response = DynamicJsonDocument(24576)'), batch.index('deserializeJson(response'))
        self.assertIn('response.capacity() >= 24576', batch)
        self.assertIn('ARDUINOJSON_VERSION_MAJOR < 7', batch)
        self.assertIn('DeserializationError::NoMemory', batch)
        self.assertIn('response.overflowed()', batch)
        self.assertRegex(caller, r'(?s)\{\s*DynamicJsonDocument documents\(0\).*?completeCloudCompartmentSet\(seen\).*?\}\s*//[^\n]*\n\s*if \(!verifyHardwareAccess\(\)')

    def test_request_pool_is_released_before_connection_and_incomplete_payload_fails_closed(self):
        batch = function_source(self.new, 'cloudReadCompartmentBatch')
        self.assertRegex(batch, r'(?s)String body;\s*\{\s*DynamicJsonDocument request\(3072\)')
        self.assertLess(batch.index('request.capacity() < 3072'), batch.index('request["documents"]'))
        self.assertRegex(batch, r'(?s)request\.overflowed\(\).*?documents\.size\(\) != 10.*?mask\.size\(\) != 6')
        self.assertIn('measureJson(request)', batch)
        self.assertIn('serialized != expected', batch)
        self.assertIn('body.length() != expected', batch)
        self.assertLess(batch.index('body.length() != expected'), batch.index('beginFirebaseRequest'))
        self.assertIn('http.end()', batch)

    def test_marker_distinguishes_candidate_without_enabling_standby_version(self):
        self.assertIn('FIRMWARE_VERSION = "v3.4.37"', self.new)
        self.assertIn('MEMFIX M1', self.new)


if __name__ == '__main__':
    unittest.main()
