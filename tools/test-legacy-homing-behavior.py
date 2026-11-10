#!/usr/bin/env python3
"""Run the real legacy homing function against a simulated Hall sensor."""
from pathlib import Path
import os
import subprocess
import tempfile

root = Path(__file__).resolve().parents[1]
source = (root / "SmartDose1.6.ino").read_text(encoding="utf-8-sig")
start = source.index("bool homeCarousel() {")
end = start
depth = 0
for end in range(source.index("{", start), len(source)):
    if source[end] == "{": depth += 1
    if source[end] == "}":
        depth -= 1
        if not depth: break
function = source[start:end + 1]
harness = r'''
using uint32_t = unsigned int;
const int ENABLE_PIN=23, DIR_PIN=5, HIGH=1, LOW=0, STEP_DELAY_US=800;
const bool HOMING_DIR=HIGH;
bool carouselHomed=false; int currentSlot=1;
int direction=HIGH, position=0, pulses=0, hallMode=0;
struct { void println(const char*) {} } Serial;
void digitalWrite(int pin, int value) { if(pin==DIR_PIN) direction=value; }
void waitForLocalHardware(int) {}
bool magnetPresent() { return hallMode==1 ? true : hallMode==2 ? false : position<=10; }
void pulseStepper(unsigned int, uint32_t) {
  position=(position+(direction==HIGH?1:3199))%3200; pulses++;
}
''' + function + r'''
extern "C" int check() {
  carouselHomed=true; currentSlot=1; position=0; pulses=0; hallMode=0;
  if(!homeCarousel() || !carouselHomed || currentSlot!=1 || position!=0 || pulses>32) return 1;
  carouselHomed=true; currentSlot=1; position=0; pulses=0; hallMode=1;
  if(homeCarousel() || carouselHomed || pulses>800) return 2;
  carouselHomed=false; currentSlot=1; position=0; pulses=0; hallMode=0;
  if(!homeCarousel() || !carouselHomed || currentSlot!=1 || position!=0 || pulses>32) return 3;
  carouselHomed=false; currentSlot=1; position=20; pulses=0; hallMode=2;
  if(homeCarousel() || carouselHomed || pulses!=20001) return 4;
  carouselHomed=false; currentSlot=1; position=0; pulses=0; hallMode=1;
  if(homeCarousel() || carouselHomed || pulses>800) return 5;
  return 0;
}
'''
compiler = next((root / '.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'))
node = next((str(p) for p in (Path(os.environ['LOCALAPPDATA']) / 'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe')))
with tempfile.TemporaryDirectory() as tmp:
    cpp, wasm = Path(tmp)/'homing.cpp', Path(tmp)/'homing.wasm'
    cpp.write_text(harness, encoding='utf8')
    subprocess.run([str(compiler), '--target=wasm32-unknown-unknown', '-nostdlib', '-fno-exceptions', '-fno-rtti', '-fno-stack-protector', '-std=c++11', '-O0', '-Wl,--no-entry', '-Wl,--export=check', str(cpp), '-o', str(wasm)], check=True, timeout=30)
    runner = "const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(x=>{const r=x.instance.exports.check();console.log('Homing simulation:',r?'FAILED case '+r:'passed');process.exit(r);});"
    subprocess.run([node, '-e', runner, str(wasm)], check=True, timeout=15)
