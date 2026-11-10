#!/usr/bin/env python3
"""Verify real ArduinoJson 7 auto-growth uses one attempt and fails safely."""
from pathlib import Path
import os, shutil, subprocess, tempfile

ROOT=Path(__file__).resolve().parents[1]
CANDIDATE=ROOT/'SmartDose_Pi_Scheduler_Fix'
ARDUINO_JSON=ROOT/'.tools/arduinojson7/ArduinoJson-7.4.3/src'
PICO=ROOT/'.tools/arduino-data/packages/esp32/tools/esp-x32/2507/picolibc/include'
compiler=next((ROOT/'.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'))
node=shutil.which('node') or next(str(p) for p in (Path(os.environ['LOCALAPPDATA'])/'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe'))
cpp=r'''
#define ARDUINOJSON_ENABLE_STD_STREAM 0
#define ARDUINOJSON_ENABLE_STD_STRING 0
#include <ArduinoJson.h>
#include "SchedulerQueryPolicy.h"
static char input[200000];
alignas(16) static unsigned char arena[400000];
struct alignas(16) Header { size_t n; };
static size_t used, offset, budget;
static int live, attempts, actions, expectedRows, status;
class TrackedAllocator: public ArduinoJson::Allocator {
 public:
  void* allocate(size_t n) override {
    if (n > budget-used || offset+sizeof(Header)+n+16>sizeof(arena)) return nullptr;
    offset=(offset+15)&~size_t(15);
    Header* h=reinterpret_cast<Header*>(arena+offset);h->n=n;
    offset+=sizeof(Header)+n;used+=n;live++;return h+1;
  }
  void deallocate(void* p) override {
    if(!p)return;Header* h=static_cast<Header*>(p)-1;used-=h->n;live--;
  }
  void* reallocate(void* p,size_t n) override {
    if(!p)return allocate(n);
    if(n==0){deallocate(p);return nullptr;}
    Header* old=static_cast<Header*>(p)-1;size_t previous=old->n;
    // Allocate while honoring actual peak usage, just as realloc may need to.
    void* replacement=allocate(n);if(!replacement)return nullptr;
    size_t copy=previous<n?previous:n;
    for(size_t i=0;i<copy;i++)static_cast<unsigned char*>(replacement)[i]=static_cast<unsigned char*>(p)[i];
    deallocate(p);return replacement;
  }
};
struct Attempt {
 ScheduleQueryResult operator()(unsigned) {
   attempts++;
   if(status!=200)return classifyScheduleResponse(status,false,false,false);
   TrackedAllocator allocator;JsonDocument document(&allocator);
   const DeserializationError error=deserializeJson(document,static_cast<const char*>(input));
   const ScheduleQueryResult result=classifyScheduleResponse(status,error==DeserializationError::NoMemory,!error,document.is<JsonArray>());
   if(result==SCHEDULE_QUERY_COMPLETE) {
     if(int(document.as<JsonArray>().size())!=expectedRows)return SCHEDULE_QUERY_FAILED;
     actions++;
   }
   return result;
 }
};
extern "C" char* buffer(){return input;}
extern "C" int run(int code,int rows,int limit,int expected) {
 used=offset=0;budget=limit;live=attempts=actions=0;status=code;expectedRows=rows;
 Attempt attempt;bool ok=runBoundedScheduleQuery(attempt);
 if(int(ok)!=expected)return 1;
 if(attempts!=1)return 2;
 if(live||used)return 3;
 if(actions!=expected)return 4;
 return 0;
}
'''
js=r'''
const fs=require('fs');let mem;
const env={__cxa_pure_virtual:()=>{throw Error('pure virtual method invoked')},strlen:p=>{const a=new Uint8Array(mem.buffer);let n=0;while(a[p+n])n++;return n;},
 memcpy:(d,s,n)=>{new Uint8Array(mem.buffer).copyWithin(d,s,s+n);return d;},
 memmove:(d,s,n)=>{new Uint8Array(mem.buffer).copyWithin(d,s,s+n);return d;},
 memset:(d,v,n)=>{new Uint8Array(mem.buffer).fill(v,d,d+n);return d;}};
WebAssembly.instantiate(fs.readFileSync(process.argv[2]),{env}).then(({instance})=>{
 const e=instance.exports;mem=e.memory;
 function check(name,text,status,rows,budget,expected){let b=Buffer.from(text+'\0');new Uint8Array(mem.buffer,e.buffer(),b.length).set(b);let r=e.run(status,rows,budget,expected);if(r)throw Error(name+': '+r)}
 const rows=n=>Array.from({length:n},(_,i)=>({document:{name:'schedule-'+i,fields:{patientUid:{stringValue:'patient-'+i},deviceId:{stringValue:'device'},compCode:{stringValue:'C7'},medicationName:{stringValue:'medicine-'+i},dosage:{stringValue:'dose-'+i},frequency:{stringValue:'Once'},isActive:{booleanValue:true},scheduledTime:{timestampValue:'2026-11-09T05:55:00Z'}}}}));
 check('empty','[]',200,0,100000,1);
 check('50 rows auto-grow',JSON.stringify(rows(50)),200,50,100000,1);
 check('real allocation failure',JSON.stringify(rows(20)),200,20,1024,0);
 check('malformed','[{',200,0,100000,0);
 check('unexpected object','{}',200,0,100000,0);
 check('auth error','[]',401,0,100000,0);
 console.log('Real ArduinoJson 7 one-attempt integration passed: 6 cases');
}).catch(e=>{console.error(e.message);process.exit(1)});
'''
with tempfile.TemporaryDirectory() as td:
 source=Path(td)/'schedule_json7.cpp';wasm=Path(td)/'schedule_json7.wasm';runner=Path(td)/'run.cjs'
 source.write_text(cpp,encoding='utf-8');runner.write_text(js,encoding='utf-8')
 subprocess.run([str(compiler),'--target=wasm32-unknown-unknown','-nostdlib','-fno-exceptions','-fno-rtti','-fno-stack-protector','-std=c++11','-D__IEEE_LITTLE_ENDIAN','-I',str(PICO),'-I',str(ARDUINO_JSON),'-I',str(CANDIDATE),'-Wl,--no-entry','-Wl,--export=run','-Wl,--export=buffer','-Wl,--export-memory','-Wl,--allow-undefined',str(source),'-o',str(wasm)],check=True,timeout=45)
 subprocess.run([node,str(runner),str(wasm)],check=True,timeout=20)
