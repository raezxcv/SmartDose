from pathlib import Path
import unittest
import importlib.util
import os
import shutil
import subprocess
import sys

class LcdConnectionTests(unittest.TestCase):
    def test_guard_skips_updates_when_disconnected_and_refreshes_cache(self):
        source = Path('SmartDose.ino').read_text(encoding='utf-8-sig')
        self.assertTrue('bool lcdConnectionReady()' in source)
        start = source.index('bool lcdConnectionReady()')
        end = source.index('\nvoid writeLcdLine', start)
        body = source[start:end]
        self.assertIn('i2cProbeLocked(LCD_ADDR)', body)
        self.assertIn('lastLcdLine1 = ""', body)
        self.assertIn('lastLcdLine2 = ""', body)
        update = source[source.index('void updateLCDDisplay() {'):source.index('void setup() {')]
        self.assertIn('if (!lcdConnectionReady() || lcdRecoveryPending) return;', update)
        self.assertNotIn('lcd.init()', body)

    def test_direct_clear_invalidates_cached_rows(self):
        source = Path('SmartDose.ino').read_text(encoding='utf-8-sig')
        self.assertTrue('void clearLcdDisplay() {' in source)
        start = source.index('void clearLcdDisplay() {')
        end = source.index('\n}', start) + 2
        helper = source[start:end]
        self.assertNotIn('lcd.clear();', helper)
        self.assertTrue('lastLcdLine1 = "";' in helper)
        self.assertTrue('lastLcdLine2 = "";' in helper)
        self.assertNotIn('lcd.clear();', source[:start] + source[end:])

    def test_cached_same_message_repaints_after_physical_clear(self):
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location('lcd_cache_parser', root / 'tools/test-firmware-local.py')
        parser = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = parser
        spec.loader.exec_module(parser)
        source = (root / 'SmartDose.ino').read_text(encoding='utf-8-sig')
        funcs = parser.functions_for(parser.tokens_for(source))
        def function(name):
            found = funcs[name]
            return 'void ' + source[found.name_offset:found.brace_end + 1] + '\n'
        harness = r"""
using size_t=unsigned long;
namespace std {enum memory_order {memory_order_release,memory_order_acquire,memory_order_acq_rel};}
struct FakeAtomic {unsigned v=0; unsigned fetch_add(unsigned x,std::memory_order){unsigned old=v;v+=x;return old;} unsigned load(std::memory_order){return v;} bool exchange(bool x,std::memory_order){bool old=v;v=x;return old;}};
FakeAtomic lcdFaultGeneration,lcdHandledGeneration,lcdFullInitCompleted;
extern "C" void* memcpy(void*d,const void*s,size_t n){auto*a=(char*)d;auto*b=(const char*)s;for(size_t i=0;i<n;i++)a[i]=b[i];return d;}
extern "C" void* memset(void*d,int c,size_t n){auto*a=(char*)d;for(size_t i=0;i<n;i++)a[i]=c;return d;}
struct String {
  char v[40]={}; String(){} String(const char*s){*this=s;}
  void operator=(const char*s){int i=0;for(;s[i]&&i<39;i++)v[i]=s[i];v[i]=0;}
  unsigned length()const{unsigned n=0;while(v[n])n++;return n;}
  char operator[](unsigned i)const{return v[i];}
  String substring(int,int limit)const{String r;int i=0;for(;v[i]&&i<limit&&i<39;i++)r.v[i]=v[i];r.v[i]=0;return r;}
  void operator+=(const char*s){unsigned i=length();for(int j=0;s[j]&&i<39;j++)v[i++]=s[j];v[i]=0;}
};
bool operator==(const String&a,const String&b){int i=0;while(a.v[i]&&a.v[i]==b.v[i])i++;return a.v[i]==b.v[i];}
String lastLcdLine1,lastLcdLine2;
bool lcdRecoveryPending=false;int lcdRecoveryStage=0;bool isOperationActive=false,lcdResponding=true,lcdProbeStarted=false;unsigned lastLcdProbe=0;const int LCD_ADDR=0x27;
bool i2cTryLock(){return true;}void i2cUnlock(){}unsigned millis(){return 1000;}void requestLcdRecovery(){}
using uint8_t=unsigned char;int nibbles=0;bool lcdWriteCheckedNibble(uint8_t,bool){nibbles++;return true;}
struct Logger{void println(const char*){}}Serial;
struct Display{int clears=0,prints=0;void clear(){clears++;}void setCursor(int,int){}void print(const String&){prints++;}} lcd;
""" + function('clearLcdDisplay') + function('writeLcdLine') + r"""
extern "C" int run(){
 writeLcdLine(0,String("Homing failed"),lastLcdLine1);
 writeLcdLine(0,String("Homing failed"),lastLcdLine1);
 if(nibbles!=34)return 1;
 clearLcdDisplay();
 writeLcdLine(0,String("Homing failed"),lastLcdLine1);
 if(nibbles!=68||lcd.clears!=0)return 2;
 return 0;
}
"""
        clang = next((root / '.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'), None)
        node = shutil.which('node') or next((str(x) for x in (Path(os.environ['LOCALAPPDATA']) / 'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe')), None)
        self.assertTrue(bool(clang and node), 'NDK clang and Node are required')
        output = root / '.tools/firmware-local-tests'
        output.mkdir(parents=True, exist_ok=True)
        cpp, wasm = output / 'lcd-cache.cpp', output / 'lcd-cache.wasm'
        cpp.write_text(harness, encoding='utf-8')
        subprocess.run([str(clang), '--target=wasm32-unknown-unknown', '-nostdlib', '-fno-exceptions', '-fno-rtti', '-fno-stack-protector', '-std=c++11', '-Wl,--no-entry', '-Wl,--export=run', str(cpp), '-o', str(wasm)], check=True, timeout=30)
        runner = "const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(x=>{const n=x.instance.exports.run();if(n){console.error('LCD cache case '+n+' failed');process.exitCode=1}else console.log('LCD cache repaint cases passed')})"
        subprocess.run([node, '-e', runner, str(wasm)], check=True, timeout=15)

    def test_dispense_requests_nonblocking_screen_recovery(self):
        source = Path('SmartDose.ino').read_text(encoding='utf-8-sig')
        self.assertTrue('void serviceLcdRecovery() {' in source)
        start = source.index('bool executeDispenseCycle(int slot, int quantity, String triggerType, String scheduleId) {')
        end = source.index('bool executeRefillCycle(', start)
        self.assertTrue('requestLcdRecovery();' in source[start:end])
        loop = source[source.index('void loop() {'):source.index('// Worker-owned, nonblocking Wi-Fi start')]
        self.assertTrue('serviceLcdRecovery();' in loop)

    def test_actual_nonblocking_recovery_sequence(self):
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location('lcd_recovery_parser', root / 'tools/test-firmware-local.py')
        parser = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = parser
        spec.loader.exec_module(parser)
        source = (root / 'SmartDose.ino').read_text(encoding='utf-8-sig')
        funcs = parser.functions_for(parser.tokens_for(source))
        def function(name, result):
            found = funcs[name]
            return result + ' ' + source[found.name_offset:found.brace_end + 1] + '\n'
        harness = r"""
using uint8_t=unsigned char;using uint32_t=unsigned int;using int32_t=int;
namespace std {enum memory_order {memory_order_release,memory_order_acquire,memory_order_acq_rel};}
struct FakeAtomic {unsigned v=0; unsigned fetch_add(unsigned x,std::memory_order){unsigned old=v;v+=x;return old;} unsigned load(std::memory_order){return v;} bool exchange(bool x,std::memory_order){bool old=v;v=x;return old;}};
FakeAtomic lcdFaultGeneration,lcdHandledGeneration,lcdFullInitCompleted;
const int LCD_ADDR=0x27;
uint32_t now=0,lastLcdUpdate=0,lastLcdProbe=0,lcdRecoveryNextAt=0;
bool lcdRecoveryPending=false,isOperationActive=false,lcdResponding=true,lcdProbeStarted=false,lcdRecoveryWorkerReady=false;
uint8_t lcdRecoveryStage=0;
struct String{int cleared=0;void operator=(const char*){cleared++;}}lastLcdLine1,lastLcdLine2;
int transmissions=0,errorCode=0;uint8_t values[200]={};
struct WireClass{void beginTransmission(int){}void write(uint8_t v){values[transmissions]=v;}int endTransmission(){transmissions++;return errorCode;}}Wire;
struct Logger{int messages=0;void println(const char*){messages++;}}Serial;
uint32_t millis(){return now;}void delayMicroseconds(int){}bool lcdConnectionReady(){return lcdResponding;}
bool i2cTryLock(){return true;}void i2cUnlock(){}
""" + function('requestLcdRecovery','void') + function('lcdWriteCheckedNibble','bool') + function('lcdWriteRecoveryNibble','bool') + function('serviceLcdRecovery','void') + r"""
extern "C" int run(){
 requestLcdRecovery();isOperationActive=true;serviceLcdRecovery();
 if(!lcdRecoveryPending||transmissions||lcdRecoveryStage)return 1;
 isOperationActive=false;serviceLcdRecovery();if(transmissions!=3||lcdRecoveryStage!=1)return 2;
 serviceLcdRecovery();if(transmissions!=3||lcdRecoveryStage!=1)return 3;
 for(int i=0;i<30 && lcdRecoveryPending;i++){now+=5;serviceLcdRecovery();}
 if(lcdRecoveryPending||transmissions!=36||lastLcdLine1.cleared!=1||lastLcdLine2.cleared!=1)return 4;
 const uint8_t expected[]={0x38,0x38,0x38,0x28,0x28,0x88,0x08,0xC8,0x08,0x18,0x08,0x68};
 for(int i=0;i<12;i++)if(values[i*3]!=expected[i]||values[i*3+1]!=(expected[i]|4)||values[i*3+2]!=expected[i])return 5;
 requestLcdRecovery();errorCode=1;serviceLcdRecovery();
 if(!lcdRecoveryPending||lcdResponding||!lcdProbeStarted||lcdRecoveryStage)return 6;
 lcdResponding=true;errorCode=0;
 for(int i=0;i<30 && lcdRecoveryPending;i++){now+=5;serviceLcdRecovery();}
 if(lcdRecoveryPending||lastLcdLine1.cleared!=2)return 7;
 now=0xfffffffeu;requestLcdRecovery();serviceLcdRecovery();now=2;serviceLcdRecovery();
 if(lcdRecoveryStage!=1)return 8;
 now=3;serviceLcdRecovery();if(lcdRecoveryStage!=2)return 9;
 return 0;
}
"""
        clang = next((root / '.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'), None)
        node = shutil.which('node') or next((str(x) for x in (Path(os.environ['LOCALAPPDATA']) / 'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe')), None)
        self.assertTrue(bool(clang and node), 'NDK clang and Node are required')
        output = root / '.tools/firmware-local-tests'
        output.mkdir(parents=True, exist_ok=True)
        cpp, wasm = output / 'lcd-recovery.cpp', output / 'lcd-recovery.wasm'
        cpp.write_text(harness, encoding='utf-8')
        subprocess.run([str(clang), '--target=wasm32-unknown-unknown', '-nostdlib', '-fno-exceptions', '-fno-rtti', '-fno-stack-protector', '-std=c++11', '-Wl,--no-entry', '-Wl,--export=run', str(cpp), '-o', str(wasm)], check=True, timeout=30)
        runner = "const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(x=>{const n=x.instance.exports.run();if(n){console.error('LCD recovery case '+n+' failed');process.exitCode=1}else console.log('LCD recovery: 9 cases passed')})"
        subprocess.run([node, '-e', runner, str(wasm)], check=True, timeout=15)

    def test_actual_probe_state_machine(self):
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location('lcd_parser', root / 'tools/test-firmware-local.py')
        parser = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = parser
        spec.loader.exec_module(parser)
        source = (root / 'SmartDose.ino').read_text(encoding='utf-8-sig')
        tokens = parser.tokens_for(source)
        found = parser.functions_for(tokens)['lcdConnectionReady']
        function = 'bool ' + source[found.name_offset:found.brace_end + 1]
        harness = r"""
using uint32_t=unsigned int;
namespace std {enum memory_order {memory_order_release,memory_order_acquire,memory_order_acq_rel};}
struct FakeAtomic {unsigned v=0; unsigned fetch_add(unsigned x,std::memory_order){unsigned old=v;v+=x;return old;} unsigned load(std::memory_order){return v;} bool exchange(bool x,std::memory_order){bool old=v;v=x;return old;}};
FakeAtomic lcdFaultGeneration,lcdHandledGeneration,lcdFullInitCompleted;
const int LCD_ADDR=0x27;
uint32_t now=0,lastLcdProbe=0;
bool lcdProbeStarted=false,lcdResponding=false;
struct String {int clear=0; void operator=(const char*) {clear++;}} lastLcdLine1,lastLcdLine2;
int probes=0,status=0,logs=0;
struct WireClass {void beginTransmission(int a) {if(a==LCD_ADDR)probes++;} int endTransmission(){return status;}} Wire;
struct Logger {void printf(const char*,...){logs++;}} Serial;
uint32_t millis(){return now;}
bool i2cTryLock(){return true;}void i2cUnlock(){}bool i2cProbeLocked(int a){Wire.beginTransmission(a);return Wire.endTransmission()==0;}
void requestLcdRecovery(){}
""" + function + r"""
extern "C" int run(){
 if(!lcdConnectionReady()||probes!=1||logs!=1||lastLcdLine1.clear!=1)return 1;
 status=1;now=4999;if(!lcdConnectionReady()||probes!=1)return 2;
 now=5000;if(lcdConnectionReady()||probes!=2||logs!=2)return 3;
 now=9999;if(lcdConnectionReady()||probes!=2)return 4;
 status=0;now=10000;if(!lcdConnectionReady()||probes!=3||logs!=3||lastLcdLine1.clear!=2||lastLcdLine2.clear!=2)return 5;
 lastLcdProbe=0xffffff00u;now=0x1288u;if(!lcdConnectionReady()||probes!=4)return 6;
 return 0;
}
"""
        clang = next((root / '.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'), None)
        node = shutil.which('node') or next((str(x) for x in (Path(os.environ['LOCALAPPDATA']) / 'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe')), None)
        self.assertTrue(bool(clang and node), 'NDK clang and Node are required')
        output = root / '.tools/firmware-local-tests'
        output.mkdir(parents=True, exist_ok=True)
        cpp, wasm = output / 'lcd.cpp', output / 'lcd.wasm'
        cpp.write_text(harness, encoding='utf-8')
        subprocess.run([str(clang), '--target=wasm32-unknown-unknown', '-nostdlib', '-fno-exceptions', '-fno-rtti', '-fno-stack-protector', '-std=c++11', '-Wl,--no-entry', '-Wl,--export=run', str(cpp), '-o', str(wasm)], check=True, timeout=30)
        runner = "const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(x=>{const n=x.instance.exports.run();if(n){console.error('LCD case '+n+' failed');process.exitCode=1}else console.log('LCD probe: 6 cases passed')})"
        subprocess.run([node, '-e', runner, str(wasm)], check=True, timeout=15)

if __name__ == '__main__': unittest.main()
