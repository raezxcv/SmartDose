"""Build a credential-free Windows generator for the reviewed v3.4.37 probe."""
from pathlib import Path
import difflib
import hashlib
import json
import re
from zipfile import ZipFile, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'SmartDose_Pi_ConfigProbe' / 'SmartDose_Pi_ConfigProbe.ino'
PROBE = ROOT / 'SmartDose_Pi_ConfigProbeV2' / 'SmartDose_Pi_ConfigProbeV2.ino'
PKG = ROOT / 'diagnostics' / 'config_probe_v2_generator'
MACROS = ('SMARTDOSE_PI_GATEWAY_IPV4', 'SMARTDOSE_WIFI_SSID', 'SMARTDOSE_WIFI_PASSWORD',
          'SMARTDOSE_FIREBASE_API_KEY', 'SMARTDOSE_DEVICE_EMAIL', 'SMARTDOSE_DEVICE_PASSWORD')


def normalized(text):
    text = text.replace('\r\n', '\n').replace('\r', '\n').lstrip('\ufeff')
    for name in MACROS:
        pattern = r'(?m)^([ \t]*#[ \t]*define[ \t]+' + re.escape(name) + r'[ \t]+)"[^"\r\n]*"([ \t]*(?://[^\r\n]*)?)$'
        text, count = re.subn(pattern, lambda m: m.group(1) + '"<LOCAL_VALUE>"' + m.group(2), text)
        if count != 1: raise ValueError('Unexpected source configuration')
    return text


def digest(text): return hashlib.sha256(text.encode('utf8')).hexdigest()


def main():
    base, probe = (path.read_text(encoding='utf8') for path in (BASE, PROBE))
    old, new = base.splitlines(keepends=True), probe.splitlines(keepends=True)
    matcher = difflib.SequenceMatcher(a=old, b=new, autojunk=False)
    blocks = []
    for group in matcher.get_grouped_opcodes(n=3):
        i0, i1 = group[0][1], group[-1][2]
        j0, j1 = group[0][3], group[-1][4]
        before, after = ''.join(old[i0:i1]), ''.join(new[j0:j1])
        if not before or base.count(before) != 1: raise ValueError('Ambiguous patch block')
        blocks.append({'before': before, 'after': after})
    current = base
    for block in blocks:
        if current.count(block['before']) != 1: raise ValueError('Patch application failed')
        current = current.replace(block['before'], block['after'], 1)
    if current != probe: raise ValueError('Patch output mismatch')
    previous = json.loads((ROOT / 'diagnostics' / 'config_probe_generator' / 'probe_patch.json').read_text(encoding='utf8'))
    obj = {'schema': 2, 'expectedBaseSha256': digest(normalized(base)),
           'expectedProbeSha256': digest(normalized(probe)),
           'expectedHeaderSha256': previous['expectedHeaderSha256'], 'patchBlocks': blocks}
    payload = json.dumps(obj, indent=2, ensure_ascii=True) + '\n'
    for name in MACROS[1:]:
        m = re.search(r'(?m)^\s*#\s*define\s+' + re.escape(name) + r'\s+"([^"\n]+)"', base)
        if not m or m.group(1) in payload: raise ValueError('Unexpected private value in patch')
    original = (ROOT / 'diagnostics' / 'config_probe_generator' / 'prepare_config_probe.ps1').read_text(encoding='utf8')
    script = original.replace("'SmartDose_Pi_Gateway.ino'", "'SmartDose_Pi_ConfigProbe.ino'")
    script = script.replace("'probe_patch.json'", "'probe_v2_patch.json'")
    script = script.replace("$payload.schema -ne 1 -or $payload.patchBlocks.Count -ne 12", f"$payload.schema -ne 2 -or $payload.patchBlocks.Count -ne {len(blocks)}")
    script = script.replace("'SmartDose_Pi_ConfigProbe'", "'SmartDose_Pi_ConfigProbeV2'")
    script = script.replace("'SmartDose_Pi_ConfigProbe.ino'), $result", "'SmartDose_Pi_ConfigProbeV2.ino'), $result")
    script = script.replace('reviewed v3.4.35 baseline', 'reviewed v3.4.36 baseline')
    script = script.replace('new SmartDose_Pi_ConfigProbe folder', 'new SmartDose_Pi_ConfigProbeV2 folder')
    script = re.sub(r"\$PatchSha256 = '[0-9a-f]{64}'", "$PatchSha256 = '" + digest(payload) + "'", script)
    PKG.mkdir(parents=True, exist_ok=True)
    (PKG / 'probe_v2_patch.json').write_text(payload, encoding='utf8', newline='\n')
    (PKG / 'prepare_config_probe_v2.ps1').write_text(script, encoding='utf8', newline='\n')
    print('Secret-free generator prepared with', len(blocks), 'reviewed anchors.')


if __name__ == '__main__': main()
