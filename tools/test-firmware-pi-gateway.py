#!/usr/bin/env python3
"""Check optional gateway dispatch against the firmware's actual C++ helper."""
from pathlib import Path
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
source = (root / 'SmartDose_Pi_Gateway/SmartDose_Pi_Gateway.ino').read_text(encoding='utf-8-sig')
spec = importlib.util.spec_from_file_location('gateway_parser', root / 'tools/test-firmware-local.py')
parser = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = parser
spec.loader.exec_module(parser)
functions = parser.functions_for(parser.tokens_for(source))

def function(name, result):
    assert name in functions, f'missing firmware gateway helper: {name}'
    f = functions[name]
    return result + ' ' + source[f.name_offset:f.brace_end + 1] + '\n'

for name in ('firestoreGet', 'rtdbGet', 'cloudReadCompartmentBatch',
             'cloudRunQuery', 'claimHardwareCommand'):
    f = functions[name]
    body = source[f.name_offset:f.brace_end + 1]
    assert 'deserializeJson' in body and 'piGatewayRecordParseFailure()' in body, name
assert 'piGatewayRecordResponse(code)' in function('checkFirebaseAuthResponse', 'void')
assert 'piGatewayConfigured() && piGatewayTarget(url)' in function('beginTlsRequest', 'bool')
assert 'FS_BASE +' not in function('piGatewayTarget', 'bool')

