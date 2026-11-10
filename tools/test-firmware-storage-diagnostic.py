#!/usr/bin/env python3
"""Exercise storage diagnostic code without accessing actual NVS or hardware."""
from pathlib import Path
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
candidate = root / 'SmartDose_Storage_Diagnostic/SmartDose_Storage_Diagnostic.ino'
baseline = root / 'SmartDose_Pi_Gateway_Diagnostic/SmartDose_Pi_Gateway_Diagnostic.ino'
source = (candidate if candidate.exists() else baseline).read_text(encoding='utf-8-sig')
spec = importlib.util.spec_from_file_location('storage_diagnostic_parser', root / 'tools/test-firmware-local.py')
assert spec and spec.loader
parser = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = parser
spec.loader.exec_module(parser)
functions = parser.functions_for(parser.tokens_for(source))


def function(name, result):
    assert name in functions, f'missing read-only storage diagnostic: {name}'
    item = functions[name]
    return result + ' ' + source[item.name_offset:item.brace_end + 1] + '\n'


fixture = r'''
using uint32_t=unsigned int; using size_t=unsigned long;
using esp_err_t=int;
const esp_err_t ESP_OK=0;
struct nvs_stats_t { size_t used_entries, free_entries, total_entries, namespace_count; };
static bool simulatedSuccess = true, unexpectedPartition = false;
static size_t simulatedFree = 20, simulatedTotal = 100;
static int statsCalls = 0;
esp_err_t nvs_get_stats(const char* partition, nvs_stats_t* stats) {
  statsCalls++; if (partition) unexpectedPartition=true;
  if (!simulatedSuccess) return -1;
  stats->free_entries=simulatedFree; stats->total_entries=simulatedTotal;
  return ESP_OK;
}
size_t strlen(const char* s){size_t n=0;while(s[n])n++;return n;}
int strcmp(const char*a,const char*b){while(*a&&*a==*b){a++;b++;}return (unsigned char)*a-(unsigned char)*b;}
size_t strlcpy(char* dst,const char* src,size_t n){size_t i=0;while(src[i]){if(n&&i<n-1)dst[i]=src[i];i++;}if(n)dst[i<n?i:n-1]=0;return i;}
extern "C" int snprintf(char* dst,size_t capacity,const char* fmt,...) {
  __builtin_va_list args; __builtin_va_start(args,fmt);
  char temp[128]; size_t i=0;
  while(*fmt && i<sizeof(temp)-1){
    if(*fmt!='%'){temp[i++]=*fmt++;continue;}
    fmt++; if(*fmt=='l'||*fmt=='z')fmt++;
    if(*fmt!='u'){__builtin_va_end(args);return -1;}fmt++;
    unsigned long v=__builtin_va_arg(args,unsigned long); char digits[20];size_t n=0;
    do {digits[n++]=char('0'+v%10);v/=10;} while(v&&n<sizeof(digits));
    while(n)temp[i++]=digits[--n];
  }
  __builtin_va_end(args);temp[i]=0;strlcpy(dst,temp,capacity);return (int)i;
}
'''
harness = fixture
for name, ret in (
    ('journalDiagnosticLabel', 'const char*'),
    ('formatNvsDiagnostic', 'void'),
    ('storageDiagnosticReadStats', 'bool'),
):
    harness += function(name, ret)

harness += r'''
extern "C" int run(){
  if(strcmp(journalDiagnosticLabel(false,false),"JRN: Unknown"))return 1;
  if(strcmp(journalDiagnosticLabel(false,true),"JRN: Unknown"))return 2;
  if(strcmp(journalDiagnosticLabel(true,false),"JRN: Check"))return 3;
  if(strcmp(journalDiagnosticLabel(true,true),"JRN: No error"))return 4;
  char out[18];out[16]='X';out[17]='Y';
  formatNvsDiagnostic(out,16,false,10,20);
  if(strcmp(out,"NVS: No stats")||out[16]!='X'||out[17]!='Y')return 5;
  formatNvsDiagnostic(out,16,true,21,20);
  if(strcmp(out,"NVS: No stats"))return 6;
  formatNvsDiagnostic(out,16,true,0,0);
  if(strcmp(out,"NVS: No stats"))return 14;
  formatNvsDiagnostic(out,16,true,0,20);
  if(strcmp(out,"NVS free: 0"))return 7;
  formatNvsDiagnostic(out,16,true,123,200);
  if(strcmp(out,"NVS free: 123"))return 8;
  formatNvsDiagnostic(out,16,true,4294967295U,4294967295U);
  if(strlen(out)>15)return 9;
  uint32_t freeEntries=999,totalEntries=999;
  simulatedSuccess=false;
  if(storageDiagnosticReadStats(freeEntries,totalEntries)||freeEntries||totalEntries)return 10;
  simulatedSuccess=true;simulatedFree=9;simulatedTotal=8;
  if(storageDiagnosticReadStats(freeEntries,totalEntries)||freeEntries||totalEntries)return 11;
  simulatedFree=0;simulatedTotal=0;
  if(storageDiagnosticReadStats(freeEntries,totalEntries)||freeEntries||totalEntries)return 15;
  simulatedFree=8;simulatedTotal=8;
  if(!storageDiagnosticReadStats(freeEntries,totalEntries)||freeEntries!=8||totalEntries!=8)return 12;
  if(unexpectedPartition||statsCalls!=4)return 13;
  return 0;
}
'''

# Read-only measurement must not change journal, pause or preferences.
getter = function('storageDiagnosticReadStats', 'bool')
for forbidden in ('nvs_set_', 'nvs_erase', 'nvs_commit', 'putBytes', 'putBool',
                  'persistAutomaticPause', 'executeDispenseCycle'):
    assert forbidden not in getter, f'storage diagnostic must not invoke {forbidden}'
assert 'nvs_get_stats' in getter, 'storage diagnostic must read NVS statistics'
display = function('updateLCDDisplay', 'void')
assert 'isOperationActive' in display, 'LCD motion guard is missing'

clang = next((root / '.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'))
node = shutil.which('node') or next(str(p) for p in (Path(os.environ['LOCALAPPDATA']) / 'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe'))
with tempfile.TemporaryDirectory() as tmp:
    cpp, wasm = Path(tmp) / 'storage.cpp', Path(tmp) / 'storage.wasm'
    cpp.write_text(harness, encoding='utf8')
    subprocess.run([str(clang), '--target=wasm32-unknown-unknown', '-nostdlib', '-fno-exceptions', '-fno-rtti', '-fno-stack-protector', '-std=c++11', '-Wl,--no-entry', '-Wl,--export=run', str(cpp), '-o', str(wasm)], check=True, timeout=30)
    runner = "const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(x=>{let n=x.instance.exports.run();if(n){console.error('Storage diagnostic case '+n+' failed');process.exitCode=1}else console.log('Storage diagnostic passed: 15 cases')})"
    subprocess.run([node, '-e', runner, str(wasm)], check=True, timeout=15)
