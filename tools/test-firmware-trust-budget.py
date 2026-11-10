#!/usr/bin/env python3
"""Keep the Firebase trust bundle small enough for ESP32 TLS handshakes."""
from pathlib import Path
import re
import unittest

source = (Path(__file__).resolve().parents[1] / 'SmartDose.ino').read_text(encoding='utf-8-sig')
bundle = re.search(r'SMARTDOSE_ROOT_CA\[\].*?R"GTSROOTS\((.*?)\)GTSROOTS"', source, re.S).group(1)


class TrustBudgetTests(unittest.TestCase):
    def test_google_root_bundle_is_bounded(self):
        self.assertEqual(bundle.count('-----BEGIN CERTIFICATE-----'), 4)
        self.assertLess(len(bundle), 6000)

    def test_tls_error_reports_largest_available_heap_block(self):
        self.assertTrue('ESP.getMaxAllocHeap()' in source)


if __name__ == '__main__':
    unittest.main()
