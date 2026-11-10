#!/usr/bin/env python3
"""Exercise the sketch's actual remote-command dispatch without hardware.

The command type branch is compiled from each sketch, not a rewritten model.
No Firebase access or physical operation is performed.
"""
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
SKETCHES = [ROOT / 'SmartDose1.6.ino', ROOT / 'SmartDose_Pi_Gateway/SmartDose_Pi_Gateway.ino']
if len(sys.argv) > 1:
    SKETCHES = [ROOT / name for name in sys.argv[1:]]
clang = next((ROOT / '.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'))
node = shutil.which('node') or next(str(p) for p in (Path(os.environ['LOCALAPPDATA']) / 'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe'))

for sketch in SKETCHES:
    source = sketch.read_text(encoding='utf-8-sig')
    enum = re.search(r'enum HardwareRequestKind\s*:\s*uint8_t\s*\{[^}]+\};', source).group()
    request = re.search(r'struct HardwareRequest\s*\{[^}]+\};', source).group()
    begin = source.index('    if (type == ', source.index('void checkHardwareCommands() {'))
    end = source.index('    if (error.isEmpty() && ', begin)
    dispatch = source[begin:end]
    harness = r'''
using uint8_t = unsigned char;
using uint32_t = unsigned int;
extern "C" void* memset(void* p,int value,unsigned long n){auto* a=(unsigned char*)p;while(n--)*a++=(unsigned char)value;return p;}
bool equal(const char* a,const char* b){while(*a && *a==*b){++a;++b;}return *a==*b;}
struct String {
 const char* s; String(const char* v=""):s(v){}
 String& operator=(const char* v){s=v;return *this;}
 bool operator==(const char* b)const{return equal(s,b);}
 bool isEmpty()const{return *s==0;}
 bool startsWith(const char* b)const{const char* a=s;while(*b){if(*a++!=*b++)return false;}return true;}
};
struct Value {
 int value;
 template <class T> T as()const {return (T)value;}
 template <class T> bool is()const {return true;}
 int operator|(int)const{return value;}
};
struct Document {Value operator[](const char* key){return Value{equal(key,"quantity")?1:equal(key,"slot")?2:90};}};
''' + enum + '\n' + request + r'''
bool cloudSmsInFlight=false;
int classify(const char* requested) {
 String type(requested), id("valid"), error;
 Document command;
 HardwareRequest request = {};
''' + dispatch + r'''
 if (equal(requested,"servo")) return error.isEmpty() ? 1 : 0;
 if (equal(requested,"sync")) return !error.isEmpty() || request.kind!=HW_SYNC ? 2 : 0;
 if (equal(requested,"dispense")) return !error.isEmpty() || request.kind!=HW_DISPENSE || request.slot!=2 || request.quantity!=1 ? 3 : 0;
 if (equal(requested,"emergency")) return !error.isEmpty() || request.kind!=HW_EMERGENCY || request.slot!=2 || request.quantity!=1 ? 4 : 0;
 return error.isEmpty() ? 5 : 0;
}
extern "C" int run(){
 int n=classify("servo"); if(n)return n;
 n=classify("sync"); if(n)return n;
 n=classify("dispense"); if(n)return n;
 n=classify("emergency"); if(n)return n;
 return classify("unknown");
}
'''
    with tempfile.TemporaryDirectory() as td:
        cpp, wasm = Path(td) / 'command.cpp', Path(td) / 'command.wasm'
        cpp.write_text(harness, encoding='utf-8')
        subprocess.run([str(clang), '--target=wasm32-unknown-unknown', '-nostdlib', '-fno-exceptions', '-fno-rtti', '-fno-stack-protector', '-std=c++11', '-Wl,--no-entry', '-Wl,--export=run', str(cpp), '-o', str(wasm)], check=True, timeout=30)
        runner = "const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(x=>{let n=x.instance.exports.run();if(n){console.error('Command case '+n+' failed');process.exitCode=1}else console.log('Five command dispatch cases passed')})"
        print(sketch.relative_to(ROOT), flush=True)
        subprocess.run([node, '-e', runner, str(wasm)], check=True, timeout=15)
