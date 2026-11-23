"""Offline tests for the Pi transport proxy; no real Firebase or device access."""
import io
from email.message import Message
import http.client
import base64
import os
from pathlib import Path
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway_proxy as gateway


# Deterministic test fixture only. Production requires a randomly generated key.
KEY = '0123456789abcdef' * 4
DEVICE = 'SD-0124'
PROJECT = 'smart-pill-dispenser-baa02'
FS = 'https://firestore.googleapis.com/v1/projects/' + PROJECT + '/databases/(default)/documents:commit'
RTDB = 'https://' + PROJECT + '-default-rtdb.firebaseio.com/hardware/' + DEVICE + '/commands/one.json?auth=private-token'
OPENSSL = shutil.which('openssl') or (r'C:\Program Files\Git\usr\bin\openssl.exe'
    if os.path.isfile(r'C:\Program Files\Git\usr\bin\openssl.exe') else None)


class Headers:
    def __init__(self, values):
        self.values = [(key.lower(), value) for key, value in values]
    def get_all(self, key):
        result = [value for name, value in self.values if name == key.lower()]
        return result or None


class Reply:
    def __init__(self, status=200, body=b'{}', headers=()):
        self.status, self.body, self.headers = status, body, Message()
        for key, value in headers: self.headers[key] = value
        if not self.headers.get('Content-Length') and not self.headers.get('Transfer-Encoding'):
            self.headers['Content-Length'] = str(len(body))
    def read(self, length):
        return self.body[:length]
    def getheader(self, key, default=None):
        return next((v for k, v in self.headers.items() if k.lower() == key.lower()), default)


class Connection:
    def __init__(self, reply=None, failure=None):
        self.reply = reply or Reply()
        self.failure = failure
        self.calls = []
        self.closed = False
    def request(self, method, path, body, headers):
        self.calls.append((method, path, body, headers))
        if self.failure: raise self.failure
    def getresponse(self): return self.reply
    def close(self): self.closed = True


def _partial_worker(sock):
    gateway._recv_frame(sock, None)
    sock.sendall(struct.pack('!I', 100) + b'{')
    time.sleep(10)


def _oversized_worker(sock):
    gateway._recv_frame(sock, None)
    sock.sendall(struct.pack('!I', gateway.MAX_IPC_FRAME_BYTES + 1))
    time.sleep(10)


def _success_worker(sock):
    gateway._recv_frame(sock, None)
    gateway._send_frame(sock, {'status': 412, 'body': 'e30=',
                               'headers': {'ETag': '"version"'}}, None)


def _conditional_worker(sock):
    item = gateway._recv_frame(sock, None)
    valid = (item.get('host') == PROJECT + '-default-rtdb.firebaseio.com'
             and item.get('method') == 'PUT'
             and item.get('target', '').endswith('?auth=private-token')
             and item.get('headers', {}).get('If-Match') == '"old"'
             and item.get('headers', {}).get('X-Firebase-ETag') == 'true')
    fake = Connection(Reply(412, b'{}', [('ETag', '"version"')]))
    result = gateway._perform_upstream(item['host'], item['target'], item['method'],
        item['headers'], base64.b64decode(item['body']), lambda *_: fake)
    valid = valid and len(fake.calls) == 1 and fake.closed
    gateway._send_frame(sock, {'status': result.status if valid else 500,
                               'body': base64.b64encode(result.body).decode('ascii'),
                               'headers': result.headers}, None)


