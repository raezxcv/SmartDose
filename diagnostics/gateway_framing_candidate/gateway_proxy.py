#!/usr/bin/env python3
"""Opt-in LAN HTTPS transport for an ESP's existing Firebase requests.

This proxy never owns Firebase credentials or commands and never retries a
request.  Authentication and all dispensing decisions remain on the ESP32.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import ipaddress
import json
import multiprocessing
import os
from pathlib import Path
import re
import socket
import ssl
import stat
import struct
import threading
import time
from urllib.parse import unquote, urlsplit


PROJECT = 'smart-pill-dispenser-baa02'
FIRESTORE_HOST = 'firestore.googleapis.com'
RTDB_HOST = PROJECT + '-default-rtdb.firebaseio.com'
FIRESTORE_ROOT = '/v1/projects/' + PROJECT + '/databases/(default)/documents'
MAX_REQUEST_BYTES = 65536
MAX_RESPONSE_BYTES = 262144
MAX_UPSTREAM_URL_BYTES = 8192
CONNECT_TIMEOUT_SECONDS = 4
UPSTREAM_DEADLINE_SECONDS = 6
CLIENT_TIMEOUT_SECONDS = 5
CLIENT_TOTAL_SECONDS = 7
TRANSPORT_DEADLINE_SECONDS = 5
TEARDOWN_RESERVE_SECONDS = .5
MAX_IPC_FRAME_BYTES = 524288
ALLOWED_METHODS = frozenset(('GET', 'POST', 'PUT', 'PATCH'))
FORWARDED_HEADERS = ('Authorization', 'Content-Type', 'X-Firebase-ETag', 'If-Match')
PRIVATE_NETWORKS = tuple(ipaddress.ip_network(value) for value in
                         ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))


@dataclass(frozen=True)
class GatewayResponse:
    status: int
    body: bytes = field(default=b'', repr=False)
    headers: dict | None = field(default=None, repr=False)


@dataclass(frozen=True)
class GatewayConfig:
    bind_address: str
    port: int
    device_id: str
    gateway_key: str = field(repr=False)
    tls_cert: str
    tls_key: str


def _error(status):
    # Never echo a URL, header, token, request body, or exception to the client.
    return GatewayResponse(status, b'Gateway request unavailable', {})


def _single_header(headers, name):
    values = headers.get_all(name) or []
    if len(values) != 1 or not isinstance(values[0], str):
        return None
    value = values[0]
    if not value or any(ord(char) < 32 or ord(char) >= 127 for char in value):
        return None
    return value


def _valid_device_id(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Z0-9_-]{1,32}', value) is not None


def _upstream_url(value, device_id):
    if (not isinstance(value, str) or len(value.encode('utf-8')) > MAX_UPSTREAM_URL_BYTES
            or any(ord(char) < 32 or ord(char) >= 127 for char in value)
            or '\\' in value or '#' in value):
        return None
    try:
        parts = urlsplit(value)
        host = parts.hostname
        port = parts.port
    except (ValueError, UnicodeError):
        return None
    if (parts.scheme != 'https' or host not in (FIRESTORE_HOST, RTDB_HOST)
            or port not in (None, 443) or parts.username is not None
            or parts.password is not None or not parts.path.startswith('/')):
        return None
    path = parts.path
    # Encoded path separators and repeated/dot segments can cross boundaries
    # after another server normalizes the URL. Queries remain byte-for-byte.
    if re.search(r'%(?![0-9a-fA-F]{2})', path):
        return None
    decoded = path
    for _ in range(3):
        if re.search(r'%2f|%5c', decoded, re.I):
            return None
        decoded = unquote(decoded)
        if '\\' in decoded or any(ord(char) < 32 or ord(char) == 127 for char in decoded):
            return None
        if '//' in decoded or any(part in ('.', '..') for part in decoded.split('/')):
            return None
    if host == FIRESTORE_HOST:
        if not (decoded == FIRESTORE_ROOT or decoded.startswith(FIRESTORE_ROOT + '/')
                or decoded.startswith(FIRESTORE_ROOT + ':')):
            return None
    else:
        prefix = '/hardware/' + device_id
        if not (decoded.startswith(prefix + '/') and decoded.endswith('.json')):
            return None
    return host, path + (('?' + parts.query) if parts.query else '')


def _read_strict_chunks(response, connection):
    """Decode a bounded chunked body with mandatory CRLF and final terminator.

    Chunk extensions and trailers are intentionally unsupported. Fail closed
    rather than treating partially received data as a complete response.
    """
    deadline = time.monotonic() + UPSTREAM_DEADLINE_SECONDS
    data = bytearray()
    sock = getattr(connection, 'sock', None)
    if sock is None:
        sock = getattr(getattr(getattr(response, 'fp', None), 'raw', None), '_sock', None)
    if sock is None:
        raise ValueError('Cannot bound upstream read')

    def read_some(n):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Upstream response deadline')
        sock.settimeout(min(CONNECT_TIMEOUT_SECONDS, remaining))
        chunk = response.fp.read1(n)
        if not chunk:
            raise ValueError('Truncated chunked response')
        return chunk

    def exact(n):
        result = bytearray()
        while len(result) < n:
            result.extend(read_some(n - len(result)))
        return bytes(result)

    def line():
        result = bytearray()
        while len(result) < 32:
            result.extend(exact(1))
            if result[-2:] == b'\r\n':
                return bytes(result[:-2])
        raise ValueError('Chunk header too long')

    for _ in range(8192):
        header = line()
        if not header or any(c not in b'0123456789abcdefABCDEF' for c in header):
            raise ValueError('Unsupported chunk size or extension')
        size = int(header, 16)
        if size == 0:
            if exact(2) != b'\r\n':
                raise ValueError('Unsupported trailer or missing terminator')
            return bytes(data)
        if size > MAX_RESPONSE_BYTES - len(data):
            raise ValueError('Response too large')
        while size:
            chunk = read_some(min(size, 8192))
            data.extend(chunk)
            size -= len(chunk)
        if exact(2) != b'\r\n':
            raise ValueError('Invalid chunk terminator')
    raise ValueError('Too many chunks')


def _read_limited(response, connection):
    # Never turn an EOF-delimited, potentially truncated upstream message into
    # an apparently complete downstream Content-Length response.
    lengths = response.headers.get_all('Content-Length') or []
    transfers = response.headers.get_all('Transfer-Encoding') or []
    if len(lengths) > 1 or len(transfers) > 1 or (lengths and transfers):
        raise ValueError('Ambiguous response framing')
    length = lengths[0].strip() if lengths else None
    if transfers and transfers[0].strip().lower() != 'chunked':
        raise ValueError('Unsupported transfer encoding')
    if not lengths and not transfers:
        if response.status == 204:
            return b''
        raise ValueError('Unframed upstream response')
    if length is not None:
        if not length or not all('0' <= c <= '9' for c in length) or int(length) > MAX_RESPONSE_BYTES:
            raise ValueError('Invalid response length')
    encoding = response.getheader('Content-Encoding')
    if encoding and encoding.lower().strip() != 'identity':
        raise ValueError('Unsupported response encoding')
    if transfers:
        return _read_strict_chunks(response, connection)
    if length == '0' or getattr(response, 'length', None) == 0:
        return b''
    # HTTPResponse.read1 performs at most one underlying buffered read. Reset
    # socket timeout to the remaining deadline on every read, preventing a
    # slow stream from keeping the sole gateway request busy indefinitely.
    if not hasattr(response, 'read1'):  # Lightweight test doubles only.
        body = response.read(MAX_RESPONSE_BYTES + 1)
        if len(body) > MAX_RESPONSE_BYTES:
            raise ValueError('Response too large')
        return body
    deadline = time.monotonic() + UPSTREAM_DEADLINE_SECONDS
    data = bytearray()
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Upstream response deadline')
        sock = getattr(connection, 'sock', None)
        if sock is None:
            # In HTTP/1.0/Connection: close, http.client transfers socket
            # ownership to the response's buffered reader.
            sock = getattr(getattr(getattr(response, 'fp', None), 'raw', None), '_sock', None)
        if sock is None:
            raise ValueError('Cannot bound upstream read')
        sock.settimeout(min(CONNECT_TIMEOUT_SECONDS, remaining))
        chunk = response.read1(min(8192, MAX_RESPONSE_BYTES + 1 - len(data)))
        if not chunk:
            if length is not None and len(data) != int(length):
                raise ValueError('Truncated response')
            return bytes(data)
        data.extend(chunk)
        if len(data) > MAX_RESPONSE_BYTES:
            raise ValueError('Response too large')
        # HTTPResponse closes its buffered reader immediately after the last
        # advertised byte. Do not look up its socket again after completion.
        if length is not None and len(data) == int(length):
            return bytes(data)


def forward(method, path, headers, body, key, device_id, connection_factory=None, transport=None,
            deadline=None, operation_id=None):
    supplied = _single_header(headers, 'X-SmartDose-Gateway-Key')
    # Reject malformed/duplicate keys before any network connection.
    if (not isinstance(key, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', key)
            or supplied is None or not hmac.compare_digest(supplied, key)):
        return _error(403)
    if path != '/proxy' or not _valid_device_id(device_id):
        return _error(400)
    if method not in ALLOWED_METHODS:
        return _error(405)
    if not isinstance(body, bytes):
        return _error(400)
    if len(body) > MAX_REQUEST_BYTES:
        return _error(413)
    if method == 'GET' and body:
        return _error(400)
    upstream = _upstream_url(_single_header(headers, 'X-SmartDose-Upstream'), device_id)
    if upstream is None:
        return _error(400)
    forwarded = {'Accept-Encoding': 'identity', 'Connection': 'close'}
    for name in FORWARDED_HEADERS:
        values = headers.get_all(name) or []
        if len(values) > 1:
            return _error(400)
        if values:
            value = _single_header(headers, name)
            if value is None:
                return _error(400)
            forwarded[name] = value
    host, target = upstream
    if transport is not None:
        if deadline is not None and time.monotonic() >= deadline - TEARDOWN_RESERVE_SECONDS:
            return _error(502)
        return transport.exchange({'host': host, 'target': target, 'method': method,
                                   'headers': forwarded,
                                   'body': base64.b64encode(body).decode('ascii')}, deadline=deadline,
                                  operation_id=operation_id)
    # Injectable direct path is used only by offline unit tests. The running
    # service always uses the process-isolated transport below.
    return _perform_upstream(host, target, method, forwarded, body, connection_factory)


def _perform_upstream(host, target, method, forwarded, body, connection_factory=None):
    connection = None
    try:
        if connection_factory is None:
            connection = http.client.HTTPSConnection(host, 443, timeout=CONNECT_TIMEOUT_SECONDS,
                                                     context=ssl.create_default_context())
        else:
            connection = connection_factory(host, 443, CONNECT_TIMEOUT_SECONDS)
        # A single upstream request only. A lost response is never replayed.
        connection.request(method, target, body=body if method != 'GET' else None,
                           headers=forwarded)
        response = connection.getresponse()
        if not isinstance(response.status, int) or response.status < 200 or response.status >= 600:
            return _error(502)
        if 300 <= response.status < 400:
            return _error(502)  # Never forward credentials to a redirect target.
        data = _read_limited(response, connection)
        outgoing = {}
        for name in ('Content-Type', 'ETag'):
            value = response.getheader(name)
            if value and not any(ord(char) < 32 or ord(char) == 127 for char in value):
                outgoing[name] = value
        return GatewayResponse(response.status, data, outgoing)
    except Exception:
        return _error(502)
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass


def _remaining(deadline):
    if deadline is None:
        return None
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('Gateway transport deadline')
    return remaining


def _recv_exact(sock, size, deadline):
    data = bytearray()
    while len(data) < size:
        sock.settimeout(_remaining(deadline))
        chunk = sock.recv(min(8192, size - len(data)))
        if not chunk:
            raise EOFError('Gateway worker connection closed')
        data.extend(chunk)
    return bytes(data)


def _recv_frame(sock, deadline):
    size = struct.unpack('!I', _recv_exact(sock, 4, deadline))[0]
    if size == 0 or size > MAX_IPC_FRAME_BYTES:
        raise ValueError('Invalid gateway worker frame')
    value = json.loads(_recv_exact(sock, size, deadline).decode('utf-8'))
    if not isinstance(value, dict):
        raise ValueError('Invalid gateway worker response')
    return value


def _send_frame(sock, value, deadline):
    payload = json.dumps(value, separators=(',', ':'), ensure_ascii=True).encode('utf-8')
    if not payload or len(payload) > MAX_IPC_FRAME_BYTES:
        raise ValueError('Invalid gateway worker frame')
    sock.settimeout(_remaining(deadline))
    # Python's socket.sendall timeout covers the total operation, not each byte.
    sock.sendall(struct.pack('!I', len(payload)) + payload)


def _worker(sock):
    # The parent sends already-validated host/path/headers. No credentials are
    # stored, logged, or used after the one request completes.
    try:
        while True:
            item = _recv_frame(sock, None)
            body = base64.b64decode(item['body'], validate=True)
            response = _perform_upstream(item['host'], item['target'], item['method'],
                                         item['headers'], body)
            _send_frame(sock, {'status': response.status,
                               'body': base64.b64encode(response.body).decode('ascii'),
                               'headers': response.headers or {}}, None)
    except BaseException:
        pass  # Never emit an exception containing forwarded request details.
    finally:
        try:
            sock.close()
        except OSError:
            pass


class IsolatedTransport:
    """One persistent subprocess; a timeout kills it and breaks the gateway.

    The service exits after responding to a timeout so systemd can restart it.
    No second request is accepted while an earlier worker could still run.
    """
    def __init__(self, worker_target=None, timeout=TRANSPORT_DEADLINE_SECONDS):
        if not 0 < timeout <= TRANSPORT_DEADLINE_SECONDS:
            raise ValueError('Unsafe gateway deadline')
        self.timeout = timeout
        self.broken = False
        self.lock = threading.Lock()
        self.state_lock = threading.Lock()
        self.abort_lock = threading.Lock()
        self.active_operation = None
        self.sock, child = socket.socketpair()
        self.process = multiprocessing.get_context('spawn').Process(
            target=worker_target or _worker, args=(child,), daemon=True)
        try:
            self.process.start()
        except BaseException:
            self.sock.close()
            child.close()
            raise
        child.close()

    def _abort(self):
        with self.abort_lock:
            if self.broken:
                return
            self.broken = True
            # Terminate before returning an error and never accept a second
            # request. Firebase may already have received the write.
            try:
                if self.process.is_alive():
                    self.process.terminate()
            except (OSError, ValueError):
                pass
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self.sock.close()
            try:
                self.process.join(timeout=.2)
                if self.process.is_alive():
                    self.process.kill()
                    self.process.join(timeout=.2)
            except (OSError, ValueError):
                pass

    def cancel_active(self, operation_id):
        # The client deadline and request start share a lock: a timeout cannot
        # observe an idle worker while an expired request is about to start.
        with self.state_lock:
            if operation_id is not None and self.active_operation is operation_id:
                self._abort()

    def exchange(self, item, deadline=None, operation_id=None):
        if self.broken or not self.lock.acquire(blocking=False):
            return _error(502)
        if operation_id is None:
            operation_id = object()
        try:
            with self.state_lock:
                end = time.monotonic() + self.timeout
                if deadline is not None:
                    end = min(end, deadline - TEARDOWN_RESERVE_SECONDS)
                if end <= time.monotonic():
                    return _error(502)  # No upstream request was sent.
                self.active_operation = operation_id
            if self.broken or not self.process.is_alive():
                self._abort()
                return _error(502)
            _send_frame(self.sock, item, end)
            result = _recv_frame(self.sock, end)
            status, encoded, headers = result.get('status'), result.get('body'), result.get('headers')
            if (not isinstance(status, int) or status < 200 or status >= 600
                    or 300 <= status < 400 or not isinstance(encoded, str)
                    or not isinstance(headers, dict) or set(headers) - {'Content-Type', 'ETag'}):
                raise ValueError('Invalid worker response')
            body = base64.b64decode(encoded, validate=True)
            if len(body) > MAX_RESPONSE_BYTES or any(
                    not isinstance(v, str) or any(ord(c) < 32 or ord(c) >= 127 for c in v)
                    for v in headers.values()):
                raise ValueError('Invalid worker response')
            return GatewayResponse(status, body, headers)
        except Exception:
            self._abort()
            return _error(502)
        finally:
            with self.state_lock:
                if self.active_operation is operation_id:
                    self.active_operation = None
            self.lock.release()

    def close(self):
        if not self.broken:
            self._abort()


def _regular_private_file(path):
    if not path or not Path(path).is_absolute():
        raise ValueError('Private file must be an absolute path')
    details = os.stat(path, follow_symlinks=False)
    if not stat.S_ISREG(details.st_mode):
        raise ValueError('Private file must be regular')
    if os.name == 'posix' and ((details.st_mode & 0o077) or details.st_uid not in (0, os.geteuid())):
        raise ValueError('Private file permissions or owner are unsafe')


def read_gateway_key(path):
    _regular_private_file(path)
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0)
    descriptor = os.open(path, flags)
    try:
        details = os.fstat(descriptor)
        if not stat.S_ISREG(details.st_mode) or (os.name == 'posix' and
                ((details.st_mode & 0o077) or details.st_uid not in (0, os.geteuid()))):
            raise ValueError('Private file permissions or owner are unsafe')
        raw = os.read(descriptor, 130)
    finally:
        os.close(descriptor)
    try:
        value = raw.decode('ascii').strip()
    except UnicodeError as error:
        raise ValueError('Invalid gateway key') from error
    # This catches obvious accidental defaults, not all predictable secrets.
    # Provisioning MUST use a cryptographic random generator.
    if not re.fullmatch(r'[0-9a-fA-F]{64}', value) or len(set(value.lower())) < 8:
        raise ValueError('Gateway key must be 32 random bytes as 64 hex characters')
    return value


def load_config():
    address = os.environ.get('SMARTDOSE_GATEWAY_BIND', '')
    port_text = os.environ.get('SMARTDOSE_GATEWAY_PORT', '')
    device_id = os.environ.get('SMARTDOSE_GATEWAY_DEVICE_ID', '')
    key_file = os.environ.get('SMARTDOSE_GATEWAY_KEY_FILE', '')
    tls_cert = os.environ.get('SMARTDOSE_GATEWAY_TLS_CERT', '')
    tls_key = os.environ.get('SMARTDOSE_GATEWAY_TLS_KEY', '')
    try:
        ip = ipaddress.ip_address(address)
        port = int(port_text)
        if (ip.version != 4 or not any(ip in network for network in PRIVATE_NETWORKS)
                or not 1024 <= port <= 65535 or not _valid_device_id(device_id)):
            raise ValueError('Invalid gateway settings')
        _regular_private_file(tls_key)
        if not Path(tls_cert).is_absolute() or not Path(tls_cert).is_file() or Path(tls_cert).is_symlink():
            raise ValueError('Invalid gateway certificate')
        key = read_gateway_key(key_file)
    except (ValueError, OSError, TypeError) as error:
        raise ValueError('Gateway configuration is missing or unsafe') from error
    return GatewayConfig(address, port, device_id, key, tls_cert, tls_key)


class GatewayHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.0'

    def setup(self):
        super().setup()
        # Socket inactivity timeouts alone do not stop a client trickling one
        # byte at a time. Bound the complete request (including header reads).
        self._request_deadline = time.monotonic() + CLIENT_TOTAL_SECONDS
        self._request_operation = object()
        self._client_deadline = threading.Timer(CLIENT_TOTAL_SECONDS, self._expire_client)
        self._client_deadline.daemon = True
        self._client_deadline.start()

    def _expire_client(self):
        cancel = getattr(self.server.transport, 'cancel_active', None)
        if cancel is not None:
            cancel(self._request_operation)
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def finish(self):
        try:
            super().finish()
        finally:
            self._client_deadline.cancel()

    def log_message(self, _format, *_args):
        pass  # Never log upstream URLs, authorization headers, or bodies.

    def _respond(self, result):
        self.send_response_only(result.status)
        self.send_header('Content-Type', (result.headers or {}).get('Content-Type', 'text/plain'))
        if 'ETag' in (result.headers or {}):
            self.send_header('ETag', result.headers['ETag'])
        self.send_header('Content-Length', str(len(result.body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Connection', 'close')
        self.end_headers()
        if result.body:
            self.wfile.write(result.body)

    def _handle(self):
        # Reject transfer-encoding and ambiguous length before reading payload.
        self.connection.settimeout(CLIENT_TIMEOUT_SECONDS)
        supplied = _single_header(self.headers, 'X-SmartDose-Gateway-Key')
        if supplied is None or not hmac.compare_digest(supplied, self.server.config.gateway_key):
            self._respond(_error(403)); return
        lengths = self.headers.get_all('Content-Length') or []
        if self.headers.get_all('Transfer-Encoding') or len(lengths) > 1:
            self._respond(_error(400)); return
        if lengths and (not lengths[0].isdigit() or int(lengths[0]) > MAX_REQUEST_BYTES):
            self._respond(_error(413)); return
        length = int(lengths[0]) if lengths else 0
        if self.command != 'GET' and not lengths:
            self._respond(_error(400)); return
        try:
            body = self.rfile.read(length) if length else b''
            if len(body) != length:
                self._respond(_error(400)); return
            result = forward(self.command, self.path, self.headers, body,
                             self.server.config.gateway_key, self.server.config.device_id,
                             transport=self.server.transport, deadline=self._request_deadline,
                             operation_id=self._request_operation)
            self._respond(result)
        except Exception:
            # Never print exceptions: they may contain sensitive URL or body data.
            try:
                self._respond(_error(502))
            except Exception:
                pass

    do_GET = _handle
    do_POST = _handle
    do_PUT = _handle
    do_PATCH = _handle


class GatewayServer(HTTPServer):
    request_queue_size = 5

    def __init__(self, config, context, transport):
        self.config, self.tls_context, self.transport = config, context, transport
        super().__init__((config.bind_address, config.port), GatewayHandler)
        self.timeout = .5

    def get_request(self):
        sock, address = self.socket.accept()
        sock.settimeout(CLIENT_TIMEOUT_SECONDS)
        try:
            return self.tls_context.wrap_socket(sock, server_side=True), address
        except Exception:
            sock.close()
            raise

    def handle_error(self, _request, _client_address):
        pass  # No request paths, client data, or exception details in logs.


def main():
    try:
        config = load_config()
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(config.tls_cert, config.tls_key)
        transport = IsolatedTransport()
        try:
            server = GatewayServer(config, context, transport)
        except Exception:
            transport.close()
            raise
    except Exception:
        # Detailed errors may expose configured paths or secret-bearing input.
        print('SmartDose gateway configuration unavailable or unsafe.', file=__import__('sys').stderr)
        return 1
    failed = False
    try:
        # If upstream exceeds its deadline, the worker is killed and no more
        # requests are accepted in this process. systemd can start a fresh
        # service; no timed-out Firebase write is replayed by the gateway.
        while not transport.broken:
            server.handle_request()
        failed = transport.broken
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        transport.close()
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
