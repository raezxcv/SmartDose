"""Static regression checks for an offline, non-deployable experiment."""
from pathlib import Path
import unittest
from test_config_probe_static import function_source

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'SmartDose_Pi_BoundedMemoryCandidate/SmartDose_Pi_BoundedMemoryCandidate.ino'
CAND = ROOT / '.tools/SmartDose_Pi_StreamCandidate/SmartDose_Pi_StreamCandidate.ino'


class StreamCandidate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = BASE.read_text(encoding='utf8')
        cls.test = CAND.read_text(encoding='utf8')

    def test_motion_local_schedule_identity_and_auth_are_untouched(self):
        for name in ('ensureFirebaseAuth', 'verifyHardwareAccess', 'downloadCloudConfigChecked',
                     'acceptCloudCompartment', 'completeCloudCompartmentSet',
                     'claimLocalSchedule', 'checkOfflineSchedules', 'checkHardwareCommands',
                     'processHardwareRequest', 'executeDispenseCycle', 'executeRefillCycle',
                     'homeCarousel', 'moveToSlot'):
            with self.subTest(name=name):
                self.assertEqual(function_source(self.base,name),function_source(self.test,name))

    def test_sms_queries_delegate_to_unchanged_legacy(self):
        original = function_source(self.base,'cloudRunQuery')
        legacy = function_source(self.test,'cloudRunQueryLegacy').replace('cloudRunQueryLegacy(', 'cloudRunQuery(', 1)
        self.assertEqual(original,legacy)
        fn = function_source(self.test,'cloudRunQuery')
        self.assertIn('if (collection != "schedules") return cloudRunQueryLegacy(', fn)
        self.assertLess(fn.index('return cloudRunQueryLegacy('),fn.index('filters.size() != 3'))
        self.assertIn('} // Release the request pool before the TLS handshake.',fn)
        self.assertIn('readFixedJson(http, client, response)',fn)

    def test_cas_has_one_read_and_one_compare_and_set(self):
        fn = function_source(self.test,'claimHardwareCommand')
        self.assertEqual(fn.count('http.GET()'),1)
        self.assertEqual(fn.count('http.PUT(body)'),1)
        self.assertIn('http.collectAllHeaders(true)',fn)
        self.assertIn('readFixedJson(http, client, command, nullptr, true)',fn)
        self.assertIn('http.addHeader("if-match", etag)',fn)

    def test_schedule_guard_precedes_cache_and_dose(self):
        fn = function_source(self.test,'checkAndExecuteDueSchedules')
        self.assertLess(fn.index('validScheduleQuery'),fn.index('queueOfflineScheduleCache'))
        self.assertLess(fn.index('validScheduleQuery'),fn.index('hardwareRequestQueue'))
        self.assertIn('validDispatchMarker(alreadyDispatched)',fn)
        self.assertIn('validDispatchMarker(prior)',fn)
        self.assertIn('sameScheduleVersion(scheduled, current)',fn)
        self.assertIn('invalidateOfflineScheduleCache()',fn)
        self.assertIn('validDispatchedDay(dispatched)',function_source(self.test,'queueOfflineScheduleCache'))

    def test_config_and_rtdb_reads_are_bounded(self):
        for name in ('firestoreGet','rtdbGet','cloudReadCompartmentBatch'):
            fn = function_source(self.test,name)
            with self.subTest(name=name):
                self.assertIn('http.collectAllHeaders(true)',fn)
                self.assertIn('readFixedJson(',fn)
                self.assertNotIn('deserializeJson(',fn)
        self.assertIn('STREAM V3',self.test)
        self.assertNotIn('setInsecure()',self.test)

if __name__ == '__main__': unittest.main()
