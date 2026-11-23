"""Loopback TLS integration tests. Fake upstream only; no Firebase or hardware."""
import base64
import http.client
import json
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'prototypes'))
import gateway_proxy as gateway
import gateway_candidate

KEY = '0123456789abcdef' * 4
TOKEN = 'sample.token.value'
DEVICE = 'SD-0124'
OWNER = 'test-owner'
ROOT = 'projects/smart-pill-dispenser-baa02/databases/(default)/documents/'
OPENSSL = shutil.which('openssl') or (r'C:\Program Files\Git\usr\bin\openssl.exe'
    if Path(r'C:\Program Files\Git\usr\bin\openssl.exe').exists() else None)


def encoded(value, status=200): return gateway.GatewayResponse(status, json.dumps(value).encode())


def response_for(item):
    if item['host'] == gateway.RTDB_HOST:
        return encoded({'patientUid': OWNER})
    if item['target'].endswith('/devices/' + DEVICE):
        return encoded({'fields': {'patientUid': {'stringValue': OWNER}}})
    if item['target'].endswith(':batchGet'):
        rows = []
        for i in range(1, 11):
            fields = {'patientUid': {'stringValue': OWNER}, 'deviceId': {'stringValue': DEVICE},
                'compartmentNumber': {'integerValue': str(i)}, 'stockCount': {'integerValue': '2'},
                'medicationName': {'stringValue': 'test'}, 'dosage': {'stringValue': 'one'}}
            rows.append({'found': {'name': ROOT + f'compartments/{DEVICE}_comp_{i}', 'fields': fields}})
        return encoded(rows)
    return gateway.GatewayResponse(404, b'{}')


class FakeTransport:
    def __init__(self): self.calls = []
    def exchange(self, item, deadline=None, operation_id=None):
        self.calls.append((item, deadline, operation_id))
        return response_for(item)
    def cancel_active(self, operation_id): pass


