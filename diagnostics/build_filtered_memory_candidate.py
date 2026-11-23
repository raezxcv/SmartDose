"""Create an isolated working sketch; never edit the installed baseline."""
from pathlib import Path
import shutil

root = Path(__file__).resolve().parents[1]
source = root / 'SmartDose_Pi_CombinedMemoryCandidate'
target = root / 'SmartDose_Pi_FilteredMemoryCandidate'
if target.exists():
    raise SystemExit('Target already exists; no files changed')
target.mkdir()
(target / '.gitignore').write_text('*\n', encoding='utf8')
shutil.copyfile(source / 'SmartDose_Pi_CombinedMemoryCandidate.ino',
                target / 'SmartDose_Pi_FilteredMemoryCandidate.ino')
shutil.copyfile(source / 'SmartDoseGatewaySecrets.h', target / 'SmartDoseGatewaySecrets.h')
print('Isolated working sketch copied; not deployed.')
