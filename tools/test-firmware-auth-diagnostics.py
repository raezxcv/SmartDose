#!/usr/bin/env python3
"""Ensure TLS failure diagnostics can be collected without logging secrets."""
from pathlib import Path
import re
import unittest

source = (Path(__file__).resolve().parents[1] / 'SmartDose.ino').read_text(encoding='utf-8-sig')
start = source.index('bool ensureFirebaseAuth() {')
end = source.index('\nvoid checkFirebaseAuthResponse', start)
auth = source[start:end]


class AuthDiagnostics(unittest.TestCase):
    def test_reports_tls_cause_and_available_memory(self):
        for required in ('client.lastError(', 'ESP.getFreeHeap()', 'WiFi.RSSI()'):
            self.assertTrue(required in auth, required)

    def test_serial_logging_never_includes_secrets(self):
        serial = '\n'.join(re.findall(r'Serial\.(?:print|println|printf)\([^;]*;', auth, re.S))
        for secret in ('SMARTDOSE_WIFI_PASSWORD', 'SMARTDOSE_DEVICE_PASSWORD',
                       'SMARTDOSE_FIREBASE_API_KEY', 'firebaseIdToken', 'endpoint'):
            self.assertNotIn(secret, serial)

    def test_success_response_reports_parse_failure_and_filters_fields(self):
        self.assertIn('DeserializationOption::Filter', auth)
        self.assertIn('parseError.c_str()', auth)
        self.assertIn('response.overflowed()', auth)
        self.assertIn('idToken', auth)
        self.assertIn('localId', auth)
        self.assertIn('expiresIn', auth)

    def test_firestore_transport_errors_report_tls_and_heap(self):
        self.assertTrue('void logFirebaseTransportError(' in source, 'Firestore transport diagnostic missing')
        diagnostic = source.split('void logFirebaseTransportError(', 1)[1].split('\n}', 1)[0]
        for required in ('client.lastError(', 'ESP.getFreeHeap()', 'ESP.getMaxAllocHeap()'):
            self.assertIn(required, diagnostic)
        for method in ('firestoreGet', 'firestorePatch', 'firestorePost'):
            section = source.split('bool ' + method + '(', 2)[-1].split('\n}', 1)[0]
            self.assertIn('logFirebaseTransportError(', section)


if __name__ == '__main__':
    unittest.main()
