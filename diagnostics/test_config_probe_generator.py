"""Offline tests of the PowerShell generator; no credentials are printed."""
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
GENERATOR = ROOT / 'diagnostics' / 'config_probe_generator' / 'prepare_config_probe.ps1'
PATCH = GENERATOR.with_name('probe_patch.json')
BASE = ROOT / 'SmartDose_Pi_Gateway' / 'SmartDose_Pi_Gateway.ino'
EXPECTED = ROOT / 'SmartDose_Pi_ConfigProbe' / 'SmartDose_Pi_ConfigProbe.ino'
HEADER = ROOT / 'SmartDose_Pi_ConfigProbe' / 'SmartDoseGatewaySecrets.h'
NAMES = ('SMARTDOSE_WIFI_SSID', 'SMARTDOSE_WIFI_PASSWORD',
         'SMARTDOSE_FIREBASE_API_KEY', 'SMARTDOSE_DEVICE_EMAIL', 'SMARTDOSE_DEVICE_PASSWORD')


def fake_user_source():
    text = BASE.read_text(encoding='utf-8')
    values = {}
    for index, name in enumerate(NAMES):
        value = 'private_test_value_' + str(index)
        text, count = re.subn(r'(?m)^(\s*#\s*define\s+' + name + r'\s+)"[^"\n]*"',
                              lambda m: m.group(1) + '"' + value + '"', text)
        if count != 1:
            raise AssertionError('Expected exactly one configuration line')
        values[name] = value
    text, count = re.subn(r'(?m)^(\s*#\s*define\s+SMARTDOSE_PI_GATEWAY_IPV4\s+)"[^"\n]*"',
                          lambda m: m.group(1) + '"172.20.10.3"', text)
    if count != 1:
        raise AssertionError('Expected exactly one gateway fallback')
    return text, values


class GeneratorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT / '.tools')
        self.root = Path(self.tmp.name)
        self.source = self.root / 'SmartDose_Pi_Gateway'
        self.source.mkdir()
        self.text, self.values = fake_user_source()
        (self.source / 'SmartDose_Pi_Gateway.ino').write_text(self.text, encoding='utf-8', newline='\n')
        shutil.copyfile(HEADER, self.source / 'SmartDoseGatewaySecrets.h')
        self.target = self.root / 'SmartDose_Pi_ConfigProbe'

    def tearDown(self):
        self.tmp.cleanup()

    def run_generator(self, script=GENERATOR):
        result = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                                 '-File', str(script), '-SketchFolder', str(self.source)],
                                text=True, capture_output=True, timeout=30)
        for secret in self.values.values():
            self.assertNotIn(secret, result.stdout + result.stderr)
        return result

    def test_creates_exact_reviewed_probe_preserving_local_settings_and_original(self):
        result = self.run_generator()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        output = (self.target / 'SmartDose_Pi_ConfigProbe.ino').read_text(encoding='utf-8')
        expected = EXPECTED.read_text(encoding='utf-8')
        for name, value in self.values.items():
            expected = re.sub(r'(?m)^(\s*#\s*define\s+' + name + r'\s+)"[^"\n]*"',
                              lambda m: m.group(1) + '"' + value + '"', expected)
        expected = re.sub(r'(?m)^(\s*#\s*define\s+SMARTDOSE_PI_GATEWAY_IPV4\s+)"[^"\n]*"',
                          lambda m: m.group(1) + '"172.20.10.3"', expected)
        self.assertEqual(output, expected)
        self.assertEqual((self.source / 'SmartDose_Pi_Gateway.ino').read_text(encoding='utf-8'), self.text)
        self.assertEqual((self.target / 'SmartDoseGatewaySecrets.h').read_bytes(), HEADER.read_bytes())

    def test_rejects_any_unreviewed_sketch_change_without_creating_output(self):
        path = self.source / 'SmartDose_Pi_Gateway.ino'
        path.write_text(self.text.replace('v3.4.35', 'v3.4.34'), encoding='utf-8')
        self.assertNotEqual(self.run_generator().returncode, 0)
        self.assertFalse(self.target.exists())

    def test_rejects_unverified_header_without_creating_output(self):
        (self.source / 'SmartDoseGatewaySecrets.h').write_bytes(b'unverified')
        self.assertNotEqual(self.run_generator().returncode, 0)
        self.assertFalse(self.target.exists())

    def test_does_not_overwrite_existing_output(self):
        self.target.mkdir()
        marker = self.target / 'do-not-overwrite.txt'
        marker.write_text('keep', encoding='utf-8')
        self.assertNotEqual(self.run_generator().returncode, 0)
        self.assertEqual(marker.read_text(encoding='utf-8'), 'keep')

    def test_rejects_tampered_patch_before_creating_output(self):
        package = self.root / 'package'
        package.mkdir()
        script = package / GENERATOR.name
        shutil.copyfile(GENERATOR, script)
        (package / PATCH.name).write_bytes(PATCH.read_bytes() + b' ')
        self.assertNotEqual(self.run_generator(script).returncode, 0)
        self.assertFalse(self.target.exists())

    def test_public_payload_does_not_contain_local_secret_values(self):
        base = BASE.read_text(encoding='utf-8')
        payload = PATCH.read_text(encoding='utf-8') + GENERATOR.read_text(encoding='utf-8')
        for name in NAMES:
            match = re.search(r'(?m)^\s*#\s*define\s+' + name + r'\s+"([^"\n]*)"', base)
            self.assertIsNotNone(match)
            self.assertNotIn(match.group(1), payload)


if __name__ == '__main__':
    unittest.main()
