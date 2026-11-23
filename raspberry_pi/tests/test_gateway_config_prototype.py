"""Offline contract checks: no Firebase, device, or running service access."""
import copy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gateway_config_prototype as config

KEY = '0123456789abcdef' * 4
DEVICE = 'SD-0124'
OWNER = 'patient-test'
TOKEN = 'test.token.value'
PREFIX = 'projects/smart-pill-dispenser-baa02/databases/(default)/documents/'


class Headers:
    def __init__(self, values): self.values = values
    def get_all(self, key):
        values = [v for k, v in self.values if k.lower() == key.lower()]
        return values or None


def fixture():
    device = {'fields': {'patientUid': {'stringValue': OWNER}}}
    access = {'patientUid': OWNER}
    batch = []
    for i in range(1, 11):
        fields = {'patientUid': {'stringValue': OWNER}, 'deviceId': {'stringValue': DEVICE},
                  'compartmentNumber': {'integerValue': str(i)}, 'stockCount': {'integerValue': '5'},
                  'medicationName': {'stringValue': 'test'}, 'dosage': {'stringValue': 'one'}}
        batch.append({'found': {'name': PREFIX + f'compartments/{DEVICE}_comp_{i}', 'fields': fields}})
    return access, device, batch


class FakeUpstream:
    def __init__(self):
        access, device, self.batch = fixture()
        self.replies = [access, device, self.batch, access, device]
        self.calls = []
    def __call__(self, kind, token, device):
        self.calls.append((kind, token, device))
        obj = self.replies.pop(0)
        if isinstance(obj, Exception): raise obj
        return obj


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.headers = Headers([('Authorization', 'Bearer ' + TOKEN), ('X-SmartDose-Gateway-Key', KEY)])
        self.fetch = FakeUpstream()
    def request(self):
        return config.handle('GET', '/v1/device/config', self.headers, b'', KEY, DEVICE, self.fetch)
    def rejected(self):
        result = self.request()
        self.assertNotEqual(result.status, 200)
        self.assertNotIn(OWNER.encode(), result.body)
        self.assertNotIn(TOKEN.encode(), result.body)
    def test_valid_config_requires_two_ordered_owner_checks(self):
        result = self.request()
        self.assertEqual(result.status, 200)
        body = json.loads(result.body)
        self.assertEqual(body['patientUid'], OWNER)
        self.assertEqual([s['slot'] for s in body['slots']], list(range(1, 11)))
        self.assertEqual([c[0] for c in self.fetch.calls], ['access','device','batch','access','device'])
        self.assertTrue(all(c[1:] == (TOKEN, DEVICE) for c in self.fetch.calls))
    def test_bad_auth_never_contacts_upstream(self):
        self.headers = Headers([('Authorization', 'Bearer ' + TOKEN), ('X-SmartDose-Gateway-Key', 'bad')])
        self.rejected()
        self.assertEqual(self.fetch.calls, [])
    def test_duplicate_auth_header_rejected(self):
        self.headers = Headers([('Authorization', 'Bearer ' + TOKEN), ('Authorization', 'Bearer other'), ('X-SmartDose-Gateway-Key', KEY)])
        self.rejected()
        self.assertEqual(self.fetch.calls, [])
    def test_changed_owner_and_incomplete_recheck_rejected(self):
        self.fetch.replies[3] = {'patientUid': 'different'}
        self.rejected()
    def test_changed_device_or_missing_recheck_rejected(self):
        for second in ({'fields': {'patientUid': {'stringValue': 'different'}}}, None, RuntimeError('failed')):
            with self.subTest(second=second):
                self.fetch = FakeUpstream()
                self.fetch.replies[4] = second
                self.rejected()
    def test_initial_ownership_mismatch_and_missing_access_rejected(self):
        for access in ({'patientUid': 'different'}, {}, None):
            with self.subTest(access=access):
                self.fetch = FakeUpstream()
                self.fetch.replies[0] = access
                self.rejected()
    def test_missing_duplicate_and_mismatched_slot_rejected(self):
        for mutate in (lambda b: b.pop(), lambda b: b.append(copy.deepcopy(b[0])),
                       lambda b: b[0]['found']['fields']['deviceId'].update(stringValue='other'),
                       lambda b: b[0]['found'].update(name=PREFIX + 'compartments/wrong')):
            with self.subTest(mutate=mutate):
                self.fetch = FakeUpstream()
                mutate(self.fetch.batch)
                self.rejected()
    def test_bad_stock_and_oversized_name_rejected(self):
        for field, value in (('stockCount', {'integerValue': '-1'}),
                             ('stockCount', {'integerValue': '2147483648'}),
                             ('medicationName', {'stringValue': 'é' * 41})):
            with self.subTest(field=field, value=value):
                self.fetch = FakeUpstream()
                self.fetch.batch[0]['found']['fields'][field] = value
                self.rejected()
    def test_partial_or_upstream_error_rejected(self):
        for failure in (RuntimeError('token secret'), None, {'error': {'message': 'denied'}}):
            with self.subTest(failure=repr(failure)):
                self.fetch = FakeUpstream()
                self.fetch.replies[2] = failure
                self.rejected()
    def test_rejects_embedded_error_malformed_slot_and_wrong_patient(self):
        for mutate in (lambda b: b[0].update(error={'message': 'private'}),
                       lambda b: b[0]['found']['fields'].update(patientUid={'stringValue': 'other'}),
                       lambda b: b[0]['found']['fields'].update(compartmentNumber={'integerValue': 'x'}),
                       lambda b: b[0]['found']['fields'].update(dosage={'stringValue': 'x\0y'})):
            with self.subTest(mutate=mutate):
                self.fetch = FakeUpstream()
                mutate(self.fetch.batch)
                self.rejected()
    def test_valid_extra_readtime_and_no_optional_strings(self):
        self.fetch.batch.append({'readTime': '2026-01-01T00:00:00Z'})
        self.fetch.batch[0]['found']['fields'].pop('dosage')
        result = self.request()
        self.assertEqual(result.status, 200)
        self.assertEqual(json.loads(result.body)['slots'][0]['dosage'], '')
        self.assertLessEqual(len(result.body), config.MAX_OUTPUT_BYTES)
    def test_unknown_route_and_body_rejected(self):
        result = config.handle('POST', '/v1/device/config', self.headers, b'{}', KEY, DEVICE, self.fetch)
        self.assertNotEqual(result.status, 200)
        self.assertEqual(self.fetch.calls, [])


if __name__ == '__main__': unittest.main()
