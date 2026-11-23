"""Synthetic, offline tests for a narrowly scoped user-requested reset plan."""
import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from user_reset_scope import plan_command, plan_schedules, validate_owners, execute_reset

OWNER = 'synthetic-owner'
DEVICE = 'SD-0124'
WHEN = 1795054393374
NOW = WHEN + 600000
PROJECT_ROOT = 'projects/smart-pill-dispenser-baa02/databases/(default)/documents/'


def command():
    return {'id': 'emergency_example', 'patientUid': OWNER, 'type': 'dispense',
            'slot': 10, 'quantity': 1, 'status': 'pending', 'requestedAt': WHEN}


def schedule(slot, device=True):
    fields = {'patientUid': {'stringValue': OWNER}, 'isActive': {'booleanValue': True},
              'compCode': {'stringValue': 'C' + str(slot)},
              'compartment': {'stringValue': 'Compartment ' + str(slot)}}
    if device:
        fields['deviceId'] = {'stringValue': DEVICE}
    return {'name': PROJECT_ROOT + 'schedules/sample' + str(slot),
            'updateTime': '2026-11-19T01:00:00.123456Z', 'fields': fields}


class ScopedResetTests(unittest.TestCase):
    def test_owners_must_match_expected(self):
        self.assertEqual(validate_owners(OWNER, OWNER, OWNER), OWNER)
        for args in [('', OWNER, OWNER), (OWNER, 'other', OWNER), (OWNER, OWNER, 'other')]:
            with self.assertRaises(ValueError): validate_owners(*args)

    def test_only_target_pending_command_is_changed(self):
        data = {'emergency_example': command(), 'other': {'status': 'completed', 'note': 'preserve'}}
        before = copy.deepcopy(data)
        identifier, payload = plan_command(data, OWNER, NOW)
        self.assertEqual(identifier, 'emergency_example')
        self.assertEqual(payload['status'], 'failed')
        self.assertEqual(payload['error'], 'Canceled at user request; no action performed.')
        self.assertEqual({k: v for k, v in payload.items() if k not in ('status', 'error')},
                         {k: v for k, v in before[identifier].items() if k != 'status'})
        self.assertEqual(data, before)

    def test_processing_drift_wrong_owner_received_and_unexpired_fail(self):
        data = {'emergency_example': command()}
        cases = []
        running = copy.deepcopy(data); running['other'] = {'status': 'processing'}; cases.append((running, NOW))
        other_pending = copy.deepcopy(data); other_pending['other'] = {'status': 'pending'}; cases.append((other_pending, NOW))
        for key, value in [('patientUid', 'other'), ('slot', 9), ('status', 'processing'),
                           ('receivedAt', 123), ('quantity', 2), ('type', 'sync'), ('id', 'other')]:
            changed = copy.deepcopy(data); changed['emergency_example'][key] = value; cases.append((changed, NOW))
        cases.append((data, WHEN + 119999))
        for changed, now in cases:
            with self.subTest(changed=changed, now=now), self.assertRaises(ValueError):
                plan_command(changed, OWNER, now)

    def test_schedule_commit_only_deactivates_two_exact_rows_with_versions(self):
        docs = [schedule(6), schedule(10, False)]
        before = copy.deepcopy(docs)
        writes = plan_schedules(docs, OWNER, DEVICE, complete=True)
        self.assertEqual(docs, before)
        self.assertEqual(len(writes), 2)
        for write, doc in zip(writes, docs):
            self.assertEqual(write['update']['name'], doc['name'])
            self.assertEqual(write['update']['fields'], {'isActive': {'booleanValue': False}})
            self.assertEqual(write['updateMask'], {'fieldPaths': ['isActive']})
            self.assertEqual(write['currentDocument'], {'updateTime': doc['updateTime']})

    def test_schedule_scope_drift_or_incomplete_fails_closed(self):
        docs = [schedule(6), schedule(10, False)]
        for changed, complete in [(docs[:1], True), (docs + [schedule(2)], True), (docs, False)]:
            with self.assertRaises(ValueError): plan_schedules(changed, OWNER, DEVICE, complete=complete)
        for mutate in (lambda d: d[0]['fields']['patientUid'].update(stringValue='other'),
                       lambda d: d[0]['fields']['isActive'].update(booleanValue=False),
                       lambda d: d[0].pop('updateTime'),
                       lambda d: d[0]['fields']['deviceId'].update(stringValue='other'),
                       lambda d: d[1]['fields'].update(deviceId={'stringValue': 'other'}),
                       lambda d: d[1]['fields']['compartment'].update(stringValue='Compartment 9')):
            changed = copy.deepcopy(docs); mutate(changed)
            with self.assertRaises(ValueError): plan_schedules(changed, OWNER, DEVICE, complete=True)

    def test_executor_dry_run_never_writes_and_live_is_single_attempt(self):
        transport = FakeTransport()
        result = execute_reset(transport, OWNER, DEVICE, NOW, apply=False)
        self.assertEqual(result, {'command': 'ready', 'schedules': 'ready'})
        self.assertEqual(transport.calls, [])
        transport = FakeTransport()
        result = execute_reset(transport, OWNER, DEVICE, NOW, apply=True)
        self.assertEqual(result, {'command': 'updated', 'schedules': 'updated'})
        self.assertEqual([call[0] for call in transport.calls], ['put', 'commit'])
        self.assertEqual(transport.calls[0][1], 'emergency_example')
        self.assertEqual(transport.calls[0][2], '"v1"')
        self.assertEqual(transport.calls[0][3]['status'], 'failed')
        self.assertEqual(len(transport.calls[1][1]), 2)

    def test_executor_failed_precondition_or_unknown_never_retries(self):
        for outcome, expected in [(412, 'precondition-failed'), ('timeout', 'unknown')]:
            transport = FakeTransport(); transport.put_result = outcome
            result = execute_reset(transport, OWNER, DEVICE, NOW, apply=True)
            self.assertEqual(result['command'], expected)
            self.assertEqual(result['schedules'], 'not-attempted')
            self.assertEqual([x[0] for x in transport.calls], ['put'])

    def test_executor_forwards_unquoted_firebase_etag_verbatim(self):
        transport = FakeTransport()
        tag = 'abcdEFGH0123+/abcdEFGH0123='
        transport.read_command_with_etag = lambda identifier: (command(), tag)
        result = execute_reset(transport, OWNER, DEVICE, NOW, apply=True)
        self.assertEqual(result['command'], 'updated')
        self.assertEqual(transport.calls[0][2], tag)

    def test_executor_checks_owner_and_processing_again_before_mutation(self):
        for changed in ('owner', 'processing', 'child', 'etag'):
            transport = FakeTransport(); transport.drift = changed
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                execute_reset(transport, OWNER, DEVICE, NOW, apply=True)
            self.assertEqual(transport.calls, [])

    def test_executor_stops_after_command_if_schedule_or_owner_drifts(self):
        for changed in ('owner-after', 'schedule-after', 'processing-after'):
            transport = FakeTransport(); transport.drift = changed
            result = execute_reset(transport, OWNER, DEVICE, NOW, apply=True)
            self.assertEqual(result['command'], 'updated')
            self.assertEqual(result['schedules'], 'not-attempted')
            self.assertEqual([x[0] for x in transport.calls], ['put'])

    def test_commit_timeout_or_precondition_is_not_retried(self):
        for outcome, expected in [(412, 'precondition-failed'), ('timeout', 'unknown')]:
            transport = FakeTransport(); transport.commit_result = outcome
            result = execute_reset(transport, OWNER, DEVICE, NOW, apply=True)
            self.assertEqual(result, {'command': 'updated', 'schedules': expected})
            self.assertEqual([x[0] for x in transport.calls], ['put', 'commit'])


