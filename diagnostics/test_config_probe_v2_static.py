"""Safety and observation checks for the isolated v3.4.37 diagnostic.

These offline checks never contact the dispenser and cannot validate hardware.
"""
from pathlib import Path
import re
import unittest
from test_config_probe_static import function_source

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'SmartDose_Pi_ConfigProbe' / 'SmartDose_Pi_ConfigProbe.ino'
PROBE = ROOT / 'SmartDose_Pi_ConfigProbeV2' / 'SmartDose_Pi_ConfigProbeV2.ino'


class DiagnosticSafety(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = BASE.read_text(encoding='utf-8')
        cls.probe = PROBE.read_text(encoding='utf-8') if PROBE.exists() else ''

    def test_dosing_and_scheduling_functions_are_byte_identical(self):
        for name in ('homeCarousel', 'moveToSlot', 'executeDispenseCycle',
                     'executeRefillCycle', 'processHardwareRequest',
                     'checkOfflineSchedules', 'checkAndExecuteDueSchedules',
                     'checkHardwareCommands', 'handleButtons',
                     'triggerEmergencySOS', 'serviceLocalEmergencyButton',
                     'verifyHardwareAccess', 'fetchPatientUid', 'rtdbGet',
                     'firestoreGet', 'checkFirebaseAuthResponse'):
            with self.subTest(name=name):
                self.assertEqual(function_source(self.probe, name), function_source(self.base, name))

    def test_observations_are_scoped_to_batch_and_cannot_add_network_actions(self):
        tls = function_source(self.probe, 'beginTlsRequest')
        batch = function_source(self.probe, 'cloudReadCompartmentBatch')
        old_tls = function_source(self.base, 'beginTlsRequest')
        old_batch = function_source(self.base, 'cloudReadCompartmentBatch')
        self.assertIn('configProbeBatchActive', tls)
        self.assertIn('url.startsWith(FS_BASE)', tls)
        self.assertIn('url.endsWith(":batchGet")', tls)
        self.assertLess(tls.index('url.length() > 4096'), tls.index("configProbeWork.configProbeRoute = 'C'"))
        self.assertLess(tls.index('const uint32_t now = millis()'), tls.index("configProbeWork.configProbeRoute = 'C'"))
        self.assertIn('configProbeBatchActive = true', batch)
        self.assertIn('configProbeBatchActive = false', batch)
        self.assertIn('client.lastError(', batch)
        # Gateway TLS is explicitly preconnected, whereas direct TLS begins
        # inside POST. Capture immediately before the selected connection.
        self.assertRegex(tls, r'(?s)if \(probeBatch\) \{\s*configProbeWork\.configProbePreHeap = ESP\.getFreeHeap\(\);\s*configProbeWork\.configProbePreLargest = ESP\.getMaxAllocHeap\(\);\s*\}\s*const bool gatewayConnected')
        self.assertRegex(batch, r"(?s)if \(configProbeWork\.configProbeRoute != 'G'\) \{.*?configProbeWork\.configProbePreHeap = ESP\.getFreeHeap\(\);.*?configProbeWork\.configProbePreLargest = ESP\.getMaxAllocHeap\(\);.*?\}\s*int code = http\.POST\(body\)")
        for target in ('client.connect', 'http.begin', 'client.stop', 'beginFirebaseRequest', 'http.POST'):
            self.assertEqual((tls + batch).count(target + '('), (old_tls + old_batch).count(target + '('))
        for name in ('setConnectTimeout', 'setTimeout', 'setHandshakeTimeout', 'setConnectionTimeout'):
            self.assertEqual(re.findall(name + r'\([^)]*\)', tls), re.findall(name + r'\([^)]*\)', old_tls))

    def test_diagnostic_display_stays_on_existing_queue_and_during_idle(self):
        screen = function_source(self.probe, 'updateLCDDisplay')
        self.assertIn('if (isOperationActive || !lcdConnectionReady()', screen)
        self.assertIn('cloudStatusQueue', screen)
        for forbidden in ('patientUid', 'idToken', 'apiKey', 'password', 'commandId', 'FS_BASE', 'RTDB_BASE'):
            self.assertNotIn(forbidden, screen)
        for marker in ('configProbeAttempt', 'configProbeRoute', 'configProbeClientTls',
                       'configProbePreHeap', 'configProbePreLargest',
                       'configProbePostHeap', 'configProbePostLargest'):
            self.assertIn(marker, screen)
        # A failed auth/setup can return before checking gateway configuration.
        # It must be displayed as unknown rather than falsely as unconfigured.
        self.assertIn('configProbeGatewayChecked', screen)
        self.assertIn('"C:?"', screen)

    def test_route_sequence_published_via_existing_queue(self):
        status = function_source(self.probe, 'cloudPublishStatus')
        self.assertIn('xQueueOverwrite(cloudStatusQueue', status)
        for key in ('configProbeAttempt', 'configProbeRoute', 'configProbeClientTls',
                    'configProbePreHeap', 'configProbePreLargest',
                    'configProbePostHeap', 'configProbePostLargest', 'configProbeGatewayChecked'):
            self.assertIn('status.' + key + ' = configProbeWork.' + key, status)
        self.assertEqual(self.probe.count('xQueueCreate('), self.base.count('xQueueCreate('))

    def test_lcd_latches_one_status_snapshot_for_each_complete_rotation(self):
        screen = function_source(self.probe, 'updateLCDDisplay')
        self.assertIn('static CloudStatus latchedProbeStatus', screen)
        self.assertIn('static uint32_t latchedProbeCycle', screen)
        self.assertIn('const uint32_t cycle = pageTick / 6', screen)
        self.assertIn('latchedProbeCycle != cycle', screen)
        self.assertIn('latchedProbeStatus = status', screen)
        self.assertIn('if (page >= 2) status = latchedProbeStatus', screen)
        self.assertIn('const String attempt = " #" + String(status.configProbeAttempt)', screen)


if __name__ == '__main__':
    unittest.main()
