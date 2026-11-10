from pathlib import Path
import os,shutil,subprocess
root=Path(__file__).resolve().parents[1]
s=(root/'SmartDose.ino').read_text(encoding='utf-8-sig')
a=s.index('  CloudAck ack = {};',s.index('void processCloudMessages() {'))
b=s.index('  if (!localEventInFlight && localOutbox.count',a)
block=s[a:b]
harness=r'''
using uint8_t=unsigned char;using uint16_t=unsigned short;using uint32_t=unsigned int;using size_t=unsigned long;
extern "C" void* memcpy(void*d,const void*s,size_t n){auto*a=(uint8_t*)d;auto*b=(const uint8_t*)s;for(size_t i=0;i<n;i++)a[i]=b[i];return d;}
extern "C" void* memset(void*d,int c,size_t n){auto*a=(uint8_t*)d;for(size_t i=0;i<n;i++)a[i]=(uint8_t)c;return d;}
int strcmp(const char*a,const char*b){while(*a&&*a==*b){a++;b++;}return (unsigned char)*a-(unsigned char)*b;}
struct CloudAck {int slot;bool discardedOwner;uint32_t stockRevision;char eventId[16];};
struct Event {char id[16];};struct Outbox {int count;Event entries[4];}localOutbox;
uint32_t stockRevision[11]={};uint16_t dirtyStockMask=0;bool localEventInFlight=false;
CloudAck pending[3];int head=0,tail=0,stateSaves=0,outboxSaves=0,publishes=0;void* cloudAckQueue=(void*)1;
const int pdTRUE=1;
int xQueueReceive(void*,CloudAck*out,int){if(head==tail)return 0;*out=pending[head++];return 1;}
void saveLocalState(){stateSaves++;}void saveLocalOutbox(){outboxSaves++;}void publishLocalSnapshot(){publishes++;}
struct Log{void println(const char*){}}Serial;
void processAck(){
''' +block+r'''
}
void reset(){head=tail=stateSaves=outboxSaves=publishes=0;localOutbox={};dirtyStockMask=0;localEventInFlight=false;}
extern "C" int run(){
 reset();stockRevision[1]=8;dirtyStockMask=2;localOutbox={1,{{"e1"}}};localEventInFlight=true;
 pending[tail++]={1,false,8,"e1"};pending[tail++]={1,false,8,"e1"};processAck();
 if(head!=1||dirtyStockMask||stateSaves!=1||outboxSaves!=1||localOutbox.count||localEventInFlight)return 1;
 processAck();if(head!=2||stateSaves!=1||outboxSaves!=1||publishes!=2)return 2;
 reset();stockRevision[1]=9;dirtyStockMask=2;localOutbox={1,{{"e2"}}};localEventInFlight=true;
 pending[tail++]={1,false,8,"e2"};processAck();if(dirtyStockMask!=2||stateSaves||outboxSaves!=1||localOutbox.count)return 3;
 reset();stockRevision[1]=8;dirtyStockMask=2;localOutbox={1,{{"e3"}}};localEventInFlight=true;
 pending[tail++]={1,true,8,"e3"};processAck();if(dirtyStockMask!=2||stateSaves||outboxSaves!=1||localOutbox.count)return 4;
 reset();stockRevision[1]=8;dirtyStockMask=2;localOutbox={1,{{"e4"}}};localEventInFlight=true;
 pending[tail++]={1,false,8,"other"};processAck();if(dirtyStockMask||stateSaves!=1||outboxSaves||localOutbox.count!=1||!localEventInFlight)return 5;
 return 0;
}
'''
clang=next((root/'.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'),None)
node=shutil.which('node') or next((str(p) for p in (Path(os.environ['LOCALAPPDATA'])/'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe')),None)
if not clang or not node:raise SystemExit('NDK clang and Node required')
out=root/'.tools/firmware-local-tests';out.mkdir(parents=True,exist_ok=True);cpp=out/'sync-ack.cpp';wasm=out/'sync-ack.wasm';cpp.write_text(harness,encoding='utf8')
subprocess.run([str(clang),'--target=wasm32-unknown-unknown','-nostdlib','-fno-exceptions','-fno-rtti','-fno-stack-protector','-std=c++11','-Wl,--no-entry','-Wl,--export=run',str(cpp),'-o',str(wasm)],check=True,timeout=30)
runner="const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(x=>{const n=x.instance.exports.run();if(n){console.error('Sync ack case '+n+' failed');process.exitCode=1}else console.log('Actual C++ sync acknowledgement: 5 cases passed')})"
subprocess.run([node,'-e',runner,str(wasm)],check=True,timeout=15)
