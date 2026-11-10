#!/usr/bin/env python3
"""Run actual RAM-only RTC proof handling without network, flash or hardware."""
from pathlib import Path
import os, re, shutil, subprocess, tempfile

ROOT=Path(__file__).resolve().parents[1]; CANDIDATE=ROOT/'SmartDose_Pi_Standby'
source=(CANDIDATE/'SmartDose_Pi_Standby.ino').read_text(encoding='utf-8-sig')
decl=re.search(r'\bstruct\s+StandbyClockProof\s*\{[^}]*\};',source,re.S)
assert decl, 'missing StandbyClockProof'
match=re.search(r'\bvoid\s+processStandbyClockProof\s*\(\s*\)\s*\{',source)
assert match, 'missing processStandbyClockProof'
start=source.index('{',match.start());depth=1
for i in range(start+1,len(source)):
    depth+=(source[i]=='{')-(source[i]=='}')
    if not depth: actual=source[match.start():i+1];break
else:raise AssertionError('unclosed proof function')

harness=r'''
#include "StandbyPolicy.h"
extern "C" void* memset(void*p,int b,__SIZE_TYPE__ n){auto*x=(unsigned char*)p;for(__SIZE_TYPE__ i=0;i<n;i++)x[i]=b;return p;}
extern "C" void* memcpy(void*a,const void*b,__SIZE_TYPE__ n){auto*x=(unsigned char*)a;auto*y=(const unsigned char*)b;for(__SIZE_TYPE__ i=0;i<n;i++)x[i]=y[i];return a;}
unsigned len(const char*s){unsigned n=0;while(s[n])n++;return n;}
unsigned strlcpy(char*out,const char*in,unsigned cap){unsigned n=len(in);if(cap){unsigned i=0;for(;i<n&&i+1<cap;i++)out[i]=in[i];out[i]=0;}return n;}
''' + decl.group(0) + r'''
using QueueHandle_t=int;const int pdTRUE=1;QueueHandle_t standbyClockProofQueue=1;
StandbyClockProof fakeProof={};bool hasProof=false;
int xQueuePeek(int q,void*p,int){if(q!=1||!hasProof)return 0;memcpy(p,&fakeProof,sizeof(fakeProof));return 1;}
int xQueueReceive(int q,void*p,int){if(!xQueuePeek(q,p,0))return 0;hasProof=false;return 1;}
StandbyRuntime localStandby={};bool standbyBootReconciled=true,standbyRtcVerified=false;
uint32_t standbyRtcAnchorUtc=0,standbyRtcAnchorMs=0;bool rtcReady=true,isOperationActive=false,rtcLost=false;
uint32_t fakeMillis=6000,fakeUtc=1800000003UL,rtcUtc=1800000003UL;
uint32_t millis(){return fakeMillis;}long time(void*){return fakeUtc;}
struct FakeRtcTime{uint32_t unixtime(){return rtcUtc;}};struct{bool lostPower(){return rtcLost;}FakeRtcTime now(){return {};}}rtc;
struct String{const char*s;String(const char*x=""):s(x){}const char*c_str()const{return s;}};String localPatientUid("patient");
int strcmp(const char*a,const char*b){while(*a&&*a==*b){a++;b++;}return (unsigned char)*a-(unsigned char)*b;}
bool standbyActionsAllowed(){return localStandby.known&&standbyBootReconciled&&standbyCanDispense(localStandby.record);}
''' + actual + r'''
void prepare(){
 standbyMakeRecord(localStandby.record,false,1800000060UL,"wake-1");localStandby.known=true;standbyBootReconciled=true;
 fakeProof={};fakeProof.heartbeatStartedAt=1000;fakeProof.heartbeatServerUtc=1800000000UL;strlcpy(fakeProof.requestId,"wake-1",sizeof(fakeProof.requestId));
 strlcpy(fakeProof.patientUid,"patient",sizeof(fakeProof.patientUid));localPatientUid=String("patient");
 hasProof=true;standbyRtcVerified=false;rtcReady=true;rtcLost=false;isOperationActive=false;fakeMillis=6000;fakeUtc=rtcUtc=1800000003UL;
}
extern "C" int run(){
 prepare();processStandbyClockProof();if(!standbyRtcVerified||standbyRtcAnchorUtc!=fakeUtc||localStandby.record.cutoffUtc!=1800000060UL)return 1;
 prepare();fakeMillis=70000;processStandbyClockProof();if(standbyRtcVerified)return 2;
 prepare();standbyMakeRecord(localStandby.record,true,1800000060UL,"wake-1");processStandbyClockProof();if(standbyRtcVerified)return 3;
 prepare();strlcpy(fakeProof.requestId,"old-id",sizeof(fakeProof.requestId));processStandbyClockProof();if(standbyRtcVerified)return 4;
 prepare();rtcLost=true;processStandbyClockProof();if(standbyRtcVerified)return 5;
 prepare();rtcUtc=fakeUtc+30;processStandbyClockProof();if(standbyRtcVerified)return 6;
 prepare();isOperationActive=true;processStandbyClockProof();if(!hasProof||standbyRtcVerified)return 7;
 // A fresh proof after 24h may renew the RAM anchor without touching cutoff.
 prepare();fakeMillis=86410000UL;fakeUtc=rtcUtc=1800086403UL;
 fakeProof.heartbeatStartedAt=fakeMillis-5000;fakeProof.heartbeatServerUtc=1800086400UL;
 processStandbyClockProof();if(!standbyRtcVerified||standbyRtcAnchorUtc!=fakeUtc||localStandby.record.cutoffUtc!=1800000060UL)return 8;
 prepare();fakeUtc+=3600;rtcUtc=fakeUtc;processStandbyClockProof();if(standbyRtcVerified)return 9;
 prepare();localPatientUid=String("new-owner");processStandbyClockProof();if(standbyRtcVerified)return 10;
 return 0;
}
'''
compiler=next((ROOT/'.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'))
node=shutil.which('node') or next(str(p) for p in (Path(os.environ['LOCALAPPDATA'])/'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe'))
with tempfile.TemporaryDirectory() as tmp:
 cpp=Path(tmp)/'proof.cpp';wasm=Path(tmp)/'proof.wasm';cpp.write_text(harness,encoding='utf-8')
 subprocess.run([str(compiler),'--target=wasm32-unknown-unknown','-nostdlib','-fno-exceptions','-fno-rtti','-fno-stack-protector','-std=c++11','-I',str(CANDIDATE),'-Wl,--no-entry','-Wl,--export=run',str(cpp),'-o',str(wasm)],check=True,timeout=45)
 runner="const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(({instance})=>{const r=instance.exports.run();console.log(r?'Failed proof case '+r:'Standby RTC proof passed: 10 cases');process.exit(r);})"
 subprocess.run([node,'-e',runner,str(wasm)],check=True,timeout=15)
