"""Run the actual pending-SMS selector with in-memory fake Firestore rows."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
source = (root / 'SmartDose_Pi_Assisted/SmartDose_Pi_Assisted.ino').read_text(encoding='utf-8-sig')

def function(signature):
    start = source.index(signature + ' {')
    opening = source.index('{', start)
    depth = 1
    for end in range(opening + 1, len(source)):
        depth += (source[end] == '{') - (source[end] == '}')
        if not depth:
            return source[start:end + 1] + '\n'
    raise RuntimeError('Function body did not close')

harness = r'''
using size_t=unsigned long; using uint32_t=unsigned int;
extern "C" void* memcpy(void* d,const void* s,size_t n){auto* o=(unsigned char*)d;auto* i=(const unsigned char*)s;for(size_t k=0;k<n;k++)o[k]=i[k];return d;}
extern "C" void* memset(void* d,int c,size_t n){auto* o=(unsigned char*)d;for(size_t k=0;k<n;k++)o[k]=(unsigned char)c;return d;}
size_t strlen(const char* s){size_t n=0;while(s[n])n++;return n;}
size_t strlcpy(char* d,const char* s,size_t c){size_t n=0;while(s[n]){if(n+1<c)d[n]=s[n];n++;}if(c)d[n<c?n:c-1]=0;return n;}
bool eq(const char* a,const char* b){while(*a&&*a==*b){a++;b++;}return *a==*b;}
struct String {
 char b[700]={}; size_t reported=0;
 String(){} String(const char*s){reported=strlcpy(b,s,sizeof(b));}
 const char*c_str()const{return b;} size_t length()const{return reported;} bool isEmpty()const{return !reported;}
 int lastIndexOf(char c)const{int out=-1;for(int i=0;b[i];i++)if(b[i]==c)out=i;return out;}
 String substring(int i)const{return String(b+i);}
};
bool operator!=(const String&a,const String&b){return !eq(a.c_str(),b.c_str());}
bool operator!=(const String&a,const char*b){return !eq(a.c_str(),b);}
struct SmsJob {bool local;uint32_t sequence,queuedAt;char documentId[129],patientUid[129],phone[32],message[481];};
struct PendingCloudSms {String documentId,updateTime;bool validPayload;SmsJob job;};
String DEVICE_ID("SD");
struct Row {bool present;const char* owner;const char* status;const char* device;const char* to;const char* message;const char* name;const char* time;bool embedded;};
Row rows[8];int rowCount=0,liveDocs=0;bool queryOk=true;
enum Kind { ENTRY,DOCUMENT,FIELDS,NAME,UPDATE };
struct JsonObject; struct Variant {
 int idx; Kind kind;
 Variant operator[](const char* key)const{if(eq(key,"fields"))return {idx,FIELDS};if(eq(key,"name"))return {idx,NAME};return {idx,UPDATE};}
 template<class T>T as()const;
 const char* operator|(const char* fallback)const{const char* v=kind==NAME?rows[idx].name:rows[idx].time;return v?v:fallback;}
};
struct JsonObject {int idx;Kind kind;bool containsKey(const char*)const{return rows[idx].present;}Variant operator[](const char*)const{return {idx,DOCUMENT};}};
template<> JsonObject Variant::as<JsonObject>()const{return {idx,FIELDS};}
struct Iterator {int i;JsonObject operator*()const{return {i,ENTRY};}Iterator& operator++(){i++;return *this;}bool operator!=(const Iterator& r)const{return i!=r.i;}};
struct JsonArray {Iterator begin()const{return {0};}Iterator end()const{return {rowCount};}};
struct DynamicJsonDocument {DynamicJsonDocument(int){liveDocs++;}~DynamicJsonDocument(){liveDocs--;}template<class T>T as()const;};
template<> JsonArray DynamicJsonDocument::as<JsonArray>()const{return {};}
String fsString(JsonObject& f,const char* key){Row&r=rows[f.idx];const char* v=eq(key,"patientUid")?r.owner:eq(key,"status")?r.status:eq(key,"deviceId")?r.device:eq(key,"to")?r.to:r.message;String out(v?v:"");if(r.embedded&&eq(key,"to"))out.reported++;return out;}
bool cloudRunQuery(const char*,const String&,DynamicJsonDocument&,const char*,bool){return queryOk;}
struct Log{void println(const char*){}} Serial;
''' + function('bool copySmsPayload(SmsJob& job, const char* documentId, const char* owner,\n                    const char* phone, const char* message)') + function('bool cloudFindPendingSms(const String& owner, PendingCloudSms& candidate)') + r'''
void clearRows(){rowCount=0;queryOk=true;for(auto&r:rows)r={};}
Row valid(){return {true,"patient","pending","SD","+639000000001","hello","projects/a/sms_queue/id1","v1",false};}
extern "C" int run(){
 String owner("patient");PendingCloudSms c={};
 clearRows();queryOk=false;if(cloudFindPendingSms(owner,c)||liveDocs)return 1;
 clearRows();if(cloudFindPendingSms(owner,c)||liveDocs)return 2;
 clearRows();rows[0]=valid();rows[0].owner="other";rows[1]=valid();rows[1].status="sent";rows[2]=valid();rows[2].device="OTHER";rowCount=3;if(cloudFindPendingSms(owner,c)||liveDocs)return 3;
 clearRows();rows[0]=valid();rowCount=1;c={};if(!cloudFindPendingSms(owner,c)||liveDocs||!c.validPayload||!eq(c.documentId.c_str(),"id1")||!eq(c.updateTime.c_str(),"v1")||!eq(c.job.phone,"+639000000001"))return 4;
 clearRows();rows[0]=valid();rows[0].to="+bad";rowCount=1;c={};if(!cloudFindPendingSms(owner,c)||c.validPayload||liveDocs)return 5;
 clearRows();rows[0]=valid();rows[0].time="";rowCount=1;if(cloudFindPendingSms(owner,c)||liveDocs)return 6;
 clearRows();rows[0]=valid();rows[0].name="";rowCount=1;if(cloudFindPendingSms(owner,c)||liveDocs)return 7;
 clearRows();rows[0]=valid();rows[0].embedded=true;rowCount=1;c={};if(!cloudFindPendingSms(owner,c)||c.validPayload||liveDocs)return 8;
 clearRows();rows[0]=valid();rows[0].present=false;rows[1]=valid();rows[1].device="";rowCount=2;c={};if(!cloudFindPendingSms(owner,c)||!c.validPayload||liveDocs)return 9;
 return 0;
}
'''
clang = next((root / '.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'), None)
node = shutil.which('node') or next((str(p) for p in (Path(os.environ['LOCALAPPDATA']) / 'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe')), None)
if not clang or not node:
    raise SystemExit('A local NDK compiler and Node are required')
with tempfile.TemporaryDirectory() as tmp:
    cpp, wasm = Path(tmp) / 'sms_select.cpp', Path(tmp) / 'sms_select.wasm'
    cpp.write_text(harness, encoding='utf8')
    subprocess.run([str(clang), '--target=wasm32-unknown-unknown', '-nostdlib', '-fno-builtin', '-fno-exceptions', '-fno-rtti', '-fno-stack-protector', '-std=c++11', '-Wl,--no-entry', '-Wl,--export=run', str(cpp), '-o', str(wasm)], check=True, timeout=60)
    runner = "const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(x=>{let r=x.instance.exports.run();console.log(r?'SMS selector failed case '+r:'Actual SMS pending selector: 9 cases passed');if(r)process.exitCode=1}).catch(e=>{console.error(e);process.exitCode=1})"
    subprocess.run([node, '-e', runner, str(wasm)], check=True, timeout=20)