class IsolatedTransportTests(unittest.TestCase):
    def test_partial_frame_times_out_kills_worker_and_blocks_next_request(self):
        transport = gateway.IsolatedTransport(worker_target=_partial_worker, timeout=0.8)
        try:
            started = time.monotonic()
            first = transport.exchange({'method': 'PUT'})
            self.assertEqual(first.status, 502)
            self.assertLess(time.monotonic() - started, 3)
            self.assertTrue(transport.broken)
            self.assertFalse(transport.process.is_alive())
            started = time.monotonic()
            second = transport.exchange({'method': 'PUT'})
            self.assertEqual(second.status, 502)
            self.assertLess(time.monotonic() - started, .3)
        finally:
            transport.close()

    def test_late_timeout_from_previous_request_cannot_cancel_current_worker(self):
        transport = gateway.IsolatedTransport(worker_target=_partial_worker, timeout=2)
        old_token, active_token = object(), object()
        results = []
        thread = threading.Thread(target=lambda: results.append(
            transport.exchange({'method': 'PUT'}, operation_id=active_token)), daemon=True)
        try:
            thread.start()
            end = time.monotonic() + 1
            while transport.active_operation is not active_token and time.monotonic() < end:
                time.sleep(.01)
            self.assertIs(transport.active_operation, active_token)
            transport.cancel_active(old_token)
            self.assertFalse(transport.broken)
            self.assertTrue(transport.process.is_alive())
            transport.cancel_active(active_token)
            thread.join(2)
            self.assertFalse(thread.is_alive())
            self.assertTrue(transport.broken)
            self.assertFalse(transport.process.is_alive())
            self.assertEqual(results[0].status, 502)
        finally:
            transport.close()


class HandlerSocket:
    def __init__(self, incoming):
        self.incoming = io.BytesIO(incoming)
        self.outgoing = bytearray()
    def settimeout(self, _value): pass
    def makefile(self, mode, _size):
        if mode != 'rb': raise AssertionError('unexpected buffered output')
        return self.incoming
    def sendall(self, data): self.outgoing.extend(data)


class StubTransport:
    def __init__(self, status=412): self.calls, self.status = [], status
    def exchange(self, item, deadline=None, operation_id=None):
        self.calls.append(item)
        return gateway.GatewayResponse(self.status, b'{}', {'ETag': '"revision"'})


class HandlerProtocolTests(unittest.TestCase):
    def invoke(self, raw, transport):
        class Server: pass
        server = Server()
        server.config = gateway.GatewayConfig('127.0.0.1', 0, DEVICE, KEY, '', '')
        server.transport = transport
        sock = HandlerSocket(raw)
        errors = io.StringIO()
        with redirect_stderr(errors):
            gateway.GatewayHandler(sock, ('127.0.0.1', 12345), server)
        return bytes(sock.outgoing), errors.getvalue()

    def test_actual_http1_handler_preserves_claim_headers_without_leaks(self):
        body = b'{"status":"processing"}'
        raw = (b'PUT /proxy HTTP/1.0\r\n'
               + b'X-SmartDose-Gateway-Key: ' + KEY.encode() + b'\r\n'
               + b'X-SmartDose-Upstream: ' + RTDB.encode() + b'\r\n'
               + b'If-Match: "old"\r\nX-Firebase-ETag: true\r\n'
               + b'Content-Type: application/json\r\nContent-Length: '
               + str(len(body)).encode() + b'\r\n\r\n' + body)
        transport = StubTransport()
        output, errors = self.invoke(raw, transport)
        self.assertTrue(output.startswith(b'HTTP/1.0 412 '))
        self.assertIn(b'ETag: "revision"', output)
        self.assertNotIn(KEY.encode(), output)
        self.assertNotIn(b'private-token', output)
        self.assertEqual(errors, '')
        self.assertEqual(len(transport.calls), 1)
        sent = transport.calls[0]
        self.assertEqual(sent['headers']['If-Match'], '"old"')
        self.assertEqual(sent['headers']['X-Firebase-ETag'], 'true')
        self.assertNotIn('X-SmartDose-Gateway-Key', sent['headers'])

    def test_bad_key_rejected_without_calling_upstream_or_logging(self):
        raw = (b'GET /proxy HTTP/1.0\r\n'
               + b'X-SmartDose-Gateway-Key: bad\r\n'
               + b'X-SmartDose-Upstream: ' + RTDB.encode() + b'\r\n\r\n')
        transport = StubTransport()
        output, errors = self.invoke(raw, transport)
        self.assertTrue(output.startswith(b'HTTP/1.0 403 '))
        self.assertFalse(transport.calls)
        self.assertNotIn(b'private-token', output)
        self.assertEqual(errors, '')

    def test_real_firebase_401_is_returned_not_rewritten(self):
        raw = (b'GET /proxy HTTP/1.0\r\nX-SmartDose-Gateway-Key: '
               + KEY.encode() + b'\r\nX-SmartDose-Upstream: '
               + RTDB.encode() + b'\r\n\r\n')
        output, errors = self.invoke(raw, StubTransport(401))
        self.assertTrue(output.startswith(b'HTTP/1.0 401 '))
        self.assertEqual(errors, '')


