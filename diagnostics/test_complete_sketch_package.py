"""Offline checks for assembling a private ESP test sketch."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from complete_sketch_package import configure_sketch


class ConfigureSketchTests(unittest.TestCase):
    def setUp(self):
        self.source = ('#define SMARTDOSE_WIFI_SSID "old"\n'
                       '#define SMARTDOSE_WIFI_PASSWORD "oldpass123"\n'
                       'first = "STREAM V3" + attempt;\n'
                       'keep_original_motion();\n')

    def test_only_requested_values_and_marker_are_changed(self):
        output = configure_sketch(self.source, 'example-ap', 'password1')
        self.assertEqual(output, '#define SMARTDOSE_WIFI_SSID "example-ap"\n'
                         '#define SMARTDOSE_WIFI_PASSWORD "password1"\n'
                         'first = "ONLINE V1" + attempt;\n'
                         'keep_original_motion();\n')

    def test_duplicate_missing_and_injected_settings_fail_closed(self):
        for source, ssid, password in [
            (self.source + '#define SMARTDOSE_WIFI_SSID "other"\n', 'ok', 'password1'),
            (self.source.replace('STREAM V3', 'unknown'), 'ok', 'password1'),
            (self.source, 'bad"ssid', 'password1'),
            (self.source, 'ok', 'bad\\pass1'),
            (self.source, 'ok', 'short'),
            (self.source, 'x' * 33, 'password1'),
        ]:
            with self.subTest(ssid=ssid), self.assertRaises(ValueError):
                configure_sketch(source, ssid, password)


if __name__ == '__main__':
    unittest.main()
