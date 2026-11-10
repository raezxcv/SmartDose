"""Thread-safe camera standby state. Never controls the dispenser hardware."""
import re
import threading
import time
from datetime import datetime


_REQUEST_ID = re.compile(r'^[A-Za-z0-9_-]{1,128}$')
_FIRMWARE_VERSION = re.compile(r'^v?([0-9]{1,6})\.([0-9]{1,6})\.([0-9]{1,6})$')


class ActivityGate:
    """Quiesce active work and reject work queued before a standby transition."""
    def __init__(self, wall_clock=time.time):
        self._condition = threading.Condition()
        self._wall_clock = wall_clock
        self._active_since = None
        self._generation = 0
        self._paused = False
        self._active = 0

    def token(self):
        with self._condition:
            return None if self._paused else self._generation

    def execute(self, token, function):
        with self._condition:
            if token is None or self._paused or token != self._generation:
                return False
            self._active += 1
        try:
            function()
            return True
        finally:
            with self._condition:
                self._active -= 1
                self._condition.notify_all()

    def pause(self, timeout):
        with self._condition:
            if not self._paused:
                self._paused = True
                self._generation += 1
            return self._condition.wait_for(lambda: self._active == 0, timeout)

    def resume(self):
        with self._condition:
            if self._paused:
                self._active_since = self._wall_clock()
            self._paused = False
            self._condition.notify_all()

    def accepts_event(self, event_time):
        with self._condition:
            return (not self._paused and event_time is not None and
                    (self._active_since is None or event_time >= self._active_since))


class StandbyControl:
    """Keep desired and confirmed states correlated with one cloud revision."""
    def __init__(self, clock=time.monotonic):
        self._lock = threading.Lock()
        self._clock = clock
        self._request = None
        self._ack = None
        self._sleep_deadline = None

    @staticmethod
    def parse(device):
        desired = device.get('standbyRequested')
        request_id = device.get('standbyRequestId')
        if type(desired) is not bool or not isinstance(request_id, str) or not _REQUEST_ID.fullmatch(request_id):
            return None
        return request_id, desired

    def observe(self, device, lease_seconds=None):
        request = self.parse(device)
        if request is None:
            return False
        with self._lock:
            if self._request != request:
                self._request = request
                self._ack = None
            self._sleep_deadline = (self._clock() + max(0, lease_seconds)
                                    if request[1] and lease_seconds is not None else None)
        return True

    @staticmethod
    def esp_sleep_lease(device, request_id, now=None):
        version = device.get('firmwareVersion')
        match = _FIRMWARE_VERSION.fullmatch(version) if isinstance(version, str) else None
        heartbeat = device.get('standbyEspLastSeen')
        if (match is None or tuple(int(part) for part in match.groups()) < (3, 4, 38) or
                device.get('standbyEspCapable') is not True or
                device.get('standbyEspStateKnown') is not True or
                device.get('standbyEspActive') is not True or
                device.get('standbyEspRequestId') != request_id or
                not isinstance(heartbeat, datetime) or heartbeat.tzinfo is None):
            return None
        now = time.time() if now is None else now
        try:
            age = now - heartbeat.timestamp()
        except (ValueError, OSError, OverflowError):
            return None
        return max(0.0, min(90.0, 90.0 - age)) if -5 <= age < 90 else None

    def defer_sleep(self):
        """Keep camera awake if the ESP's matching standby state is not fresh."""
        with self._lock:
            self._request = None
            self._ack = None
            self._sleep_deadline = None

    def _expire_sleep(self):
        if (self._request is not None and self._request[1] and
                self._sleep_deadline is not None and self._clock() >= self._sleep_deadline):
            self._request = self._ack = None
            self._sleep_deadline = None

    def request(self):
        with self._lock:
            self._expire_sleep()
            return self._request

    def acknowledgement(self):
        with self._lock:
            self._expire_sleep()
            return self._ack if self._ack == self._request else None

    def complete(self, request_id, desired):
        with self._lock:
            self._expire_sleep()
            if self._request != (request_id, desired):
                return False
            self._ack = self._request
            return True
