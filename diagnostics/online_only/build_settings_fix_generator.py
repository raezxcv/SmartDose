"""Create an isolated review-only generator, without contacting devices."""
from pathlib import Path
import hashlib
import json
import re
import shutil
import zipfile

ROOT = Path(__file__).resolve().parents[2]
OLD = ROOT / 'diagnostics/online_only/generator'
OUT = ROOT / 'diagnostics/online_only/generator_settings_fix'
BASE = ROOT / 'SmartDose_Pi_BoundedMemoryCandidate/SmartDose_Pi_BoundedMemoryCandidate.ino'
CANDIDATE = ROOT / '.tools/SmartDose_Pi_OnlineCandidate/SmartDose_Pi_OnlineCandidate.ino'
ARCHIVE = ROOT / 'release/SmartDose-Online-Review-Settings-Fix.zip'
NAMES = ('SMARTDOSE_PI_GATEWAY_IPV4', 'SMARTDOSE_WIFI_SSID', 'SMARTDOSE_WIFI_PASSWORD',
         'SMARTDOSE_FIREBASE_API_KEY', 'SMARTDOSE_DEVICE_EMAIL', 'SMARTDOSE_DEVICE_PASSWORD',
         'SMARTDOSE_PI_GATEWAY_TLS_NAME', 'SMARTDOSE_PI_GATEWAY_KEY_HEX')


def normalized(path):
    text = path.read_text(encoding='utf8').replace('\r\n', '\n').replace('\r', '\n').lstrip('\ufeff')
    for name in NAMES:
        pattern = r'(?m)^([ \t]*#[ \t]*define[ \t]+' + re.escape(name) + r'[ \t]+)"[^"\r\n]*"([ \t]*(?://[^\r\n]*)?)$'
        text, count = re.subn(pattern, lambda m: m.group(1) + '"<LOCAL_VALUE>"' + m.group(2), text)
        if count != 1:
            raise ValueError('Configuration line count differs')
    return hashlib.sha256(text.encode()).hexdigest()


OUT.mkdir(parents=True, exist_ok=True)
payload = json.loads((OLD / 'online_patch.json').read_text(encoding='utf8'))
payload['expectedBaseSha256'] = normalized(BASE)
payload['expectedCandidateSha256'] = normalized(CANDIDATE)
patch_bytes = json.dumps(payload, ensure_ascii=True, separators=(',', ':')).encode('utf8')
(OUT / 'online_patch.json').write_bytes(patch_bytes)
text = (OLD / 'prepare_online_candidate.ps1').read_text(encoding='utf8')
text = re.sub(r"(?m)^\$PatchSha256 = '[0-9a-f]{64}'$", "$PatchSha256 = '" + hashlib.sha256(patch_bytes).hexdigest() + "'", text, count=1)
text = text.replace("  'SMARTDOSE_DEVICE_EMAIL', 'SMARTDOSE_DEVICE_PASSWORD')",
    "  'SMARTDOSE_DEVICE_EMAIL', 'SMARTDOSE_DEVICE_PASSWORD',`n  'SMARTDOSE_PI_GATEWAY_TLS_NAME', 'SMARTDOSE_PI_GATEWAY_KEY_HEX')".replace('`n', '\n'))
text = text.replace("'[ \\t]+)\"[^\"\\r\\n]*\"([ \\t]*(?://[^\\r\\n]*)?)$'",
    "'[ \\t]+)\"([^\"\\r\\n]*)\"([ \\t]*(?://[^\\r\\n]*)?)$'")
needle = "$replacement = $m.Groups[1].Value + '\"<LOCAL_VALUE>\"' + $m.Groups[2].Value"
replacement = """$value = $m.Groups[2].Value
    if ($name -eq 'SMARTDOSE_PI_GATEWAY_TLS_NAME' -and $value -cnotmatch '^(?:[A-Za-z0-9.-]{1,253})?$') { throw 'Invalid gateway TLS name fallback.' }
    if ($name -eq 'SMARTDOSE_PI_GATEWAY_KEY_HEX' -and $value -cnotmatch '^(?:[0-9A-Fa-f]{64})?$') { throw 'Invalid gateway key fallback.' }
    $replacement = $m.Groups[1].Value + '"<LOCAL_VALUE>"' + $m.Groups[3].Value"""
if text.count(needle) != 1:
    raise ValueError('Normalization anchor differs')
text = text.replace(needle, replacement)
if "SMARTDOSE_PI_GATEWAY_KEY_HEX')" not in text or '"([^"\\r\\n]*)"' not in text:
    raise ValueError('Normalization pattern not installed')
(OUT / 'prepare_online_candidate.ps1').write_text(text, encoding='utf8', newline='\n')
readme = (OLD / 'README.txt').read_text(encoding='utf8')
readme = readme.replace('Only to prepare a review copy:',
    'This version permits only the two reviewed quoted gateway fallback values to differ; it still verifies the entire normalized sketch and exact settings-header fingerprint.\n\nOnly to prepare a review copy:')
(OUT / 'README.txt').write_text(readme, encoding='utf8', newline='\n')
with zipfile.ZipFile(ARCHIVE, 'w', zipfile.ZIP_DEFLATED) as archive:
    for name in ('prepare_online_candidate.ps1', 'online_patch.json', 'README.txt'):
        archive.write(OUT / name, arcname=name)
print('Created review-only generator and archive; no device interaction.')
