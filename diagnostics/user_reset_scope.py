"""Pure planner for a user-authorized scoped reset; performs no network I/O.

The caller must use the target child's Firebase ETag for a single conditional
PUT, check the returned status, and re-read without retrying on unknown outcome.
Both Firestore writes must be sent in one commit. RTDB and Firestore are
different services and cannot be changed atomically together.
"""
import copy
import re

REQUESTED_AT = 1795054393374
ROOT = 'projects/smart-pill-dispenser-baa02/databases/(default)/documents/schedules/'
ERROR = 'Canceled at user request; no action performed.'


def valid_etag(value):
    """Accept bounded Firebase opaque versions and never rewrite their bytes."""
    if (not isinstance(value, str) or value in ('null_etag', '"null_etag"', '*')
            or value.startswith('W/')):
        return False
    token = r'[A-Za-z0-9_+/\-]{1,198}={0,2}'
    return bool(re.fullmatch(token, value) or re.fullmatch('"' + token + '"', value))


def validate_owners(expected, firestore, rtdb):
    if (not isinstance(expected, str) or not expected or len(expected.encode('utf-8')) > 128
            or expected != firestore or expected != rtdb):
        raise ValueError('owner verification unavailable or mismatched')
    return expected


def plan_command(commands, owner, now):
    if not isinstance(commands, dict) or not isinstance(owner, str) or not owner:
        raise ValueError('invalid command snapshot')
    if type(now) is not int or now - REQUESTED_AT <= 120000:
        raise ValueError('request is not expired')
    allowed = {'pending', 'processing', 'completed', 'failed', 'rejected', 'cancelled', 'canceled', 'expired'}
    target = []
    pending = 0
    for key, row in commands.items():
        if not isinstance(key, str) or not isinstance(row, dict) or row.get('status') not in allowed:
            raise ValueError('malformed command snapshot')
        if row['status'] == 'processing':
            raise ValueError('a command is processing')
        if row['status'] == 'pending':
            pending += 1
        if type(row.get('requestedAt')) is int and row['requestedAt'] == REQUESTED_AT:
            target.append((key, row))
    if len(target) != 1 or pending != 1:
        raise ValueError('target is absent or ambiguous')
    key, row = target[0]
    if (not re.fullmatch(r'emergency_[A-Za-z0-9_-]{1,118}', key)
            or row.get('id') != key or row.get('patientUid') != owner
            or row.get('status') != 'pending' or row.get('type') != 'dispense'
            or type(row.get('slot')) is not int or row['slot'] != 10
            or type(row.get('quantity')) is not int or row['quantity'] != 1
            or row.get('receivedAt') is not None):
        raise ValueError('target no longer matches the approved request')
    result = copy.deepcopy(row)
    result['status'] = 'failed'
    result['error'] = ERROR
    return key, result


def _str_field(fields, name):
    value = fields.get(name)
    return value.get('stringValue') if isinstance(value, dict) else None


def plan_schedules(documents, owner, device, *, complete):
    if complete is not True or not isinstance(documents, list) or len(documents) != 2:
        raise ValueError('schedule snapshot is incomplete or changed')
    if not isinstance(owner, str) or not owner or device != 'SD-0124':
        raise ValueError('invalid approved scope')
    seen = set()
    writes = []
    for doc in documents:
        if not isinstance(doc, dict) or not isinstance(doc.get('fields'), dict):
            raise ValueError('malformed schedule')
        fields, name, updated = doc['fields'], doc.get('name'), doc.get('updateTime')
        if (not isinstance(name, str) or not name.startswith(ROOT)
                or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', name[len(ROOT):])
                or not isinstance(updated, str)
                or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?Z', updated)
                or _str_field(fields, 'patientUid') != owner
                or not isinstance(fields.get('isActive'), dict)
                or fields['isActive'].get('booleanValue') is not True):
            raise ValueError('schedule identity, state or version changed')
        code = _str_field(fields, 'compCode')
        if code not in ('C6', 'C10') or code in seen:
            raise ValueError('unexpected schedule slot')
        seen.add(code)
        if _str_field(fields, 'compartment') != 'Compartment ' + code[1:]:
            raise ValueError('inconsistent schedule slot')
        associated = _str_field(fields, 'deviceId')
        if (code == 'C6' and associated != device) or (code == 'C10' and 'deviceId' in fields):
            raise ValueError('schedule device association changed')
        writes.append({'update': {'name': name, 'fields': {'isActive': {'booleanValue': False}}},
                       'updateMask': {'fieldPaths': ['isActive']},
                       'currentDocument': {'updateTime': updated}})
    if seen != {'C6', 'C10'}:
        raise ValueError('approved schedules changed')
    return writes


