#!/usr/bin/env python3
"""Verify the candidate's real LCD row writer stops safely on I2C failure."""
from pathlib import Path
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
source = (root / 'SmartDose_LCD_Recovery/SmartDose_LCD_Recovery.ino').read_text(encoding='utf-8-sig')
spec = importlib.util.spec_from_file_location('lcd_candidate_row_parser', root/'tools/test-firmware-local.py')
parser = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = parser
spec.loader.exec_module(parser)
functions = parser.functions_for(parser.tokens_for(source))

def function(name, result):
    node = functions[name]
    return result + ' ' + source[node.name_offset:node.brace_end+1] + '\n'

harness = r'''
using uint8_t=unsigned char;using uint32_t=unsigned int;using size_t=unsigned long;
struct String {
  char value[40]={};
  String(){} String(const char*s){*this=s;}
  String& operator=(const char*s){int i=0;for(;s[i]&&i<39;i++)value[i]=s[i];value[i]=0;return *this;}
  unsigned length()const{unsigned i=0;while(value[i])i++;return i;}
  String substring(int start,int end)const{String s;int n=0;for(int i=start;value[i]&&i<end&&n<39;i++)s.value[n++]=value[i];s.value[n]=0;return s;}
  String& operator+=(const char*s){unsigned i=length();for(int j=0;s[j]&&i<39;j++)value[i++]=s[j];value[i]=0;return *this;}
  char operator[](int i)const{return value[i];}
};
bool operator==(const String&a,const String&b){int i=0;while(a.value[i]&&a.value[i]==b.value[i])i++;return a.value[i]==b.value[i];}
const int LCD_ADDR=0x27;bool isOperationActive=false,lcdRecoveryPending=false,lcdProbeStarted=false;
uint8_t lcdRecoveryStage=0,lcdRecoveryNibble=0;uint32_t lastLcdProbe=0,currentMillis=9876;
uint32_t millis(){return currentMillis;} void delayMicroseconds(int){}
struct Bus{int calls=0,failAt=0;uint8_t pending=0,values[400]={};void beginTransmission(int){}size_t write(uint8_t v){pending=v;return 1;}int endTransmission(){values[calls]=pending;calls++;return failAt==calls?4:0;}}Wire;
''' + function('lcdWriteExpander','bool') + function('requestLcdRecovery','void') + function('lcdRecoveryFailed','void') + function('lcdWriteNibble','bool') + function('lcdWriteByte','bool') + function('writeLcdLine','void') + r'''
extern "C" int check(){
  String previous;writeLcdLine(0,String("A"),previous);
  if(Wire.calls!=102 || previous.length()!=16)return 1;
  if(Wire.values[0]!=0x88 || Wire.values[1]!=0x8c || Wire.values[2]!=0x88 ||
     Wire.values[6]!=0x49 || Wire.values[7]!=0x4d || Wire.values[8]!=0x49)return 2;
  writeLcdLine(0,String("A"),previous);if(Wire.calls!=102)return 3;
  isOperationActive=true;String other;writeLcdLine(1,String("B"),other);
  if(Wire.calls!=102 || other.length())return 4;
  isOperationActive=false;Wire.failAt=Wire.calls+5;
  writeLcdLine(1,String("B"),other);
  if(Wire.calls!=107 || other.length() || !lcdRecoveryPending || !lcdProbeStarted || lastLcdProbe!=currentMillis)return 5;
  Wire.failAt=0;writeLcdLine(1,String("B"),other);if(Wire.calls!=107)return 6;
  // Every byte of a 16-character row can fail; stop immediately and never
  // claim that a partially written row was displayed successfully.
  for(int fail=1;fail<=102;fail++){
    Wire.calls=0;Wire.failAt=fail;lcdRecoveryPending=false;lcdProbeStarted=false;
    String unfinished;writeLcdLine(0,String("A"),unfinished);
    if(Wire.calls!=fail || unfinished.length() || !lcdRecoveryPending ||
       !lcdProbeStarted || lastLcdProbe!=currentMillis)return 7;
  }
  return 0;
}
'''
compiler = next((root/'.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'))
node = shutil.which('node') or next(str(p) for p in (Path(os.environ['LOCALAPPDATA'])/'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe'))
with tempfile.TemporaryDirectory() as tmp:
    cpp, wasm = Path(tmp)/'lcd_row.cpp', Path(tmp)/'lcd_row.wasm'
    cpp.write_text(harness, encoding='utf8')
    subprocess.run([str(compiler), '--target=wasm32-unknown-unknown', '-nostdlib', '-fno-exceptions', '-fno-rtti', '-fno-stack-protector', '-std=c++11', '-Wl,--no-entry', '-Wl,--export=check', str(cpp), '-o', str(wasm)], check=True, timeout=30)
    runner="const f=require('fs');WebAssembly.instantiate(f.readFileSync(process.argv[1]),{}).then(x=>{const n=x.instance.exports.check();console.log(n?'LCD row failed case '+n:'LCD checked row writes: 7 cases passed, including all 102 possible I2C failures');process.exitCode=n?1:0})"
    subprocess.run([node, '-e', runner, str(wasm)], check=True, timeout=15)
