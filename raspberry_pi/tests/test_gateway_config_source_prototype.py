"""Offline Firebase adapter tests. The fake transport never opens sockets."""
import base64
import copy
import json
from pathlib import Path
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway_proxy as gateway
import gateway_config_prototype as config
import gateway_config_source_prototype as source

KEY = '0123456789abcdef' * 4
TOKEN = 'test.token.value'
DEVICE = 'SD-0124'
OWNER = 'test-patient'


def batch_fixture():
    rows = []
    for i in range(1, 11):
        fields = {'patientUid': {'stringValue': OWNER}, 'deviceId': {'stringValue': DEVICE},
                  'compartmentNumber': {'integerValue': str(i)}, 'stockCount': {'integerValue': '3'},
                  'medicationName': {'stringValue': 'test'}, 'dosage': {'stringValue': 'one'}}
        rows.append({'found': {'name': config.PROJECT_ROOT + f'compartments/{DEVICE}_comp_{i}', 'fields': fields}})
    return rows


class FakeTransport:
    def __init__(self):
        self.calls = []
        self.results = []
    def exchange(self, item, deadline=None, operation_id=None):
        self.calls.append((item, deadline))
        response = self.results.pop(0)
        if isinstance(response, BaseException): raise response
        return response


class Headers:
    def get_all(self, name):
        return {'Authorization': ['Bearer ' + TOKEN], 'X-SmartDose-Gateway-Key': [KEY]}.get(name)


def response(value, status=200):
    return gateway.GatewayResponse(status, json.dumps(value).encode())


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.transport = FakeTransport()
        self.deadline = time.monotonic() + 10
        self.fetch = source.FirebaseConfigSource(KEY, DEVICE, self.transport, self.deadline)
    def test_complete_handler_uses_device_token_and_known_read_paths_only(self):
        access = response({'patientUid': OWNER})
        device = response({'fields': {'patientUid': {'stringValue': OWNER}}})
        self.transport.results = [access, device, response(batch_fixture()), access, device]
        result = config.handle('GET', '/v1/device/config', Headers(), b'', KEY, DEVICE, self.fetch)
        self.assertEqual(result.status, 200)
        self.assertEqual(len(json.loads(result.body)['slots']), 10)
        self.assertEqual(len(self.transport.calls), 5)
        calls = [c[0] for c in self.transport.calls]
        self.assertEqual([c['method'] for c in calls], ['GET', 'GET', 'POST', 'GET', 'GET'])
        self.assertEqual(calls[0]['host'], gateway.RTDB_HOST)
        self.assertEqual(calls[0]['target'], f'/hardware/{DEVICE}/access.json?auth={TOKEN}')
        self.assertEqual(calls[1]['target'], gateway.FIRESTORE_ROOT + '/devices/' + DEVICE)
        self.assertEqual(calls[1]['headers']['Authorization'], 'Bearer ' + TOKEN)
        self.assertEqual(calls[2]['target'], gateway.FIRESTORE_ROOT + ':batchGet')
        self.assertEqual(calls[2]['headers']['Authorization'], 'Bearer ' + TOKEN)
        request = json.loads(base64.b64decode(calls[2]['body']))
        self.assertEqual(request['documents'], [config.PROJECT_ROOT + f'compartments/{DEVICE}_comp_{i}' for i in range(1, 11)])
        self.assertEqual(set(request['mask']['fieldPaths']), {'patientUid', 'deviceId', 'compartmentNumber', 'stockCount', 'medicationName', 'dosage'})
        self.assertTrue(all(deadline == self.deadline for _, deadline in self.transport.calls))
        self.assertNotIn(TOKEN.encode(), result.body)
    def test_non_200_and_bad_json_rejected_without_leaking_token(self):
        bad = [gateway.GatewayResponse(401, b'{}'), gateway.GatewayResponse(200, b'{'),
               gateway.GatewayResponse(200, b'{"patientUid":"a","patientUid":"b"}'),
               gateway.GatewayResponse(200, b'{"value":NaN}'),
               gateway.GatewayResponse(200, b'\xff'), RuntimeError(TOKEN)]
        for reply in bad:
            with self.subTest(reply=repr(reply)):
                self.transport = FakeTransport(); self.transport.results = [reply]
                self.fetch = source.FirebaseConfigSource(KEY, DEVICE, self.transport, time.monotonic() + 10)
                with self.assertRaises(source.SourceUnavailable) as raised:
                    self.fetch('access', TOKEN, DEVICE)
                self.assertNotIn(TOKEN, str(raised.exception))
    def test_rejects_wrong_response_types_and_nested_duplicate_keys(self):
        for kind, body in [('access', b'[]'), ('device', b'[]'), ('batch', b'{}'),
                           ('batch', b'[{"found":{"fields":{"x":1,"x":2}}}]')]:
            with self.subTest(kind=kind):
                self.transport = FakeTransport()
                self.transport.results = [gateway.GatewayResponse(200, body)]
                self.fetch = source.FirebaseConfigSource(KEY, DEVICE, self.transport, time.monotonic() + 10)
                with self.assertRaises(source.SourceUnavailable): self.fetch(kind, TOKEN, DEVICE)
    def test_rejects_oversized_body_and_malformed_batch(self):
        for body in (b'x' * (source.MAX_RESPONSE_BYTES + 1), b'[{"found":', b'[{"error":{}}]'):
            with self.subTest(size=len(body)):
                self.transport = FakeTransport(); self.transport.results = [gateway.GatewayResponse(200, body)]
                self.fetch = source.FirebaseConfigSource(KEY, DEVICE, self.transport, time.monotonic() + 10)
                result = config.handle('GET', '/v1/device/config', Headers(), b'', KEY, DEVICE,
                                       lambda kind, token, device: ({'patientUid': OWNER} if kind == 'access' else
                                           {'fields': {'patientUid': {'stringValue': OWNER}}} if kind == 'device' else
                                           self.fetch(kind, token, device)))
                self.assertNotEqual(result.status, 200)
    def test_mismatched_device_unknown_kind_and_expired_deadline_make_no_calls(self):
        for kind, token, device in [('access', TOKEN, 'wrong'), ('unknown', TOKEN, DEVICE),
                                    ('access', 'not a token', DEVICE)]:
            with self.subTest(kind=kind, device=device):
                with self.assertRaises(source.SourceUnavailable): self.fetch(kind, token, device)
        self.assertEqual(self.transport.calls, [])
        expired = source.FirebaseConfigSource(KEY, DEVICE, self.transport, time.monotonic() - 1)
        with self.assertRaises(source.SourceUnavailable): expired('access', TOKEN, DEVICE)
        self.assertEqual(self.transport.calls, [])
    def test_transport_exception_and_deadline_after_response_fail_closed(self):
        class Slow:
            def exchange(self, item, deadline=None, operation_id=None):
                time.sleep(0.7)
                return response({'patientUid': OWNER})
        fetch = source.FirebaseConfigSource(KEY, DEVICE, Slow(), time.monotonic() + 0.65)
        with self.assertRaises(source.SourceUnavailable): fetch('access', TOKEN, DEVICE)
    def test_cannot_fall_back_to_direct_network(self):
        with self.assertRaises(ValueError):
            source.FirebaseConfigSource(KEY, DEVICE, None, self.deadline)


if __name__ == '__main__': unittest.main()
