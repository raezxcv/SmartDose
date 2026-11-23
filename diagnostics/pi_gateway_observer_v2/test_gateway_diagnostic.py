import types
import unittest
from email.message import Message

import gateway_diagnostic as diagnostic


def module_fixture():
    class Handler:
        def __init__(self, peer='172.20.10.2', key='real-key', fail_write=False):
            self.client_address = (peer, 45678)
            self.headers = Message()
            self.headers['X-SmartDose-Gateway-Key'] = key
            self.headers['X-SmartDose-Upstream'] = 'https://firestore.googleapis.com/v1/projects/private/databases/(default)/documents:batchGet?secret=private'
            self.server = types.SimpleNamespace(config=types.SimpleNamespace(gateway_key='real-key'))
            self.command = 'POST'
            self.fail_write = fail_write
            self.original_calls = 0
        def _respond(self, result):
            if self.fail_write:
                raise OSError('private body and secret')
            return result
        def _handle(self):
            self.original_calls += 1
            return self._respond(types.SimpleNamespace(status=200))
        do_POST = _handle
        do_GET = _handle
        do_PUT = _handle
        do_PATCH = _handle
    class Server:
        def get_request(self):
            return object(), ('172.20.10.2', 45678)
    return types.SimpleNamespace(GatewayHandler=Handler, GatewayServer=Server)


class ObserverTests(unittest.TestCase):
    def test_logs_request_stages_before_original_response_and_redacts(self):
        module = module_fixture()
        events = []
        diagnostic.install(module, enabled=True, sink=events.append, now=lambda: 100.0)
        handler = module.GatewayHandler()
        result = handler.do_POST()
        self.assertEqual(result.status, 200)
        self.assertEqual(handler.original_calls, 1)
        self.assertEqual(events, ['[gateway-diag] esp arrival batch_get',
                                  '[gateway-diag] esp key_ok',
                                  '[gateway-diag] esp response batch_get 200'])
        for secret in ('real-key', 'private', '172.20.10.2', '45678', 'firestore'):
            self.assertNotIn(secret, repr(events))

    def test_failed_response_is_recorded_but_exception_unchanged(self):
        module = module_fixture()
        events = []
        diagnostic.install(module, enabled=True, sink=events.append, now=lambda: 100.0)
        handler = module.GatewayHandler(fail_write=True)
        with self.assertRaisesRegex(OSError, 'private body and secret'):
            handler.do_POST()
        self.assertIn('[gateway-diag] esp response batch_get 200', events)
        self.assertIn('[gateway-diag] esp response_write_failed', events)
        self.assertLess(events.index('[gateway-diag] esp response batch_get 200'),
                        events.index('[gateway-diag] esp response_write_failed'))
        self.assertNotIn('private', repr(events))

    def test_foreign_client_and_bad_key_never_leak_values(self):
        module = module_fixture()
        events = []
        diagnostic.install(module, enabled=True, sink=events.append, now=lambda: 100.0)
        handler = module.GatewayHandler(peer='192.0.2.55', key='bad-secret')
        handler.do_POST()
        self.assertIn('[gateway-diag] other key_rejected', events)
        self.assertNotIn('bad-secret', repr(events))
        self.assertNotIn('192.0.2.55', repr(events))

    def test_logging_errors_do_not_change_original_behavior(self):
        module = module_fixture()
        def fail(_line):
            raise ValueError('logging failed')
        diagnostic.install(module, enabled=True, sink=fail, now=lambda: 100.0)
        handler = module.GatewayHandler()
        self.assertEqual(handler.do_POST().status, 200)
        self.assertEqual(handler.original_calls, 1)

    def test_tls_success_source_and_failure_without_exception_text(self):
        module = module_fixture()
        events = []
        diagnostic.install(module, enabled=True, sink=events.append, now=lambda: 100.0)
        module.GatewayServer().get_request()
        self.assertEqual(events, ['[gateway-diag] esp tls_ok'])
        other = module_fixture()
        def fail(_self):
            raise OSError('private problem')
        other.GatewayServer.get_request = fail
        diagnostic.install(other, enabled=True, sink=events.append, now=lambda: 100.0)
        with self.assertRaises(OSError):
            other.GatewayServer().get_request()
        self.assertEqual(events[-1], '[gateway-diag] unknown accept_or_tls_error')
        self.assertNotIn('private', repr(events))

    def test_disabled_mode_and_rate_limit(self):
        module = module_fixture()
        original = module.GatewayHandler.do_POST
        diagnostic.install(module, enabled=False)
        self.assertIs(module.GatewayHandler.do_POST, original)
        events = []
        diagnostic.install(module, enabled=True, sink=events.append, now=lambda: 100.0)
        handler = module.GatewayHandler()
        handler.do_POST()
        handler.do_POST()
        self.assertEqual(len(events), 3)
        self.assertEqual(handler.original_calls, 2)


if __name__ == '__main__':
    unittest.main()
