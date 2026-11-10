from pathlib import Path
import importlib.util, os, shutil, subprocess, sys
root=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('parser',root/'tools/test-firmware-local.py'); p=importlib.util.module_from_spec(spec); sys.modules[spec.name]=p; spec.loader.exec_module(p)
s=(root/'SmartDose.ino').read_text(encoding='utf8'); f=p.functions_for(p.tokens_for(s))['initializationReady']
source=r'''
struct CloudStatus {bool wifi; bool authenticated;};
bool carouselHomed=false; void* cloudStatusQueue=(void*)1; bool available=true; CloudStatus cloud={}; const int pdTRUE=1;
int xQueuePeek(void*,CloudStatus* out,int){*out=cloud;return available?1:0;}
'''+'bool '+s[f.name_offset:f.brace_end+1]+r'''
extern "C" int run(){
 if(initializationReady())return 1;
 carouselHomed=true; if(!initializationReady())return 2;
 cloud.wifi=true; if(!initializationReady())return 3;
 cloud.authenticated=true; if(!initializationReady())return 4;
 available=false; if(!initializationReady())return 5;
 available=true;cloudStatusQueue=nullptr; if(!initializationReady())return 6;
 cloudStatusQueue=(void*)1;carouselHomed=false;if(initializationReady())return 7;
 return 0;
}
'''
clang=next((root/'.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'),None)
node=shutil.which('node') or next((str(q) for q in (Path(os.environ['LOCALAPPDATA'])/'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe')),None)
if not clang or not node: raise SystemExit('NDK clang and Node required')
out=root/'.tools/firmware-local-tests';out.mkdir(parents=True,exist_ok=True);cpp=out/'initialization.cpp';wasm=out/'initialization.wasm';cpp.write_text(source,encoding='utf8')
subprocess.run([str(clang),'--target=wasm32-unknown-unknown','-nostdlib','-fno-exceptions','-fno-rtti','-fno-stack-protector','-std=c++11','-Wl,--no-entry','-Wl,--export=run',str(cpp),'-o',str(wasm)],check=True,timeout=30)
runner="const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(x=>{let n=x.instance.exports.run();if(n){console.error('readiness case '+n+' failed');process.exitCode=1}else console.log('Actual C++ startup readiness: 7 cases passed')})"
subprocess.run([node,'-e',runner,str(wasm)],check=True,timeout=15)
