#!/usr/bin/env python3
"""Exercise the production scheduler's bounded, read-only query retries."""
from pathlib import Path
import os, shutil, subprocess, tempfile

ROOT = Path(__file__).resolve().parents[1]
CANDIDATE = ROOT / 'SmartDose_Pi_Scheduler_Fix'
header = CANDIDATE / 'SchedulerQueryPolicy.h'
assert header.exists(), 'scheduler query policy is missing'

compiler = next((ROOT / '.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'))
node = shutil.which('node') or next(str(p) for p in (Path(os.environ['LOCALAPPDATA']) / 'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe'))
harness = r'''
#include "SchedulerQueryPolicy.h"
struct Attempt {
  int count=0; unsigned last=0; unsigned maximum=0; unsigned need=0;
  bool transportFail=false, active=false, overlap=false;
  ScheduleQueryResult operator()(unsigned capacity) {
    if(active) overlap=true;
    active=true; count++; last=capacity; if(capacity>maximum) maximum=capacity;
    ScheduleQueryResult result = transportFail ? SCHEDULE_QUERY_FAILED :
       capacity<need ? SCHEDULE_QUERY_NO_MEMORY : SCHEDULE_QUERY_COMPLETE;
    active=false; return result;
  }
};
extern "C" int run() {
  if(classifyScheduleResponse(200,false,true,true)!=SCHEDULE_QUERY_COMPLETE)return 6;
  if(classifyScheduleResponse(200,true,false,false)!=SCHEDULE_QUERY_NO_MEMORY)return 7;
  if(classifyScheduleResponse(401,true,false,false)!=SCHEDULE_QUERY_FAILED)return 8;
  if(classifyScheduleResponse(200,false,false,false)!=SCHEDULE_QUERY_FAILED)return 9;
  if(classifyScheduleResponse(200,false,true,false)!=SCHEDULE_QUERY_FAILED)return 10;
  Attempt small; small.need=1000;
  if(!runBoundedScheduleQuery(small)||small.count!=1||small.maximum>=49152||small.overlap)return 1;
#if ARDUINOJSON_VERSION_MAJOR >= 7
  Attempt noMemory; noMemory.need=12000;
  if(runBoundedScheduleQuery(noMemory)||noMemory.count!=1||noMemory.overlap)return 2;
#else
  Attempt medium; medium.need=12000;
  if(!runBoundedScheduleQuery(medium)||medium.count<2||medium.maximum>=49152||medium.overlap)return 2;
  Attempt maximum; maximum.need=49152;
  if(!runBoundedScheduleQuery(maximum)||maximum.last!=49152||maximum.overlap)return 3;
  Attempt tooLarge; tooLarge.need=49153;
  if(runBoundedScheduleQuery(tooLarge)||tooLarge.last!=49152||tooLarge.overlap)return 4;
#endif
  Attempt failed; failed.transportFail=true;
  if(runBoundedScheduleQuery(failed)||failed.count!=1||failed.overlap)return 5;
  return 0;
}
'''
with tempfile.TemporaryDirectory() as td:
    cpp, wasm = Path(td)/'query.cpp', Path(td)/'query.wasm'
    cpp.write_text(harness, encoding='utf-8')
    for version in (6, 7):
        subprocess.run([str(compiler), '--target=wasm32-unknown-unknown', '-nostdlib', '-fno-exceptions', '-fno-rtti', '-fno-stack-protector', '-std=c++11', f'-DARDUINOJSON_VERSION_MAJOR={version}', '-I', str(CANDIDATE), '-Wl,--no-entry', '-Wl,--export=run', str(cpp), '-o', str(wasm)], check=True, timeout=45)
        runner="const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(({instance})=>{const r=instance.exports.run();console.log(r?'scheduler query policy failed case '+r:'scheduler query policy passed');process.exit(r);})"
        subprocess.run([node, '-e', runner, str(wasm)], check=True, timeout=15)
        print(f'ArduinoJson {version} policy verified',flush=True)
