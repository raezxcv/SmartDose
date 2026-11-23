#!/usr/bin/env python3
"""Optional, metadata-only wrapper around the unchanged SmartDose Pi gateway.

No request, credential, URL, response body, address or identifier is logged.
This wrapper never sends requests, retries, changes doses, or alters gateway
security checks. It refuses to run against an unreviewed source file.
"""
import hashlib
import hmac
import importlib.util
import os
from pathlib import Path
import re
import sys
import threading
import time
from urllib.parse import urlsplit

REVIEWED_SHA256 = '902a1e06c4d0ecac6adea257a32d003a28355ce510ea5d784f920b9276900d55'
SOURCE = Path('/home/admin/smartpill/gateway/gateway_proxy.py')
STATUSES = frozenset((200, 201, 204, 400, 401, 403, 404, 405, 408, 409, 412, 413, 429, 500, 502, 503, 504))
# This is the address observed for the ESP at the time the observer was
# prepared. A changed address makes the label inconclusive; it is never logged.
OBSERVED_ESP_IP = '172.20.10.2'


def source_matches(data, expected=REVIEWED_SHA256):
    return hmac.compare_digest(hashlib.sha256(data).hexdigest(), expected)


def request_category(method, value):
    try:
        parts = urlsplit(value if isinstance(value, str) else '')
        host = parts.hostname or ''
        path = parts.path
        if host == 'firestore.googleapis.com':
            if method == 'POST' and path.endswith('/documents:batchGet'):
                return 'batch_get'
            if method == 'GET' and re.search(r'/documents/devices/[^/]+$', path):
                return 'device_get'
        if (method == 'GET' and (host.endswith('.firebaseio.com') or host.endswith('.firebasedatabase.app')) and
                re.search(r'/hardware/[^/]+/access\.json$', path)):
            return 'access_get'
    except (ValueError, UnicodeError):
        pass
    return 'other'


def install(module, enabled=False, sink=None, now=time.monotonic):
    if not enabled:
        return
    sink = sink or (lambda line: print(line, file=sys.stderr, flush=True))
    lock = threading.Lock()
    last = {}

    def source(peer):
        try:
            return 'esp' if peer[0] == OBSERVED_ESP_IP else 'other'
        except (TypeError, IndexError, KeyError):
            return 'unknown'

    def emit(client, stage, category=None, status=None):
        # Every emitted token comes from these fixed enumerations only.
        if client not in {'esp', 'other', 'unknown'} or stage not in {
                'arrival', 'key_ok', 'key_rejected', 'response',
                'response_write_failed', 'tls_ok', 'accept_or_tls_error'}:
            return
        if category is not None and category not in {'batch_get', 'device_get', 'access_get', 'other'}:
            return
        code = str(status) if type(status) is int and status in STATUSES else 'other'
        text = '[gateway-diag] ' + client + ' ' + stage
        if category is not None:
            text += ' ' + category
        if status is not None:
            text += ' ' + code
        try:
            with lock:
                current = now()
                if current - last.get(text, float('-inf')) < 15:
                    return
                last[text] = current
                sink(text)
        except Exception:
            pass  # A diagnostic failure must never alter an HTTP response.

    def category_for(handler):
        try:
            values = handler.headers.get_all('X-SmartDose-Upstream') or []
            return request_category(handler.command, values[0] if len(values) == 1 else None)
        except Exception:
            return 'other'

    original_respond = module.GatewayHandler._respond
    def respond(self, result):
        try:
            emit(source(self.client_address), 'response', category_for(self), result.status)
        except Exception:
            pass
        try:
            return original_respond(self, result)
        except BaseException:
            try:
                emit(source(self.client_address), 'response_write_failed')
            except Exception:
                pass
            raise

    def wrap_handler(original):
        def handle(self):
            try:
                client = source(self.client_address)
                emit(client, 'arrival', category_for(self))
                keys = self.headers.get_all('X-SmartDose-Gateway-Key') or []
                key_ok = (len(keys) == 1 and isinstance(keys[0], str) and
                          hmac.compare_digest(keys[0], self.server.config.gateway_key))
                emit(client, 'key_ok' if key_ok else 'key_rejected')
            except Exception:
                pass
            return original(self)
        return handle

    original_get_request = module.GatewayServer.get_request
    def get_request(self):
        try:
            result = original_get_request(self)
        except Exception:
            emit('unknown', 'accept_or_tls_error')
            raise
        try:
            emit(source(result[1]), 'tls_ok')
        except Exception:
            pass
        return result

    module.GatewayHandler._respond = respond
    for method in ('GET', 'POST', 'PUT', 'PATCH'):
        attr = 'do_' + method
        setattr(module.GatewayHandler, attr, wrap_handler(getattr(module.GatewayHandler, attr)))
    module.GatewayServer.get_request = get_request


def main():
    try:
        if not source_matches(SOURCE.read_bytes()):
            print('Gateway source differs from reviewed version; diagnostic not started.', file=sys.stderr)
            return 1
        spec = importlib.util.spec_from_file_location('smartdose_original_gateway', SOURCE)
        if spec is None or spec.loader is None:
            return 1
        original = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = original
        spec.loader.exec_module(original)
        enabled = os.environ.get('SMARTDOSE_GATEWAY_DIAGNOSTICS') == '1'
        install(original, enabled=enabled)
        return original.main()
    except Exception:
        print('Gateway diagnostic could not start.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
