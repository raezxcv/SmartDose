from pathlib import Path
import importlib.util,os,shutil,subprocess,sys
root=Path(__file__).resolve().parents[1];spec=importlib.util.spec_from_file_location('lcd_row_parser',root/'tools/test-firmware-local.py');p=importlib.util.module_from_spec(spec);sys.modules[spec.name]=p;spec.loader.exec_module(p)
s=(root/'SmartDose.ino').read_text(encoding='utf8');f=p.functions_for(p.tokens_for(s))
def fun(n,t):
 x=f[n];return t+' '+s[x.name_offset:x.brace_end+1]+'\n'
harness=r'''
using uint8_t=unsigned char;using uint32_t=unsigned int;using size_t=unsigned long;
extern "C" void* memcpy(void*d,const void*s,size_t n){auto*a=(char*)d;auto*b=(const char*)s;for(size_t i=0;i<n;i++)a[i]=b[i];return d;}
extern "C" void* memset(void*d,int c,size_t n){auto*a=(char*)d;for(size_t i=0;i<n;i++)a[i]=c;return d;}
namespace std{enum memory_order{memory_order_release};}
struct Atomic{int v=0;void fetch_add(int n,std::memory_order){v+=n;}}lcdFaultGeneration;
struct String{char v[40]={};String(){}String(const char*s){*this=s;}void operator=(const char*s){int i=0;for(;s[i]&&i<39;i++)v[i]=s[i];v[i]=0;}unsigned length()const{unsigned n=0;while(v[n])n++;return n;}String substring(int,int max)const{String r;int i=0;for(;v[i]&&i<max&&i<39;i++)r.v[i]=v[i];r.v[i]=0;return r;}void operator+=(const char*s){unsigned i=length();for(int j=0;s[j]&&i<39;j++)v[i++]=s[j];v[i]=0;}char operator[](unsigned i)const{return v[i];}};
bool operator==(const String&a,const String&b){int i=0;while(a.v[i]&&a.v[i]==b.v[i])i++;return a.v[i]==b.v[i];}
const int LCD_ADDR=0x27;bool isOperationActive=false,lockBusy=false,lcdResponding=true,lcdProbeStarted=false;uint32_t lastLcdProbe=0,now=5000;int requests=0,transactions=0,failAt=0;uint8_t values[600]={};
bool i2cTryLock(){if(lockBusy)return false;lockBusy=true;return true;}void i2cUnlock(){lockBusy=false;}
uint32_t millis(){return now;}void delayMicroseconds(int){}void requestLcdRecovery(){requests++;}
struct Bus{void beginTransmission(int){}void write(uint8_t v){values[transactions]=v;}int endTransmission(){transactions++;return failAt&&transactions==failAt?5:0;}}Wire;
struct Log{void println(const char*){}}Serial;
''' +fun('lcdWriteCheckedNibble','bool')+fun('writeLcdLine','void')+r'''
extern "C" int run(){String previous;writeLcdLine(0,String("A"),previous);
 if(transactions!=102||lockBusy||requests)return 1;
 if(values[0]!=0x88||values[3]!=0x08||values[6]!=0x49||values[9]!=0x19)return 2;
 writeLcdLine(0,String("A"),previous);if(transactions!=102)return 3;
 String second;writeLcdLine(1,String("B"),second);if(transactions!=204||values[102]!=0xc8||values[108]!=0x49)return 4;
 String failed;failAt=transactions+5;writeLcdLine(0,String("C"),failed);
 if(transactions!=209||lockBusy||requests!=1||lcdResponding||!lcdProbeStarted||lastLcdProbe!=now||failed.length())return 5;
 isOperationActive=true;failAt=0;writeLcdLine(0,String("D"),failed);if(transactions!=209||requests!=1)return 6;
 isOperationActive=false;lockBusy=true;writeLcdLine(0,String("D"),failed);if(transactions!=209||requests!=1)return 7;
 return 0;}
'''
clang=next((root/'.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'),None);node=shutil.which('node') or next((str(q) for q in (Path(os.environ['LOCALAPPDATA'])/'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe')),None)
if not clang or not node:raise SystemExit('NDK clang and Node required')
out=root/'.tools/firmware-local-tests';out.mkdir(parents=True,exist_ok=True);cpp=out/'lcd-row.cpp';wasm=out/'lcd-row.wasm';cpp.write_text(harness,encoding='utf8')
subprocess.run([str(clang),'--target=wasm32-unknown-unknown','-nostdlib','-fno-exceptions','-fno-rtti','-fno-stack-protector','-std=c++11','-Wl,--no-entry','-Wl,--export=run',str(cpp),'-o',str(wasm)],check=True,timeout=30)
runner="const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(x=>{let n=x.instance.exports.run();if(n){console.error('LCD row case '+n+' failed');process.exitCode=1}else console.log('Actual C++ LCD row writes: 7 cases passed')})"
subprocess.run([node,'-e',runner,str(wasm)],check=True,timeout=15)
