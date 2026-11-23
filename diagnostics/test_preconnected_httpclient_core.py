"""Test the installed Arduino core's actual preconnected-socket branch.

This runs on the host with a fake transport. It does not contact hardware and
does not establish that the full ESP32/Pi/Firebase system works.
"""
from pathlib import Path
import subprocess
import tempfile
import unittest
import sys

from test_config_probe_static import function_source

ROOT = Path(__file__).resolve().parents[1]
CORE = (ROOT / '.tools/arduino-data-3312/packages/esp32/hardware/esp32/3.3.12/'
        'libraries/HTTPClient/src/HTTPClient.cpp')


class CorePreconnectedSocketTest(unittest.TestCase):
    def test_actual_core_closes_preconnected_socket_unless_reuse_enabled(self):
        source = CORE.read_text(encoding='utf-8')
        funcs = '\n'.join(function_source(source, name) for name in
                          ('HTTPClient::connected', 'HTTPClient::setReuse',
                           'HTTPClient::useHTTP10', 'HTTPClient::connect'))
        prefix = r'''
#include <string>
#include <cstdio>
#define log_d(...) ((void)0)
struct FakeClient {
  bool alive = true; int stops = 0; int reconnects = 0;
  int available() { return 0; }
  bool connected() { return alive; }
  int read() { return -1; }
  void stop() { alive = false; ++stops; }
  bool connect(const char*, unsigned, int) { ++reconnects; return false; }
  void setTimeout(unsigned) {}
};
struct HTTPClient {
  FakeClient* _client; bool _reuse = true, _useHTTP10 = false;
  std::string _host = "gateway-hostname";
  unsigned _port = 8443, _tcpTimeout = 8000; int _connectTimeout = 6000;
  bool getClient() { return _client != nullptr; }
  bool connected(); void setReuse(bool); void useHTTP10(bool); bool connect();
};
'''
        suffix = r'''
int main() {
  FakeClient oldSocket; HTTPClient oldHttp{&oldSocket};
  oldHttp.useHTTP10(true);
  if (oldHttp.connect() || oldSocket.stops != 1 || oldSocket.reconnects != 1) return 1;
  FakeClient newSocket; HTTPClient newHttp{&newSocket};
  newHttp.useHTTP10(true); newHttp.setReuse(true);
  if (!newHttp.connect() || newSocket.stops || newSocket.reconnects || !newHttp._useHTTP10) return 2;
  std::puts("actual core preconnect behavior verified");
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            cpp = Path(tmp) / 'http.cpp'
            exe = Path(tmp) / 'http.exe'
            cpp.write_text(prefix + funcs + suffix, encoding='utf-8')
            zig = ROOT / '.tools/ziglang/ziglang/zig.exe'
            build = subprocess.run([str(zig), 'c++', '-target', 'x86-windows-gnu',
                                    '-std=c++17', str(cpp), '-o', str(exe)],
                                   capture_output=True, text=True, timeout=60)
            self.assertEqual(build.returncode, 0, build.stderr)
            run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=15)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn('behavior verified', run.stdout)

    def test_pi_handler_closes_http10_even_if_client_requests_keepalive(self):
        sys.path.insert(0, str(ROOT / 'raspberry_pi/tests'))
        try:
            import test_gateway_proxy as existing
            request = (b'GET /proxy HTTP/1.0\r\nConnection: keep-alive\r\n'
                       + b'X-SmartDose-Gateway-Key: ' + existing.KEY.encode() + b'\r\n'
                       + b'X-SmartDose-Upstream: ' + existing.RTDB.encode() + b'\r\n\r\n')
            transport = existing.StubTransport(200)
            output, errors = existing.HandlerProtocolTests().invoke(request + request, transport)
            self.assertEqual(errors, '')
            self.assertEqual(len(transport.calls), 1)
            self.assertTrue(output.startswith(b'HTTP/1.0 200 '))
            self.assertIn(b'Connection: close\r\n', output)
            self.assertIn(b'Content-Length: 2\r\n', output)
            self.assertEqual(output.count(b'HTTP/1.0 200 '), 1)
        finally:
            sys.path.pop(0)


if __name__ == '__main__':
    unittest.main()
