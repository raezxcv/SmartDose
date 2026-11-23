"""Offline tests for preconnected HTTPS socket handling; no live commands."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from derive_gateway_preconnect_candidate import ROOT, SOURCE, derive
from test_config_probe_static import function_source

CORE = ROOT / '.tools/arduino-data-3312/packages/esp32/hardware/esp32/3.3.12/libraries/HTTPClient/src/HTTPClient.cpp'


class GatewayPreconnectTests(unittest.TestCase):
    def test_firmware_only_changes_successful_gateway_socket(self):
        original = SOURCE.read_text(encoding='utf-8')
        candidate = derive(original)
        for name in ('piGatewayTarget', 'verifyHardwareAccess', 'fetchPatientUid',
                     'readFixedJson', 'claimHardwareCommand', 'executeDispenseCycle',
                     'processHardwareRequest', 'checkAndExecuteDueSchedules', 'checkOfflineSchedules'):
            self.assertEqual(function_source(original, name), function_source(candidate, name), name)
        gateway = function_source(candidate, 'beginTlsRequest')
        self.assertEqual(gateway.count('http.setReuse(true)'), 1)
        self.assertEqual(gateway.count('http.setFollowRedirects(HTTPC_DISABLE_FOLLOW_REDIRECTS)'), 1)
        self.assertLess(gateway.index('if (gatewayConnected)'), gateway.index('http.setReuse(true)'))
        self.assertLess(gateway.index('http.setReuse(true)'), gateway.index('piGatewayRequestInFlight = true'))
        self.assertLess(gateway.index('piGatewayRequestInFlight = true'), gateway.index('return true;'))
        self.assertIn('first = "PRECON V1" + attempt;', candidate)

    def test_core_3312_actual_connect_preserves_preconnected_socket(self):
        core = CORE.read_text(encoding='utf-8')
        funcs = '\n'.join(function_source(core, name) for name in
                          ('HTTPClient::setReuse', 'HTTPClient::useHTTP10', 'HTTPClient::connect'))
        prefix = r'''
#include <string>
#include <cstdio>
#include <cstdint>
#define log_d(...) ((void)0)
struct FakeClient {
 bool online=true; int stops=0, connects=0;
 int available() {return 0;} int read() {return -1;}
 void stop(){++stops;online=false;}
 bool connect(const char *, uint16_t, int){++connects;return false;}
 void setTimeout(int){}
};
class HTTPClient {
 public:
 FakeClient *_client; bool _reuse=true,_useHTTP10=false;
 std::string _host="pi-certificate-name.invalid";
 uint16_t _port=8443; int _connectTimeout=2500,_tcpTimeout=8000;
 explicit HTTPClient(FakeClient &c):_client(&c){}
 bool connected(){return _client && _client->online;}
 bool getClient(){return _client!=nullptr;}
 void setReuse(bool); void useHTTP10(bool); bool connect();
};
'''
        suffix = r'''
int main() {
 FakeClient original; HTTPClient old(original); old.useHTTP10(true);
 if(old.connect() || original.stops!=1 || original.connects!=1) return 1;
 FakeClient fixed; HTTPClient candidate(fixed); candidate.useHTTP10(true);candidate.setReuse(true);
 if(!candidate.connect() || fixed.stops!=0 || fixed.connects!=0 || !candidate._useHTTP10) return 2;
 FakeClient closed; closed.online=false; HTTPClient failed(closed);failed.useHTTP10(true);failed.setReuse(true);
 if(failed.connect() || closed.connects!=1) return 3;
 std::puts("actual core connect reproduced and preserved");
}
'''
        zig = ROOT / '.tools/ziglang/ziglang/zig.exe'
        with tempfile.TemporaryDirectory() as d:
            source = Path(d) / 'test.cpp'; exe = Path(d) / 'test.exe'
            source.write_text(prefix + funcs + suffix, encoding='utf-8')
            build = subprocess.run([str(zig), 'c++', '-target', 'x86-windows-gnu', '-std=c++17',
                                    str(source), '-o', str(exe)], capture_output=True, text=True, timeout=60)
            self.assertEqual(build.returncode, 0, build.stderr)
            run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn('actual core connect reproduced and preserved', run.stdout)

    def test_gateway_closes_each_connection_and_redirects_disabled(self):
        gateway = (ROOT / 'raspberry_pi/gateway_proxy.py').read_text(encoding='utf-8')
        self.assertIn("protocol_version = 'HTTP/1.0'", gateway)
        self.assertIn("self.send_header('Connection', 'close')", gateway)
        core = CORE.read_text(encoding='utf-8')
        # HTTPClient rejects reuse for HTTP/1.0 responses.
        self.assertIn("_canReuse = (headerLine[sizeof \"HTTP/1.\" - 1] != '0')", core)
        self.assertIn('_followRedirects != HTTPC_DISABLE_FOLLOW_REDIRECTS', core)


if __name__ == '__main__':
    unittest.main()
