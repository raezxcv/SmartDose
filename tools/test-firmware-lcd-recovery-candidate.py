#!/usr/bin/env python3
"""Run the candidate's real incremental LCD recovery against a fake I2C bus."""
from pathlib import Path
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
source = (root / 'SmartDose_LCD_Recovery/SmartDose_LCD_Recovery.ino').read_text(encoding='utf-8-sig')
spec = importlib.util.spec_from_file_location('lcd_candidate_parser', root/'tools/test-firmware-local.py')
parser = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = parser
spec.loader.exec_module(parser)
functions = parser.functions_for(parser.tokens_for(source))

def function(name, result):
    if name not in functions:
        raise AssertionError(f'Missing LCD recovery function {name}')
    node = functions[name]
    return result + ' ' + source[node.name_offset:node.brace_end + 1] + '\n'

def array(name):
    m = re.search(r'(?:static\s+)?const\s+uint8_t\s+' + name + r'\s*\[[^]]*\]\s*=\s*\{[^}]*\}\s*;', source, re.S)
    if not m:
        raise AssertionError(f'Missing LCD recovery array {name}')
    return m.group(0) + '\n'

harness = r'''
using uint8_t=unsigned char; using uint32_t=unsigned int; using size_t=unsigned long;
struct String { bool empty=false; String& operator=(const char* s){empty=!s[0];return *this;} };
String lastLcdLine1, lastLcdLine2;
const int LCD_ADDR=0x27;
bool isOperationActive=false, lcdRecoveryPending=false, lcdProbeStarted=false;
uint8_t lcdRecoveryStage=0, lcdRecoveryNibble=0;
uint32_t lastLcdProbe=0, lcdRecoveryWaitStarted=0, lcdRecoveryWaitMs=0, currentMillis=0, lastLcdUpdate=0;
uint32_t millis(){return currentMillis;}
void delayMicroseconds(int){}
struct Bus {
  int calls=0, probes=0, failAt=0, bytes=0; bool hasByte=false;
  uint8_t pending=0, values[400]={};
  void beginTransmission(int){hasByte=false;}
  size_t write(uint8_t value){pending=value;hasByte=true;return 1;}
  int endTransmission(){calls++; if(failAt==calls)return 4; if(hasByte)values[bytes++]=pending; else probes++; return 0;}
} Wire;
struct Log {void println(const char*){} void printf(const char*,...){} } Serial;
''' + array('lcdRecoveryNibbles') + array('lcdRecoveryDelaysMs') + function('lcdWriteExpander','bool') + function('requestLcdRecovery','void') + function('lcdRecoveryFailed','void') + function('lcdWriteNibble','bool') + function('lcdConnectionReady','bool') + r'''
extern "C" int check() {
  // Pending recovery never touches the shared bus while actuators are active.
  requestLcdRecovery(); isOperationActive=true; currentMillis=1000;
  for(int i=0;i<10;i++)if(lcdConnectionReady() || Wire.calls)return 1;
  // An absent display fails once, then it must be retried no more than every 5 seconds.
  isOperationActive=false; Wire.failAt=1;
  if(lcdConnectionReady() || Wire.calls!=1)return 2;
  currentMillis=5999;
  if(lcdConnectionReady() || Wire.calls!=1)return 3;
  // Recovery runs cooperatively: at most three I2C transactions per loop pass.
  currentMillis=6000; Wire.failAt=0; bool ready=false;
  for(int i=0;i<1000 && !ready;i++){
    int before=Wire.calls; ready=lcdConnectionReady();
    if(Wire.calls-before>3)return 4;
    currentMillis+=5;
  }
  if(!ready || lcdRecoveryPending || !lastLcdLine1.empty || !lastLcdLine2.empty)return 5;
  // This is the 16x2 LiquidCrystal_I2C 4-bit initialization sequence with backlight.
  const uint8_t expected[]={0x08,
    0x38,0x3c,0x38, 0x38,0x3c,0x38, 0x38,0x3c,0x38, 0x28,0x2c,0x28,
    0x28,0x2c,0x28, 0x88,0x8c,0x88, 0x08,0x0c,0x08, 0xc8,0xcc,0xc8,
    0x08,0x0c,0x08, 0x18,0x1c,0x18, 0x08,0x0c,0x08, 0x68,0x6c,0x68,
    0x08,0x0c,0x08, 0x28,0x2c,0x28};
  if(Wire.bytes != (int)sizeof(expected))return 6;
  for(int i=0;i<Wire.bytes;i++)if(Wire.values[i]!=expected[i])return 7;
  int calls=Wire.calls;
  if(!lcdConnectionReady() || Wire.calls!=calls)return 8;
  // A new operation interrupts recovery without any additional bus transaction.
  requestLcdRecovery(); currentMillis+=5000; lcdConnectionReady();
  isOperationActive=true; calls=Wire.calls;
  for(int i=0;i<30;i++){currentMillis+=5;if(lcdConnectionReady() || Wire.calls!=calls)return 9;}
  return 0;
}
'''
compiler = next((root/'.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'))
node = shutil.which('node') or next(str(p) for p in (Path(os.environ['LOCALAPPDATA'])/'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe'))
with tempfile.TemporaryDirectory() as tmp:
    cpp, wasm = Path(tmp)/'lcd.cpp', Path(tmp)/'lcd.wasm'
    cpp.write_text(harness, encoding='utf8')
    subprocess.run([str(compiler), '--target=wasm32-unknown-unknown', '-nostdlib', '-fno-exceptions', '-fno-rtti', '-fno-stack-protector', '-std=c++11', '-Wl,--no-entry', '-Wl,--export=check', str(cpp), '-o', str(wasm)], check=True, timeout=30)
    runner="const f=require('fs');WebAssembly.instantiate(f.readFileSync(process.argv[1]),{}).then(x=>{const n=x.instance.exports.check();console.log(n?'LCD recovery failed case '+n:'LCD recovery actual C++ simulation: 9 cases passed');process.exitCode=n?1:0})"
    subprocess.run([node, '-e', runner, str(wasm)], check=True, timeout=15)
