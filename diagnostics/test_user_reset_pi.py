"""Offline transport tests: synthetic identities and in-memory responses only."""
import copy
import hashlib
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from user_reset_pi import PiResetTransport


class Response:
    def __init__(self, value=None, status=200, headers=None):
        self.status_code, self.headers = status, headers or {}
        self.raw = json.dumps(value).encode()
    def iter_content(self, chunk_size):
        for i in range(0, len(self.raw), chunk_size): yield self.raw[i:i+chunk_size]
    def close(self): pass


class Session:
    def __init__(self): self.calls = []; self.replies = []
    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.replies.pop(0)


class PiTransportTests(unittest.TestCase):
    def setUp(self):
        self.session = Session()
        self.refs = {'C6': (hashlib.sha256(b'n1').hexdigest(), '2026-11-19T01:00:00Z'),
                     'C10': (hashlib.sha256(b'n2').hexdigest(), '2026-11-19T01:00:01Z')}
        self.t = PiResetTransport('synthetic-oauth-token', 'caregiver@example.org', self.session,
                                  hashlib.sha256(b'owner').hexdigest(), self.refs)

    def test_rtdb_child_conditional_put_is_single_scoped_request(self):
        self.session.replies = [Response({'status': 'failed'})]
        self.assertEqual(self.t.put_command_if_match('emergency_abc', '"v1"', {'status': 'failed'}), 200)
        self.assertEqual(len(self.session.calls), 1)
        method, url, options = self.session.calls[0]
        self.assertEqual(method, 'PUT')
        self.assertTrue(url.endswith('/hardware/SD-0124/commands/emergency_abc.json'))
        self.assertEqual(options['headers']['If-Match'], '"v1"')
        self.assertFalse(options['allow_redirects'])
        self.assertEqual(options['json'], {'status': 'failed'})
        self.assertEqual(options['timeout'], (5, 8))

    def test_child_read_requires_etag(self):
        self.session.replies = [Response({'status': 'pending'}, headers={})]
        with self.assertRaises(ValueError): self.t.read_command_with_etag('emergency_abc')
        self.assertEqual(self.session.calls[0][2]['headers']['X-Firebase-ETag'], 'true')

    def test_etags_forwarded_verbatim_and_malformed_rejected(self):
        for tag in ('"v1"', 'abcdEFGH0123+/abcdEFGH0123='):
            with self.subTest(tag=tag):
                self.session.calls.clear()
                self.session.replies = [Response({'status': 'pending'}, headers={'ETag': tag}), Response({})]
                _, actual = self.t.read_command_with_etag('emergency_abc')
                self.assertEqual(actual, tag)
                self.t.put_command_if_match('emergency_abc', actual, {'status': 'failed'})
                self.assertEqual(self.session.calls[-1][2]['headers']['If-Match'], tag)
        for tag in ('', '*', 'null_etag', '"null_etag"', 'W/"abc"', 'W/abc', 'abc\r\ninjected:1', 'a b', 'a,b'):
            with self.subTest(tag=tag):
                self.session.replies = [Response({}, headers={'ETag': tag})]
                with self.assertRaises(ValueError): self.t.read_command_with_etag('emergency_abc')

    def test_schedule_commit_is_one_post_with_exact_writes(self):
        writes = [{'update': {'name': 'synthetic', 'fields': {'isActive': {'booleanValue': False}}},
                   'updateMask': {'fieldPaths': ['isActive']},
                   'currentDocument': {'updateTime': '2026-11-19T01:00:00Z'}}]
        self.session.replies = [Response({})]
        self.assertEqual(self.t.commit_schedules(writes), 200)
        method, url, options = self.session.calls[0]
        self.assertEqual(method, 'POST')
        self.assertTrue(url.endswith('/documents:commit'))
        self.assertEqual(options['json'], {'writes': writes})
        self.assertFalse(options['allow_redirects'])

    def test_schedule_queries_union_and_refuse_unbound_legacy(self):
        docs = [{'document': {'name': 'n1', 'updateTime': '2026-11-19T01:00:00Z',
                              'fields': {'isActive': {'booleanValue': True}, 'compCode': {'stringValue': 'C6'}}}},
                {'document': {'name': 'n2', 'updateTime': '2026-11-19T01:00:01Z',
                              'fields': {'isActive': {'booleanValue': True}, 'compCode': {'stringValue': 'C10'}}}}]
        self.session.replies = [Response(copy.deepcopy(docs)), Response(copy.deepcopy(docs))]
        rows, complete = self.t.read_active_schedules('owner')
        self.assertTrue(complete)
        self.assertEqual(len(rows), 2)
        self.assertEqual(len(self.session.calls), 2)
        for call, field in zip(self.session.calls, ('patientUid', 'patientId')):
            self.assertEqual(call[2]['json']['structuredQuery']['where']['fieldFilter']['field']['fieldPath'], field)

    def test_malformed_query_and_failed_http_rejected(self):
        for reply in [Response([{'error': {'message': 'hidden'}}]), Response([], status=403)]:
            self.session = Session(); self.t = PiResetTransport('synthetic-oauth-token', 'caregiver@example.org', self.session, hashlib.sha256(b'owner').hexdigest(), self.refs)
            self.session.replies = [reply]
            with self.assertRaises(ValueError): self.t.read_active_schedules('owner')

    def test_read_owners_enforces_exact_caregiver_binding(self):
        owner = 'owner'
        device = {'fields': {'patientUid': {'stringValue': owner}}}
        access = {'patientUid': owner}
        caregiver = {'document': {'name': 'projects/smart-pill-dispenser-baa02/databases/(default)/documents/users/caregiver',
                                  'fields': {'email': {'stringValue': 'caregiver@example.org'},
                                             'role': {'stringValue': 'caregiver'}}}}
        patient_link = {'fields': {'deviceId': {'stringValue': 'SD-0124'},
                                   'caregiverUids': {'arrayValue': {'values': [{'stringValue': 'caregiver'}]}}}}
        self.session.replies = [Response(device), Response(access), Response([caregiver]), Response(patient_link)]
        self.assertEqual(self.t.read_owners(), (owner, owner))
        self.assertEqual(len(self.session.calls), 4)

    def test_unlinked_caregiver_fails_closed(self):
        owner = 'owner'
        self.session.replies = [Response({'fields': {'patientUid': {'stringValue': owner}}}),
            Response({'patientUid': owner}),
            Response([{'document': {'name': 'projects/smart-pill-dispenser-baa02/databases/(default)/documents/users/caregiver',
                                    'fields': {'email': {'stringValue': 'caregiver@example.org'}, 'role': {'stringValue': 'caregiver'}}}}]),
            Response({'fields': {'deviceId': {'stringValue': 'SD-0124'}, 'caregiverUids': {'arrayValue': {'values': []}}}})]
        with self.assertRaises(ValueError): self.t.read_owners()
        self.assertEqual(self.t.stage, 'caregiver-link-read')

    def test_wrong_previously_verified_patient_fails_before_any_query(self):
        self.session.replies = [Response({'fields': {'patientUid': {'stringValue': 'other'}}}),
                                Response({'patientUid': 'other'})]
        with self.assertRaises(ValueError): self.t.read_owners()
        self.assertEqual(len(self.session.calls), 2)
        self.assertEqual(self.t.stage, 'rtdb-access-read')

    def test_replaced_or_edited_schedule_snapshot_is_rejected(self):
        docs = [{'document': {'name': 'n1', 'updateTime': '2026-11-19T01:00:00Z',
                              'fields': {'isActive': {'booleanValue': True}, 'compCode': {'stringValue': 'C6'}}}},
                {'document': {'name': 'replacement', 'updateTime': '2026-11-19T01:00:01Z',
                              'fields': {'isActive': {'booleanValue': True}, 'compCode': {'stringValue': 'C10'}}}}]
        self.session.replies = [Response(docs), Response([])]
        with self.assertRaises(ValueError): self.t.read_active_schedules('owner')


if __name__ == '__main__': unittest.main()
