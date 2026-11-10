from pathlib import Path
import importlib.util, os, shutil, subprocess, sys
root=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('firmware_parser',root/'tools/test-firmware-local.py')
parser=importlib.util.module_from_spec(spec);sys.modules[spec.name]=parser;spec.loader.exec_module(parser)
source=(root/'SmartDose.ino').read_text(encoding='utf-8-sig')
funcs=parser.functions_for(parser.tokens_for(source))
def extract(name):
 f=funcs[name];return 'bool '+source[f.name_offset:f.brace_end+1]+'\n'
harness=r'''
using size_t=unsigned long;
int strcmp(const char*a,const char*b){while(*a && *a==*b){a++;b++;}return (unsigned char)*a-(unsigned char)*b;}
struct String {const char* value;String(const char*v=""):value(v){}bool isEmpty()const{return !value||!value[0];}};
bool operator==(const String&a,const String&b){return !strcmp(a.value,b.value);} bool operator==(const String&a,const char*b){return !strcmp(a.value,b);} bool operator!=(const String&a,const String&b){return !(a==b);}
struct Field {const char* value;const char* operator|(const char* fallback)const{return value?value:fallback;}};
struct JsonObject {const char* patient;const char* caregiver;const char* uid;Field operator[](const char*)const{return {uid};}};
struct JsonArray {JsonObject* beginPtr;JsonObject* endPtr;JsonObject* begin(){return beginPtr;}JsonObject* end(){return endPtr;}};
String fsString(JsonObject&f,const char*key){return String(!strcmp(key,"patientUid")?f.patient:f.caregiver);}
struct ContactCacheUpdate {bool enabled;int count;const char* phones[4];};
''' + extract('cloudContactApproved') + extract('cloudCaregiverPhoneAllowed') + r'''
extern "C" int run(){
 JsonObject values[]={{"","","caregiver-a"},{"","","caregiver-b"}};JsonArray allowed{values,values+2};String owner="patient-a";
 JsonObject good{"patient-a","caregiver-a",""};if(!cloudContactApproved(good,allowed,owner))return 1;
 JsonObject patient{"patient-a","patient-a",""};if(cloudContactApproved(patient,allowed,owner))return 2;
 JsonObject revoked{"patient-a","former-caregiver",""};if(cloudContactApproved(revoked,allowed,owner))return 3;
 JsonObject foreign{"patient-b","caregiver-a",""};if(cloudContactApproved(foreign,allowed,owner))return 4;
 JsonObject unlinked{"patient-a","",""};if(cloudContactApproved(unlinked,allowed,owner))return 5;
 ContactCacheUpdate list{true,1,{"+639000000001"}};if(!cloudCaregiverPhoneAllowed(list,String("+639000000001")))return 6;
 if(cloudCaregiverPhoneAllowed(list,String("+639000000002")))return 7;
 list.enabled=false;if(cloudCaregiverPhoneAllowed(list,String("+639000000001")))return 8;
 return 0;
}
'''
clang=next((root/'.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'),None)
node=shutil.which('node') or next((str(x) for x in (Path(os.environ['LOCALAPPDATA'])/'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe')),None)
if not clang or not node:raise SystemExit('NDK clang and Node are required')
out=root/'.tools/firmware-local-tests';out.mkdir(parents=True,exist_ok=True);cpp=out/'sms-recipient.cpp';wasm=out/'sms-recipient.wasm';cpp.write_text(harness,encoding='utf8')
subprocess.run([str(clang),'--target=wasm32-unknown-unknown','-nostdlib','-fno-exceptions','-fno-rtti','-fno-stack-protector','-std=c++11','-Wl,--no-entry','-Wl,--export=run',str(cpp),'-o',str(wasm)],check=True,timeout=30)
runner="const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(x=>{const n=x.instance.exports.run();if(n){console.error('Recipient case '+n+' failed');process.exitCode=1}else console.log('Actual C++ caregiver recipient checks passed: 8 cases')})"
subprocess.run([node,'-e',runner,str(wasm)],check=True,timeout=15)
