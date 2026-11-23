"""Scoped Pi reset transport. Dry-run by default; no automatic write retries.

This is intentionally restricted to one previously authorized command and
two linked-patient schedules. The planner owns every mutation decision.
Never print bearer tokens, document IDs, patient IDs or server responses.
"""
import argparse
import hashlib
import hmac
import json
import os
import re
import sys
import time
from urllib.parse import quote

from user_reset_scope import execute_reset, validate_owners, valid_etag

PROJECT = 'smart-pill-dispenser-baa02'
DEVICE = 'SD-0124'
FS = 'https://firestore.googleapis.com/v1/projects/' + PROJECT + '/databases/(default)/documents'
RTDB = 'https://' + PROJECT + '-default-rtdb.firebaseio.com/hardware/' + DEVICE
ROOT = 'projects/' + PROJECT + '/databases/(default)/documents/'
MAX_BYTES = 2 * 1024 * 1024
EXPECTED_OWNER_SHA256 = '7cbfcf60e95a64bc76f996eefc449a93e1e221e5c73a21c12876056f88125df4'
EXPECTED_SCHEDULE_REFS = {
    'C6': ('6764efc716755d895c17678643502268dc33c31dc0b1a3bfbd5098ec07f81ccd', '2026-11-02T08:58:29.921786Z'),
    'C10': ('afe18ef452e35d40fc33bea2ba13408b82fe3f242836c6d5360e478dbd006f9b', '2026-10-25T14:05:07.115456Z'),
}


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON key')
        result[key] = value
    return result


def _json(raw):
    return json.loads(raw.decode('utf-8'), object_pairs_hook=_unique,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('invalid JSON')))


def _string(fields, name):
    value = fields.get(name) if isinstance(fields, dict) else None
    return value.get('stringValue') if isinstance(value, dict) else None


