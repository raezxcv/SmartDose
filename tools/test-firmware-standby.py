#!/usr/bin/env python3
"""Exercise standby safety policy without a device, network, or real secrets."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
HEADER = ROOT / 'SmartDose_Pi_Standby' / 'StandbyPolicy.h'
SKETCH = ROOT / 'SmartDose_Pi_Standby' / 'SmartDose_Pi_Standby.ino'

def sketch_function(source, name):
    import re
    match = re.search(r'\b' + re.escape(name) + r'\s*\([^;]*?\)\s*\{', source, re.S)
    assert match, f'missing firmware function {name}'
    start = source.index('{', match.start())
    depth = 1
    for i in range(start + 1, len(source)):
        depth += (source[i] == '{') - (source[i] == '}')
        if depth == 0:
            return source[start:i + 1]
    raise AssertionError(f'unclosed firmware function {name}')

def main():
    assert HEADER.is_file(), 'standby policy is missing'
    compiler = next((ROOT / '.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'))
    node = shutil.which('node') or next(str(p) for p in
        (Path(os.environ['LOCALAPPDATA']) / 'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe'))
    harness = r'''
#include "StandbyPolicy.h"
extern "C" void* memset(void* p, int b, __SIZE_TYPE__ n) { auto* x=(unsigned char*)p; for (__SIZE_TYPE__ i=0;i<n;i++) x[i]=b; return p; }
extern "C" void* memcpy(void* a, const void* b, __SIZE_TYPE__ n) { auto* x=(unsigned char*)a; auto* y=(const unsigned char*)b; for (__SIZE_TYPE__ i=0;i<n;i++) x[i]=y[i]; return a; }
struct FakeStore {
  StandbyRecord saved = {}; int failure=0, writes=0;
  __SIZE_TYPE__ putBytes(const char*,const void* p,__SIZE_TYPE__ n) { writes++; if(failure==1)return 0; memcpy(&saved,p,n); return n; }
  __SIZE_TYPE__ getBytesLength(const char*) { return failure==2 ? 0 : sizeof(saved); }
  __SIZE_TYPE__ getBytes(const char*,void* p,__SIZE_TYPE__ n) { if(failure==3)return 0; memcpy(p,&saved,n); if(failure==4)((StandbyRecord*)p)->cutoffUtc++; return n; }
};
extern "C" int run() {
  StandbyRecord r = {};
  if (standbyRecordValid(r)) return 1;
  if (standbyCanDispense(r)) return 2;
  if (standbyCanSchedule(r, 1800000000UL)) return 3;
  if (standbyWakeCutoff(100UL) != 0) return 4;
  const uint32_t now=1800000010UL, cutoff=standbyWakeCutoff(now);
  if (cutoff <= now || cutoff % 60UL) return 5;
  if (!standbyMakeRecord(r, true, 0, "sleep-1") || !standbyRecordValid(r)) return 6;
  if (standbyCanDispense(r) || standbyCanSchedule(r, cutoff + 60)) return 7;
  StandbyRecord saved=r; // simulated power loss/reboot preserves sleep record
  if (!standbyRecordValid(saved) || standbyCanDispense(saved)) return 8;
  if (!standbyMakeRecord(r, false, cutoff, "wake-2") || !standbyRecordValid(r)) return 9;
  if (!standbyCanDispense(r)) return 10;
  if (standbyCanSchedule(r, cutoff - 60) || standbyCanSchedule(r, cutoff - 1)) return 11;
  if (!standbyCanSchedule(r, cutoff) || !standbyCanSchedule(r, cutoff + 60)) return 12;
  saved=r; // after reboot cutoff must still prevent catch-up
  if (!standbyRecordValid(saved) || standbyCanSchedule(saved, cutoff-60)) return 13;
  saved.cutoffUtc++; if (standbyRecordValid(saved) || standbyCanDispense(saved)) return 14;
  if (standbyMakeRecord(r, false, cutoff, "")) return 15;
  if (standbyMakeRecord(r, true, 0, "bad/name")) return 16;
  if (standbyWakeCutoff(0xffffffffUL)) return 17;
  if (standbyMakeRecord(r, false, 0, "wake")) return 18;
  // Every boot starts without cloud reconciliation, even with a valid record.
  if (!standbyMakeRecord(r, false, cutoff, "wake-3")) return 19;
  if (standbyBootCanSchedule(false, r, cutoff + 60)) return 20;
  if (!standbyBootCanSchedule(true, r, cutoff + 60)) return 21;
  if (standbyBootCanSchedule(true, r, cutoff - 60)) return 22;
  if (standbyBootCanManual(false, false, r)) return 23;
  if (!standbyBootCanManual(false, true, r)) return 24;
  if (!standbyMakeRecord(r, true, cutoff, "sleep-4")) return 25;
  if (standbyBootCanManual(false, true, r) || standbyBootCanManual(true, true, r)) return 26;
  if (standbyBootCanSchedule(true, r, cutoff + 60)) return 27;
  StandbyRuntime state = {}; FakeStore store;
  if (!standbyCommit(store, state, r) || !state.known || !state.record.active) return 28;
  StandbyRecord next={}; if (!standbyMakeRecord(next,false,cutoff,"wake-5")) return 29;
  for (int fail=1;fail<=4;fail++) {
    state.known=true; state.record=r; store.failure=fail;
    if (standbyCommit(store,state,next) || state.known || standbyBootCanSchedule(state.known,state.record,cutoff+60)) return 29+fail;
  }
  store.failure=0; if (!standbyCommit(store,state,next) || !state.known || !standbyBootCanSchedule(true,state.record,cutoff+60)) return 34;
  next.checksum++; int before=store.writes; if (standbyCommit(store,state,next) || store.writes!=before) return 35;
  const uint32_t server=1800000000UL;
  uint32_t bounded=standbyVerifiedWakeCutoff(server,server+3,5000);
  if (bounded < server+7 || bounded % 60) return 36;
  if (standbyVerifiedWakeCutoff(server,server+50,5000)) return 37;
  if (standbyVerifiedWakeCutoff(server,server-10,5000)) return 38;
  if (standbyVerifiedWakeCutoff(server,server+3,45001)) return 39;
  if (standbyVerifiedWakeCutoff(0xffffffffUL,0xffffffffUL,1000)) return 40;
  // Translate a local RTC day/minute into the same UTC cutoff used by cloud.
  const uint32_t offset=28800UL, localDay=1800057600UL; // exact local midnight
  if (localDay % 86400UL) return 41;
  const uint32_t utcDue=standbyUtcForLocalMinute(localDay, 15*60, offset);
  if (!utcDue || utcDue != localDay+15*3600UL-offset) return 42;
  if (standbyUtcForLocalMinute(localDay,1440,offset) || standbyUtcForLocalMinute(1,0,offset)) return 43;
  if (standbyUtcForCachedMinute(utcDue, utcDue, offset) != utcDue) return 44;
  if (!standbyMakeRecord(r,false,utcDue+60,"wake-6")) return 45;
  if (standbyBootCanSchedule(true,r,utcDue) || !standbyBootCanSchedule(true,r,utcDue+60)) return 46;
  if (standbyCanScheduleSnapshot(false,false,utcDue,utcDue+60)) return 47;
  if (standbyCanScheduleSnapshot(true,true,utcDue,utcDue+60)) return 48;
  if (standbyCanScheduleSnapshot(true,false,utcDue+60,utcDue)) return 49;
  if (!standbyCanScheduleSnapshot(true,false,utcDue,utcDue)) return 50;
  if (!standbyRtcTimesAgree(true,server,server+3)) return 51;
  if (standbyRtcTimesAgree(false,server,server) || standbyRtcTimesAgree(true,server,server+4)) return 52;
  if (standbyRtcTimesAgree(true,server+4,server) || standbyRtcTimesAgree(true,0,server)) return 53;
  if (!standbyAnchoredClocksAgree(true,server,1000,server+10,server+10,11000)) return 54;
  if (standbyAnchoredClocksAgree(false,server,1000,server+10,server+10,11000)) return 55;
  if (standbyAnchoredClocksAgree(true,server,1000,server+3610,server+3610,11000)) return 56;
  if (standbyAnchoredClocksAgree(true,server,1000,server+10,server+14,11000)) return 57;
  if (standbyAnchoredClocksAgree(true,server,1000,server+86400,server+86400,86401000)) return 58;
  if (!standbyAnchoredClocksAgree(true,server,0xfffff000UL,server+5,server+5,904UL)) return 59;
  if (!standbyClockProofAllowed(true,false,"wake-6","wake-6",server,server+3,5000)) return 60;
  if (standbyClockProofAllowed(false,false,"wake-6","wake-6",server,server+3,5000)) return 61;
  if (standbyClockProofAllowed(true,true,"wake-6","wake-6",server,server+3,5000)) return 62;
  if (standbyClockProofAllowed(true,false,"wake-6","wake-7",server,server+3,5000)) return 63;
  if (standbyClockProofAllowed(true,false,"wake-6","wake-6",server,server+3,45001)) return 64;
  return 0;
}
'''
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / 'policy.cpp'
        wasm = Path(tmp) / 'policy.wasm'
        source.write_text(harness, encoding='utf-8')
        subprocess.run([str(compiler), '--target=wasm32-unknown-unknown', '-nostdlib',
            '-fno-exceptions', '-fno-rtti', '-fno-stack-protector', '-std=c++11',
            '-I', str(HEADER.parent), '-Wl,--no-entry', '-Wl,--export=run',
            str(source), '-o', str(wasm)], check=True, timeout=45)
        runner = "const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(({instance})=>{const r=instance.exports.run();console.log(r?'Failed standby policy case '+r:'Standby safety policy passed: 64 cases');process.exit(r);})"
        subprocess.run([node, '-e', runner, str(wasm)], check=True, timeout=15)
    source = SKETCH.read_text(encoding='utf-8-sig')
    physical = sketch_function(source, 'handleButtons')
    assert physical.index('triggerEmergencySOS()') < physical.index('standbyActionsAllowed()'), 'SOS must precede standby gate'
    for name in ('executeDispenseCycle', 'executeRefillCycle', 'checkOfflineSchedules',
                 'processHardwareRequest', 'checkAndExecuteDueSchedules'):
        assert 'standby' in sketch_function(source, name).lower(), f'{name} lacks standby protection'
    offline = sketch_function(source, 'checkOfflineSchedules')
    assert 'standbyCanSchedule' in offline and offline.index('standbyCanSchedule') < offline.index('claimLocalSchedule'), 'offline dose cutoff must precede claim'
    assert 'standbyRtcVerified' in offline and 'rtc.lostPower()' in offline and 'standbyAnchoredClocksAgree' in offline, 'offline RTC must remain anchored after wake'
    assert offline.index('standbyAnchoredClocksAgree') < offline.index('claimLocalSchedule'), 'RTC drift must block before journal claim'
    online = sketch_function(source, 'checkAndExecuteDueSchedules')
    assert 'standbyCanSchedule' in online and online.index('standbyCanSchedule') < online.index('rtdbPut(dedupPath'), 'online dose cutoff must precede claim'
    hw = sketch_function(source, 'processHardwareRequest')
    assert 'standbyCanSchedule' in hw and hw.index('standbyCanSchedule') < hw.index('executeDispenseCycle'), 'queued scheduled request needs a final cutoff check'
    heartbeat = sketch_function(source, 'pushHeartbeat')
    for field in ('standbyEspCapable', 'standbyEspStateKnown', 'standbyEspActive', 'standbyEspRequestId', 'standbyEspLastSeen'):
        assert field in heartbeat, f'missing {field}'
    assert 'standbyBootReconciled = false' in source, 'boot must start unreconciled'
    print('Firmware standby safety gates checked')

if __name__ == '__main__':
    main()
