"""Offline tests for the read-only, line-number-only M2 comparison."""
import shutil
import subprocess
import tempfile
import unittest
import hashlib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'SmartDose_Pi_BoundedMemoryCandidate' / 'SmartDose_Pi_BoundedMemoryCandidate.ino'
DIAG = ROOT / 'diagnostics' / 'online_baseline_diff'


class BaselineDiffTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='smartdose baseline diff ')
        self.folder = Path(self.tmp.name)
        self.source = self.folder / BASE.name
        shutil.copyfile(BASE, self.source)
        self.tool = self.folder / 'tool'
        shutil.copytree(DIAG, self.tool)

    def tearDown(self): self.tmp.cleanup()

    def run_check(self):
        return subprocess.run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File',
                               str(self.tool / 'compare_m2_lines.ps1'), '-SketchFolder', str(self.folder)],
                              capture_output=True, text=True, timeout=60)

    def test_identical_and_crlf_are_equal(self):
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Source matches', result.stdout)
        text = self.source.read_text(encoding='utf8')
        self.source.write_bytes(text.replace('\n', '\r\n').encode('utf8'))
        self.assertIn('Source matches', self.run_check().stdout)

    def test_private_macro_values_do_not_change_comparison_or_print(self):
        text = self.source.read_text(encoding='utf8')
        import re
        marker = 'very-private-ssid-not-to-print'
        text, count = re.subn(r'(?m)^(\s*#\s*define\s+SMARTDOSE_WIFI_SSID\s+)"[^"\r\n]*"',
                              lambda m: m.group(1) + '"' + marker + '"', text)
        self.assertEqual(count, 1)
        self.source.write_text(text, encoding='utf8')
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Source matches', result.stdout)
        self.assertNotIn(marker, result.stdout + result.stderr)

    def test_change_insertion_and_deletion_reveal_only_line_numbers(self):
        lines = self.source.read_text(encoding='utf8').splitlines(keepends=True)
        cases = [('replace', lines[:100] + ['// secret-do-not-print\n'] + lines[101:], '101'),
                 ('insert', lines[:200] + ['// secret-do-not-print\n'] + lines[200:], '201'),
                 ('delete', lines[:300] + lines[301:], '301')]
        for label, changed, line in cases:
            with self.subTest(label=label):
                self.source.write_text(''.join(changed), encoding='utf8')
                result = self.run_check()
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn('difference', result.stdout.lower())
                self.assertIn(line, result.stdout)
                self.assertNotIn('secret-do-not-print', result.stdout + result.stderr)

    def test_tampered_manifest_fails_without_source_output(self):
        manifest = self.tool / 'm2_line_hashes.json'
        manifest.write_bytes(manifest.read_bytes() + b' ')
        result = self.run_check()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('fingerprint', (result.stdout + result.stderr).lower())
        self.assertNotIn('#define', result.stdout + result.stderr)

    def test_comparison_is_read_only_and_archive_has_only_expected_files(self):
        digest = lambda p: hashlib.sha256(p.read_bytes()).digest()
        before = {p.relative_to(self.folder): digest(p) for p in self.folder.rglob('*') if p.is_file()}
        result = self.run_check()
        after = {p.relative_to(self.folder): digest(p) for p in self.folder.rglob('*') if p.is_file()}
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(before, after)
        with zipfile.ZipFile(ROOT / 'release/SmartDose-M2-Compare-ReadOnly.zip') as archive:
            self.assertEqual(set(archive.namelist()), {'compare_m2_lines.ps1', 'm2_line_hashes.json', 'README.txt'})


if __name__ == '__main__': unittest.main()
