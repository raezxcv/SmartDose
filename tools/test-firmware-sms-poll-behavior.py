"""Exercise the real SMS poll controller without network or modem hardware."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
source = (root / 'SmartDose_Pi_Assisted/SmartDose_Pi_Assisted.ino').read_text(encoding='utf-8-sig')
start = source.index('void processSmsQueue() {')
opening = source.index('{', start)
depth = 1
for end in range(opening + 1, len(source)):
    depth += (source[end] == '{') - (source[end] == '}')
    if not depth:
        break
else:
    raise RuntimeError('SMS poll body not found')
function = source[start:end + 1]
harness = r'''
using size_t = unsigned long;
using uint32_t = unsigned int;
extern "C" void* memcpy(void* d,const void* s,size_t n){auto* o=(unsigned char*)d;auto* i=(const unsigned char*)s;for(size_t k=0;k<n;k++)o[k]=i[k];return d;}
extern "C" void* memset(void* d,int c,size_t n){auto* o=(unsigned char*)d;for(size_t k=0;k<n;k++)o[k]=(unsigned char)c;return d;}
size_t strlcpy(char* out,const char* in,size_t cap){size_t i=0;while(in[i]){if(i+1<cap)out[i]=in[i];i++;}if(cap)out[i<cap?i:cap-1]=0;return i;}
bool equal(const char*a,const char*b){while(*a&&*a==*b){a++;b++;}return *a==*b;}
struct String {char value[160]={}; String(){} String(const char*s){strlcpy(value,s,sizeof(value));} const char*c_str()const{return value;}};
struct SmsJob { bool local; uint32_t sequence,queuedAt; char documentId[129],patientUid[129],phone[32],message[481]; };
struct PendingCloudSms {String documentId,updateTime;bool validPayload;SmsJob job;};
struct SmsResult {bool local;uint32_t sequence;char documentId[129],patientUid[129];int outcome;bool quarantined;};
struct ContactCacheUpdate { bool enabled; };
bool smsWorkerReady=true,cloudSmsInFlight=false,cloudSmsQuarantined=false,cloudHasSmsResult=false;
String trustedPatientUid("patient"); SmsJob cloudSmsJob={}; SmsResult cloudSmsResult={};
unsigned cloudSmsSequence=0, cloudLastSmsResultTry=0; int smsJobQueue=1;
const int pdTRUE=1; struct Log {void println(const char*){}} Serial;
bool auth=true,pending=false,profile=true,allowed=true,payload=true,claim=true,queue=true;
int authCalls=0,queryCalls=0,profileCalls=0,allowCalls=0,claimCalls=0,sendCalls=0,step=0,claimOrder=0,sendOrder=0;
bool verifyHardwareAccess(){authCalls++;return auth;}
bool cloudFindPendingSms(const String& owner, PendingCloudSms& c){queryCalls++;if(!pending)return false;c.documentId=String("message-1");c.updateTime=String("version-1");c.validPayload=payload;strlcpy(c.job.documentId,"message-1",129);strlcpy(c.job.patientUid,owner.c_str(),129);strlcpy(c.job.phone,"+639000000001",32);strlcpy(c.job.message,"hello",481);return true;}
bool cloudReadCaregiverContacts(const String&,ContactCacheUpdate& c){profileCalls++;c.enabled=true;return profile;}
bool caregiverPhoneAllowed(const ContactCacheUpdate& c,const char* p){allowCalls++;return c.enabled&&allowed&&equal(p,"+639000000001");}
bool cloudCommitSmsState(const String& id,const char* status,const String& update,bool includeReset,bool resetRequired){claimCalls++;claimOrder=++step;return claim&&equal(id.c_str(),"message-1")&&equal(status,"processing")&&equal(update.c_str(),"version-1")&&!includeReset&&!resetRequired;}
void cloudCopy(char*out,size_t cap,const String& s){strlcpy(out,s.c_str(),cap);}
uint32_t millis(){return 123;}
int xQueueSend(int,SmsJob*,int){sendCalls++;sendOrder=++step;return queue?1:0;}
''' + function + r'''
void reset(){smsWorkerReady=true;cloudSmsInFlight=false;cloudSmsQuarantined=false;cloudHasSmsResult=false;cloudSmsJob={};cloudSmsResult={};cloudSmsSequence=0;auth=true;pending=false;profile=true;allowed=true;payload=true;claim=true;queue=true;authCalls=queryCalls=profileCalls=allowCalls=claimCalls=sendCalls=step=claimOrder=sendOrder=0;}
extern "C" int run(){
 reset();processSmsQueue();if(authCalls!=1||queryCalls!=1||profileCalls||claimCalls||sendCalls)return 1;
 reset();auth=false;processSmsQueue();if(authCalls!=1||queryCalls||profileCalls||claimCalls||sendCalls)return 2;
 reset();pending=true;profile=false;processSmsQueue();if(profileCalls!=1||claimCalls||sendCalls||cloudSmsInFlight)return 3;
 reset();pending=true;processSmsQueue();if(profileCalls!=1||allowCalls!=1||claimCalls!=1||sendCalls!=1||claimOrder>=sendOrder||!cloudSmsInFlight||cloudHasSmsResult)return 4;
 reset();pending=true;allowed=false;processSmsQueue();if(claimCalls!=1||sendCalls||!cloudHasSmsResult||!cloudSmsInFlight)return 5;
 reset();pending=true;payload=false;processSmsQueue();if(allowCalls||claimCalls!=1||sendCalls||!cloudHasSmsResult)return 6;
 reset();pending=true;claim=false;processSmsQueue();if(claimCalls!=1||sendCalls||cloudSmsInFlight||cloudHasSmsResult)return 7;
 reset();pending=true;queue=false;processSmsQueue();if(claimCalls!=1||sendCalls!=1||!cloudHasSmsResult||!cloudSmsInFlight)return 8;
 reset();cloudSmsInFlight=true;processSmsQueue();if(authCalls||queryCalls||sendCalls)return 9;
 reset();cloudSmsQuarantined=true;processSmsQueue();if(authCalls||queryCalls||sendCalls)return 10;
 return 0;
}
'''
clang = next((root / '.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'), None)
node = shutil.which('node') or next((str(p) for p in (Path(os.environ['LOCALAPPDATA']) / 'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe')), None)
if not clang or not node:
    raise SystemExit('A local NDK compiler and Node are required')
with tempfile.TemporaryDirectory() as tmp:
    cpp, wasm = Path(tmp) / 'sms_poll.cpp', Path(tmp) / 'sms_poll.wasm'
    cpp.write_text(harness, encoding='utf8')
    subprocess.run([str(clang), '--target=wasm32-unknown-unknown', '-nostdlib', '-fno-builtin', '-fno-exceptions', '-fno-rtti', '-fno-stack-protector', '-std=c++11', '-Wl,--no-entry', '-Wl,--export=run', str(cpp), '-o', str(wasm)], check=True, timeout=60)
    runner = "const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(x=>{let r=x.instance.exports.run();console.log(r?'SMS poll failed case '+r:'Actual SMS poll controller: 10 cases passed');if(r)process.exitCode=1}).catch(e=>{console.error(e);process.exitCode=1})"
    subprocess.run([node, '-e', runner, str(wasm)], check=True, timeout=20)