def execute_reset(transport, owner, device, now, *, apply=False):
    """Execute at most one child CAS and one two-write Firestore commit.

    `transport` is injected; no production credentials or network code live
    here. Its methods must enforce timeouts and return HTTP status integers.
    A timeout or unrecognized error on a write is an UNKNOWN outcome: never
    repeat it automatically. A no-processing read and a child CAS are not one
    atomic operation, so an unrelated command could race this procedure.
    """
    if device != 'SD-0124' or type(apply) is not bool:
        raise ValueError('invalid approved scope')
    firestore_owner, rtdb_owner = transport.read_owners()
    validate_owners(owner, firestore_owner, rtdb_owner)
    original = transport.read_commands()
    identifier, payload = plan_command(original, owner, now)
    child, etag = transport.read_command_with_etag(identifier)
    if child != original[identifier] or not valid_etag(etag):
        raise ValueError('target or conditional version changed')
    documents, complete = transport.read_active_schedules(owner)
    writes = plan_schedules(documents, owner, device, complete=complete)
    if not apply:
        return {'command': 'ready', 'schedules': 'ready'}

    firestore_owner, rtdb_owner = transport.read_owners()
    validate_owners(owner, firestore_owner, rtdb_owner)
    fresh = transport.read_commands()
    fresh_id, fresh_payload = plan_command(fresh, owner, now)
    if fresh_id != identifier or fresh[identifier] != child or fresh_payload != payload:
        raise ValueError('target changed before conditional write')
    try:
        status = transport.put_command_if_match(identifier, etag, payload)
    except Exception:
        return {'command': 'unknown', 'schedules': 'not-attempted'}
    if status == 412:
        return {'command': 'precondition-failed', 'schedules': 'not-attempted'}
    if status != 200:
        return {'command': 'unknown', 'schedules': 'not-attempted'}

    # An irreversible external update has occurred; report partial progress
    # rather than hiding it if any subsequent check fails.
    try:
        firestore_owner, rtdb_owner = transport.read_owners()
        validate_owners(owner, firestore_owner, rtdb_owner)
        after = transport.read_commands()
        if not isinstance(after, dict) or after.get(identifier) != payload:
            raise ValueError('updated command not confirmed')
        for key, row in after.items():
            if not isinstance(key, str) or not isinstance(row, dict):
                raise ValueError('malformed command snapshot')
            if row.get('status') in ('pending', 'processing'):
                raise ValueError('another unfinished command appeared')
        fresh_documents, complete = transport.read_active_schedules(owner)
        current_writes = plan_schedules(fresh_documents, owner, device, complete=complete)
        if sorted(writes, key=lambda x: x['update']['name']) != sorted(current_writes, key=lambda x: x['update']['name']):
            raise ValueError('schedule scope changed')
    except Exception:
        return {'command': 'updated', 'schedules': 'not-attempted'}
    try:
        status = transport.commit_schedules(writes)
    except Exception:
        return {'command': 'updated', 'schedules': 'unknown'}
    if status == 412:
        return {'command': 'updated', 'schedules': 'precondition-failed'}
    return {'command': 'updated', 'schedules': 'updated' if status == 200 else 'unknown'}
