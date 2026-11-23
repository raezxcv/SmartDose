"""Offline tests of the secret-free Windows candidate generator."""
import re
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMBINED = os.environ.get('SMARTDOSE_MEMORY_COMBINED') == '1'
PACKAGE = ROOT / ('diagnostics/config_combined_memory_generator' if COMBINED else 'diagnostics/config_memory_candidate_generator')
GENERATOR = PACKAGE / ('prepare_combined_memory.ps1' if COMBINED else 'prepare_memory_candidate.ps1')
PATCH = PACKAGE / ('combined_memory_patch.json' if COMBINED else 'memory_candidate_patch.json')
BASE = ROOT / 'SmartDose_Pi_ConfigProbeV2/SmartDose_Pi_ConfigProbeV2.ino'
HEADER = BASE.with_name('SmartDoseGatewaySecrets.h')
TARGET_NAME = 'SmartDose_Pi_CombinedMemoryCandidate' if COMBINED else 'SmartDose_Pi_MemoryCandidate'
EXPECTED = ROOT / TARGET_NAME / (TARGET_NAME+'.ino')
NAMES = ('SMARTDOSE_WIFI_SSID', 'SMARTDOSE_WIFI_PASSWORD', 'SMARTDOSE_FIREBASE_API_KEY',
         'SMARTDOSE_DEVICE_EMAIL', 'SMARTDOSE_DEVICE_PASSWORD')


class GeneratorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT / '.tools')
        self.root = Path(self.tmp.name)
        self.source = self.root / 'SmartDose_Pi_ConfigProbeV2'
        self.source.mkdir()
        self.original = BASE.read_text(encoding='utf8')
        self.values = {}
        for n, name in enumerate(NAMES):
            value = 'private_test_value_' + str(n)
            self.original, count = re.subn(r'(?m)^(\s*#\s*define\s+' + name + r'\s+)"[^"\n]*"',
                lambda m: m.group(1) + '"' + value + '"', self.original)
            self.assertEqual(count, 1)
            self.values[name] = value
        self.original, count = re.subn(r'(?m)^(\s*#\s*define\s+SMARTDOSE_PI_GATEWAY_IPV4\s+)"[^"\n]*"',
            lambda m: m.group(1) + '"172.20.10.3"', self.original)
        self.assertEqual(count, 1)
        (self.source / 'SmartDose_Pi_ConfigProbeV2.ino').write_text(self.original, encoding='utf8', newline='\n')
        shutil.copyfile(HEADER, self.source / 'SmartDoseGatewaySecrets.h')
        self.target = self.root / TARGET_NAME

    def tearDown(self): self.tmp.cleanup()

    def run_generator(self, script=GENERATOR):
        result = subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(script),
                                 '-SketchFolder', str(self.source)], capture_output=True, text=True, timeout=30)
        for value in self.values.values(): self.assertNotIn(value, result.stdout + result.stderr)
        return result

    def test_creates_reviewed_sketch_preserving_secrets_and_source(self):
        result = self.run_generator()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        actual = (self.target / (TARGET_NAME+'.ino')).read_text(encoding='utf8')
        expected = EXPECTED.read_text(encoding='utf8')
        for name, value in self.values.items():
            expected = re.sub(r'(?m)^(\s*#\s*define\s+' + name + r'\s+)"[^"\n]*"',
                              lambda m: m.group(1) + '"' + value + '"', expected)
        expected = re.sub(r'(?m)^(\s*#\s*define\s+SMARTDOSE_PI_GATEWAY_IPV4\s+)"[^"\n]*"',
                          lambda m: m.group(1) + '"172.20.10.3"', expected)
        self.assertEqual(actual, expected)
        self.assertEqual((self.source / 'SmartDose_Pi_ConfigProbeV2.ino').read_text(encoding='utf8'), self.original)
        self.assertEqual((self.target / 'SmartDoseGatewaySecrets.h').read_bytes(), HEADER.read_bytes())

    def test_rejects_changed_source(self):
        (self.source / 'SmartDose_Pi_ConfigProbeV2.ino').write_text(self.original.replace('v3.4.37', 'v3.4.35'), encoding='utf8')
        self.assertNotEqual(self.run_generator().returncode, 0)
        self.assertFalse(self.target.exists())

    def test_rejects_wrong_header(self):
        (self.source / 'SmartDoseGatewaySecrets.h').write_bytes(b'unverified')
        self.assertNotEqual(self.run_generator().returncode, 0)
        self.assertFalse(self.target.exists())

    def test_never_overwrites_existing_folder(self):
        self.target.mkdir()
        marker = self.target / 'keep.txt'
        marker.write_text('keep', encoding='utf8')
        self.assertNotEqual(self.run_generator().returncode, 0)
        self.assertEqual(marker.read_text(), 'keep')

    def test_rejects_tampered_patch(self):
        pkg = self.root / 'pkg'
        pkg.mkdir()
        script = pkg / GENERATOR.name
        shutil.copyfile(GENERATOR, script)
        (pkg / PATCH.name).write_bytes(PATCH.read_bytes() + b' ')
        self.assertNotEqual(self.run_generator(script).returncode, 0)
        self.assertFalse(self.target.exists())

    def test_public_payload_does_not_include_local_credentials(self):
        source = BASE.read_text(encoding='utf8')
        payload = PATCH.read_text(encoding='utf8') + GENERATOR.read_text(encoding='utf8')
        for name in NAMES:
            match = re.search(r'(?m)^\s*#\s*define\s+' + name + r'\s+"([^"\n]+)"', source)
            self.assertIsNotNone(match)
            self.assertNotIn(match.group(1), payload)


if __name__ == '__main__': unittest.main()
