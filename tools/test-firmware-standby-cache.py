#!/usr/bin/env python3
"""Run actual standby schedule-cache application with fake queue and NVS."""
from pathlib import Path
import os,re,shutil,subprocess,tempfile
ROOT=Path(__file__).resolve().parents[1]; CANDIDATE=ROOT/'SmartDose_Pi_Standby'
source=(CANDIDATE/'SmartDose_Pi_Standby.ino').read_text(encoding='utf-8-sig')
def decl(name):
 m=re.search(r'\bstruct\s+'+name+r'\s*\{[^}]*\};',source,re.S);assert m,name;return m.group(0)+'\n'
def function(name):
 m=re.search(r'\bvoid\s+'+name+r'\s*\(\s*\)\s*\{',source);assert m,name
 start=source.index('{',m.start());depth=1
 for i in range(start+1,len(source)):
  depth+=(source[i]=='{')-(source[i]=='}')
  if not depth:return source[m.start():i+1]+'\n'
 raise AssertionError(name)
harness=r'''
#include "StandbyPolicy.h"
#include <stddef.h>
extern "C" void* memset(void*p,int b,__SIZE_TYPE__ n){auto*x=(unsigned char*)p;for(__SIZE_TYPE__ i=0;i<n;i++)x[i]=b;return p;}
extern "C" void* memcpy(void*a,const void*b,__SIZE_TYPE__ n){auto*x=(unsigned char*)a;auto*y=(const unsigned char*)b;for(__SIZE_TYPE__ i=0;i<n;i++)x[i]=y[i];return a;}
unsigned strlen(const char*s){unsigned n=0;while(s[n])n++;return n;}
int strcmp(const char*a,const char*b){while(*a&&*a==*b){a++;b++;}return (unsigned char)*a-(unsigned char)*b;}
unsigned strlcpy(char*out,const char*in,unsigned cap){unsigned n=strlen(in);if(cap){unsigned i=0;for(;i<n&&i+1<cap;i++)out[i]=in[i];out[i]=0;}return n;}
extern "C" int snprintf(char*out,__SIZE_TYPE__ cap,const char*,int n){if(cap){out[0]='k';if(cap>1)out[1]=char('0'+n);if(cap>2)out[2]=0;}return 2;}
struct String{const char*s;String(const char*x=""):s(x){}const char*c_str()const{return s;}};
const uint8_t OFFLINE_SCHEDULE_LIMIT=50;
''' + decl('CachedSchedule') + decl('ScheduleCacheUpdate') + r'''
struct FakePreferences{int writes=0,failAt=0;bool fail=false,diskValid=true;int putBool(const char*,bool v){writes++;if(fail||writes==failAt)return 0;diskValid=v;return 1;}__SIZE_TYPE__ putBytes(const char*,const void*,__SIZE_TYPE__ n){writes++;return fail||writes==failAt?0:n;}}localPreferences;
bool preferencesReady=true,localScheduleCacheReady=false;StandbyRuntime localStandby={};bool standbyBootReconciled=true;
bool standbyActionsAllowed(){return localStandby.known&&standbyBootReconciled&&standbyCanDispense(localStandby.record);}
ScheduleCacheUpdate localScheduleCache={},incomingScheduleCache={},queued={};
int scheduleCacheQueue=1;const int pdTRUE=1;bool hasQueued=false;
int xQueueReceive(int,void*p,int){if(!hasQueued)return 0;memcpy(p,&queued,sizeof(queued));hasQueued=false;return 1;}
String localPatientUid("patient"),DEVICE_ID("device"),pillNames[11],pillDosages[11];bool compartmentConfigured[11];
bool boundedLocalEventString(const char*s,unsigned n){for(unsigned i=0;i<n;i++)if(!s[i])return true;return false;}
uint32_t workflowMedicationHash(const char*,const char*){return 7;}
''' + function('applyWorkflowScheduleCache') + r'''
void prepare(){
 standbyMakeRecord(localStandby.record,false,1800000060UL,"wake-1");localStandby.known=true;standbyBootReconciled=true;
 queued={};queued.complete=true;queued.count=1;queued.syncedUtc=1800000060UL;
 strlcpy(queued.patientUid,"patient",sizeof(queued.patientUid));strlcpy(queued.deviceId,"device",sizeof(queued.deviceId));
 queued.rows[0].slot=1;queued.rows[0].frequency=1;queued.rows[0].startUtc=1800000000UL;queued.rows[0].medicationHash=7;strlcpy(queued.rows[0].id,"id",sizeof(queued.rows[0].id));
 compartmentConfigured[1]=true;localScheduleCacheReady=false;preferencesReady=true;localPreferences.writes=0;localPreferences.failAt=0;localPreferences.fail=false;localPreferences.diskValid=true;hasQueued=true;
}
extern "C" int run(){
 prepare();queued.syncedUtc=1800000059UL;applyWorkflowScheduleCache();if(localPreferences.writes||localScheduleCacheReady)return 1;
 prepare();queued.complete=false;applyWorkflowScheduleCache();if(localPreferences.writes||localScheduleCacheReady)return 2;
 prepare();queued.rows[0].medicationHash=8;applyWorkflowScheduleCache();if(localPreferences.writes||localScheduleCacheReady)return 3;
 prepare();strlcpy(queued.patientUid,"other",sizeof(queued.patientUid));applyWorkflowScheduleCache();if(localPreferences.writes||localScheduleCacheReady)return 4;
 prepare();localPreferences.fail=true;applyWorkflowScheduleCache();if(localScheduleCacheReady)return 5;
 prepare();applyWorkflowScheduleCache();if(!localScheduleCacheReady||localScheduleCache.syncedUtc!=1800000060UL||localPreferences.writes!=4||!localPreferences.diskValid)return 6;
 prepare();localPreferences.failAt=2;applyWorkflowScheduleCache();if(localScheduleCacheReady||localPreferences.diskValid)return 7;
 prepare();queued.count=2;queued.rows[1]=queued.rows[0];queued.rows[1].medicationHash=8;applyWorkflowScheduleCache();if(localPreferences.writes||localScheduleCacheReady||!localPreferences.diskValid)return 8;
 return 0;
}
'''
compiler=next((ROOT/'.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'))
node=shutil.which('node') or next(str(p) for p in (Path(os.environ['LOCALAPPDATA'])/'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe'))
with tempfile.TemporaryDirectory() as tmp:
 cpp=Path(tmp)/'cache.cpp';wasm=Path(tmp)/'cache.wasm';cpp.write_text(harness,encoding='utf-8')
 subprocess.run([str(compiler),'--target=wasm32-unknown-unknown','-nostdlib','-fno-exceptions','-fno-rtti','-fno-stack-protector','-std=c++11','-I',str(CANDIDATE),'-Wl,--no-entry','-Wl,--export=run',str(cpp),'-o',str(wasm)],check=True,timeout=45)
 runner="const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(({instance})=>{const r=instance.exports.run();console.log(r?'Failed cache case '+r:'Standby schedule cache passed: 8 cases');process.exit(r);})"
 subprocess.run([node,'-e',runner,str(wasm)],check=True,timeout=15)