harness = r'''
using size_t=unsigned long; using uint32_t=unsigned int; using uint16_t=unsigned short;
unsigned long strlen(const char* s){unsigned long n=0;while(s[n])n++;return n;}
int strcmp(const char*a,const char*b){while(*a&&*a==*b){a++;b++;}return (unsigned char)*a-(unsigned char)*b;}
const char* strstr(const char*a,const char*b){for(;*a;a++){const char*x=a,*y=b;while(*x&&*x==*y){x++;y++;}if(!*y)return a;}return nullptr;}
struct String {
 const char* s; String(const char* p=""):s(p){};
 bool startsWith(const String& x)const {const char*a=s,*b=x.s;while(*b)if(*a++!=*b++)return false;return true;}
 int length()const{return (int)strlen(s);} char operator[](int n)const{return s[n];}
};
String operator+(const String& a,const char* b){static char result[256];int i=0;while(a.s[i]&&i<200){result[i]=a.s[i];i++;}while(*b&&i<254)result[i++]=*b++;result[i]=0;return String(result);}
const String FS_BASE("https://firestore.googleapis.com/v1/projects/project/databases/(default)/documents");
const String RTDB_BASE("https://project.firebaseio.com");
const char* SMARTDOSE_ROOT_CA="cloud-root";
const int WL_CONNECTED=3; bool wifiAvailable=true, clockValid=true;
struct {int status(){return wifiAvailable ? WL_CONNECTED : 0;}} WiFi;
long time(void*){return clockValid ? 1800000000L : 0;} unsigned int ticks=100000;
uint32_t millis(){return ticks;}
const char* testIp="192.168.1.10"; const char* testName="gateway.local";
const char* testKey="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
const char* testCa="-----BEGIN CERTIFICATE-----\nvalid certificate\n-----END CERTIFICATE-----";
bool piGatewayCooldown=false, piGatewayRequestInFlight=false, piGatewayResponseWasGateway=false;
uint32_t piGatewayFailedAt=0;
#define SMARTDOSE_PI_GATEWAY_IPV4 testIp
#define SMARTDOSE_PI_GATEWAY_TLS_NAME testName
#define SMARTDOSE_PI_GATEWAY_KEY_HEX testKey
#define SMARTDOSE_PI_GATEWAY_CA_PEM testCa
#define SMARTDOSE_PI_GATEWAY_PORT 8443
struct IPAddress { unsigned char p[4]={}; bool fromString(const char* s) {int n[4]={},part=0,digit=0;for(;*s;s++){if(*s=='.'){if(!digit||part==3)return false;part++;digit=0;}else if(*s>='0'&&*s<='9'){n[part]=n[part]*10+*s-'0';if(n[part]>255)return false;digit++;}else return false;}if(part!=3||!digit)return false;for(int i=0;i<4;i++)p[i]=n[i];return true;} unsigned char operator[](int n)const{return p[n];}};
struct WiFiClientSecure {
 bool result=true, wasStopped=false;int connects=0, readTimeout=0;const char* ca=nullptr; const char* tlsName=nullptr;IPAdressPlaceholder
 void setCACert(const char*p){ca=p;} void setHandshakeTimeout(int){} void setConnectionTimeout(int){}
 void setTimeout(int n){readTimeout=n;}
 int connect(IPAddress, uint16_t, const char* host,const char*,const char*,const char*){connects++;tlsName=host;return result;}
 void stop(){wasStopped=true;}
};
struct HTTPClient {
 int direct=0,gateway=0,upstreamHeaders=0,keyHeaders=0;bool beginResult=true;const char* path=nullptr;
 void setConnectTimeout(int){} void setTimeout(int){} void useHTTP10(bool){}
 bool begin(WiFiClientSecure&,String){direct++;return true;}
 bool begin(WiFiClientSecure&,String,uint16_t,String p,bool){gateway++;path=p.s;return beginResult;}
 void addHeader(const char* name,const String&){if(!strcmp(name,"X-SmartDose-Upstream"))upstreamHeaders++;if(!strcmp(name,"X-SmartDose-Gateway-Key"))keyHeaders++;}
};
'''.replace('IPAdressPlaceholder', '') + function('piGatewayConfigured','bool') + function('piGatewayTarget','bool') + function('piGatewayRecordResponse','void') + function('piGatewayRecordParseFailure','void') + function('beginTlsRequest','bool') + r'''
extern "C" int run(){
 const String target("https://firestore.googleapis.com/v1/projects/project/databases/(default)/documents/devices/d");
 const String rtdb("https://project.firebaseio.com/hardware/d.json?auth=token");
 const String signin("https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key=key");
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,signin)||h.direct!=1||h.gateway||c.connects)return 1; }
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,target)||h.gateway!=1||h.direct||c.connects!=1||h.upstreamHeaders!=1||h.keyHeaders!=1||strcmp(h.path,"/proxy")||strcmp(c.tlsName,"gateway.local")||c.readTimeout!=8000)return 2; }
 { WiFiClientSecure c; HTTPClient h; c.result=false; if(!beginTlsRequest(h,c,rtdb)||h.direct!=1||c.connects!=1||h.upstreamHeaders||h.keyHeaders||!c.wasStopped||strcmp(c.ca,"cloud-root"))return 3; }
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,target)||h.direct!=1||c.connects)return 4; }
 ticks+=30001;
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,target)||h.gateway!=1||c.connects!=1)return 5; }
 testKey="0000000000000000000000000000000000000000000000000000000000000000";
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,target)||h.direct!=1||c.connects)return 6; }
 testKey="0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"; testIp="8.8.8.8";
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,target)||h.direct!=1||c.connects)return 7; }
 testIp="192.168.1.10";
 { WiFiClientSecure c; HTTPClient h; String bad("https://project.firebaseio.com/hardware/d.json?auth=x\r\nInjected: y"); if(beginTlsRequest(h,c,bad)||h.direct||c.connects)return 8; }
 { WiFiClientSecure c; HTTPClient h; wifiAvailable=false; if(beginTlsRequest(h,c,target)||h.direct||h.gateway||c.connects)return 9; wifiAvailable=true; }
 { WiFiClientSecure c; HTTPClient h; clockValid=false; if(beginTlsRequest(h,c,target)||h.direct||h.gateway||c.connects)return 10; clockValid=true; }
 testCa="";
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,target)||h.direct!=1||h.gateway||c.connects)return 11; }
 testCa="-----BEGIN CERTIFICATE-----\nvalid certificate\n-----END CERTIFICATE-----"; testName="gateway.local\r\nHeader";
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,target)||h.direct!=1||h.gateway||c.connects)return 12; }
 testName="gateway.local";
 { WiFiClientSecure c; HTTPClient h; h.beginResult=false; if(!beginTlsRequest(h,c,target)||h.direct!=1||h.gateway!=1||c.connects||h.upstreamHeaders||h.keyHeaders||!c.wasStopped)return 13; }
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,target)||h.direct!=1||h.gateway||c.connects)return 14; }
 ticks+=30001;
 { WiFiClientSecure c; HTTPClient h; String other("https://firestore.googleapis.com/v1/projects/project/databases/(default)/documentsEvil"); if(!beginTlsRequest(h,c,other)||h.direct!=1||h.gateway||c.connects)return 15; }
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,target)||h.gateway!=1||h.direct)return 16; piGatewayRecordResponse(504); if(h.direct||!piGatewayCooldown)return 17; }
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,target)||h.direct!=1||h.gateway||h.keyHeaders)return 18; piGatewayRecordResponse(503); }
 ticks+=30001;
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,signin)||h.direct!=1||h.gateway)return 19; piGatewayRecordResponse(503); }
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,target)||h.gateway!=1||h.direct)return 20; piGatewayRecordResponse(401); if(piGatewayCooldown)return 21; }
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,target)||h.gateway!=1||h.direct)return 22; piGatewayRecordResponse(-1); }
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,target)||h.direct!=1||h.gateway)return 23; }
 ticks+=30001;
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,target)||h.gateway!=1||h.direct)return 24; piGatewayRecordResponse(403); }
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,target)||h.direct!=1||h.gateway)return 25; }
 piGatewayCooldown=false; ticks=0xfffffff0U;
 { WiFiClientSecure c; HTTPClient h; c.result=false; if(!beginTlsRequest(h,c,target)||h.direct!=1||c.connects!=1)return 26; }
 ticks=0x20U;
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,target)||h.direct!=1||h.gateway)return 27; }
 ticks=30000U;
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,target)||h.gateway!=1||h.direct)return 28; }
 piGatewayRecordResponse(200); piGatewayRecordParseFailure();
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,target)||h.direct!=1||h.gateway)return 29; piGatewayRecordResponse(200); piGatewayRecordParseFailure(); }
 ticks+=30001;
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,target)||h.gateway!=1||h.direct)return 30; }
 piGatewayRecordResponse(200);
 { WiFiClientSecure c; HTTPClient h; if(!beginTlsRequest(h,c,signin)||h.direct!=1||h.gateway)return 31; piGatewayRecordResponse(200); piGatewayRecordParseFailure(); if(piGatewayCooldown)return 32; }
 return 0;
}
'''

clang = next((root / '.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'))
node = shutil.which('node') or next((str(p) for p in (Path(os.environ['LOCALAPPDATA']) / 'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe')))
with tempfile.TemporaryDirectory() as tmp:
    cpp, wasm = Path(tmp) / 'gateway.cpp', Path(tmp) / 'gateway.wasm'
    cpp.write_text(harness, encoding='utf8')
    subprocess.run([str(clang), '--target=wasm32-unknown-unknown', '-nostdlib', '-fno-exceptions', '-fno-rtti', '-fno-stack-protector', '-std=c++11', '-Wl,--no-entry', '-Wl,--export=run', str(cpp), '-o', str(wasm)], check=True, timeout=30)
    runner = "const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(x=>{let n=x.instance.exports.run();if(n){console.error('Gateway case '+n+' failed');process.exitCode=1}else console.log('Gateway dispatch checks passed: 32 cases')})"
    subprocess.run([node, '-e', runner, str(wasm)], check=True, timeout=15)