@unittest.skipUnless(OPENSSL, 'OpenSSL required for ephemeral test certificate')
class CandidateTlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='smartdose-gateway-tls-')
        cls.cert = str(Path(cls.temp.name) / 'cert.pem')
        cls.key = str(Path(cls.temp.name) / 'key.pem')
        subprocess.run([OPENSSL, 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
                        '-subj', '/CN=localhost', '-addext', 'subjectAltName=DNS:localhost',
                        '-keyout', cls.key, '-out', cls.cert], check=True, capture_output=True)
        cls.server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        cls.server_context.minimum_version = ssl.TLSVersion.TLSv1_2
        cls.server_context.load_cert_chain(cls.cert, cls.key)
        cls.client_context = ssl.create_default_context(cafile=cls.cert)
    @classmethod
    def tearDownClass(cls): cls.temp.cleanup()
    def setUp(self): self.transport = FakeTransport(); self.server = None
    def tearDown(self):
        if self.server:
            self.server.shutdown(); self.server.server_close(); self.thread.join(2)
    def start(self, enabled):
        cfg = gateway.GatewayConfig('127.0.0.1', 0, DEVICE, KEY, self.cert, self.key)
        self.server = gateway_candidate.CandidateGatewayServer(cfg, self.server_context, self.transport,
                                                               enable_config=enabled)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
    def request(self, path, method='GET', headers=None, body=None):
        connection = http.client.HTTPSConnection('localhost', self.server.server_port,
                                               context=self.client_context, timeout=5)
        try:
            connection.request(method, path, headers=headers or {}, body=body)
            reply = connection.getresponse()
            return reply.status, reply.read(), dict(reply.getheaders())
        finally: connection.close()
    def auth(self): return {'X-SmartDose-Gateway-Key': KEY, 'Authorization': 'Bearer ' + TOKEN}
    def test_opt_in_tls_success_uses_same_deadline_and_never_leaks(self):
        self.start(True)
        status, body, headers = self.request('/v1/device/config', headers=self.auth())
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body)['slots']), 10)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertEqual(int(headers['Content-Length']), len(body))
        self.assertNotIn(KEY.encode(), body); self.assertNotIn(TOKEN.encode(), body)
        self.assertEqual(len(self.transport.calls), 5)
        self.assertEqual(len({call[1] for call in self.transport.calls}), 1)
        self.assertEqual(len({id(call[2]) for call in self.transport.calls}), 1)
    def test_disabled_or_bad_key_cannot_read(self):
        self.start(False)
        status, _, _ = self.request('/v1/device/config', headers=self.auth())
        self.assertNotEqual(status, 200); self.assertEqual(self.transport.calls, [])
    def test_bad_or_missing_key_and_post_cannot_read(self):
        self.start(True)
        for method, headers in [('GET', {'Authorization': 'Bearer ' + TOKEN}),
                                ('GET', {'X-SmartDose-Gateway-Key': 'wrong', 'Authorization': 'Bearer ' + TOKEN}),
                                ('POST', self.auth())]:
            with self.subTest(method=method, headers=headers):
                status, _, _ = self.request('/v1/device/config', method, headers, b'' if method == 'POST' else None)
                self.assertNotEqual(status, 200)
        self.assertEqual(self.transport.calls, [])
    def test_original_proxy_still_forwards_authenticated_requests(self):
        self.start(False)
        url = 'https://' + gateway.FIRESTORE_HOST + gateway.FIRESTORE_ROOT + '/devices/' + DEVICE
        status, _, _ = self.request('/proxy', headers={'X-SmartDose-Gateway-Key': KEY,
            'X-SmartDose-Upstream': url, 'Authorization': 'Bearer ' + TOKEN})
        self.assertEqual(status, 200); self.assertEqual(len(self.transport.calls), 1)
        self.assertEqual(self.transport.calls[0][0]['headers']['Authorization'], 'Bearer ' + TOKEN)
    def test_partial_invalid_and_bad_status_cannot_succeed(self):
        class Bad(FakeTransport):
            def exchange(self, item, deadline=None, operation_id=None):
                self.calls.append((item, deadline, operation_id))
                return gateway.GatewayResponse(200, b'{"patientUid":')
        self.transport = Bad(); self.start(True)
        status, body, _ = self.request('/v1/device/config', headers=self.auth())
        self.assertNotEqual(status, 200)
        self.assertNotIn(TOKEN.encode(), body); self.assertNotIn(KEY.encode(), body)
    def test_duplicate_headers_and_ambiguous_frames_never_reach_transport(self):
        self.start(True)
        base = (b'GET /v1/device/config HTTP/1.0\r\nHost: localhost\r\n'
                + b'X-SmartDose-Gateway-Key: ' + KEY.encode() + b'\r\n'
                + b'Authorization: Bearer ' + TOKEN.encode() + b'\r\n')
        for suffix in (b'Authorization: Bearer second\r\n\r\n',
                       b'Content-Length: 0\r\nContent-Length: 0\r\n\r\n',
                       b'Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n',
                       b'Content-Length: 3\r\n\r\nabc'):
            with self.subTest(suffix=suffix):
                with socket.create_connection(('localhost', self.server.server_port), timeout=3) as raw:
                    with self.client_context.wrap_socket(raw, server_hostname='localhost') as tls:
                        tls.sendall(base + suffix)
                        result = tls.recv(4096)
                self.assertTrue(result.startswith((b'HTTP/1.0 400', b'HTTP/1.0 403')))
                self.assertNotIn(TOKEN.encode(), result)
        self.assertEqual(self.transport.calls, [])
    def test_shared_deadline_cancels_active_transport_without_success(self):
        class Cancellable(FakeTransport):
            def __init__(self):
                super().__init__(); self.cancelled = threading.Event(); self.operation = None
                self.started_at = None; self.cancelled_at = None
            def exchange(self, item, deadline=None, operation_id=None):
                self.calls.append((item, deadline, operation_id)); self.operation = operation_id
                self.started_at = time.monotonic()
                self.cancelled.wait(2)
                return gateway.GatewayResponse(502, b'{}')
            def cancel_active(self, operation_id):
                if self.operation is operation_id:
                    self.cancelled_at = time.monotonic(); self.cancelled.set()
        self.transport = Cancellable()
        with patch.object(gateway, 'CLIENT_TOTAL_SECONDS', .4), patch.object(gateway, 'TEARDOWN_RESERVE_SECONDS', .05):
            self.start(True)
            started = time.monotonic()
            try:
                status, _, _ = self.request('/v1/device/config', headers=self.auth())
                self.assertNotEqual(status, 200)
            except (OSError, http.client.HTTPException):
                pass  # A deadline may close the TLS socket before a response.
            self.assertLess(time.monotonic() - started, 4)
            self.assertTrue(self.transport.cancelled.wait(1))
            self.assertLess(self.transport.cancelled_at - self.transport.started_at, .8)
            self.assertEqual(len(self.transport.calls), 1)
    def test_cannot_construct_server_without_injected_transport(self):
        cfg = gateway.GatewayConfig('127.0.0.1', 0, DEVICE, KEY, self.cert, self.key)
        with self.assertRaises(ValueError):
            gateway_candidate.CandidateGatewayServer(cfg, self.server_context, None, enable_config=True)


if __name__ == '__main__': unittest.main()
