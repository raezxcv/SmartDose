from pathlib import Path
import importlib.util,os,shutil,subprocess,sys
root=Path(__file__).resolve().parents[1];s=(root/'SmartDose.ino').read_text(encoding='utf8');loop=s.split('void cloudTask(void* parameter) {',1)[1]
if 'serviceCloudHeartbeat(' not in loop or loop.index('serviceCloudHeartbeat(')>loop.index('checkHardwareCommands()'):raise SystemExit('Heartbeat not prioritized')
spec=importlib.util.spec_from_file_location('parser',root/'tools/test-firmware-local.py');p=importlib.util.module_from_spec(spec);sys.modules[spec.name]=p;spec.loader.exec_module(p);f=p.functions_for(p.tokens_for(s))['serviceCloudHeartbeat']
source=r'''using uint32_t=unsigned int;uint32_t tick=1000;int calls=0;bool result=false;uint32_t millis(){return tick;}bool pushHeartbeat(){calls++;return result;}
'''+'void '+s[f.name_offset:f.brace_end+1]+r'''
extern "C" int run(){uint32_t last=0;bool attempted=false,success=false;serviceCloudHeartbeat(last,attempted,success);if(calls!=1||success||last!=1000)return 1;tick=5999;serviceCloudHeartbeat(last,attempted,success);if(calls!=1)return 2;tick=6000;result=true;serviceCloudHeartbeat(last,attempted,success);if(calls!=2||!success)return 3;tick=35999;serviceCloudHeartbeat(last,attempted,success);if(calls!=2)return 4;tick=36000;serviceCloudHeartbeat(last,attempted,success);if(calls!=3)return 5;last=0xffffff00u;tick=0x7500;serviceCloudHeartbeat(last,attempted,success);if(calls!=4)return 6;return 0;}
'''
clang=next((root/'.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'),None);node=shutil.which('node') or next((str(q) for q in (Path(os.environ['LOCALAPPDATA'])/'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe')),None)
if not clang or not node:raise SystemExit('NDK clang and Node required')
out=root/'.tools/firmware-local-tests';out.mkdir(parents=True,exist_ok=True);cpp=out/'heartbeat.cpp';wasm=out/'heartbeat.wasm';cpp.write_text(source,encoding='utf8')
subprocess.run([str(clang),'--target=wasm32-unknown-unknown','-nostdlib','-fno-exceptions','-fno-rtti','-fno-stack-protector','-std=c++11','-Wl,--no-entry','-Wl,--export=run',str(cpp),'-o',str(wasm)],check=True,timeout=30)
runner="const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(x=>{let n=x.instance.exports.run();if(n){console.error('heartbeat case '+n+' failed');process.exitCode=1}else console.log('Actual heartbeat retry and priority: 6 cases passed')})"
subprocess.run([node,'-e',runner,str(wasm)],check=True,timeout=15)