class FakeTransport:
    def __init__(self):
        self.calls = []; self.put_result = 200; self.commit_result = 200
        self.drift = None; self.owner_reads = 0; self.command_reads = 0; self.schedule_reads = 0
        self.saved_command = command()
    def read_owners(self):
        self.owner_reads += 1
        if self.drift == 'owner' and self.owner_reads >= 2: return OWNER, 'other'
        if self.drift == 'owner-after' and self.calls: return OWNER, 'other'
        return OWNER, OWNER
    def read_commands(self):
        self.command_reads += 1
        data = {'emergency_example': copy.deepcopy(self.saved_command)}
        if self.drift == 'processing' and self.command_reads >= 2: data['x'] = {'status': 'processing'}
        if self.drift == 'processing-after' and self.calls: data['x'] = {'status': 'processing'}
        return data
    def read_command_with_etag(self, identifier):
        row = command()
        if self.drift == 'child': row['receivedAt'] = 12
        return row, '' if self.drift == 'etag' else '"v1"'
    def read_active_schedules(self, owner):
        self.schedule_reads += 1
        docs = [schedule(6), schedule(10, False)]
        if self.drift == 'schedule-after' and self.calls: docs[0]['updateTime'] = '2026-11-19T01:00:01Z'
        return docs, True
    def put_command_if_match(self, identifier, etag, payload):
        self.calls.append(('put', identifier, etag, copy.deepcopy(payload)))
        if self.put_result == 'timeout': raise TimeoutError()
        if self.put_result == 200: self.saved_command = copy.deepcopy(payload)
        return self.put_result
    def commit_schedules(self, writes):
        self.calls.append(('commit', copy.deepcopy(writes)))
        if self.commit_result == 'timeout': raise TimeoutError()
        return self.commit_result


if __name__ == '__main__': unittest.main()
