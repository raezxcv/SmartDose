"""Review-only generator tests. No device, network or secret output."""
import hashlib
import re
import shutil
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'SmartDose_Pi_BoundedMemoryCandidate'
EXPECTED = ROOT / '.tools/SmartDose_Pi_OnlineCandidate/SmartDose_Pi_OnlineCandidate.ino'
GEN = ROOT / 'diagnostics/online_only/generator'
ARCHIVE = ROOT / 'release/SmartDose-Online-Review-Only.zip'


def digest(path): return hashlib.sha256(path.read_bytes()).digest()


class OnlineGeneratorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='smartdose online review ')
        self.parent = Path(self.temp.name)
        self.source = self.parent / 'SmartDose_Pi_BoundedMemoryCandidate'
        self.gen = self.parent / 'generator'
        self.source.mkdir()
        shutil.copytree(GEN, self.gen)
        for name in ('SmartDose_Pi_BoundedMemoryCandidate.ino', 'SmartDoseGatewaySecrets.h'):
            shutil.copyfile(BASE / name, self.source / name)
        self.target = self.parent / 'SmartDose_Pi_OnlineCandidate'

    def tearDown(self): self.temp.cleanup()

    def run_generator(self):
        return subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
                               str(self.gen / 'prepare_online_candidate.ps1'), '-SketchFolder', str(self.source)],
                              text=True, capture_output=True, timeout=40)

    def test_exact_candidate_header_and_no_overwrite(self):
        result = self.run_generator()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(digest(self.target / 'SmartDose_Pi_OnlineCandidate.ino'), digest(EXPECTED))
        self.assertEqual(digest(self.target / 'SmartDoseGatewaySecrets.h'),
                         digest(self.source / 'SmartDoseGatewaySecrets.h'))
        self.assertIn('NOT SAFE TO UPLOAD', result.stdout)
        self.assertNotEqual(self.run_generator().returncode, 0)

    def test_source_header_and_patch_drift_rejected(self):
        sketch = self.source / 'SmartDose_Pi_BoundedMemoryCandidate.ino'
        original = sketch.read_bytes(); sketch.write_bytes(original + b'\n// unexpected\n')
        self.assertNotEqual(self.run_generator().returncode, 0); self.assertFalse(self.target.exists())
        sketch.write_bytes(original)
        header = self.source / 'SmartDoseGatewaySecrets.h'
        original_header = header.read_bytes(); header.write_bytes(original_header + b'\n// unexpected\n')
        self.assertNotEqual(self.run_generator().returncode, 0); self.assertFalse(self.target.exists())
        header.write_bytes(original_header)
        patch = self.gen / 'online_patch.json'; patch.write_bytes(patch.read_bytes() + b' ')
        self.assertNotEqual(self.run_generator().returncode, 0); self.assertFalse(self.target.exists())

    def test_local_ssid_password_and_gateway_preserved_without_printing(self):
        sketch = self.source / 'SmartDose_Pi_BoundedMemoryCandidate.ino'
        text = sketch.read_text(encoding='utf8')
        for name, value in [('SMARTDOSE_WIFI_SSID', 'TEST-LOCAL-PRIVATE-SSID'),
                            ('SMARTDOSE_WIFI_PASSWORD', 'test-private-password'),
                            ('SMARTDOSE_PI_GATEWAY_IPV4', '172.20.10.77')]:
            pattern = r'(?m)^(\s*#\s*define\s+' + name + r'\s+)"[^"\r\n]*"'
            text, count = re.subn(pattern, lambda m: m.group(1) + '"' + value + '"', text)
            self.assertEqual(count, 1)
        sketch.write_text(text, encoding='utf8', newline='\n')
        result = self.run_generator(); self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        generated = (self.target / 'SmartDose_Pi_OnlineCandidate.ino').read_text(encoding='utf8')
        for value in ('TEST-LOCAL-PRIVATE-SSID', 'test-private-password', '172.20.10.77'):
            self.assertIn(value, generated); self.assertNotIn(value, result.stdout + result.stderr)

    def test_archive_contains_only_review_generator_and_runs(self):
        with zipfile.ZipFile(ARCHIVE) as archive:
            self.assertEqual(set(archive.namelist()), {'prepare_online_candidate.ps1', 'online_patch.json', 'README.txt'})
            archive.extractall(self.gen)
        result = self.run_generator(); self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(digest(self.target / 'SmartDose_Pi_OnlineCandidate.ino'), digest(EXPECTED))


if __name__ == '__main__': unittest.main()
