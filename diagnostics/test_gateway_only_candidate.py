"""Exercise the candidate's extracted transport functions without hardware."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from derive_gateway_only_candidate import ROOT, SOURCE, derive
from test_config_probe_static import function_source


class GatewayOnlyTests(unittest.TestCase):
    def test_candidate_changes_transport_and_diagnostics_only(self):
        source = SOURCE.read_text(encoding='utf-8')
        changed = derive(source)
        for name in ('fetchPatientUid', 'verifyHardwareAccess', 'readFixedJson',
                     'claimHardwareCommand', 'processHardwareRequest', 'executeDispenseCycle',
                     'checkAndExecuteDueSchedules', 'checkOfflineSchedules'):
            self.assertEqual(function_source(source, name), function_source(changed, name), name)
        self.assertIn('first = "GWONLY V1" + attempt;', changed)
        self.assertEqual(derive(source), changed)

    def test_actual_transport_is_gateway_only_and_records_failures(self):
        source = derive(SOURCE.read_text(encoding='utf-8'))
        extracted = '\n'.join(function_source(source, name) for name in
            ('piGatewayTarget', 'piGatewayRecordResponse', 'piGatewayRecordParseFailure', 'beginTlsRequest'))
        prefix = r'''
#include <string>
#include <cstdint>
#include <ctime>
#include <cstdio>
class String : public std::string {
 public:
  using std::string::string;
  String(const std::string &s):std::string(s){}
  bool startsWith(const String &s) const {return rfind(s,0)==0;}
  bool endsWith(const String &s) const {return length()>=s.length() && compare(length()-s.length(),s.length(),s)==0;}
};
const String FS_BASE="https://fs", RTDB_BASE="https://db";
const char *SMARTDOSE_PI_GATEWAY_IPV4="192.0.2.1", *SMARTDOSE_PI_GATEWAY_TLS_NAME="test.local";
const char *SMARTDOSE_PI_GATEWAY_CA_PEM="CA", *SMARTDOSE_PI_GATEWAY_KEY_HEX="key", *SMARTDOSE_ROOT_CA="ROOT";
const int SMARTDOSE_PI_GATEWAY_PORT=8443, WL_CONNECTED=3, MALLOC_CAP_INTERNAL=1, MALLOC_CAP_8BIT=2;
struct {int status() {return WL_CONNECTED;}} WiFi;
struct IPAddress {void fromString(const char *) {}};
unsigned clockMs=0; unsigned millis(){return clockMs;}
size_t heap_caps_get_free_size(int){return 80000;} size_t heap_caps_get_largest_free_block(int){return 36000;}
bool haveConfig=true; bool piGatewayConfigured(){return haveConfig;}
bool configProbeActive=false, configProbeBatchActive=false;
struct {int configProbeAccess=0; bool configProbeGatewayChecked=false, configProbeGatewayConfigured=false;
 char configProbeRoute='?'; unsigned configProbePreHeap=0, configProbePreLargest=0;
 bool configProbeGatewayFailed=false; int configProbeGatewayTls=0;} configProbeWork;
bool piGatewayCooldown=false, piGatewayRequestInFlight=false, piGatewayResponseWasGateway=false;
unsigned piGatewayFailedAt=0; char lastGatewayFailureKind='-'; int32_t lastGatewayFailureDetail=0;
bool connectionSucceeds=false, beginSucceeds=true; int connectCalls=0, directBegins=0, gatewayBegins=0, headerCount=0;
struct WiFiClientSecure {
 void setCACert(const char*){} void setHandshakeTimeout(int){} void setConnectionTimeout(int){}
 bool connect(IPAddress,int,const char*,const char*,void*,void*) {++connectCalls; return connectionSucceeds;}
 int lastError(char*,size_t) {return -32512;} void setTimeout(int){} void stop(){}
};
struct HTTPClient {
 void setConnectTimeout(int){} void setTimeout(int){} void useHTTP10(bool){}
 bool begin(WiFiClientSecure&,String,int,String,bool) {++gatewayBegins; return beginSucceeds;}
 bool begin(WiFiClientSecure&,const String&) {++directBegins; return true;}
 void addHeader(const char*,const String&) {++headerCount;}
};
'''
        suffix = r'''
void reset(){clockMs=0;piGatewayCooldown=false;piGatewayFailedAt=0;
 piGatewayRequestInFlight=false;piGatewayResponseWasGateway=false;
 haveConfig=true;connectionSucceeds=false;beginSucceeds=true;
 lastGatewayFailureKind='-';lastGatewayFailureDetail=0;
 connectCalls=directBegins=gatewayBegins=headerCount=0;}
int main(){
 HTTPClient h; WiFiClientSecure c;
 reset(); haveConfig=false;
 if(beginTlsRequest(h,c,FS_BASE+"/devices/a") || directBegins || connectCalls) return 1;
 reset(); piGatewayCooldown=true;piGatewayFailedAt=100;clockMs=29999;
 if(beginTlsRequest(h,c,RTDB_BASE+"/x") || directBegins || connectCalls) return 2;
 clockMs=30100;
 if(beginTlsRequest(h,c,RTDB_BASE+"/x") || directBegins || connectCalls!=1 ||
    !piGatewayCooldown || lastGatewayFailureKind!='T' || lastGatewayFailureDetail!=-32512) return 3;
 clockMs=60100;connectionSucceeds=true;
 if(!beginTlsRequest(h,c,FS_BASE+"/devices/a") || directBegins || connectCalls!=2 ||
    !piGatewayRequestInFlight || piGatewayCooldown || headerCount!=2) return 4;
 piGatewayRecordResponse(200); if(!piGatewayResponseWasGateway) return 5;
 piGatewayRecordParseFailure(); if(!piGatewayCooldown || lastGatewayFailureKind!='P') return 6;
 reset();piGatewayRequestInFlight=true;piGatewayRecordResponse(503);
 if(!piGatewayCooldown || lastGatewayFailureKind!='H' || lastGatewayFailureDetail!=503) return 7;
 reset(); if(!beginTlsRequest(h,c,"https://identity.example/signin") || directBegins!=1 || gatewayBegins) return 8;
 reset(); beginSucceeds=false;
 if(beginTlsRequest(h,c,FS_BASE+"/devices/a") || directBegins || lastGatewayFailureKind!='B') return 9;
 std::puts("gateway only, cooldown, failure latches and identity direct passed");
}
'''
        zig = ROOT / '.tools/ziglang/ziglang/zig.exe'
        with tempfile.TemporaryDirectory() as d:
            cpp = Path(d) / 'test.cpp'
            binary = Path(d) / 'test.exe'
            cpp.write_text(prefix + extracted + suffix, encoding='utf-8')
            build = subprocess.run([str(zig), 'c++', '-target', 'x86-windows-gnu', '-std=c++17', str(cpp), '-o', str(binary)],
                                   capture_output=True, text=True, timeout=60)
            self.assertEqual(build.returncode, 0, build.stderr)
            run = subprocess.run([str(binary)], capture_output=True, text=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn('gateway only', run.stdout)


if __name__ == '__main__':
    unittest.main()
