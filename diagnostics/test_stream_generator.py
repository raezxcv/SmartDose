"""Local-only secret-preserving generator tests; no firmware upload or network."""
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'SmartDose_Pi_BoundedMemoryCandidate'
GEN = ROOT / 'diagnostics/stream_retry_v3/generator'
EXPECTED = ROOT / '.tools/SmartDose_Pi_StreamCandidate/SmartDose_Pi_StreamCandidate.ino'


def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()


class GeneratorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='smartdose stream generator ')
        self.parent = Path(self.temp.name)
        self.source = self.parent / 'SmartDose_Pi_BoundedMemoryCandidate'
        self.gen = self.parent / 'generator'
        self.source.mkdir(); shutil.copytree(GEN,self.gen)
        for name in ('SmartDose_Pi_BoundedMemoryCandidate.ino', 'SmartDoseGatewaySecrets.h'):
            shutil.copyfile(BASE/name, self.source/name)
        self.target = self.parent / 'SmartDose_Pi_StreamCandidate'
    def tearDown(self): self.temp.cleanup()
    def run_generator(self):
        return subprocess.run(['powershell','-NoProfile','-ExecutionPolicy','Bypass','-File',
                               str(self.gen/'prepare_stream_candidate.ps1'), '-SketchFolder',str(self.source)],
                              text=True,capture_output=True,timeout=30)
    def test_exact_baseline_produces_exact_reviewed_candidate_and_preserves_header(self):
        result = self.run_generator(); self.assertEqual(result.returncode,0,result.stdout + result.stderr)
        self.assertEqual(digest(self.target/'SmartDose_Pi_StreamCandidate.ino'),digest(EXPECTED))
        self.assertEqual(digest(self.target/'SmartDoseGatewaySecrets.h'),digest(self.source/'SmartDoseGatewaySecrets.h'))
        self.assertIn('NOT SAFE TO UPLOAD',result.stdout)
        self.assertFalse(self.run_generator().returncode==0, 'refuses to overwrite')
    def test_sketch_or_header_drift_is_rejected_without_target(self):
        sketch=self.source/'SmartDose_Pi_BoundedMemoryCandidate.ino'
        original=sketch.read_bytes(); sketch.write_bytes(original+b'\n// unexpected change\n')
        self.assertNotEqual(self.run_generator().returncode,0); self.assertFalse(self.target.exists())
        sketch.write_bytes(original)
        header=self.source/'SmartDoseGatewaySecrets.h'; header.write_bytes(header.read_bytes()+b'\n// modified\n')
        self.assertNotEqual(self.run_generator().returncode,0); self.assertFalse(self.target.exists())
    def test_patch_tampering_rejected(self):
        patch=self.gen/'stream_patch.json'; patch.write_bytes(patch.read_bytes()+b' ')
        self.assertNotEqual(self.run_generator().returncode,0); self.assertFalse(self.target.exists())
    def test_review_archive_has_only_generator_files_and_runs(self):
        archive=ROOT/'release/SmartDose-Stream-Review-Only.zip'
        with zipfile.ZipFile(archive) as zipped:
            self.assertEqual(set(zipped.namelist()),{'prepare_stream_candidate.ps1','stream_patch.json','README.txt'})
            zipped.extractall(self.gen)
        result=self.run_generator(); self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(digest(self.target/'SmartDose_Pi_StreamCandidate.ino'),digest(EXPECTED))
    def test_mutable_ssid_password_and_ip_are_preserved_without_being_printed(self):
        sketch=self.source/'SmartDose_Pi_BoundedMemoryCandidate.ino'
        text=sketch.read_text(encoding='utf8')
        for name,value in [('SMARTDOSE_WIFI_SSID','TEST-SSID-PRIVATE'),('SMARTDOSE_WIFI_PASSWORD','test-secret-1234'),
                           ('SMARTDOSE_PI_GATEWAY_IPV4','172.20.10.77')]:
            pattern=r'(?m)^(\s*#\s*define\s+'+name+r'\s+)"[^"\r\n]*"'
            text,count=re.subn(pattern,lambda m:m.group(1)+'"'+value+'"',text)
            self.assertEqual(count,1)
        sketch.write_text(text,encoding='utf8',newline='\n')
        result=self.run_generator(); self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        content=(self.target/'SmartDose_Pi_StreamCandidate.ino').read_text(encoding='utf8')
        for value in ('TEST-SSID-PRIVATE','test-secret-1234','172.20.10.77'):
            self.assertIn(value,content); self.assertNotIn(value,result.stdout+result.stderr)


if __name__ == '__main__': unittest.main()