class PiResetTransport:
    def __init__(self, token, caregiver_email, session, expected_owner_sha256, expected_schedule_refs):
        if (not isinstance(token, str) or not token or any(c in token for c in '\r\n')
                or not isinstance(caregiver_email, str) or not caregiver_email or len(caregiver_email) > 254
                or not isinstance(expected_owner_sha256, str)
                or not re.fullmatch(r'[0-9a-f]{64}', expected_owner_sha256)
                or not isinstance(expected_schedule_refs, dict)
                or set(expected_schedule_refs) != {'C6', 'C10'}):
            raise ValueError('invalid transport')
        self._token, self._email, self._session = token, caregiver_email, session
        self.stage = 'initialization'
        self._owner_digest = expected_owner_sha256
        self._schedule_refs = dict(expected_schedule_refs)
        for value in self._schedule_refs.values():
            if (not isinstance(value, tuple) or len(value) != 2
                    or not isinstance(value[0], str) or not re.fullmatch(r'[0-9a-f]{64}', value[0])
                    or not isinstance(value[1], str) or not value[1]):
                raise ValueError('invalid schedule reference')

    def _request(self, method, url, *, headers=None, payload=None, read_json=True):
        if not (url.startswith(FS + '/') or url.startswith(FS + ':') or url.startswith(RTDB + '/')):
            raise ValueError('unsupported destination')
        merged = {'Authorization': 'Bearer ' + self._token}
        if headers: merged.update(headers)
        kwargs = {'headers': merged, 'allow_redirects': False, 'timeout': (5, 8), 'stream': True}
        if payload is not None: kwargs['json'] = payload
        response = self._session.request(method, url, **kwargs)
        try:
            if not read_json:
                return response.status_code, None, response.headers
            if response.status_code != 200:
                raise ValueError('read unavailable')
            parts = bytearray()
            for chunk in response.iter_content(chunk_size=8192):
                parts.extend(chunk)
                if len(parts) > MAX_BYTES: raise ValueError('response too large')
            return response.status_code, _json(bytes(parts)), response.headers
        finally:
            response.close()

    def _query(self, collection, field, value, limit):
        if collection not in ('users', 'schedules') or field not in ('email', 'patientUid', 'patientId'):
            raise ValueError('unsupported query')
        body = {'structuredQuery': {'from': [{'collectionId': collection}], 'where': {'fieldFilter': {
            'field': {'fieldPath': field}, 'op': 'EQUAL', 'value': {'stringValue': value}}}, 'limit': limit}}
        _, rows, _ = self._request('POST', FS + ':runQuery', payload=body)
        if not isinstance(rows, list): raise ValueError('malformed query')
        documents = []
        for row in rows:
            if not isinstance(row, dict) or 'error' in row:
                raise ValueError('malformed query row')
            if 'document' in row:
                if not isinstance(row['document'], dict): raise ValueError('malformed document')
                documents.append(row['document'])
            elif set(row) != {'readTime'} or not isinstance(row['readTime'], str):
                raise ValueError('invalid metadata')
        if len(documents) >= limit: raise ValueError('query limit reached')
        return documents

    def read_owners(self):
        self.stage = 'device-owner-read'
        _, device_doc, _ = self._request('GET', FS + '/devices/' + DEVICE)
        self.stage = 'rtdb-access-read'
        _, access, _ = self._request('GET', RTDB + '/access.json')
        if not isinstance(device_doc, dict) or not isinstance(access, dict):
            raise ValueError('owner unavailable')
        firestore_owner = _string(device_doc.get('fields'), 'patientUid')
        rtdb_owner = access.get('patientUid')
        validate_owners(firestore_owner, firestore_owner, rtdb_owner)
        actual_digest = hashlib.sha256(firestore_owner.encode('utf-8')).hexdigest()
        if not hmac.compare_digest(actual_digest, self._owner_digest):
            raise ValueError('patient identity changed')
        self.stage = 'caregiver-query'
        caregivers = self._query('users', 'email', self._email, 2)
        if len(caregivers) != 1: raise ValueError('caregiver ambiguous')
        caregiver = caregivers[0]
        fields, name = caregiver.get('fields'), caregiver.get('name')
        prefix = ROOT + 'users/'
        if (not isinstance(fields, dict) or _string(fields, 'role') != 'caregiver'
                or _string(fields, 'email') != self._email or not isinstance(name, str)
                or not name.startswith(prefix) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', name[len(prefix):])):
            raise ValueError('invalid caregiver')
        caregiver_uid = name[len(prefix):]
        self.stage = 'caregiver-link-read'
        _, patient, _ = self._request('GET', FS + '/patientHardwareAccess/' + quote(firestore_owner, safe=''))
        patient_fields = patient.get('fields') if isinstance(patient, dict) else None
        if not isinstance(patient_fields, dict) or _string(patient_fields, 'deviceId') != DEVICE:
            raise ValueError('patient device link missing')
        caregivers_field = patient_fields.get('caregiverUids')
        values = caregivers_field.get('arrayValue', {}).get('values', []) if isinstance(caregivers_field, dict) else []
        if not isinstance(values, list) or sum(isinstance(v, dict) and v.get('stringValue') == caregiver_uid for v in values) != 1:
            raise ValueError('caregiver link missing')
        return firestore_owner, rtdb_owner

    def read_commands(self):
        self.stage = 'command-list-read'
        _, data, _ = self._request('GET', RTDB + '/commands.json')
        if data is None: return {}
        if not isinstance(data, dict) or len(data) > 1000: raise ValueError('invalid command list')
        return data

    def read_command_with_etag(self, identifier):
        self.stage = 'target-etag-read'
        if not re.fullmatch(r'emergency_[A-Za-z0-9_-]{1,118}', identifier): raise ValueError('invalid command id')
        _, row, headers = self._request('GET', RTDB + '/commands/' + quote(identifier, safe='') + '.json',
                                        headers={'X-Firebase-ETag': 'true'})
        etag = headers.get('ETag') or headers.get('etag')
        if not valid_etag(etag):
            raise ValueError('conditional version unavailable')
        return row, etag

    def read_active_schedules(self, owner):
        if not isinstance(owner, str) or not owner: raise ValueError('invalid owner')
        documents = {}
        for field in ('patientUid', 'patientId'):
            self.stage = 'schedule-' + ('patient-uid' if field == 'patientUid' else 'patient-id') + '-query'
            for document in self._query('schedules', field, owner, 201):
                name = document.get('name')
                if not isinstance(name, str) or not name: raise ValueError('missing document name')
                if name in documents and documents[name] != document: raise ValueError('inconsistent schedule snapshot')
                documents[name] = document
        active = []
        for doc in documents.values():
            fields = doc.get('fields')
            state = fields.get('isActive') if isinstance(fields, dict) else None
            if not isinstance(state, dict) or type(state.get('booleanValue')) is not bool:
                raise ValueError('schedule state unavailable')
            if state['booleanValue']: active.append(doc)
        seen = set()
        self.stage = 'schedule-fingerprint-check'
        for doc in active:
            code = _string(doc.get('fields'), 'compCode')
            name = doc.get('name')
            if code not in self._schedule_refs or code in seen or not isinstance(name, str):
                raise ValueError('active schedules changed')
            expected_digest, expected_update = self._schedule_refs[code]
            actual_digest = hashlib.sha256(name.encode('utf-8')).hexdigest()
            if not hmac.compare_digest(actual_digest, expected_digest) or doc.get('updateTime') != expected_update:
                raise ValueError('active schedule identity or version changed')
            seen.add(code)
        if seen != set(self._schedule_refs): raise ValueError('active schedules changed')
        return active, True

    def put_command_if_match(self, identifier, etag, payload):
        self.stage = 'conditional-command-write'
        if not re.fullmatch(r'emergency_[A-Za-z0-9_-]{1,118}', identifier): raise ValueError('invalid command id')
        if not valid_etag(etag): raise ValueError('invalid conditional version')
        status, _, _ = self._request('PUT', RTDB + '/commands/' + quote(identifier, safe='') + '.json',
                                     headers={'If-Match': etag}, payload=payload, read_json=False)
        return status

    def commit_schedules(self, writes):
        self.stage = 'schedule-commit'
        status, _, _ = self._request('POST', FS + ':commit', payload={'writes': writes}, read_json=False)
        return status


def main():
    parser = argparse.ArgumentParser(description='Scoped reset; default is read-only dry run.')
    parser.add_argument('--apply', action='store_true', help='Apply the exact previously authorized reset once.')
    parser.add_argument('--service-account', default='/home/admin/smartpill/camera/service_account_key.json')
    args = parser.parse_args()
    transport = None
    try:
        from google.auth.transport.requests import Request
        from google.oauth2 import service_account
        import requests
        email = os.environ.get('SMARTDOSE_RESET_CAREGIVER_EMAIL', '')
        if not email: raise ValueError('caregiver email unavailable')
        with open(args.service_account, encoding='utf-8') as f: info = json.load(f)
        if info.get('project_id') != PROJECT: raise ValueError('wrong service account project')
        creds = service_account.Credentials.from_service_account_info(info, scopes=[
            'https://www.googleapis.com/auth/datastore',
            'https://www.googleapis.com/auth/firebase.database',
            'https://www.googleapis.com/auth/userinfo.email'])
        creds.refresh(Request())
        if not creds.token: raise ValueError('OAuth unavailable')
        session = requests.Session()
        session.trust_env = False
        transport = PiResetTransport(creds.token, email, session, EXPECTED_OWNER_SHA256, EXPECTED_SCHEDULE_REFS)
        owner, access = transport.read_owners()
        validate_owners(owner, owner, access)
        result = execute_reset(transport, owner, DEVICE, int(time.time() * 1000), apply=args.apply)
        print('Command:', result['command'])
        print('Schedules:', result['schedules'])
        if result['command'] not in ('ready', 'updated') or result['schedules'] not in ('ready', 'updated'):
            return 1
        return 0
    except Exception:
        allowed_stages = {'initialization', 'device-owner-read', 'rtdb-access-read', 'caregiver-query',
                          'caregiver-link-read', 'command-list-read', 'target-etag-read',
                          'schedule-patient-uid-query', 'schedule-patient-id-query',
                          'schedule-fingerprint-check', 'conditional-command-write', 'schedule-commit'}
        if transport is not None and transport.stage in allowed_stages:
            print('Last check:', transport.stage)
        print('Reset stopped: verification or connection unavailable; do not retry blindly.')
        return 1


if __name__ == '__main__':
    sys.exit(main())
