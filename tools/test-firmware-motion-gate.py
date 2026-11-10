from pathlib import Path
import os,shutil,subprocess
root=Path(__file__).resolve().parents[1]
s=(root/'SmartDose.ino').read_text(encoding='utf8')
a=s.index('class MotionNetworkGuard {');b=s.index('\nvoid endNetworkGate()',a)
code=s[a:b]
harness=r'''
using uint32_t=unsigned int;using TickType_t=unsigned int;
#define pdMS_TO_TICKS(x) (x)
namespace std { enum memory_order {memory_order_acquire,memory_order_release}; }
struct AtomicBool {bool value=false;void store(bool v,std::memory_order){value=v;}bool load(std::memory_order){return value;}} motionWanted;
void* motionNetworkMutex=(void*)1;const int pdTRUE=1;
uint32_t now=0;bool locked=false,flipOnTake=false;int sosCalls=0,releaseAfter=0;
uint32_t millis(){return now;}
int xSemaphoreTake(void* handle,TickType_t ticks){
 if(!handle)return 0;
 if(locked){now+=ticks;return 0;}
 locked=true;if(flipOnTake&&ticks==0){motionWanted.value=true;flipOnTake=false;}return 1;
}
void xSemaphoreGive(void*){locked=false;}
void serviceLocalEmergencyButton(){sosCalls++;if(releaseAfter&&sosCalls==releaseAfter)locked=false;}
''' +code+r'''
extern "C" int run(){
 if(!tryBeginNetwork()||!locked)return 1;
 {MotionNetworkGuard motion;releaseAfter=3;if(!motion.acquire()||!motion.held||sosCalls!=3)return 2;
  if(!locked||!motionWanted.value||tryBeginNetwork())return 3;}
 if(locked||motionWanted.value)return 4;
 if(!tryBeginNetwork()||!locked)return 5;
 releaseAfter=0;now=0;sosCalls=0;
 {MotionNetworkGuard motion;if(motion.acquire()||motion.held||now<9000||sosCalls==0)return 6;}
 if(!locked||motionWanted.value)return 7;
 locked=false;motionNetworkMutex=nullptr;
 {MotionNetworkGuard motion;if(motion.acquire()||motion.held)return 8;}
 if(motionWanted.value)return 9;
 motionNetworkMutex=(void*)1;flipOnTake=true;
 if(tryBeginNetwork()||locked||!motionWanted.value)return 10;
 motionWanted.value=false;if(!tryBeginNetwork()||!locked)return 11;
 return 0;
}
'''
clang=next((root/'.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'),None)
node=shutil.which('node') or next((str(p) for p in (Path(os.environ['LOCALAPPDATA'])/'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe')),None)
if not clang or not node:raise SystemExit('NDK clang and Node required')
out=root/'.tools/firmware-local-tests';out.mkdir(parents=True,exist_ok=True);cpp=out/'motion-gate.cpp';wasm=out/'motion-gate.wasm';cpp.write_text(harness,encoding='utf8')
subprocess.run([str(clang),'--target=wasm32-unknown-unknown','-nostdlib','-fno-exceptions','-fno-rtti','-fno-stack-protector','-std=c++11','-Wl,--no-entry','-Wl,--export=run',str(cpp),'-o',str(wasm)],check=True,timeout=30)
runner="const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(x=>{const n=x.instance.exports.run();if(n){console.error('Motion gate case '+n+' failed');process.exitCode=1}else console.log('Actual C++ motion/network arbitration: 13 cases passed')})"
subprocess.run([node,'-e',runner,str(wasm)],check=True,timeout=15)
