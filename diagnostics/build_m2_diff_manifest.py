"""Build line fingerprints from the already-reviewed local M2 baseline.

The produced file contains hashes only; it never contains sketch text or local
credential values. Not used on the remote upload computer.
"""
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'SmartDose_Pi_BoundedMemoryCandidate' / 'SmartDose_Pi_BoundedMemoryCandidate.ino'
PATCH = ROOT / 'diagnostics/online_only/generator/online_patch.json'
OUT = ROOT / 'diagnostics/online_baseline_diff/m2_line_hashes.json'
MUTABLE = ('SMARTDOSE_PI_GATEWAY_IPV4', 'SMARTDOSE_WIFI_SSID', 'SMARTDOSE_WIFI_PASSWORD',
           'SMARTDOSE_FIREBASE_API_KEY', 'SMARTDOSE_DEVICE_EMAIL', 'SMARTDOSE_DEVICE_PASSWORD')

def sha(text): return hashlib.sha256(text.encode('utf8')).hexdigest()

text = SOURCE.read_bytes().decode('utf8').replace('\r\n', '\n').replace('\r', '\n').lstrip('\ufeff')
for name in MUTABLE:
    pattern = r'(?m)^([ \t]*#[ \t]*define[ \t]+' + re.escape(name) + r'[ \t]+)"[^"\r\n]*"([ \t]*(?://[^\r\n]*)?)$'
    text, count = re.subn(pattern, lambda m: m.group(1) + '"<LOCAL_VALUE>"' + m.group(2), text)
    if count != 1: raise ValueError('Missing or ambiguous configuration')
expected = json.loads(PATCH.read_text(encoding='utf8'))['expectedBaseSha256']
if sha(text) != expected: raise ValueError('Local baseline does not match reviewed patch')
lines = text.split('\n')
content = {'schema': 1, 'count': len(lines), 'hashes': [sha(line) for line in lines]}
OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps(content, separators=(',', ':')) + '\n', encoding='ascii', newline='\n')
print('Fingerprint manifest created; no sketch content or values displayed.')
