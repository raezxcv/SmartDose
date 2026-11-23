"""Offline tests for a review-only generator. No device/network access."""
import re
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'SmartDose_Pi_BoundedMemoryCandidate'
GEN = ROOT / 'diagnostics/online_only/generator_settings_fix'
ZIP = ROOT / 'release/SmartDose-Online-Review-Settings-Fix.zip'
SKETCH = 'SmartDose_Pi_BoundedMemoryCandidate.ino'
HEADER = 'SmartDoseGatewaySecrets.h'


class SettingsFixTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='smartdose normalization ')
        self.parent = Path(self.temp.name)
        self.source = self.parent / 'SmartDose_Pi_BoundedMemoryCandidate'
        self.source.mkdir()
        for name in (SKETCH, HEADER):
            shutil.copyfile(BASE / name, self.source / name)
        self.gen = self.parent / 'generator'
        shutil.copytree(GEN, self.gen)
        self.target = self.parent / 'SmartDose_Pi_OnlineCandidate'

    def tearDown(self):
        self.temp.cleanup()

    def run_generator(self):
        return subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
            str(self.gen / 'prepare_online_candidate.ps1'), '-SketchFolder', str(self.source)],
            text=True, capture_output=True, timeout=45)

    def set_fallbacks(self, tls='smartdose-gateway.local', key='a1' * 32):
        path = self.source / SKETCH
        text = path.read_text(encoding='utf8')
        for name, value in [('SMARTDOSE_PI_GATEWAY_TLS_NAME', tls), ('SMARTDOSE_PI_GATEWAY_KEY_HEX', key)]:
            pattern = r'(?m)^(\s*#\s*define\s+' + name + r'\s+)"[^"\r\n]*"'
            text, count = re.subn(pattern, lambda m: m.group(1) + '"' + value + '"', text)
            self.assertEqual(count, 1)
        path.write_text(text, encoding='utf8', newline='\n')

    def test_gateway_fallback_values_preserved_without_disclosure(self):
        self.set_fallbacks()
        before = (self.source / SKETCH).read_bytes()
        header = (self.source / HEADER).read_bytes()
        result = self.run_generator()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.source / SKETCH).read_bytes(), before)
        self.assertEqual((self.target / HEADER).read_bytes(), header)
        out = (self.target / 'SmartDose_Pi_OnlineCandidate.ino').read_text(encoding='utf8')
        for value in ('smartdose-gateway.local', 'a1' * 32):
            self.assertIn(value, out)
            self.assertNotIn(value, result.stdout + result.stderr)
        expected = (ROOT / '.tools/SmartDose_Pi_OnlineCandidate/SmartDose_Pi_OnlineCandidate.ino').read_text(encoding='utf8')
        for name in ('SMARTDOSE_PI_GATEWAY_TLS_NAME', 'SMARTDOSE_PI_GATEWAY_KEY_HEX'):
            pattern = r'(?m)^(\s*#\s*define\s+' + name + r'\s+)"[^"\r\n]*"'
            out, count = re.subn(pattern, lambda m: m.group(1) + '""', out)
            self.assertEqual(count, 1)
        self.assertEqual(out.replace('\r\n', '\n'), expected.replace('\r\n', '\n'))
        self.assertNotEqual(self.run_generator().returncode, 0)

    def test_executable_injection_and_invalid_gateway_values_are_rejected(self):
        for tls, key in [('abc\\', 'a1' * 32), ('valid.local', 'bad-key'),
                         ('host;malicious', 'a1' * 32), ('host', 'a' * 63)]:
            with self.subTest(tls=tls):
                shutil.copyfile(BASE / SKETCH, self.source / SKETCH)
                self.set_fallbacks(tls, key)
                self.assertNotEqual(self.run_generator().returncode, 0)
                self.assertFalse(self.target.exists())

    def test_nonsettings_change_or_header_change_or_tamper_is_rejected(self):
        self.set_fallbacks()
        p = self.source / SKETCH
        pristine = p.read_bytes(); p.write_bytes(pristine + b'\n// drift\n')
        self.assertNotEqual(self.run_generator().returncode, 0)
        self.assertFalse(self.target.exists()); p.write_bytes(pristine)
        h = self.source / HEADER
        original = h.read_bytes(); h.write_bytes(original + b'\n// drift\n')
        self.assertNotEqual(self.run_generator().returncode, 0)
        self.assertFalse(self.target.exists()); h.write_bytes(original)
        patch = self.gen / 'online_patch.json'
        patch.write_bytes(patch.read_bytes() + b' ')
        self.assertNotEqual(self.run_generator().returncode, 0)
        self.assertFalse(self.target.exists())

    def test_archive_contains_only_review_files(self):
        with zipfile.ZipFile(ZIP) as archive:
            self.assertEqual(set(archive.namelist()), {'prepare_online_candidate.ps1', 'online_patch.json', 'README.txt'})
            archive.extractall(self.gen)
        self.set_fallbacks()
        result = self.run_generator()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((self.target / 'SmartDose_Pi_OnlineCandidate.ino').exists())


if __name__ == '__main__':
    unittest.main()
