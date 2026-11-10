from pathlib import Path
import importlib.util,os,shutil,subprocess,sys
root=Path(__file__).resolve().parents[1];s=(root/'SmartDose.ino').read_text(encoding='utf8');spec=importlib.util.spec_from_file_location('parser',root/'tools/test-firmware-local.py');p=importlib.util.module_from_spec(spec);sys.modules[spec.name]=p;spec.loader.exec_module(p);f=p.functions_for(p.tokens_for(s))
if 'serviceDeviceRegistration' not in f:raise SystemExit('registration retry helper missing')
a=f['serviceDeviceRegistration'];source=r'''using uint32_t=unsigned int;uint32_t tick=1000;int calls=0;bool result=false;uint32_t millis(){return tick;}bool deviceAutoRegister(){calls++;return result;}
'''+'void '+s[a.name_offset:a.brace_end+1]+r'''
extern "C" int run(){uint32_t last=0;bool attempted=false,registered=false;serviceDeviceRegistration(last,attempted,registered);if(calls!=1||registered||last!=1000)return 1;tick=5999;serviceDeviceRegistration(last,attempted,registered);if(calls!=1)return 2;tick=6000;result=true;serviceDeviceRegistration(last,attempted,registered);if(calls!=2||!registered)return 3;tick=20000;serviceDeviceRegistration(last,attempted,registered);if(calls!=2)return 4;registered=false;last=0xffffff00u;tick=0x1300;serviceDeviceRegistration(last,attempted,registered);if(calls!=3)return 5;return 0;}
'''
clang=next((root/'.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'),None);node=shutil.which('node') or next((str(q) for q in (Path(os.environ['LOCALAPPDATA'])/'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe')),None)
if not clang or not node:raise SystemExit('NDK clang and Node required')
out=root/'.tools/firmware-local-tests';out.mkdir(parents=True,exist_ok=True);cpp=out/'registration.cpp';wasm=out/'registration.wasm';cpp.write_text(source,encoding='utf8')
subprocess.run([str(clang),'--target=wasm32-unknown-unknown','-nostdlib','-fno-exceptions','-fno-rtti','-fno-stack-protector','-std=c++11','-Wl,--no-entry','-Wl,--export=run',str(cpp),'-o',str(wasm)],check=True,timeout=30)
runner="const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(x=>{let n=x.instance.exports.run();if(n){console.error('registration case '+n+' failed');process.exitCode=1}else console.log('Actual registration retry: 5 cases passed')})"
subprocess.run([node,'-e',runner,str(wasm)],check=True,timeout=15)
