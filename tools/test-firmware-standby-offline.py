#!/usr/bin/env python3
"""Run the actual RTC scheduler guard with fake time, queues and actuator."""
from pathlib import Path
import os, re, shutil, subprocess, tempfile

ROOT = Path(__file__).resolve().parents[1]
CANDIDATE = ROOT / 'SmartDose_Pi_Standby'
source = (CANDIDATE / 'SmartDose_Pi_Standby.ino').read_text(encoding='utf-8-sig')
match = re.search(r'\bvoid\s+checkOfflineSchedules\s*\(\s*\)\s*\{', source)
assert match
start = source.index('{',match.start()); depth = 1
for i in range(start+1,len(source)):
    depth += (source[i]=='{') - (source[i]=='}')
    if not depth:
        actual = source[match.start():i+1]
        break
else: raise AssertionError('unclosed RTC scheduler')

harness = r'''
#include "StandbyPolicy.h"
extern "C" void* memset(void*p,int b,__SIZE_TYPE__ n){auto*x=(unsigned char*)p;for(__SIZE_TYPE__ i=0;i<n;i++)x[i]=b;return p;}
extern "C" void* memcpy(void*a,const void*b,__SIZE_TYPE__ n){auto*x=(unsigned char*)a;auto*y=(const unsigned char*)b;for(__SIZE_TYPE__ i=0;i<n;i++)x[i]=y[i];return a;}
int strcmp(const char*a,const char*b){while(*a&&*a==*b){a++;b++;}return (unsigned char)*a-(unsigned char)*b;}
struct String{const char*s;String(const char*x=""):s(x){}const char*c_str()const{return s;}String&operator=(const char*x){s=x;return *this;}};
struct CachedSchedule{uint32_t startUtc;uint32_t medicationHash;int slot;char id[16];};
struct {char patientUid[16];uint32_t syncedUtc;int count;CachedSchedule rows[1];} localScheduleCache;
struct CloudStatus{bool authenticated;bool remotePending;};struct HardwareRequest{int value;};
struct {int count;} localOutbox;
const int LOCAL_OUTBOX_CAPACITY=4, pdTRUE=1;const uint32_t LOCAL_OFFSET_SECONDS=28800UL;
String localPatientUid("patient"),pillNames[11],pillDosages[11],activeCommandId;
bool compartmentConfigured[11],isOperationActive=false,localAutomaticPaused=false,rtcReady=true,localScheduleCacheReady=true;
bool standbyRtcVerified=true;uint32_t standbyRtcAnchorUtc=0,standbyRtcAnchorMs=0;
StandbyRuntime localStandby={};bool standbyBootReconciled=true;
bool standbyActionsAllowed(){return localStandby.known&&standbyBootReconciled&&standbyCanDispense(localStandby.record);}
int cloudStatusQueue=1,hardwareRequestQueue=2;bool cloudAuth=false,remoteHold=false,queued=false;
int xQueuePeek(int q,void*p,int){if(q==1){auto*s=(CloudStatus*)p;s->authenticated=cloudAuth;s->remotePending=remoteHold;return 1;}return queued?1:0;}
uint32_t fakeMs=2000,lastOfflineScheduleTick=0,systemUtc=1800000000UL,rtcUtc=1800000000UL;
uint32_t millis(){return fakeMs;}long time(void*){return systemUtc;}
bool rtcLost=false;struct FakeTime{uint32_t unixtime(){return rtcUtc;}};struct{bool lostPower(){return rtcLost;}FakeTime now(){return {};}}rtc;
void applyWorkflowScheduleCache(){};bool cachedScheduleDue(const CachedSchedule&,uint32_t,uint32_t){return true;}
uint32_t workflowMedicationHash(const char*,const char*){return 7;}
int claims=0,dispenses=0;bool claimLocalSchedule(const char*,uint32_t){claims++;return true;}
bool executeDispenseCycle(int,int,const char*,const char*){dispenses++;return true;}
''' + actual + r'''
void prepare(uint32_t cutoff,uint32_t due){
  standbyMakeRecord(localStandby.record,false,cutoff,"wake-1");localStandby.known=true;standbyBootReconciled=true;
  standbyRtcVerified=true;rtcReady=true;rtcLost=false;cloudAuth=false;remoteHold=false;queued=false;isOperationActive=false;
  localAutomaticPaused=false;localScheduleCacheReady=true;localOutbox.count=0;fakeMs+=2000;lastOfflineScheduleTick=0;claims=dispenses=0;
  localScheduleCache.patientUid[0]='p';localScheduleCache.patientUid[1]='a';localScheduleCache.patientUid[2]='t';localScheduleCache.patientUid[3]='i';localScheduleCache.patientUid[4]='e';localScheduleCache.patientUid[5]='n';localScheduleCache.patientUid[6]='t';localScheduleCache.patientUid[7]=0;
  localScheduleCache.syncedUtc=cutoff;localScheduleCache.count=1;localScheduleCache.rows[0].slot=1;localScheduleCache.rows[0].startUtc=due;localScheduleCache.rows[0].medicationHash=7;localScheduleCache.rows[0].id[0]='x';localScheduleCache.rows[0].id[1]=0;
  compartmentConfigured[1]=true;rtcUtc=systemUtc;standbyRtcAnchorUtc=systemUtc;standbyRtcAnchorMs=fakeMs;
}
extern "C" int run(){
  const uint32_t day=1800057600UL;const uint32_t due=standbyUtcForLocalMinute(day,15*60,LOCAL_OFFSET_SECONDS);
  systemUtc=due+20;
  prepare(due+60,due);checkOfflineSchedules();if(claims||dispenses)return 1;
  prepare(due,due);standbyRtcVerified=false;checkOfflineSchedules();if(claims||dispenses)return 2;
  prepare(due,due);rtcLost=true;checkOfflineSchedules();if(claims||dispenses||standbyRtcVerified)return 3;
  prepare(due,due);rtcUtc=systemUtc+30;checkOfflineSchedules();if(claims||dispenses||standbyRtcVerified)return 4;
  prepare(due,due);standbyMakeRecord(localStandby.record,true,due,"sleep-1");checkOfflineSchedules();if(claims||dispenses)return 5;
  prepare(due,due);cloudAuth=true;checkOfflineSchedules();if(claims||dispenses)return 6;
  prepare(due,due);checkOfflineSchedules();if(claims!=1||dispenses!=1)return 7;
  prepare(due,due);systemUtc+=3600;rtcUtc=systemUtc;checkOfflineSchedules();systemUtc-=3600;
  if(claims||dispenses||standbyRtcVerified)return 8;
  prepare(due,due);fakeMs+=86400000UL;checkOfflineSchedules();
  if(claims||dispenses||standbyRtcVerified)return 9;
  prepare(due,due);localScheduleCache.syncedUtc=due-1;checkOfflineSchedules();
  if(claims||dispenses)return 10;
  prepare(due,due);localScheduleCacheReady=false;checkOfflineSchedules();
  if(claims||dispenses)return 11;
  prepare(due,due);checkOfflineSchedules();if(claims!=1||dispenses!=1)return 12;
  return 0;
}
'''
compiler=next((ROOT/'.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'))
node=shutil.which('node') or next(str(p) for p in (Path(os.environ['LOCALAPPDATA'])/'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe'))
with tempfile.TemporaryDirectory() as tmp:
    cpp=Path(tmp)/'offline.cpp';wasm=Path(tmp)/'offline.wasm';cpp.write_text(harness,encoding='utf-8')
    subprocess.run([str(compiler),'--target=wasm32-unknown-unknown','-nostdlib','-fno-exceptions','-fno-rtti','-fno-stack-protector','-std=c++11','-I',str(CANDIDATE),'-Wl,--no-entry','-Wl,--export=run',str(cpp),'-o',str(wasm)],check=True,timeout=45)
    runner="const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(({instance})=>{const r=instance.exports.run();console.log(r?'Failed offline case '+r:'Standby RTC scheduler passed: 12 cases');process.exit(r);})"
    subprocess.run([node,'-e',runner,str(wasm)],check=True,timeout=15)