class OtherIsolatedTransportTests(unittest.TestCase):
    def test_oversized_frame_fails_closed_and_kills_worker(self):
        transport = gateway.IsolatedTransport(worker_target=_oversized_worker, timeout=1.2)
        try:
            self.assertEqual(transport.exchange({'method': 'GET'}).status, 502)
            self.assertTrue(transport.broken)
            self.assertFalse(transport.process.is_alive())
        finally:
            transport.close()

    def test_valid_worker_response_preserves_status_body_and_etag(self):
        transport = gateway.IsolatedTransport(worker_target=_success_worker, timeout=2)
        try:
            result = transport.exchange({'method': 'PUT'})
            self.assertEqual((result.status, result.body), (412, b'{}'))
            self.assertEqual(result.headers['ETag'], '"version"')
        finally:
            transport.close()


@unittest.skipUnless(OPENSSL, 'OpenSSL is required for local TLS compatibility tests')
class GatewayTlsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.cert, cls.key = cls.create_cert('server')
        cls.wrong_cert, _ = cls.create_cert('wrong')

    @classmethod
    def tearDownClass(cls): cls.temp.cleanup()

    @classmethod
    def create_cert(cls, name):
        cert = str(Path(cls.temp.name) / (name + '.crt'))
        key = str(Path(cls.temp.name) / (name + '.key'))
        subprocess.run([OPENSSL, 'req', '-x509', '-newkey', 'ec',
            '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes',
            '-keyout', key, '-out', cert, '-days', '1', '-subj', '/CN=localhost',
            '-addext', 'subjectAltName=DNS:localhost'],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        return cert, key

    def server(self, transport=None):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(self.cert, self.key)
        transport = transport or StubTransport()
        config = gateway.GatewayConfig('127.0.0.1', 0, DEVICE, KEY, self.cert, self.key)
        server = gateway.GatewayServer(config, context, transport)
        server.timeout = 3
        thread = threading.Thread(target=server.handle_request, daemon=True)
        thread.start()
        return server, transport, thread

    def test_pinned_tls_and_gateway_key_forward_conditional_result(self):
        server, transport, thread = self.server()
        try:
            client_context = ssl.create_default_context(cafile=self.cert)
            conn = http.client.HTTPSConnection('localhost', server.server_port,
                                               timeout=3, context=client_context)
            conn.request('PUT', '/proxy', body=b'{}', headers={
                'X-SmartDose-Gateway-Key': KEY,
                'X-SmartDose-Upstream': RTDB,
                'If-Match': '"old"', 'X-Firebase-ETag': 'true'})
            response = conn.getresponse()
            self.assertEqual(response.status, 412)
            self.assertEqual(response.getheader('ETag'), '"revision"')
            self.assertEqual(response.read(), b'{}')
            self.assertEqual(len(transport.calls), 1)
            self.assertEqual(transport.calls[0]['headers']['If-Match'], '"old"')
            conn.close()
        finally:
            thread.join(4); server.server_close()

    def test_wrong_certificate_is_rejected_before_forwarding(self):
        server, transport, thread = self.server()
        try:
            context = ssl.create_default_context(cafile=self.wrong_cert)
            conn = http.client.HTTPSConnection('localhost', server.server_port,
                                               timeout=3, context=context)
            with self.assertRaises(ssl.SSLCertVerificationError):
                conn.request('GET', '/proxy', headers={
                    'X-SmartDose-Gateway-Key': KEY, 'X-SmartDose-Upstream': RTDB})
            self.assertFalse(transport.calls)
            conn.close()
        finally:
            thread.join(4); server.server_close()

    def test_wrong_gateway_key_is_rejected_after_tls(self):
        server, transport, thread = self.server()
        try:
            context = ssl.create_default_context(cafile=self.cert)
            conn = http.client.HTTPSConnection('localhost', server.server_port,
                                               timeout=3, context=context)
            conn.request('GET', '/proxy', headers={
                'X-SmartDose-Gateway-Key': 'wrong', 'X-SmartDose-Upstream': RTDB})
            response = conn.getresponse()
            self.assertEqual(response.status, 403)
            response.read()
            self.assertFalse(transport.calls)
            conn.close()
        finally:
            thread.join(4); server.server_close()

    def test_tls_handler_and_isolated_worker_preserve_claim_contract(self):
        transport = gateway.IsolatedTransport(worker_target=_conditional_worker, timeout=2)
        server, _, thread = self.server(transport)
        try:
            context = ssl.create_default_context(cafile=self.cert)
            conn = http.client.HTTPSConnection('localhost', server.server_port,
                                               timeout=4, context=context)
            conn.request('PUT', '/proxy', body=b'{}', headers={
                'X-SmartDose-Gateway-Key': KEY, 'X-SmartDose-Upstream': RTDB,
                'If-Match': '"old"', 'X-Firebase-ETag': 'true'})
            response = conn.getresponse()
            self.assertEqual(response.status, 412)
            self.assertEqual(response.getheader('ETag'), '"version"')
            self.assertEqual(response.read(), b'{}')
            conn.close()
        finally:
            thread.join(4); server.server_close(); transport.close()

    def test_trickled_headers_are_cut_off_by_total_deadline(self):
        with patch.object(gateway, 'CLIENT_TOTAL_SECONDS', .4):
            server, transport, thread = self.server()
            try:
                context = ssl.create_default_context(cafile=self.cert)
                raw = socket.create_connection(('127.0.0.1', server.server_port), timeout=3)
                conn = context.wrap_socket(raw, server_hostname='localhost')
                conn.settimeout(2)
                conn.sendall(b'GET /proxy HTTP/1.0\r\nX-Incomplete: ')
                time.sleep(.8)
                try:
                    self.assertEqual(conn.recv(1), b'')
                except (OSError, ssl.SSLError):
                    pass  # A TLS close/reset also proves the deadline fired.
                self.assertFalse(transport.calls)
                conn.close()
            finally:
                thread.join(4); server.server_close()

    def test_trickled_body_is_cut_off_before_upstream(self):
        with patch.object(gateway, 'CLIENT_TOTAL_SECONDS', .4):
            server, transport, thread = self.server()
            try:
                context = ssl.create_default_context(cafile=self.cert)
                raw = socket.create_connection(('127.0.0.1', server.server_port), timeout=3)
                conn = context.wrap_socket(raw, server_hostname='localhost')
                conn.settimeout(2)
                conn.sendall(b'PUT /proxy HTTP/1.0\r\nX-SmartDose-Gateway-Key: '
                    + KEY.encode() + b'\r\nX-SmartDose-Upstream: ' + RTDB.encode()
                    + b'\r\nContent-Length: 20\r\n\r\n{')
                time.sleep(.8)
                self.assertFalse(transport.calls)
                conn.close()
            finally:
                thread.join(4); server.server_close()

    def test_slow_body_cannot_leave_worker_running_after_client_deadline(self):
        with patch.object(gateway, 'CLIENT_TOTAL_SECONDS', 1.5), \
             patch.object(gateway, 'TEARDOWN_RESERVE_SECONDS', .3):
            transport = gateway.IsolatedTransport(worker_target=_partial_worker, timeout=2)
            server, _, thread = self.server(transport)
            start = time.monotonic()
            try:
                context = ssl.create_default_context(cafile=self.cert)
                raw = socket.create_connection(('127.0.0.1', server.server_port), timeout=3)
                conn = context.wrap_socket(raw, server_hostname='localhost')
                conn.settimeout(4)
                conn.sendall(b'PUT /proxy HTTP/1.0\r\nX-SmartDose-Gateway-Key: '
                    + KEY.encode() + b'\r\nX-SmartDose-Upstream: ' + RTDB.encode()
                    + b'\r\nContent-Length: 2\r\n\r\n{')
                time.sleep(.7)
                conn.sendall(b'}')
                data = conn.recv(4096)
                self.assertTrue(data.startswith(b'HTTP/1.0 502 '))
                self.assertLess(time.monotonic() - start, 2.5)
                self.assertTrue(transport.broken)
                self.assertFalse(transport.process.is_alive())
                conn.close()
            finally:
                thread.join(4); server.server_close(); transport.close()

class GatewayProxyTests(unittest.TestCase):
    def request(self, url=FS, method='POST', extra=(), body=b'{}', connection=None, path='/proxy'):
        headers = Headers([('X-SmartDose-Gateway-Key', KEY), ('X-SmartDose-Upstream', url), *extra])
        connection = connection or Connection()
        calls = []
        def factory(host, port, timeout):
            calls.append((host, port, timeout))
            return connection
        result = gateway.forward(method, path, headers, body, KEY, DEVICE, factory)
        return result, connection, calls

    def test_forwards_firestore_authorization_but_never_gateway_key(self):
        result, conn, calls = self.request(extra=[('Authorization', 'Bearer private-token'),
                                                   ('Content-Type', 'application/json')])
        self.assertEqual(result.status, 200)
        self.assertEqual(calls[0][0:2], ('firestore.googleapis.com', 443))
        method, path, body, headers = conn.calls[0]
        self.assertEqual(method, 'POST')
        self.assertEqual(path, '/v1/projects/' + PROJECT + '/databases/(default)/documents:commit')
        self.assertEqual(headers['Authorization'], 'Bearer private-token')
        self.assertNotIn('X-SmartDose-Gateway-Key', headers)
        self.assertNotIn('X-SmartDose-Upstream', headers)
        self.assertTrue(conn.closed)

    def test_forwards_conditional_claim_without_retry_and_preserves_etag(self):
        conn = Connection(Reply(412, b'{"status":"processing"}', [('ETag', '"revision"')]))
        result, conn, _ = self.request(RTDB, 'PUT', [('If-Match', '"old"'),
            ('X-Firebase-ETag', 'true')], b'{"status":"processing"}', conn)
        self.assertEqual(result.status, 412)
        self.assertEqual(result.headers.get('ETag'), '"revision"')
        self.assertEqual(len(conn.calls), 1)
        self.assertEqual(conn.calls[0][3]['If-Match'], '"old"')
        self.assertEqual(conn.calls[0][3]['X-Firebase-ETag'], 'true')
        self.assertTrue(conn.calls[0][1].endswith('?auth=private-token'))

    def test_requires_correct_single_gateway_key_and_single_upstream(self):
        for values in [[], [('X-SmartDose-Gateway-Key', 'wrong')],
                       [('X-SmartDose-Gateway-Key', KEY), ('X-SmartDose-Gateway-Key', KEY)]]:
            conn = Connection()
            headers = Headers([('X-SmartDose-Upstream', FS), *values])
            result = gateway.forward('POST', '/proxy', headers, b'{}', KEY, DEVICE,
                                     lambda *_: self.fail('must not call upstream'))
            self.assertEqual(result.status, 403)
        result, _, _ = self.request(extra=[('X-SmartDose-Upstream', FS)])
        self.assertEqual(result.status, 400)

    def test_expired_handler_deadline_never_starts_upstream(self):
        transport = StubTransport()
        headers = Headers([('X-SmartDose-Gateway-Key', KEY), ('X-SmartDose-Upstream', FS)])
        result = gateway.forward('POST', '/proxy', headers, b'{}', KEY, DEVICE,
                                 transport=transport, deadline=time.monotonic() - 1)
        self.assertEqual(result.status, 502)
        self.assertFalse(transport.calls)

    def test_rejects_non_allowlisted_or_unsafe_urls_without_network(self):
        bad = ['http://firestore.googleapis.com/a',
               'https://firestore.googleapis.com.evil.invalid/a',
               'https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword',
               'https://user:password@firestore.googleapis.com/a',
               'https://firestore.googleapis.com:444/a',
               'https://firestore.googleapis.com/a#fragment',
               'https://firestore.googleapis.com/v1/projects/other/databases/(default)/documents',
               'https://' + PROJECT + '-default-rtdb.firebaseio.com/.settings/rules.json',
               'https://' + PROJECT + '-default-rtdb.firebaseio.com/hardware/OTHER/commands.json',
               'https://' + PROJECT + '-default-rtdb.firebaseio.com/hardware/' + DEVICE + '/%2e%2e/rules.json']
        for url in bad:
            with self.subTest(url=url):
                result, conn, calls = self.request(url)
                self.assertEqual(result.status, 400)
                self.assertFalse(conn.calls)
                self.assertFalse(calls)

    def test_refuses_path_query_unknown_methods_and_hop_headers(self):
        for method, path in [('DELETE', '/proxy'), ('GET', '/proxy?token=secret'), ('GET', '/other')]:
            with self.subTest(method=method,path=path):
                result, conn, calls = self.request(RTDB, method, path=path, body=b'')
                self.assertIn(result.status, (400, 405))
                self.assertFalse(calls)
        result, conn, _ = self.request(extra=[('Cookie', 'private-cookie'), ('Host', 'evil.invalid'),
                                               ('Connection', 'close')])
        self.assertEqual(result.status, 200)
        self.assertFalse(set(conn.calls[0][3]) & {'Cookie', 'Host'})
        self.assertEqual(conn.calls[0][3]['Connection'], 'close')

    def test_ambiguous_write_error_never_retries_or_leaks_tokens(self):
        conn = Connection(failure=TimeoutError('secret upstream URL and private-token'))
        result, conn, _ = self.request(RTDB, 'PUT', body=b'private-body', connection=conn)
        self.assertEqual(result.status, 502)
        self.assertEqual(len(conn.calls), 1)
        self.assertNotIn(b'private', result.body)
        self.assertTrue(conn.closed)

    def test_redirects_and_oversized_or_compressed_responses_are_rejected(self):
        for reply in [Reply(302, b'', [('Location', 'https://evil.invalid')]),
                      Reply(200, b'x' * (gateway.MAX_RESPONSE_BYTES + 1)),
                      Reply(200, b'compressed', [('Content-Encoding', 'gzip')])]:
            result, conn, _ = self.request(connection=Connection(reply))
            self.assertEqual(result.status, 502)
            self.assertEqual(len(conn.calls), 1)
            self.assertNotIn('Location', result.headers)

    def test_fails_closed_for_oversized_input_and_missing_runtime_secrets(self):
        result, conn, calls = self.request(body=b'x' * (gateway.MAX_REQUEST_BYTES + 1))
        self.assertEqual(result.status, 413)
        self.assertFalse(calls)
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError): gateway.load_config()

    def test_key_file_requires_strong_key_and_private_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'key'
            path.write_text(KEY, encoding='ascii')
            path.chmod(0o600)
            self.assertEqual(gateway.read_gateway_key(str(path)), KEY)
            path.write_text('short', encoding='ascii')
            with self.assertRaises(ValueError): gateway.read_gateway_key(str(path))
            path.write_text('a' * 64, encoding='ascii')
            with self.assertRaises(ValueError): gateway.read_gateway_key(str(path))
            if os.name == 'posix':
                path.write_text(KEY, encoding='ascii'); path.chmod(0o644)
                with self.assertRaises(ValueError): gateway.read_gateway_key(str(path))

    def test_real_http_response_framing(self):
        examples = [
            (b'HTTP/1.0 200 OK\r\nContent-Length: 5\r\n\r\nhello', b'hello'),
            (b'HTTP/1.0 200 OK\r\nContent-Length: 0\r\n\r\n', b''),
            (b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n0\r\n\r\n', b'hello'),
        ]
        for wire, expected in examples:
            with self.subTest(wire=wire):
                sender, receiver = socket.socketpair()
                try:
                    sender.sendall(wire); sender.shutdown(socket.SHUT_WR)
                    response = http.client.HTTPResponse(receiver)
                    response.begin()
                    self.assertEqual(gateway._read_limited(response, Connection()), expected)
                    response.close()
                finally:
                    sender.close(); receiver.close()

    def test_real_http_response_rejects_truncated_and_oversized(self):
        examples = [
            b'HTTP/1.0 200 OK\r\nContent-Length: 8\r\n\r\nhello',
            b'HTTP/1.0 200 OK\r\nContent-Length: 262145\r\n\r\n',
            b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n8\r\nhello',
        ]
        for wire in examples:
            with self.subTest(wire=wire):
                sender, receiver = socket.socketpair()
                try:
                    sender.sendall(wire); sender.shutdown(socket.SHUT_WR)
                    response = http.client.HTTPResponse(receiver)
                    response.begin()
                    with self.assertRaises((ValueError, http.client.IncompleteRead)):
                        gateway._read_limited(response, Connection())
                    response.close()
                finally:
                    sender.close(); receiver.close()


if __name__ == '__main__':
    unittest.main()
