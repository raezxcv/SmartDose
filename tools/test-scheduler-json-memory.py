#!/usr/bin/env python3
"""Exercise bounded scheduler policy using real 32-bit ArduinoJson v6 parsing."""
from pathlib import Path
import json, os, shutil, subprocess, tempfile

ROOT = Path(__file__).resolve().parents[1]
CANDIDATE = ROOT / 'SmartDose_Pi_Scheduler_Fix'
ARDUINO_JSON = ROOT / '.tools/arduino-user/libraries/ArduinoJson/src'
PICO = ROOT / '.tools/arduino-data/packages/esp32/tools/esp-x32/2507/picolibc/include'
compiler = next((ROOT / '.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'))
node = shutil.which('node') or next(str(p) for p in (Path(os.environ['LOCALAPPDATA'])/'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe'))

cpp = r'''
#define ARDUINOJSON_ENABLE_STD_STREAM 0
#define ARDUINOJSON_ENABLE_STD_STRING 0
#include <ArduinoJson.h>
#include "SchedulerQueryPolicy.h"
static char input[200000];
alignas(16) static unsigned char pool[50000];
static int outstanding, overlapping, attempts, actions, expectedRows, status, maximum, lastCapacity;
struct TrackedAllocator {
  void* allocate(size_t n) {
    if (outstanding) { overlapping++; return nullptr; }
    if (n > sizeof(pool)) return nullptr;
    outstanding=1; return pool;
  }
  void deallocate(void* p) { if(p) outstanding=0; }
  void* reallocate(void* p, size_t n) { return n <= sizeof(pool) ? p : nullptr; }
};
struct Attempt {
  ScheduleQueryResult operator()(unsigned capacity) {
    attempts++; lastCapacity=capacity;
    if(int(capacity)>maximum) maximum=int(capacity);
    if(status != 200) return classifyScheduleResponse(status,false,false,false);
    ArduinoJson::BasicJsonDocument<TrackedAllocator> document(capacity);
    const DeserializationError error=deserializeJson(document, static_cast<const char*>(input));
    ScheduleQueryResult result=classifyScheduleResponse(status,error==DeserializationError::NoMemory,
      !error,document.is<JsonArray>());
    if(result==SCHEDULE_QUERY_COMPLETE) {
      if(int(document.as<JsonArray>().size()) != expectedRows) return SCHEDULE_QUERY_FAILED;
      actions++; // Represents moving on to the pre-existing guarded scan, not dispensing.
    }
    return result;
  }
};
extern "C" char* buffer(){return input;}
extern "C" int run(int code,int rows,int expectSuccess,int minAttempts,int maxAttempts,int maxCapacity) {
  outstanding=overlapping=attempts=actions=maximum=lastCapacity=0;
  status=code; expectedRows=rows;
  Attempt attempt;
  bool result=runBoundedScheduleQuery(attempt);
  if(int(result)!=expectSuccess) return 1;
  if(attempts<minAttempts || attempts>maxAttempts) return 2;
  if(maximum>maxCapacity || overlapping || outstanding) return 3;
  if(actions!=expectSuccess) return 4;
  return 0;
}
'''
js = r'''
const fs=require('fs');
const bytes=fs.readFileSync(process.argv[2]); let mem;
const env={strlen:(p)=>{const a=new Uint8Array(mem.buffer);let n=0;while(a[p+n])n++;return n;}};
WebAssembly.instantiate(bytes,{env}).then(({instance})=>{
 const e=instance.exports;mem=e.memory;
 function check(name,text,status,rows,ok,min,max,cap){
   const bytes=Buffer.from(text+'\0');new Uint8Array(mem.buffer,e.buffer(),bytes.length).set(bytes);
   const r=e.run(status,rows,ok,min,max,cap);if(r)throw Error(name+': '+r);
 }
 const rows=n=>Array.from({length:n},(_,i)=>({document:{name:'schedule-'+i,updateTime:'2026-11-09T05:00:00Z',fields:{
  patientUid:{stringValue:'patient-'+i},deviceId:{stringValue:'device'},
  compCode:{stringValue:'C7'},medicationName:{stringValue:'medicine-'+i},
  dosage:{stringValue:'dose-'+i},frequency:{stringValue:'Once'},isActive:{booleanValue:true},
  scheduledTime:{timestampValue:'2026-11-09T05:55:00Z'}}}}));
 check('empty',JSON.stringify([]),200,0,1,1,1,8192);
 check('one',JSON.stringify(rows(1)),200,1,1,1,1,8192);
 check('medium escalation',JSON.stringify(rows(35)),200,35,1,2,4,49152);
 check('50 schedule responses',JSON.stringify(rows(50)),200,50,1,2,4,49152);
 check('51st row is not silently omitted',JSON.stringify(rows(51)),200,51,1,2,4,49152);
 check('too large',JSON.stringify(rows(140)),200,140,0,4,4,49152);
 check('malformed','[{',200,0,0,1,1,8192);
 check('unexpected object','{}',200,0,0,1,1,8192);
 check('transport failed','[]',401,0,0,1,1,8192);
 console.log('Real ArduinoJson 6 scheduler bounded-query integration passed: 9 cases');
}).catch(e=>{console.error(e.message);process.exit(1)});
'''

with tempfile.TemporaryDirectory() as td:
    source=Path(td)/'schedule_json.cpp'; wasm=Path(td)/'schedule_json.wasm'; runner=Path(td)/'run.cjs'
    source.write_text(cpp,encoding='utf-8');runner.write_text(js,encoding='utf-8')
    subprocess.run([str(compiler),'--target=wasm32-unknown-unknown','-nostdlib','-fno-exceptions','-fno-rtti','-fno-stack-protector','-std=c++11','-D__IEEE_LITTLE_ENDIAN','-I',str(PICO),'-I',str(ARDUINO_JSON),'-I',str(CANDIDATE),'-Wl,--no-entry','-Wl,--export=run','-Wl,--export=buffer','-Wl,--export-memory','-Wl,--allow-undefined',str(source),'-o',str(wasm)],check=True,timeout=45)
    subprocess.run([node,str(runner),str(wasm)],check=True,timeout=20)
