from pathlib import Path
import importlib.util,os,shutil,subprocess,sys
root=Path(__file__).resolve().parents[1];spec=importlib.util.spec_from_file_location('i2c_lock_parser',root/'tools/test-firmware-local.py');p=importlib.util.module_from_spec(spec);sys.modules[spec.name]=p;spec.loader.exec_module(p)
s=(root/'SmartDose.ino').read_text(encoding='utf8');f=p.functions_for(p.tokens_for(s))
if 'decodeRtcBcd' not in f:raise SystemExit('RTC checked-read helper is missing')
def fun(n,t):
 x=f[n];return t+' '+s[x.name_offset:x.brace_end+1]+'\n'
harness=r'''
using uint8_t=unsigned char;using uint16_t=unsigned short;using uint32_t=unsigned int;using size_t=unsigned long;
namespace std{enum memory_order{memory_order_release};}
struct Atomic{int value=0;void fetch_add(int n,std::memory_order){value+=n;}}lcdFaultGeneration;
void* i2cMutex=(void*)1;const int pdTRUE=1;bool mutexTaken=false;int status=0,address=-1,reads=0,count=7,index=0;bool rtcReady=true;
int xSemaphoreTake(void*p,int){if(!p||mutexTaken)return 0;mutexTaken=true;return 1;}void xSemaphoreGive(void*){mutexTaken=false;}
uint8_t rtcData[7]={0x00,0x30,0x14,0x02,0x02,0x11,0x26};
struct Bus{void beginTransmission(uint8_t a){address=a;}size_t write(uint8_t){return 1;}int endTransmission(){return status;}size_t requestFrom(uint8_t a,size_t,bool){address=a;index=0;return count;}int available(){return count-index;}int read(){reads++;return rtcData[index++];}}Wire;
struct DateTime{int year,month,day,hour,minute,second;DateTime(int y,int m,int d,int h,int n,int s):year(y),month(m),day(d),hour(h),minute(n),second(s){}bool isValid()const{return year>=2000&&year<=2099&&month>=1&&month<=12&&day>=1&&day<=31&&hour<24&&minute<60&&second<60;}uint32_t unixtime()const{return 1800000000u+(uint32_t)hour;}};
''' +fun('i2cTryLock','bool')+fun('i2cUnlock','void')+fun('i2cProbeLocked','bool')+fun('decodeRtcBcd','bool')+fun('readRtcEpochLocked','bool')+fun('readRtcEpoch','bool')+r'''
extern "C" int run(){uint32_t epoch=0;
 rtcReady=false;if(readRtcEpoch(epoch)||reads||mutexTaken)return 1;
 rtcReady=true;mutexTaken=true;if(readRtcEpoch(epoch)||reads||!mutexTaken)return 2;
 mutexTaken=false;status=2;if(readRtcEpoch(epoch)||reads||mutexTaken||lcdFaultGeneration.value)return 3;
 status=5;if(readRtcEpoch(epoch)||reads||mutexTaken||lcdFaultGeneration.value!=1)return 4;
 status=0;count=7;if(!readRtcEpoch(epoch)||reads!=7||mutexTaken||address!=0x68||epoch!=1800000014u)return 5;
 reads=0;count=3;if(readRtcEpoch(epoch)||reads||mutexTaken)return 6;
 count=7;reads=0;rtcData[1]=0x7a;if(readRtcEpoch(epoch)||reads!=7||mutexTaken)return 7;
 rtcData[1]=0x30;rtcData[2]=0x72;reads=0;if(!readRtcEpoch(epoch)||epoch!=1800000012u)return 8;
 rtcData[2]=0x52;reads=0;if(!readRtcEpoch(epoch)||epoch!=1800000000u)return 9;
 rtcData[5]=0x91;reads=0;if(readRtcEpoch(epoch)||mutexTaken)return 10;
 i2cMutex=nullptr;reads=0;if(readRtcEpoch(epoch)||reads)return 11;
 return 0;}
'''
clang=next((root/'.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'),None);node=shutil.which('node') or next((str(q) for q in (Path(os.environ['LOCALAPPDATA'])/'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe')),None)
if not clang or not node:raise SystemExit('NDK clang and Node required')
out=root/'.tools/firmware-local-tests';out.mkdir(parents=True,exist_ok=True);cpp=out/'i2c-lock.cpp';wasm=out/'i2c-lock.wasm';cpp.write_text(harness,encoding='utf8')
subprocess.run([str(clang),'--target=wasm32-unknown-unknown','-nostdlib','-fno-exceptions','-fno-rtti','-fno-stack-protector','-std=c++11','-Wl,--no-entry','-Wl,--export=run',str(cpp),'-o',str(wasm)],check=True,timeout=30)
runner="const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(x=>{let n=x.instance.exports.run();if(n){console.error('I2C lock case '+n+' failed');process.exitCode=1}else console.log('Actual C++ I2C/RTC checked read: 11 cases passed')})"
subprocess.run([node,'-e',runner,str(wasm)],check=True,timeout=15)
