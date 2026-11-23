"""Compose two reviewed isolated candidates; never deploy or alter inputs."""
from pathlib import Path
import shutil
from test_config_probe_static import function_source

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT/'SmartDose_Pi_ConfigProbeV2/SmartDose_Pi_ConfigProbeV2.ino'
BATCH = ROOT/'SmartDose_Pi_MemoryCandidate/SmartDose_Pi_MemoryCandidate.ino'
SCHEDULE = ROOT/'SmartDose_Pi_ScheduleMemoryCandidate/SmartDose_Pi_ScheduleMemoryCandidate.ino'
TARGET = ROOT/'SmartDose_Pi_CombinedMemoryCandidate'


def once(text, old, new):
    if text.count(old) != 1: raise ValueError('Missing or ambiguous source; no output created')
    return text.replace(old,new,1)


def transform(base, batch, schedule):
    old_declaration = '''bool cloudRunQuery(const String& collection, const String& owner, JsonDocument& response,
                   const char* status, bool activeOnly);'''
    new_declaration = '''bool cloudRunQuery(const String& collection, const String& owner, DynamicJsonDocument& response,
                   const char* status, bool activeOnly, size_t deferredCapacity = 0);'''
    result=once(batch,old_declaration,new_declaration)
    for name in ('cloudRunQuery','checkAndExecuteDueSchedules'):
        original=function_source(base,name)
        scheduled=function_source(schedule,name)
        result=once(result,original,scheduled)
    return result


def main():
    result=transform(BASE.read_text(encoding='utf8'),BATCH.read_text(encoding='utf8'),SCHEDULE.read_text(encoding='utf8'))
    if TARGET.exists(): raise SystemExit('Target exists; no files overwritten')
    TARGET.mkdir()
    (TARGET/'.gitignore').write_text('*\n',encoding='utf8')
    (TARGET/'SmartDose_Pi_CombinedMemoryCandidate.ino').write_text(result,encoding='utf8',newline='\n')
    shutil.copyfile(BASE.with_name('SmartDoseGatewaySecrets.h'),TARGET/'SmartDoseGatewaySecrets.h')
    print('Isolated private combined candidate created; no deployment performed.')


if __name__=='__main__': main()
