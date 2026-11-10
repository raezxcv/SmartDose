#!/usr/bin/env python3
"""Run actual standby cloud reconciliation against deterministic fake reads."""
from pathlib import Path
import os,re,shutil,subprocess,tempfile
ROOT=Path(__file__).resolve().parents[1]; CANDIDATE=ROOT/'SmartDose_Pi_Standby'
source=(CANDIDATE/'SmartDose_Pi_Standby.ino').read_text(encoding='utf-8-sig')
def declaration(name):
 m=re.search(r'\bstruct\s+'+name+r'\s*\{[^}]*\};',source,re.S);assert m,name;return m.group(0)+'\n'
def function(name):
 m=re.search(r'\bbool\s+'+name+r'\s*\(\s*\)\s*\{',source);assert m,name
 start=source.index('{',m.start());depth=1
 for i in range(start+1,len(source)):
  depth+=(source[i]=='{')-(source[i]=='}')
  if not depth:return source[m.start():i+1]+'\n'
 raise AssertionError(name)
harness=r'''
#include "StandbyPolicy.h"
extern "C" void* memset(void*p,int b,__SIZE_TYPE__ n){auto*x=(unsigned char*)p;for(__SIZE_TYPE__ i=0;i<n;i++)x[i]=b;return p;}
extern "C" void* memcpy(void*a,const void*b,__SIZE_TYPE__ n){auto*x=(unsigned char*)a;auto*y=(const unsigned char*)b;for(__SIZE_TYPE__ i=0;i<n;i++)x[i]=y[i];return a;}
unsigned len(const char*s){unsigned n=0;while(s[n])n++;return n;}
int strcmp(const char*a,const char*b){while(*a&&*a==*b){a++;b++;}return (unsigned char)*a-(unsigned char)*b;}
unsigned strlcpy(char*out,const char*in,unsigned cap){unsigned n=len(in);if(cap){unsigned i=0;for(;i<n&&i+1<cap;i++)out[i]=in[i];out[i]=0;}return n;}
struct String{const char*s;String(const char*x=""):s(x){}const char*c_str()const{return s;}unsigned length()const{return len(s);}};
bool operator==(const String&a,const String&b){return strcmp(a.s,b.s)==0;}bool operator!=(const String&a,const String&b){return !(a==b);}
String operator+(const char*a,const String&){return String(a);}String operator+(const String&a,const char*){return a;}
const String DEVICE_ID("device");
struct Fields{bool valid=true,desired=false;const char*id="req-1";const char*owner="patient";const char*stamp="valid";};
Fields docFirst,docSecond;
struct Obj;
struct Node{
 Fields*f;const char*k;
 Node operator[](const char*x)const{return {f,x};}
 template<class T> bool is()const{return f&&f->valid;}
 template<class T> T as()const;
 const char* operator|(const char*x)const{return f&&f->stamp?f->stamp:x;}
};
struct Obj{Fields*f;Node operator[](const char*x)const{return {f,x};}};
template<>bool Node::as<bool>()const{return f->desired;}
template<>Obj Node::as<Obj>()const{return {f};}
using JsonObject=Obj;
struct DynamicJsonDocument{Fields*f=nullptr;DynamicJsonDocument(int){}Node operator[](const char*x){return {f,x};}};
int reads=0;bool failReads=false;
bool firestoreGet(const String&,DynamicJsonDocument&d){if(failReads)return false;d.f=reads++==0?&docFirst:&docSecond;return true;}
String fsString(Obj f,const char*k){return String(strcmp(k,"patientUid")==0?f.f->owner:f.f->id);}
struct DateTime{uint32_t value;DateTime(const char*s):value(s&&s[0]=='v'?1800000000UL:0){}bool isValid(){return value!=0;}uint32_t unixtime(){return value;}};
struct LocalSnapshot{bool busy=false;unsigned pendingEvents=0,dirtyMask=0;char patientUid[16]="patient";bool standbyKnown=true,standbyActive=false,standbyRtcVerified=true;char standbyRequestId[65]="old-id";};
LocalSnapshot snap;bool failSnapshot=false,changeOwnerAfterFirst=false;int snapshots=0;
bool cloudSnapshot(LocalSnapshot&out){if(failSnapshot)return false;out=snap;if(changeOwnerAfterFirst&&snapshots++>0)strlcpy(out.patientUid,"other",sizeof(out.patientUid));return true;}
String trustedPatientUid("patient");bool access=true;bool verifyHardwareAccess(){return access;}
''' + declaration('StandbyRequest') + declaration('StandbyClockProof') + r'''
using QueueHandle_t=int;const int pdTRUE=1;QueueHandle_t standbyRequestQueue=1,standbyResultQueue=2,standbyClockProofQueue=3;
bool cloudRequestInFlight=false,cloudSmsInFlight=false,cloudHasLocalEvent=false,cloudAckPending=false;
bool standbyHeartbeatReady=true;uint32_t standbyHeartbeatStartedAt=1000,standbyLastProofAttemptAt=0;
uint32_t fakeMillis=6000,fakeUtc=1800000003UL;uint32_t millis(){return fakeMillis;}long time(void*){return fakeUtc;}
int requests=0,proofs=0;StandbyRequest lastReq={};StandbyClockProof lastProof={};
int xQueueSend(int q,const void*p,int){if(q!=1)return 0;requests++;memcpy(&lastReq,p,sizeof(lastReq));return 1;}
int xQueueOverwrite(int q,const void*p){if(q!=3)return 0;proofs++;memcpy(&lastProof,p,sizeof(lastProof));return 1;}
''' + function('cloudQueueStandbyRequest') + r'''
void prepare(){
 docFirst={};docSecond={};snap={};reads=requests=proofs=snapshots=0;failReads=failSnapshot=changeOwnerAfterFirst=false;trustedPatientUid=String("patient");
 cloudRequestInFlight=cloudSmsInFlight=cloudHasLocalEvent=cloudAckPending=false;access=true;
 standbyHeartbeatReady=true;standbyHeartbeatStartedAt=1000;standbyLastProofAttemptAt=0;fakeMillis=6000;fakeUtc=1800000003UL;
}
extern "C" int run(){
 prepare();docFirst.desired=docSecond.desired=true;if(!cloudQueueStandbyRequest()||requests!=1||!lastReq.active||reads!=2)return 1;
 prepare();docFirst.desired=true;docSecond.desired=false;if(cloudQueueStandbyRequest()||requests)return 2;
 prepare();access=false;if(cloudQueueStandbyRequest()||requests)return 3;
 prepare();standbyHeartbeatReady=false;if(cloudQueueStandbyRequest()||requests)return 4;
 prepare();docFirst.desired=docSecond.desired=true;cloudRequestInFlight=true;if(cloudQueueStandbyRequest()||requests)return 5;
 prepare();cloudRequestInFlight=true;if(!cloudQueueStandbyRequest()||requests!=1||lastReq.active)return 6;
 prepare();strlcpy(snap.standbyRequestId,"req-1",sizeof(snap.standbyRequestId));if(cloudQueueStandbyRequest()||requests||proofs!=1||reads!=1)return 7;
 prepare();snap.standbyActive=true;docFirst.desired=docSecond.desired=true;strlcpy(snap.standbyRequestId,"req-1",sizeof(snap.standbyRequestId));if(cloudQueueStandbyRequest()||requests||proofs)return 8;
 prepare();docFirst.valid=false;if(cloudQueueStandbyRequest()||requests)return 9;
 prepare();snap.busy=true;if(cloudQueueStandbyRequest()||requests)return 10;
 prepare();docFirst.owner="other";if(cloudQueueStandbyRequest()||requests)return 11;
 prepare();docFirst.desired=docSecond.desired=true;snap.pendingEvents=1;if(cloudQueueStandbyRequest()||requests)return 12;
 prepare();snap.pendingEvents=1;if(!cloudQueueStandbyRequest()||requests!=1)return 13;
 prepare();strlcpy(snap.standbyRequestId,"req-1",sizeof(snap.standbyRequestId));access=false;if(cloudQueueStandbyRequest()||proofs)return 14;
 prepare();strlcpy(snap.standbyRequestId,"req-1",sizeof(snap.standbyRequestId));trustedPatientUid=String("other");if(cloudQueueStandbyRequest()||proofs)return 15;
 prepare();strlcpy(snap.standbyRequestId,"req-1",sizeof(snap.standbyRequestId));changeOwnerAfterFirst=true;if(cloudQueueStandbyRequest()||proofs)return 16;
 return 0;
}
'''
compiler=next((ROOT/'.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'))
node=shutil.which('node') or next(str(p) for p in (Path(os.environ['LOCALAPPDATA'])/'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe'))
with tempfile.TemporaryDirectory() as tmp:
 cpp=Path(tmp)/'cloud.cpp';wasm=Path(tmp)/'cloud.wasm';cpp.write_text(harness,encoding='utf-8')
 subprocess.run([str(compiler),'--target=wasm32-unknown-unknown','-nostdlib','-fno-exceptions','-fno-rtti','-fno-stack-protector','-std=c++11','-I',str(CANDIDATE),'-Wl,--no-entry','-Wl,--export=run',str(cpp),'-o',str(wasm)],check=True,timeout=45)
 runner="const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(({instance})=>{const r=instance.exports.run();console.log(r?'Failed cloud case '+r:'Standby cloud reconciliation passed: 16 cases');process.exit(r);})"
 subprocess.run([node,'-e',runner,str(wasm)],check=True,timeout=15)
