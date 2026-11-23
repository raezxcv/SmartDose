"""Generate a secret-free M2 patch. Never touch the original sketch."""
from pathlib import Path
import difflib
import json
import re
from build_config_probe_v2_package import normalized, digest, MACROS

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'SmartDose_Pi_CombinedMemoryCandidate/SmartDose_Pi_CombinedMemoryCandidate.ino'
NEW = ROOT / 'SmartDose_Pi_BoundedMemoryCandidate/SmartDose_Pi_BoundedMemoryCandidate.ino'
PACKAGE = ROOT / 'diagnostics/config_bounded_memory_generator'


def main():
    base = BASE.read_text(encoding='utf8')
    candidate = NEW.read_text(encoding='utf8')
    old, new = base.splitlines(keepends=True), candidate.splitlines(keepends=True)
    blocks = []
    for group in difflib.SequenceMatcher(a=old, b=new, autojunk=False).get_grouped_opcodes(n=3):
        before = ''.join(old[group[0][1]:group[-1][2]])
        after = ''.join(new[group[0][3]:group[-1][4]])
        if not before or base.count(before) != 1:
            raise ValueError('Missing or ambiguous patch')
        blocks.append({'before': before, 'after': after})
    result = base
    for block in blocks:
        if result.count(block['before']) != 1:
            raise ValueError('Patch verification failed')
        result = result.replace(block['before'], block['after'], 1)
    if result != candidate:
        raise ValueError('Patch output differs')
    prior = json.loads((ROOT / 'diagnostics/config_combined_memory_generator/combined_memory_patch.json').read_text(encoding='utf8'))
    payload = json.dumps({'schema': 5, 'expectedBaseSha256': digest(normalized(base)),
                          'expectedProbeSha256': digest(normalized(candidate)),
                          'expectedHeaderSha256': prior['expectedHeaderSha256'],
                          'patchBlocks': blocks}, indent=2, ensure_ascii=True) + '\n'
    for name in MACROS[1:]:
        match = re.search(r'(?m)^\s*#\s*define\s+' + re.escape(name) + r'\s+"([^"\n]+)"', base)
        if not match or match.group(1) in payload:
            raise ValueError('Private value in patch')
    script = (ROOT / 'diagnostics/config_combined_memory_generator/prepare_combined_memory.ps1').read_text(encoding='utf8')
    script = script.replace("'SmartDose_Pi_ConfigProbeV2.ino'", "'SmartDose_Pi_CombinedMemoryCandidate.ino'")
    script = script.replace("'combined_memory_patch.json'", "'bounded_memory_patch.json'")
    script = re.sub(r'\$payload\.schema -ne 4 -or \$payload\.patchBlocks\.Count -ne \d+',
                    f'$payload.schema -ne 5 -or $payload.patchBlocks.Count -ne {len(blocks)}', script)
    script = script.replace("'SmartDose_Pi_CombinedMemoryCandidate'", "'SmartDose_Pi_BoundedMemoryCandidate'")
    script = script.replace("'SmartDose_Pi_CombinedMemoryCandidate.ino'), $result", "'SmartDose_Pi_BoundedMemoryCandidate.ino'), $result")
    script = script.replace('reviewed v3.4.37 diagnostic baseline', 'reviewed v3.4.37 M1 baseline')
    script = script.replace('new SmartDose_Pi_CombinedMemoryCandidate folder', 'new SmartDose_Pi_BoundedMemoryCandidate folder')
    script = re.sub(r"\$PatchSha256 = '[0-9a-f]{64}'", "$PatchSha256 = '" + digest(payload) + "'", script)
    PACKAGE.mkdir(parents=True, exist_ok=True)
    (PACKAGE / 'bounded_memory_patch.json').write_text(payload, encoding='utf8', newline='\n')
    (PACKAGE / 'prepare_bounded_memory.ps1').write_text(script, encoding='utf8', newline='\n')
    print('Secret-free M2 generator created:', len(blocks), 'reviewable blocks.')


if __name__ == '__main__':
    main()
