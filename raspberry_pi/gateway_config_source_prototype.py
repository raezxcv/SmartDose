"""Read-only Firebase source for the isolated config prototype.

NOT integrated with, installed into, or started by the running Pi service.
This adapter has no listener and cannot actuate a device or write Firebase.
It only calls the existing proxy's upstream forwarder with an explicitly
injected transport, the device's own Firebase ID token, and a shared absolute
monotonic deadline. Tests inject a socket-free fake; production integration
would need the gateway's isolated, deadline-enforcing transport. An adapter
for an HTTP handler must pass that handler's operation_id so cancellation is
bound to the same request. Never log headers, URLs, tokens, bodies or exceptions.
"""
import json
import math
import re
import time

import gateway_proxy as gateway

MAX_RESPONSE_BYTES = 65536
_FIELDS = ('patientUid', 'deviceId', 'compartmentNumber', 'stockCount', 'medicationName', 'dosage')


class SourceUnavailable(Exception):
    """Sanitized failure; no upstream response or token is exposed."""


class _Headers:
    def __init__(self, values):
        self._values = values

    def get_all(self, name):
        value = self._values.get(name.lower())
        return None if value is None else [value]


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate JSON key')
        result[key] = value
    return result


def _invalid_constant(_):
    raise ValueError('nonfinite JSON constant')


class FirebaseConfigSource:
    """Callable ``fetch(kind, token, device_id)`` for config.handle.

    The injected transport must itself enforce the absolute deadline and bound
    upstream reads; a post-return check cannot interrupt a blocked transport.
    It must not persist or expose the supplied ID token. This class rejects a
    missing transport so it cannot silently fall back to direct network access.
    """
    def __init__(self, gateway_key, device_id, transport, deadline, operation_id=None):
        if (not isinstance(gateway_key, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', gateway_key)
                or not isinstance(device_id, str) or not re.fullmatch(r'[A-Z0-9_-]{1,32}', device_id)
                or transport is None or not callable(getattr(transport, 'exchange', None))
                or isinstance(deadline, bool) or not isinstance(deadline, (int, float))
                or not math.isfinite(deadline)):
            raise ValueError('invalid source configuration')
        self._gateway_key = gateway_key
        self._device_id = device_id
        self._transport = transport
        self._deadline = deadline
        self._operation_id = operation_id if operation_id is not None else object()

    def __call__(self, kind, token, device_id):
        try:
            if (kind not in ('access', 'device', 'batch') or device_id != self._device_id
                    or not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,8192}', token)
                    or time.monotonic() >= self._deadline):
                raise ValueError('invalid request')
            headers = {'x-smartdose-gateway-key': self._gateway_key}
            body = b''
            if kind == 'access':
                url = 'https://' + gateway.RTDB_HOST + '/hardware/' + device_id + '/access.json?auth=' + token
                method = 'GET'
            else:
                url = 'https://' + gateway.FIRESTORE_HOST + gateway.FIRESTORE_ROOT
                headers['authorization'] = 'Bearer ' + token
                if kind == 'device':
                    url += '/devices/' + device_id
                    method = 'GET'
                else:
                    url += ':batchGet'
                    method = 'POST'  # Firestore batchGet is read-only.
                    prefix = 'projects/' + gateway.PROJECT + '/databases/(default)/documents/compartments/'
                    request = {'documents': [prefix + device_id + '_comp_' + str(i) for i in range(1, 11)],
                               'mask': {'fieldPaths': list(_FIELDS)}}
                    body = json.dumps(request, separators=(',', ':')).encode('ascii')
                    headers['content-type'] = 'application/json'
            headers['x-smartdose-upstream'] = url
            reply = gateway.forward(method, '/proxy', _Headers(headers), body,
                                    self._gateway_key, self._device_id,
                                    transport=self._transport, deadline=self._deadline,
                                    operation_id=self._operation_id)
            if (time.monotonic() >= self._deadline or reply.status != 200
                    or not isinstance(reply.body, bytes) or len(reply.body) > MAX_RESPONSE_BYTES):
                raise ValueError('upstream unavailable')
            value = json.loads(reply.body.decode('utf-8'), object_pairs_hook=_unique_pairs,
                               parse_constant=_invalid_constant)
            if not isinstance(value, list if kind == 'batch' else dict):
                raise ValueError('upstream shape')
            return value
        except Exception:
            raise SourceUnavailable('configuration source unavailable') from None
