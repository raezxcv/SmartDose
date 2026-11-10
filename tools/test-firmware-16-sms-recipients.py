from pathlib import Path
import importlib.util
import os
import shutil
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('firmware_parser', root / 'tools/test-firmware-local.py')
parser = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = parser
spec.loader.exec_module(parser)
source = (root / 'SmartDose1.6.ino').read_text(encoding='utf-8-sig')
funcs = parser.functions_for(parser.tokens_for(source))

def body(name):
    f = funcs[name]
    return source[f.name_offset:f.brace_end + 1]

cache = body('cloudReadCaregiverContacts')
assert 'patientHardwareAccess/' in cache
assert 'users/' in cache
assert 'caregiverUids' in cache
assert '"role"' in cache and '"caregiver"' in cache
assert '"phone"' in cache
assert 'cloudRunQuery("contacts"' not in cache
assert '"cgContacts"' in body('loadOfflineSmsState')
assert '"cgContacts"' in body('serviceOfflineSms')
assert 'caregiverPhoneAllowed' in body('serviceOfflineSms')
assert 'cloudReadCaregiverContacts' in body('cloudWriteSosEvent')
assert 'cloudReadCaregiverContacts' in body('processSmsQueue')
assert 'caregiverPhoneAllowed' in body('processSmsQueue')
assert 'status == "dispensed"' in body('queueLocalEvent')
assert 'trigger + "_sms"' in body('queueLocalEvent')
assert 'sourceType.endsWith("_sms")' in body('cloudWriteDispensingEvent')
assert 'sourceType.remove(sourceType.length() - 4)' in body('cloudWriteDispensingEvent')
assert '!(alert.submittedMask & bit)' in body('serviceOfflineSms')

# Compile the real recipient helpers to WebAssembly and exercise recipient
# selection against patient, disabled, missing, malformed and oversize cases.
harness = r'''
using size_t = unsigned long;
using uint8_t = unsigned char;
extern "C" void* memcpy(void* target,const void* source,size_t count) {
  auto* out=(unsigned char*)target; const auto* in=(const unsigned char*)source;
  for(size_t i=0;i<count;++i) out[i]=in[i]; return target;
}
size_t strlen(const char* x) { size_t n=0; while(x[n]) ++n; return n; }
int strcmp(const char* a,const char* b) {
  while(*a && *a==*b) { ++a; ++b; }
  return (unsigned char)*a - (unsigned char)*b;
}
bool boundedLocalEventString(const char* value,size_t limit) {
  for(size_t i=0; i<limit; ++i) if (!value[i]) return true;
  return false;
}
const uint8_t OFFLINE_CONTACT_LIMIT=4;
struct ContactCacheUpdate { bool enabled; uint8_t count; char phones[4][32]; };
''' + 'bool ' + body('validOfflinePhone') + '\n' + 'bool ' + body('caregiverPhoneAllowed') + r'''
extern "C" int run() {
  ContactCacheUpdate c={true,1,{"+639000000001"}};
  if (!caregiverPhoneAllowed(c,"+639000000001")) return 1;
  if (caregiverPhoneAllowed(c,"+639000000002")) return 2;
  if (caregiverPhoneAllowed(c,"")) return 3;
  if (caregiverPhoneAllowed(c,"+invalid")) return 4;
  c.enabled=false; if (caregiverPhoneAllowed(c,"+639000000001")) return 5;
  c.enabled=true; c.count=0; if (caregiverPhoneAllowed(c,"+639000000001")) return 6;
  c.count=5; if (caregiverPhoneAllowed(c,"+639000000001")) return 7;
  return 0;
}
'''
clang = next((root / '.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'), None)
node = shutil.which('node') or next((str(p) for p in (Path(os.environ['LOCALAPPDATA']) / 'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe')), None)
if not clang or not node:
    raise SystemExit('NDK clang and Node are required')
out = root / '.tools/firmware-local-tests'
out.mkdir(parents=True, exist_ok=True)
cpp, wasm = out / 'legacy-sms-recipient.cpp', out / 'legacy-sms-recipient.wasm'
cpp.write_text(harness, encoding='utf8')
subprocess.run([str(clang), '--target=wasm32-unknown-unknown', '-nostdlib', '-fno-exceptions', '-fno-rtti', '-fno-stack-protector', '-std=c++11', '-Wl,--no-entry', '-Wl,--export=run', str(cpp), '-o', str(wasm)], check=True, timeout=30)
runner = "const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(x=>{const n=x.instance.exports.run();if(n){console.error('Recipient case '+n+' failed');process.exitCode=1}else console.log('Actual caregiver recipient C++ checks passed: 7 cases')})"
subprocess.run([node, '-e', runner, str(wasm)], check=True, timeout=15)
print('Firmware 1.6 caregiver SMS routing structure checks passed')
