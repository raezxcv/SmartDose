#!/usr/bin/env python3
"""Exercise compact offline LCD diagnostics without exposing cloud secrets."""
from pathlib import Path
import importlib.util, os, re, shutil, subprocess, sys, unittest
ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / 'SmartDose.ino').read_text(encoding='utf8')
spec = importlib.util.spec_from_file_location('cloud_lcd_parser', ROOT / 'tools/test-firmware-local.py')
p = importlib.util.module_from_spec(spec); sys.modules[spec.name] = p; spec.loader.exec_module(p)
f = p.functions_for(p.tokens_for(SOURCE))

def function_body(name):
    item = f[name]
    return SOURCE[item.name_offset:item.brace_end + 1]

class CloudLcdDiagnostics(unittest.TestCase):
    def test_cloud_queue_has_bounded_error_snapshot(self):
        match = re.search(r'struct\s+CloudStatus\s*\{([^}]+)\}', SOURCE, re.S)
        self.assertIsNotNone(match, 'CloudStatus is missing')
        for name in ('errorValid', 'errorAt', 'errorHttp', 'errorTls'):
            self.assertRegex(match.group(1), r'\b' + name + r'\b', name)
        self.assertTrue('cloudPublishStatus' in f, 'cloud status publisher missing')
        publish = function_body('cloudPublishStatus')
        for name in ('errorValid', 'errorAt', 'errorHttp', 'errorTls'):
            self.assertIn('status.' + name, publish)

    def test_error_capture_stays_in_cloud_and_avoids_secrets(self):
        self.assertTrue('recordCloudTransportError' in f, 'cloud error recorder missing')
        recorder = function_body('recordCloudTransportError')
        self.assertRegex(recorder, r'recordCloudTransportError\s*\(\s*int\s+httpCode\s*,\s*int\s+tlsCode\s*\)')
        for forbidden in ('WiFiClient', 'password', 'firebaseIdToken', 'endpoint', 'patientUid', 'Serial.print', 'lcd.'):
            self.assertNotIn(forbidden, recorder)
        for caller in ('ensureFirebaseAuth', 'logFirebaseTransportError'):
            self.assertIn('recordCloudTransportError(', function_body(caller), caller)
        heartbeat = function_body('pushHeartbeat')
        for name in ('errorValid', 'errorAt', 'errorHttp', 'errorTls'):
            self.assertNotIn('fields["' + name + '"]', heartbeat)

    def test_lcd_shows_cloud_diagnostics_in_system_info_not_readiness_gate(self):
        self.assertTrue('cloudLcdErrorText' in f, 'LCD error formatting helper missing')
        lcd = function_body('updateLCDDisplay')
        self.assertIn('isOperationActive', lcd)
        self.assertIn('!initializationReady()', lcd)
        self.assertIn('default: {', lcd, 'System info branch missing')
        info = lcd.split('default: {', 1)[1]
        self.assertIn('cloudLcdErrorText(', info, 'Cloud errors belong in system info')
        self.assertRegex(info, r'4000(?:UL|U|L)?', 'Diagnostic alternates every four seconds')
        self.assertIn('status.lastCloudSuccess', info, 'Cloud status must expire if the worker stalls')
        self.assertIn('90000UL', info, 'Cloud status must not remain online after its freshness window')

    def test_actual_cpp_error_formatting_and_expiry(self):
        self.assertTrue('cloudLcdErrorText' in f, 'LCD error formatting helper missing')
        helper = function_body('cloudLcdErrorText')
        harness = r'''
using uint32_t=unsigned int;using int32_t=int;
struct CloudStatus {bool errorValid=false;uint32_t errorAt=0;int errorHttp=0;int errorTls=0;};
struct String {
 char v[80];String(){v[0]=0;}
 String(const char*s){int i=0;while(s[i]&&i<79){v[i]=s[i];i++;}v[i]=0;}
 String(int n){int i=0;if(n<0){v[i++]='-';n=-n;}char b[16];int j=0;do{b[j++]=char('0'+n%10);n/=10;}while(n);while(j)v[i++]=b[--j];v[i]=0;}
 bool isEmpty()const{return v[0]==0;}
};
String operator+(const String&a,const String&b){String o;int i=0,j=0;while(a.v[i]&&i<79){o.v[i]=a.v[i];i++;}while(b.v[j]&&i<79)o.v[i++]=b.v[j++];o.v[i]=0;return o;}
bool eq(const String&a,const char*b){int i=0;while(a.v[i]&&a.v[i]==b[i])i++;return a.v[i]==b[i];}
''' + 'String ' + helper + r'''
extern "C" int run(){CloudStatus s={};
 if(!cloudLcdErrorText(s,1000).isEmpty())return 1;
 s.errorValid=true;s.errorAt=1000;s.errorHttp=-1;s.errorTls=-16;
 if(!eq(cloudLcdErrorText(s,1000),"Last TLS: -16"))return 2;
 s.errorTls=-9984;if(!eq(cloudLcdErrorText(s,2000),"Last TLS: -9984"))return 3;
 s.errorTls=0;if(!eq(cloudLcdErrorText(s,2000),"Last net: -1"))return 4;
 if(cloudLcdErrorText(s,120999).isEmpty())return 5;
 if(!cloudLcdErrorText(s,121000).isEmpty())return 6;
 s.errorAt=0xfffffff0u;s.errorTls=-16;if(!eq(cloudLcdErrorText(s,0x10u),"Last TLS: -16"))return 7;
 s.errorHttp=200;s.errorTls=0;if(!cloudLcdErrorText(s,0x10u).isEmpty())return 8;
 return 0;}
'''
        clang=next((ROOT/'.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'),None)
        node=shutil.which('node') or next((str(q) for q in (Path(os.environ['LOCALAPPDATA'])/'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe')),None)
        if not clang or not node:self.fail('NDK clang and Node required')
        out=ROOT/'.tools/firmware-local-tests';out.mkdir(parents=True,exist_ok=True);cpp=out/'cloud-lcd-diagnostics.cpp';wasm=out/'cloud-lcd-diagnostics.wasm';cpp.write_text(harness,encoding='utf8')
        subprocess.run([str(clang),'--target=wasm32-unknown-unknown','-nostdlib','-fno-exceptions','-fno-rtti','-fno-stack-protector','-std=c++11','-Wl,--no-entry','-Wl,--export=run',str(cpp),'-o',str(wasm)],check=True,timeout=30)
        runner="const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(x=>{let n=x.instance.exports.run();if(n){console.error('LCD diagnostic case '+n+' failed');process.exitCode=1}else console.log('Actual LCD cloud diagnostic: 8 cases passed')})"
        subprocess.run([node,'-e',runner,str(wasm)],check=True,timeout=15)

if __name__=='__main__':unittest.main()
