"""Create a secret-free generator that derives a byte counter from reviewed M2."""
from pathlib import Path
import difflib
import json
import re
from build_config_probe_v2_package import normalized, digest, MACROS

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'SmartDose_Pi_BoundedMemoryCandidate/SmartDose_Pi_BoundedMemoryCandidate.ino'
NEW = ROOT / 'SmartDose_Pi_ByteCountProbe/SmartDose_Pi_ByteCountProbe.ino'
PACKAGE = ROOT / 'diagnostics/config_bytecount_generator'

def main():
    base, probe = BASE.read_text(encoding='utf8'), NEW.read_text(encoding='utf8')
    old, new = base.splitlines(keepends=True), probe.splitlines(keepends=True)
    blocks=[]
    for group in difflib.SequenceMatcher(a=old,b=new,autojunk=False).get_grouped_opcodes(n=3):
        before=''.join(old[group[0][1]:group[-1][2]])
        after=''.join(new[group[0][3]:group[-1][4]])
        if not before or base.count(before)!=1: raise ValueError('Ambiguous patch')
        blocks.append({'before':before,'after':after})
    result=base
    for block in blocks:
        if result.count(block['before'])!=1: raise ValueError('Patch verification failed')
        result=result.replace(block['before'],block['after'],1)
    if result!=probe: raise ValueError('Patch differs')
    previous=json.loads((ROOT/'diagnostics/config_bounded_memory_generator/bounded_memory_patch.json').read_text(encoding='utf8'))
    payload=json.dumps({'schema':6,'expectedBaseSha256':digest(normalized(base)),
        'expectedProbeSha256':digest(normalized(probe)),'expectedHeaderSha256':previous['expectedHeaderSha256'],
        'patchBlocks':blocks},indent=2,ensure_ascii=True)+'\n'
    for name in MACROS[1:]:
        match=re.search(r'(?m)^\s*#\s*define\s+'+re.escape(name)+r'\s+"([^"\n]+)"',base)
        if not match or match.group(1) in payload: raise ValueError('Private value in patch')
    script=(ROOT/'diagnostics/config_bounded_memory_generator/prepare_bounded_memory.ps1').read_text(encoding='utf8')
    script=script.replace("'SmartDose_Pi_CombinedMemoryCandidate.ino'", "'SmartDose_Pi_BoundedMemoryCandidate.ino'")
    script=script.replace("'bounded_memory_patch.json'", "'bytecount_patch.json'")
    script=re.sub(r'\$payload\.schema -ne 5 -or \$payload\.patchBlocks\.Count -ne \d+',
                  f'$payload.schema -ne 6 -or $payload.patchBlocks.Count -ne {len(blocks)}',script)
    script=script.replace("'SmartDose_Pi_BoundedMemoryCandidate'", "'SmartDose_Pi_ByteCountProbe'")
    script=script.replace("'SmartDose_Pi_BoundedMemoryCandidate.ino'), $result", "'SmartDose_Pi_ByteCountProbe.ino'), $result")
    script=script.replace('reviewed v3.4.37 M1 baseline','reviewed v3.4.37 M2 baseline')
    script=script.replace('new SmartDose_Pi_BoundedMemoryCandidate folder','new SmartDose_Pi_ByteCountProbe folder')
    script=re.sub(r"\$PatchSha256 = '[0-9a-f]{64}'", "$PatchSha256 = '"+digest(payload)+"'",script)
    PACKAGE.mkdir(parents=True,exist_ok=True)
    (PACKAGE/'bytecount_patch.json').write_text(payload,encoding='utf8',newline='\n')
    (PACKAGE/'prepare_bytecount.ps1').write_text(script,encoding='utf8',newline='\n')
    print('Secret-free diagnostic generator created:',len(blocks),'blocks.')

if __name__=='__main__': main()
