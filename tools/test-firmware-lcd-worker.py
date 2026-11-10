from pathlib import Path
import importlib.util,os,shutil,subprocess,sys
root=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('lcd_worker_parser',root/'tools/test-firmware-local.py');p=importlib.util.module_from_spec(spec);sys.modules[spec.name]=p;spec.loader.exec_module(p)
s=(root/'SmartDose.ino').read_text(encoding='utf8');f=p.functions_for(p.tokens_for(s))['attemptLcdInitRecovery'];function='bool '+s[f.name_offset:f.brace_end+1]
harness=r'''
using uint32_t=unsigned int;
namespace std{enum memory_order{memory_order_acquire,memory_order_release};}
struct Atomic{uint32_t v=0;uint32_t load(std::memory_order){return v;}void store(uint32_t x,std::memory_order){v=x;}};
Atomic lcdFaultGeneration,lcdHandledGeneration,lcdFullInitCompleted;
bool gateBusy=false,mutexBusy=false,probePresent=true,failSecondProbe=false,newFaultDuringInit=false;
int gates=0,unlocks=0,probes=0,inits=0,backlights=0,clocks=0,timeouts=0;
const int LCD_ADDR=0x27;
bool tryBeginNetwork(){if(gateBusy)return false;gateBusy=true;gates++;return true;}
void endNetworkGate(){gateBusy=false;}
bool i2cTryLock(){if(mutexBusy)return false;mutexBusy=true;return true;}
void i2cUnlock(){mutexBusy=false;unlocks++;}
bool i2cProbeLocked(int){probes++;return probePresent&&!(failSecondProbe&&(probes%2==0));}
struct Lcd{void init(){inits++;if(newFaultDuringInit)lcdFaultGeneration.v++;}void backlight(){backlights++;}}lcd;
struct Bus{void setClock(int v){if(v==100000)clocks++;}void setTimeOut(int v){if(v==50)timeouts++;}}Wire;
struct Logger{void println(const char*){}}Serial;
''' +function+r'''
extern "C" int run(){
 if(attemptLcdInitRecovery()||gates||inits)return 1;
 lcdFaultGeneration.v=1;gateBusy=true;if(attemptLcdInitRecovery()||inits||!gateBusy)return 2;
 gateBusy=false;mutexBusy=true;if(attemptLcdInitRecovery()||inits||gateBusy||!mutexBusy)return 3;
 mutexBusy=false;probePresent=false;if(attemptLcdInitRecovery()||inits||gateBusy||mutexBusy)return 4;
 probePresent=true;probes=0;failSecondProbe=true;
 if(attemptLcdInitRecovery()||inits!=1||lcdHandledGeneration.v||gateBusy||mutexBusy)return 5;
 failSecondProbe=false;probes=0;
 if(!attemptLcdInitRecovery()||inits!=2||lcdHandledGeneration.v!=1||lcdFullInitCompleted.v!=1||gateBusy||mutexBusy)return 6;
 if(clocks!=2||timeouts!=2||backlights!=2)return 7;
 lcdFaultGeneration.v=2;newFaultDuringInit=true;probes=0;
 if(!attemptLcdInitRecovery()||lcdHandledGeneration.v!=2||lcdFaultGeneration.v!=3)return 8;
 return 0;
}
'''
clang=next((root/'.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'),None);node=shutil.which('node') or next((str(q) for q in (Path(os.environ['LOCALAPPDATA'])/'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe')),None)
if not clang or not node:raise SystemExit('NDK clang and Node required')
out=root/'.tools/firmware-local-tests';out.mkdir(parents=True,exist_ok=True);cpp=out/'lcd-worker.cpp';wasm=out/'lcd-worker.wasm';cpp.write_text(harness,encoding='utf8')
subprocess.run([str(clang),'--target=wasm32-unknown-unknown','-nostdlib','-fno-exceptions','-fno-rtti','-fno-stack-protector','-std=c++11','-Wl,--no-entry','-Wl,--export=run',str(cpp),'-o',str(wasm)],check=True,timeout=30)
runner="const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(x=>{let n=x.instance.exports.run();if(n){console.error('LCD worker case '+n+' failed');process.exitCode=1}else console.log('Actual C++ LCD initialization arbitration: 8 cases passed')})"
subprocess.run([node,'-e',runner,str(wasm)],check=True,timeout=15)
