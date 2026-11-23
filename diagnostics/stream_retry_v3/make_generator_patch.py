"""Generate a credential-free, anchored patch for the on-site M2 baseline."""
from pathlib import Path
import difflib
import hashlib
import json
import re

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / 'SmartDose_Pi_BoundedMemoryCandidate/SmartDose_Pi_BoundedMemoryCandidate.ino'
HEAD = ROOT / 'SmartDose_Pi_BoundedMemoryCandidate/SmartDoseGatewaySecrets.h'
CAND = ROOT / '.tools/SmartDose_Pi_StreamCandidate/SmartDose_Pi_StreamCandidate.ino'
OUT = ROOT / 'diagnostics/stream_retry_v3/generator'
MUTABLE = ('SMARTDOSE_PI_GATEWAY_IPV4', 'SMARTDOSE_WIFI_SSID', 'SMARTDOSE_WIFI_PASSWORD',
           'SMARTDOSE_FIREBASE_API_KEY', 'SMARTDOSE_DEVICE_EMAIL', 'SMARTDOSE_DEVICE_PASSWORD')


def normalized(text):
    text = text.replace('\r\n', '\n').replace('\r', '\n').lstrip('\ufeff')
    for name in MUTABLE:
        pattern = re.compile(r'(?m)^([ \t]*#[ \t]*define[ \t]+' + re.escape(name) +
                             r'[ \t]+)"[^"\r\n]*"([ \t]*(?://[^\r\n]*)?)$')
        text, count = pattern.subn(r'\1"<LOCAL_VALUE>"\2', text)
        if count != 1: raise ValueError('configuration normalization failed')
    return text


def sha(text): return hashlib.sha256(text.encode('utf8')).hexdigest()


base_raw = BASE.read_text(encoding='utf8')
candidate_raw = CAND.read_text(encoding='utf8')
base, candidate = normalized(base_raw), normalized(candidate_raw)
a, b = base.splitlines(keepends=True), candidate.splitlines(keepends=True)
ops = [x for x in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if x[0] != 'equal']
working = base
blocks = []
for _, i1, i2, j1, j2 in reversed(ops):
    old, replacement = ''.join(a[i1:i2]), ''.join(b[j1:j2])
    for n in range(0, min(i1, 200) + 1):
        context = ''.join(a[i1 - n:i1])
        before = context + old
        after = context + replacement
        if before and '<LOCAL_VALUE>' not in before and working.count(before) == 1:
            break
    else:
        raise ValueError('could not find safe unique patch anchor')
    working = working.replace(before, after, 1)
    blocks.append({'before': before, 'after': after})
if working != candidate: raise ValueError('generated patch does not reproduce candidate')
payload = {'schema': 6, 'expectedBaseSha256': sha(base), 'expectedCandidateSha256': sha(candidate),
           'expectedHeaderSha256': hashlib.sha256(HEAD.read_bytes()).hexdigest(), 'patchBlocks': blocks}
encoded = json.dumps(payload, indent=2, ensure_ascii=True) + '\n'
# A patch is shareable only if it contains none of the actual mutable values.
for name in MUTABLE:
    match = re.search(r'(?m)^\s*#\s*define\s+' + re.escape(name) + r'\s+"([^"\r\n]*)"', base_raw)
    if match and len(match.group(1)) >= 8 and match.group(1) in encoded:
        raise ValueError('private sketch value detected in patch')
OUT.mkdir(exist_ok=True)
(OUT / 'stream_patch.json').write_text(encoded, encoding='utf8', newline='\n')
print(f'Generated {len(blocks)} anchored patch blocks; no values or settings printed.')
