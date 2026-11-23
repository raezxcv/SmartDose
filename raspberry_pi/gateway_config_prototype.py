"""Isolated read-only config handler; NOT connected to the running gateway.

The caller MUST expose this only through the existing authenticated TLS listener
and provide ``fetch(kind, token, device_id)``. The callback must use the supplied
device Firebase token (not service-account privileges), enforce the upstream
HTTP status, response-size and timeout limits, and return fully decoded JSON.
It must never log tokens. This module does not start a listener, issue network
requests, send commands, persist state or dispense medication.

The ESP must independently validate the returned owner, canonical slots,
revision and current device state; this handler cannot make those checks atomic
with subsequent actuation. This prototype is not a deployment artifact.
"""
from dataclasses import dataclass
import hmac
import json
import re

MAX_OUTPUT_BYTES = 8192
PROJECT_ROOT = 'projects/smart-pill-dispenser-baa02/databases/(default)/documents/'


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes


def _error(status=502):
    return Response(status, b'{"error":"configuration unavailable"}')


def _header(headers, name):
    values = headers.get_all(name) or []
    if len(values) != 1 or not isinstance(values[0], str):
        return None
    value = values[0]
    if not value or any(ord(c) < 32 or ord(c) >= 127 for c in value):
        return None
    return value


def _text(value, maximum, *, nonempty=False):
    if not isinstance(value, str) or '\x00' in value:
        raise ValueError('invalid text')
    try:
        size = len(value.encode('utf-8'))
    except UnicodeError as exc:
        raise ValueError('invalid text') from exc
    if size > maximum or (nonempty and not size):
        raise ValueError('text limit')
    return value


def _field(fields, key, *, optional=False, maximum=128):
    field = fields.get(key)
    if field is None and optional:
        return ''
    if not isinstance(field, dict):
        raise ValueError('invalid field')
    # Well-formed application records use Firestore stringValue. Refuse
    # unexpected typed values rather than silently accepting malformed data.
    return _text(field.get('stringValue'), maximum, nonempty=not optional)


def _owner(fetch, token, device):
    # Match ESP ordering: RTDB access first, Firestore device second.
    access = fetch('access', token, device)
    device_doc = fetch('device', token, device)
    if not isinstance(access, dict) or not isinstance(device_doc, dict):
        raise ValueError('invalid owner records')
    owner = _text(access.get('patientUid'), 128, nonempty=True)
    fields = device_doc.get('fields')
    if not isinstance(fields, dict) or _field(fields, 'patientUid') != owner:
        raise ValueError('owner mismatch')
    return owner


def _integer(fields, name, maximum):
    value = fields.get(name)
    text = value.get('integerValue') if isinstance(value, dict) else None
    if not isinstance(text, str) or not re.fullmatch(r'[0-9]{1,10}', text):
        raise ValueError('invalid integer')
    result = int(text)
    if result > maximum:
        raise ValueError('integer limit')
    return result


def _slots(batch, owner, device):
    if not isinstance(batch, list) or len(batch) > 11:
        raise ValueError('invalid batch')
    slots = {}
    prefix = PROJECT_ROOT + 'compartments/' + device + '_comp_'
    for entry in batch:
        if not isinstance(entry, dict) or 'missing' in entry or 'error' in entry:
            raise ValueError('bad batch item')
        if 'found' not in entry:
            # Firestore can return a metadata-only readTime row for an empty
            # result; it is never counted as a compartment.
            if set(entry) != {'readTime'} or not isinstance(entry['readTime'], str):
                raise ValueError('bad batch metadata')
            continue
        found = entry['found']
        if not isinstance(found, dict) or not isinstance(found.get('fields'), dict):
            raise ValueError('bad document')
        fields = found['fields']
        slot = _integer(fields, 'compartmentNumber', 10)
        stock = _integer(fields, 'stockCount', 2147483647)
        if (slot < 1 or slot in slots or found.get('name') != prefix + str(slot)
                or _field(fields, 'patientUid') != owner
                or _field(fields, 'deviceId') != device):
            raise ValueError('invalid slot identity')
        slots[slot] = {'slot': slot, 'stock': stock,
                       'name': _field(fields, 'medicationName', optional=True, maximum=80),
                       'dosage': _field(fields, 'dosage', optional=True, maximum=80)}
    if set(slots) != set(range(1, 11)):
        raise ValueError('incomplete slots')
    return [slots[i] for i in range(1, 11)]


def handle(method, path, headers, body, gateway_key, device_id, fetch):
    """Return bounded JSON for a validated request; never perform a write.

    Ownership checks surround the config read and the original owner must
    remain the same. A 200 requires ten complete matching records.
    """
    if method != 'GET' or path != '/v1/device/config' or body != b'':
        return _error(400)
    supplied = _header(headers, 'X-SmartDose-Gateway-Key')
    auth = _header(headers, 'Authorization')
    if (not isinstance(gateway_key, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', gateway_key)
            or supplied is None or not hmac.compare_digest(supplied, gateway_key)
            or auth is None or not re.fullmatch(r'Bearer [A-Za-z0-9_.-]{1,8192}', auth)
            or not isinstance(device_id, str) or not re.fullmatch(r'[A-Z0-9_-]{1,32}', device_id)):
        return _error(403)
    token = auth[7:]
    try:
        owner = _owner(fetch, token, device_id)
        slots = _slots(fetch('batch', token, device_id), owner, device_id)
        if _owner(fetch, token, device_id) != owner:
            raise ValueError('changed owner')
        output = json.dumps({'version': 1, 'deviceId': device_id, 'patientUid': owner,
                             'slots': slots}, separators=(',', ':'), ensure_ascii=True).encode('ascii')
        if len(output) > MAX_OUTPUT_BYTES:
            raise ValueError('output limit')
        return Response(200, output)
    except Exception:
        # Do not leak upstream errors, owner data, or Firebase tokens.
        return _error()
