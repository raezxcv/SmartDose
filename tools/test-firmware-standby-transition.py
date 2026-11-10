#!/usr/bin/env python3
"""Run the actual main-core standby transition with fake queues and NVS."""
from pathlib import Path
import os
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CANDIDATE = ROOT / 'SmartDose_Pi_Standby'
source = (CANDIDATE / 'SmartDose_Pi_Standby.ino').read_text(encoding='utf-8-sig')

def declaration(name):
    match = re.search(r'\bstruct\s+' + name + r'\s*\{[^}]*\};', source, re.S)
    assert match, 'missing ' + name
    return match.group(0) + '\n'

def function(name):
    match = re.search(r'\bvoid\s+' + name + r'\s*\(\s*\)\s*\{', source)
    assert match, 'missing ' + name
    start = source.index('{', match.start()); depth = 1
    for i in range(start + 1, len(source)):
        depth += (source[i] == '{') - (source[i] == '}')
        if depth == 0: return source[match.start():i + 1] + '\n'
    raise AssertionError('unclosed ' + name)

harness = r'''
#include "StandbyPolicy.h"
extern "C" void* memset(void* p,int b,__SIZE_TYPE__ n){auto*x=(unsigned char*)p;for(__SIZE_TYPE__ i=0;i<n;i++)x[i]=b;return p;}
extern "C" void* memcpy(void*a,const void*b,__SIZE_TYPE__ n){auto*x=(unsigned char*)a;auto*y=(const unsigned char*)b;for(__SIZE_TYPE__ i=0;i<n;i++)x[i]=y[i];return a;}
unsigned len(const char*s){unsigned n=0;while(s[n])n++;return n;}
unsigned strlcpy(char*out,const char*in,unsigned cap){unsigned n=len(in);if(cap){unsigned i=0;for(;i<n&&i+1<cap;i++)out[i]=in[i];out[i]=0;}return n;}
bool same(const char*a,const char*b){while(*a&&*a==*b){a++;b++;}return *a==*b;}
struct String{const char*s;String(const char*x=""):s(x){}unsigned length()const{return len(s);}};
bool operator==(const String&a,const String&b){return same(a.s,b.s);}
''' + declaration('StandbyRequest') + declaration('StandbyResult') + r'''
extern uint32_t fakeMillis,fakeUtc;
struct FakeStore {
  StandbyRecord saved={}; bool fail=false;
  uint32_t writeDelay=0,clockJump=0;
  __SIZE_TYPE__ putBytes(const char*,const void*p,__SIZE_TYPE__ n){if(fail)return 0;memcpy(&saved,p,n);fakeMillis+=writeDelay;fakeUtc+=writeDelay/1000+clockJump;return n;}
  __SIZE_TYPE__ getBytesLength(const char*){return sizeof(saved);}
  __SIZE_TYPE__ getBytes(const char*,void*p,__SIZE_TYPE__ n){memcpy(p,&saved,n);return n;}
} localPreferences;
using QueueHandle_t=int;const int pdTRUE=1;
QueueHandle_t standbyRequestQueue=1,standbyResultQueue=2,hardwareRequestQueue=3;
QueueHandle_t scheduleCacheQueue=4;bool localScheduleCacheReady=true,cacheQueued=true,failQueueReset=false;uint32_t resetDelay=0;
StandbyRequest fakeRequest={};StandbyResult fakeResult={};bool hasRequest=false,hasResult=false;int queuedHardware=0;
int xQueuePeek(int q,void*p,int){if(q!=1||!hasRequest)return 0;memcpy(p,&fakeRequest,sizeof(fakeRequest));return 1;}
int xQueueReceive(int q,void*p,int){if(!xQueuePeek(q,p,0))return 0;hasRequest=false;return 1;}
int xQueueOverwrite(int q,const void*p){if(q!=2)return 0;memcpy(&fakeResult,p,sizeof(fakeResult));hasResult=true;return 1;}
int xQueueReset(int q){if(q!=4||failQueueReset)return 0;cacheQueued=false;fakeMillis+=resetDelay;fakeUtc+=resetDelay/1000;return 1;}
int uxQueueMessagesWaiting(int){return queuedHardware;}
bool preferencesReady=true,isOperationActive=false,localSmsInFlight=false,localSosPending=false,localEventInFlight=false;
struct {int count;} localOutbox;unsigned dirtyStockMask=0;
bool carouselHomed=false,localAutomaticPaused=true,standbyBootReconciled=true;
String localPatientUid("patient");StandbyRuntime localStandby={};
uint32_t fakeMillis=6000,fakeUtc=1800000003UL;uint32_t millis(){return fakeMillis;}long time(void*){return fakeUtc;}
bool rtcReady=true, standbyRtcVerified=false, rtcLost=false; uint32_t rtcUtc=1800000003UL;
uint32_t standbyRtcAnchorUtc=0,standbyRtcAnchorMs=0;
struct FakeRtcTime { uint32_t unixtime(){return rtcUtc;} };
struct { bool lostPower(){return rtcLost;} FakeRtcTime now(){return {};} } rtc;
int movementCount=0;bool homeCarousel(){movementCount++;return true;}
void showLocalNotice(const char*,const char*,uint32_t=1200){}
void publishLocalSnapshot(){}
struct {void println(const char*){}} Serial;
''' + function('processStandbyRequest') + r'''
void setupRequest(){
  fakeRequest={};fakeRequest.active=false;fakeRequest.heartbeatStartedAt=1000;fakeRequest.heartbeatServerUtc=1800000000UL;
  strlcpy(fakeRequest.requestId,"wake-1",sizeof(fakeRequest.requestId));
  strlcpy(fakeRequest.patientUid,"patient",sizeof(fakeRequest.patientUid));
  standbyMakeRecord(localStandby.record,true,0,"sleep-1");localStandby.known=true;
  hasRequest=true;hasResult=false;movementCount=0;carouselHomed=false;localAutomaticPaused=true;
  localPreferences.fail=false;localPreferences.writeDelay=0;localPreferences.clockJump=0;fakeMillis=6000;fakeUtc=1800000003UL;
  rtcReady=true;rtcLost=false;rtcUtc=1800000003UL;standbyRtcVerified=false;
  localScheduleCacheReady=true;cacheQueued=true;failQueueReset=false;resetDelay=0;
}
extern "C" int run(){
  setupRequest();processStandbyRequest();
  if(!hasResult || !fakeResult.ok || movementCount || !localAutomaticPaused || !localStandby.known || localStandby.record.active || !standbyRtcVerified || localScheduleCacheReady || cacheQueued) return 1;
  setupRequest();fakeUtc=0;processStandbyRequest();
  if(!hasResult || fakeResult.ok || movementCount || !localAutomaticPaused || !localStandby.record.active) return 2;
  setupRequest();localPreferences.fail=true;processStandbyRequest();
  if(!hasResult || fakeResult.ok || movementCount || !localAutomaticPaused || localStandby.known || standbyBootReconciled || !cacheQueued) return 3;
  setupRequest();isOperationActive=true;processStandbyRequest();isOperationActive=false;
  if(hasResult || !hasRequest || movementCount || !localStandby.record.active) return 4;
  setupRequest();queuedHardware=1;processStandbyRequest();queuedHardware=0;
  if(hasResult || !hasRequest || movementCount || !localStandby.record.active) return 5;
  setupRequest();fakeRequest.active=true;localOutbox.count=1;processStandbyRequest();localOutbox.count=0;
  if(hasResult || !hasRequest || movementCount || !localStandby.record.active) return 6;
  // A pending event does not prevent a non-actuating wake; the event remains.
  setupRequest();localOutbox.count=1;processStandbyRequest();
  if(!hasResult || !fakeResult.ok || localOutbox.count!=1 || movementCount || !localAutomaticPaused) return 7;
  localOutbox.count=0;
  setupRequest();standbyMakeRecord(localStandby.record,false,1800000060UL,"awake-0");
  fakeRequest.active=true;processStandbyRequest();
  if(!hasResult || !fakeResult.ok || !localStandby.record.active || !localAutomaticPaused || movementCount) return 8;
  setupRequest();fakeRequest.active=true;localSmsInFlight=true;processStandbyRequest();localSmsInFlight=false;
  if(hasResult || !hasRequest || movementCount) return 9;
  setupRequest();fakeMillis=70000;processStandbyRequest();fakeMillis=6000;
  if(!hasResult || fakeResult.ok || movementCount || !localAutomaticPaused) return 10;
  setupRequest();localStandby={};standbyBootReconciled=false;processStandbyRequest();
  if(!hasResult || !fakeResult.ok || !localStandby.known || !standbyBootReconciled || movementCount || !localAutomaticPaused) return 11;
  setupRequest();rtcLost=true;processStandbyRequest();
  if(!hasResult || !fakeResult.ok || standbyRtcVerified || movementCount) return 12;
  setupRequest();rtcUtc=fakeUtc+30;processStandbyRequest();
  if(!hasResult || !fakeResult.ok || standbyRtcVerified || movementCount) return 13;
  // Persistence crossing the wake-minute boundary must leave state unknown.
  setupRequest();fakeUtc=1800000055UL;rtcUtc=fakeUtc;fakeRequest.heartbeatServerUtc=1800000052UL;
  localPreferences.writeDelay=10000;processStandbyRequest();
  if(!hasResult || fakeResult.ok || localStandby.known || standbyBootReconciled || movementCount || !localAutomaticPaused) return 14;
  // A system clock jump while committing must likewise fail closed.
  setupRequest();localPreferences.clockJump=3600;processStandbyRequest();
  if(!hasResult || fakeResult.ok || localStandby.known || standbyBootReconciled || movementCount || !localAutomaticPaused) return 15;
  setupRequest();fakeUtc=1800000055UL;rtcUtc=fakeUtc;fakeRequest.heartbeatServerUtc=1800000052UL;
  resetDelay=10000;processStandbyRequest();
  if(!hasResult || fakeResult.ok || localStandby.known || standbyBootReconciled || movementCount) return 16;
  setupRequest();failQueueReset=true;processStandbyRequest();
  if(!hasResult || fakeResult.ok || localStandby.known || standbyBootReconciled || localScheduleCacheReady || movementCount) return 17;
  return 0;
}
'''

compiler=next((ROOT/'.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'))
node=shutil.which('node') or next(str(p) for p in (Path(os.environ['LOCALAPPDATA'])/'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe'))
with tempfile.TemporaryDirectory() as tmp:
    cpp=Path(tmp)/'transition.cpp';wasm=Path(tmp)/'transition.wasm';cpp.write_text(harness,encoding='utf-8')
    subprocess.run([str(compiler),'--target=wasm32-unknown-unknown','-nostdlib','-fno-exceptions','-fno-rtti','-fno-stack-protector','-std=c++11','-I',str(CANDIDATE),'-Wl,--no-entry','-Wl,--export=run',str(cpp),'-o',str(wasm)],check=True,timeout=45)
    runner="const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(({instance})=>{const r=instance.exports.run();console.log(r?'Failed transition case '+r:'Standby main transition passed: 17 cases');process.exit(r);})"
    subprocess.run([node,'-e',runner,str(wasm)],check=True,timeout=15)
