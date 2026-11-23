import contextlib
import hashlib
import io
import importlib.util
import os
from pathlib import Path
import tempfile
import types
import unittest
from email.message import Message
from unittest.mock import patch

import gateway_diagnostic as diagnostic


class Handler:
    def __init__(self, upstream, key='test-gateway-key', status_method='GET'):
        self.command = status_method
        self.headers = Message()
        self.headers['X-SmartDose-Upstream'] = upstream
        self.headers['X-SmartDose-Gateway-Key'] = key
        self.server = types.SimpleNamespace(config=types.SimpleNamespace(gateway_key='test-gateway-key'))
        self.responses = []

    def _respond(self, response):
        self.responses.append(response)


class Server:
    def get_request(self):
        return 'same result'


def module_fixture():
    class H(Handler):
        pass
    class S(Server):
        pass
    return types.SimpleNamespace(GatewayHandler=H, GatewayServer=S)


class DiagnosticTests(unittest.TestCase):
    def test_disabled_does_not_patch_gateway(self):
        m = module_fixture()
        original = m.GatewayHandler._respond
        diagnostic.install(m, enabled=False, sink=lambda _: self.fail('unexpected log'))
        self.assertIs(original, m.GatewayHandler._respond)

    def test_event_contains_only_static_category_and_status(self):
        m = module_fixture()
        lines = []
        diagnostic.install(m, enabled=True, sink=lines.append, now=lambda: 100.0)
        secret = 'do-not-log-token-or-patient'
        handler = m.GatewayHandler('https://firestore.googleapis.com/v1/projects/private/databases/(default)/documents:batchGet?token=' + secret,
                                   status_method='POST')
        response = types.SimpleNamespace(status=200, body=secret.encode(), headers={'secret': secret})
        handler._respond(response)
        self.assertEqual(handler.responses, [response])
        self.assertEqual(lines, ['[gateway-diag] batch_get 200'])
        self.assertNotIn(secret, repr(lines))

    def test_auth_rejection_and_tls_failure_are_redacted_and_propagated(self):
        m = module_fixture()
        lines = []
        diagnostic.install(m, enabled=True, sink=lines.append, now=lambda: 100.0)
        handler = m.GatewayHandler('https://example.invalid/private?token=hide-me', key='wrong-secret')
        response = types.SimpleNamespace(status=403)
        handler._respond(response)
        self.assertEqual(lines, ['[gateway-diag] key_rejected 403'])
        self.assertNotIn('secret', repr(lines))
        self.assertEqual(m.GatewayServer().get_request(), 'same result')
        self.assertEqual(lines[-1], '[gateway-diag] tls_ok')

    def test_logging_failure_never_changes_response(self):
        m = module_fixture()
        def broken(_):
            raise OSError('private error')
        diagnostic.install(m, enabled=True, sink=broken, now=lambda: 100.0)
        handler = m.GatewayHandler('https://example.invalid/secret')
        result = types.SimpleNamespace(status=502)
        handler._respond(result)
        self.assertEqual(handler.responses, [result])

    def test_actual_gateway_response_preserves_body_and_headers(self):
        source = Path(__file__).resolve().parents[2] / 'raspberry_pi' / 'gateway_proxy.py'
        spec = importlib.util.spec_from_file_location('gateway_for_diagnostic_test', source)
        import sys
        gateway = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = gateway
        spec.loader.exec_module(gateway)
        lines = []
        diagnostic.install(gateway, enabled=True, sink=lines.append, now=lambda: 100.0)
        sent = []
        handler = Handler('https://firestore.googleapis.com/v1/projects/private/databases/(default)/documents:batchGet?secret=never-log', status_method='POST')
        handler.wfile = io.BytesIO()
        handler.send_response_only = lambda value: sent.append(('status', value))
        handler.send_header = lambda key, value: sent.append((key, value))
        handler.end_headers = lambda: sent.append(('end', None))
        response = gateway.GatewayResponse(200, b'actual-response', {'Content-Type': 'application/json', 'ETag': 'same-etag'})
        gateway.GatewayHandler._respond(handler, response)
        self.assertEqual(handler.wfile.getvalue(), b'actual-response')
        self.assertIn(('status', 200), sent)
        self.assertIn(('Content-Length', str(len(b'actual-response'))), sent)
        self.assertIn(('ETag', 'same-etag'), sent)
        self.assertEqual(lines, ['[gateway-diag] batch_get 200'])

    def test_tls_error_is_reraised_without_exception_text(self):
        m = module_fixture()
        def fail(_self):
            raise ValueError('secret-token-never-log')
        m.GatewayServer.get_request = fail
        lines = []
        diagnostic.install(m, enabled=True, sink=lines.append, now=lambda: 100.0)
        with self.assertRaises(ValueError):
            m.GatewayServer().get_request()
        self.assertEqual(lines, ['[gateway-diag] tls_error'])

    def test_rate_limit_and_source_hash_guard(self):
        self.assertTrue(diagnostic.source_matches(b'abc', hashlib.sha256(b'abc').hexdigest()))
        self.assertFalse(diagnostic.source_matches(b'abd', hashlib.sha256(b'abc').hexdigest()))
        m = module_fixture()
        lines = []
        diagnostic.install(m, enabled=True, sink=lines.append, now=lambda: 100.0)
        handler = m.GatewayHandler('https://example.invalid/secret')
        handler._respond(types.SimpleNamespace(status=200))
        handler._respond(types.SimpleNamespace(status=200))
        self.assertEqual(lines, ['[gateway-diag] other 200'])
        self.assertEqual(len(handler.responses), 2)

    def test_unreviewed_source_is_not_executed(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'gateway_proxy.py'
            marker = Path(directory) / 'executed'
            source.write_text('from pathlib import Path\nPath(' + repr(str(marker)) + ').touch()\n')
            output = io.StringIO()
            with patch.object(diagnostic, 'SOURCE', source), contextlib.redirect_stderr(output):
                self.assertEqual(diagnostic.main(), 1)
            self.assertFalse(marker.exists())
            self.assertIn('differs from reviewed version', output.getvalue())


if __name__ == '__main__':
    unittest.main()
