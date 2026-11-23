"""Build a secret-free review-only generator; never uploads or contacts devices."""
import hashlib
import json
from pathlib import Path
import re
import zipfile

ROOT = Path(__file__).resolve().parents[2]
HERE = ROOT / 'diagnostics/online_only'
GEN = HERE / 'generator'
PREV = ROOT / 'diagnostics/stream_retry_v3/generator'
BASE = ROOT / 'SmartDose_Pi_BoundedMemoryCandidate/SmartDose_Pi_BoundedMemoryCandidate.ino'
STREAM = ROOT / '.tools/SmartDose_Pi_StreamCandidate/SmartDose_Pi_StreamCandidate.ino'
TARGET = ROOT / '.tools/SmartDose_Pi_OnlineCandidate/SmartDose_Pi_OnlineCandidate.ino'
MACROS = ('SMARTDOSE_PI_GATEWAY_IPV4', 'SMARTDOSE_WIFI_SSID', 'SMARTDOSE_WIFI_PASSWORD',
          'SMARTDOSE_FIREBASE_API_KEY', 'SMARTDOSE_DEVICE_EMAIL', 'SMARTDOSE_DEVICE_PASSWORD')


def normalize(value):
    value = value.replace('\r\n', '\n').replace('\r', '\n').lstrip('\ufeff')
    for name in MACROS:
        pattern = r'(?m)^([ \t]*#[ \t]*define[ \t]+' + re.escape(name) + r'[ \t]+)"[^"\r\n]*"([ \t]*(?://[^\r\n]*)?)$'
        value, count = re.subn(pattern, lambda m: m.group(1) + '"<LOCAL_VALUE>"' + m.group(2), value)
        if count != 1:
            raise ValueError('Configuration macro missing or ambiguous')
    return value


def digest(value): return hashlib.sha256(value.encode('utf8')).hexdigest()


def main():
    prior = json.loads((PREV / 'stream_patch.json').read_text(encoding='utf8'))
    if prior['schema'] != 6 or len(prior['patchBlocks']) != 18:
        raise ValueError('Unexpected prior patch')
    if digest(normalize(BASE.read_text(encoding='utf8'))) != prior['expectedBaseSha256']:
        raise ValueError('Unexpected baseline')
    if digest(normalize(STREAM.read_text(encoding='utf8'))) != prior['expectedCandidateSha256']:
        raise ValueError('Unexpected stream candidate')
    # Replay our builder in memory. This never invokes its final file writes.
    builder_path = HERE / 'build_candidate.py'
    builder_text = builder_path.read_text(encoding='utf8')
    marker = 'OUT.mkdir(parents=True, exist_ok=True)'
    if builder_text.count(marker) != 1:
        raise ValueError('Unexpected builder layout')
    scope = {'__file__': str(builder_path), '__name__': '_offline_generator'}
    exec(compile(builder_text.split(marker)[0], str(builder_path), 'exec'), scope)
    target = TARGET.read_text(encoding='utf8')
    if scope['source'] != target:
        raise ValueError('Candidate differs from reviewed local build')
    payload = dict(prior)
    payload['schema'] = 7
    payload['expectedCandidateSha256'] = digest(normalize(target))
    payload['patchBlocks'] = prior['patchBlocks'] + scope['patch_blocks']
    encoded = (json.dumps(payload, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf8')
    patch_hash = hashlib.sha256(encoded).hexdigest()
    ps = (PREV / 'prepare_stream_candidate.ps1').read_text(encoding='utf8')
    ps = re.sub(r"\$PatchSha256 = '[0-9a-f]{64}'", "$PatchSha256 = '" + patch_hash + "'", ps)
    ps = ps.replace('stream_patch.json', 'online_patch.json')
    ps = ps.replace('$payload.schema -ne 6 -or $payload.patchBlocks.Count -ne 18',
                    '$payload.schema -ne 7 -or $payload.patchBlocks.Count -ne ' + str(len(payload['patchBlocks'])))
    ps = ps.replace('SmartDose_Pi_StreamCandidate', 'SmartDose_Pi_OnlineCandidate')
    GEN.mkdir(parents=True, exist_ok=True)
    (GEN / 'online_patch.json').write_bytes(encoded)
    (GEN / 'prepare_online_candidate.ps1').write_text(ps, encoding='utf8', newline='\n')
    readme = (HERE / 'README-review.txt').read_text(encoding='utf8')
    (GEN / 'README.txt').write_text(readme, encoding='utf8', newline='\n')
    archive = ROOT / 'release/SmartDose-Online-Review-Only.zip'
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as z:
        for name in ('prepare_online_candidate.ps1', 'online_patch.json', 'README.txt'):
            z.write(GEN / name, name)
    # Ensure no actual credentials from the local sketch or header are embedded.
    sketch = BASE.read_text(encoding='utf8')
    for name in MACROS:
        match = re.search(r'(?m)^\s*#\s*define\s+' + re.escape(name) + r'\s+"([^"\r\n]*)"', sketch)
        if not match:
            raise ValueError('Missing private setting')
        secret = match.group(1)
        if len(secret) >= 8 and any(secret.encode('utf8') in (GEN / name_).read_bytes()
                                     for name_ in ('prepare_online_candidate.ps1', 'online_patch.json', 'README.txt')):
            raise ValueError('Private value found in generator')
    header = (ROOT / '.tools/SmartDose_Pi_StreamCandidate/SmartDoseGatewaySecrets.h').read_text(encoding='utf8')
    for macro in ('SMARTDOSE_PI_GATEWAY_IPV4', 'SMARTDOSE_PI_GATEWAY_KEY_HEX'):
        match = re.search(r'(?m)^\s*#\s*define\s+' + re.escape(macro) + r'\s+"([^"\r\n]*)"', header)
        if not match:
            raise ValueError('Missing private gateway setting')
        secret = match.group(1)
        if len(secret) >= 8 and any(secret.encode('utf8') in (GEN / name_).read_bytes()
                                     for name_ in ('prepare_online_candidate.ps1', 'online_patch.json', 'README.txt')):
            raise ValueError('Private gateway setting found in generator')
    print('Review-only archive prepared; no device contacted or upload performed.')


if __name__ == '__main__': main()
