"""Build a credential-free, fail-closed candidate sketch generator."""
from pathlib import Path
import difflib
import hashlib
import json
import re

from build_config_probe_v2_package import normalized, digest, MACROS

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'SmartDose_Pi_ConfigProbeV2' / 'SmartDose_Pi_ConfigProbeV2.ino'
CANDIDATE = ROOT / 'SmartDose_Pi_MemoryCandidate' / 'SmartDose_Pi_MemoryCandidate.ino'
PACKAGE = ROOT / 'diagnostics' / 'config_memory_candidate_generator'


def main():
    base = BASE.read_text(encoding='utf8')
    candidate = CANDIDATE.read_text(encoding='utf8')
    old, new = base.splitlines(keepends=True), candidate.splitlines(keepends=True)
    blocks = []
    for group in difflib.SequenceMatcher(a=old, b=new, autojunk=False).get_grouped_opcodes(n=3):
        before = ''.join(old[group[0][1]:group[-1][2]])
        after = ''.join(new[group[0][3]:group[-1][4]])
        if not before or base.count(before) != 1:
            raise ValueError('Ambiguous patch block')
        blocks.append({'before': before, 'after': after})
    result = base
    for block in blocks:
        if result.count(block['before']) != 1: raise ValueError('Patch application failed')
        result = result.replace(block['before'], block['after'], 1)
    if result != candidate: raise ValueError('Patch output mismatch')
    prior = json.loads((ROOT / 'diagnostics/config_probe_v2_generator/probe_v2_patch.json').read_text(encoding='utf8'))
    payload = json.dumps({'schema': 3, 'expectedBaseSha256': digest(normalized(base)),
                          'expectedProbeSha256': digest(normalized(candidate)),
                          'expectedHeaderSha256': prior['expectedHeaderSha256'],
                          'patchBlocks': blocks}, indent=2, ensure_ascii=True) + '\n'
    for name in MACROS[1:]:
        match = re.search(r'(?m)^\s*#\s*define\s+' + re.escape(name) + r'\s+"([^"\n]+)"', base)
        if not match or match.group(1) in payload: raise ValueError('Private value in patch')
    oldscript = (ROOT / 'diagnostics/config_probe_v2_generator/prepare_config_probe_v2.ps1').read_text(encoding='utf8')
    script = oldscript.replace("'SmartDose_Pi_ConfigProbe.ino'", "'SmartDose_Pi_ConfigProbeV2.ino'")
    script = script.replace("'probe_v2_patch.json'", "'memory_candidate_patch.json'")
    script = re.sub(r'\$payload\.schema -ne 2 -or \$payload\.patchBlocks\.Count -ne \d+',
                    f'$payload.schema -ne 3 -or $payload.patchBlocks.Count -ne {len(blocks)}', script)
    script = script.replace("'SmartDose_Pi_ConfigProbeV2'", "'SmartDose_Pi_MemoryCandidate'")
    script = script.replace("'SmartDose_Pi_ConfigProbeV2.ino'), $result", "'SmartDose_Pi_MemoryCandidate.ino'), $result")
    script = script.replace('reviewed v3.4.36 baseline', 'reviewed v3.4.37 diagnostic baseline')
    script = script.replace('new SmartDose_Pi_ConfigProbeV2 folder', 'new SmartDose_Pi_MemoryCandidate folder')
    script = re.sub(r"\$PatchSha256 = '[0-9a-f]{64}'", "$PatchSha256 = '" + digest(payload) + "'", script)
    PACKAGE.mkdir(parents=True, exist_ok=True)
    (PACKAGE / 'memory_candidate_patch.json').write_text(payload, encoding='utf8', newline='\n')
    (PACKAGE / 'prepare_memory_candidate.ps1').write_text(script, encoding='utf8', newline='\n')
    print('Secret-free candidate generator prepared with', len(blocks), 'anchors.')


if __name__ == '__main__': main()
