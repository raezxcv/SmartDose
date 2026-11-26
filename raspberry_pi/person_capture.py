"""Person detections associated with recent, verified dispensing events."""
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import logging
import os
from pathlib import Path
import queue
import re
import threading
import time

LOG = logging.getLogger('smartdose.person')
SAFE_ID = re.compile(r'^[A-Za-z0-9_-]{1,128}$')
LOG_ID = re.compile(r'^[A-Za-z0-9_.-]{1,128}$')


@dataclass(frozen=True)
class PersonEvent:
    log_id: str
    patient_uid: str
    device_id: str
    event_at: float
    captured_at: float
    jpeg: bytes


class DetectionBuffer:
    def __init__(self):
        self.lock = threading.Lock()
        self.frames = deque()
        self.bytes = 0
        self.suspended = False

    def add(self, captured_at, jpeg, person):
        if not person or not jpeg:
            return
        with self.lock:
            if self.suspended:
                return
            data = bytes(jpeg)
            self.frames.append((captured_at, data))
            self.bytes += len(data)
            while self.frames and (captured_at - self.frames[0][0] > 60 or self.bytes > 8 * 1024 * 1024):
                self.bytes -= len(self.frames.popleft()[1])

    def nearest(self, event_at, tolerance):
        with self.lock:
            if self.suspended or not self.frames:
                return None
            sample = min(self.frames, key=lambda row: abs(row[0] - event_at))
            return sample if abs(sample[0] - event_at) <= tolerance else None

    def suspend(self):
        with self.lock:
            self.suspended = True
            self.frames.clear()
            self.bytes = 0

    def resume(self):
        with self.lock:
            self.suspended = False


def select_event(log_id, event, patient, device, frames, now, gate=None):
    if (not LOG_ID.fullmatch(log_id or '') or log_id in ('.', '..') or not SAFE_ID.fullmatch(patient or '')
            or not SAFE_ID.fullmatch(device or '') or event.get('patientUid') != patient
            or event.get('deviceId') != device or event.get('eventTimeKnown') is False
            or event.get('status') not in ('dispensed', 'taken', 'partial', 'missed', 'failed')):
        return None
    stamp = event.get('timestamp')
    if not isinstance(stamp, datetime) or stamp.tzinfo is None:
        return None
    event_at = stamp.timestamp()
    if gate is not None and not gate.accepts_event(event_at):
        return None
    if not -5 <= now - event_at <= 60:
        return None
    sample = frames.nearest(event_at, 10)
    if sample is None:
        return None
    return PersonEvent(log_id, patient, device, event_at, sample[0], sample[1])


def photo_id(log_id):
    return hashlib.sha256(log_id.encode('utf-8')).hexdigest()


class PersonWorker:
    """One pending frame; all expensive inference stays off the camera thread."""
    def __init__(self, model, cv2, frames, gate=None):
        self.model, self.cv2, self.frames = model, cv2, frames
        self.gate = gate
        self.condition = threading.Condition()
        self.pending = None
        self.stopped = False
        self.thread = threading.Thread(target=self.run, daemon=True, name='person-inference')
        self.thread.start()

    def submit(self, image, captured_at):
        token = self.gate.token() if self.gate else None
        if self.gate and token is None:
            return
        with self.condition:
            if not self.stopped:
                self.pending = (image.copy(), captured_at, token)
                self.condition.notify()

    def run(self):
        next_run = 0.0
        while True:
            with self.condition:
                while not self.stopped:
                    delay = next_run - time.monotonic()
                    if self.pending is not None and delay <= 0:
                        break
                    self.condition.wait(timeout=max(.001, delay) if self.pending is not None else None)
                if self.stopped:
                    return
                image, captured_at, token = self.pending
                self.pending = None
            try:
                def infer():
                    result = self.model.predict(source=image, classes=[0], conf=.5, imgsz=384, verbose=False)[0]
                    if result.boxes is not None and len(result.boxes) > 0:
                        ok, jpeg = self.cv2.imencode('.jpg', image, [self.cv2.IMWRITE_JPEG_QUALITY, 75])
                        if ok:
                            self.frames.add(captured_at, jpeg.tobytes(), True)
                if self.gate:
                    self.gate.execute(token, infer)
                else:
                    infer()
            except Exception as error:
                LOG.warning('Person detection failed (%s)', type(error).__name__)
            next_run = time.monotonic() + 1

    def close(self):
        with self.condition:
            self.stopped = True
            self.condition.notify_all()
        self.thread.join(timeout=3)


def photo_folder(root, patient, device):
    if not SAFE_ID.fullmatch(patient or '') or not SAFE_ID.fullmatch(device or ''):
        raise ValueError('Invalid photo scope')
    root = Path(root)
    folder = root / patient / device
    if any(path.is_symlink() for path in (root, root / patient, folder)):
        raise ValueError('Photo directories must not be symlinks')
    return folder


def read_photo(root, patient, device, key):
    if not re.fullmatch(r'[a-f0-9]{64}', key or ''):
        return None
    try:
        path = photo_folder(root, patient, device) / (key + '.jpg')
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
            return None
        return path.read_bytes()
    except (OSError, ValueError):
        return None


def start_events(config, publisher, detections, root, gate=None):
    """Watch recent device events; save locally and notify currently linked caregivers."""
    from firebase_admin import firestore, messaging
    from google.cloud.firestore_v1.base_query import FieldFilter
    from datetime import timedelta
    db = publisher.database
    jobs = queue.Queue(maxsize=100)
    stop = threading.Event()
    device_ref = db.collection('devices').document(config.device_id)
    access_ref = db.collection('hardwareAccess').document(config.device_id)
    log_collection = db.collection('dispensingLogs')

    def process(job):
        folder = photo_folder(root, job.patient_uid, job.device_id)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder = photo_folder(root, job.patient_uid, job.device_id)
        key = photo_id(job.log_id)
        target = folder / (key + '.jpg')
        if target.is_symlink():
            raise RuntimeError('Unsafe photo path')
        # Never replace the original photo on an event replay.
        try:
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, 'wb') as file:
                file.write(job.jpeg)
        patient_ref = db.collection('patientHardwareAccess').document(job.patient_uid)
        log_ref = log_collection.document(job.log_id)
        doc_id = 'person_' + key

        # Each recipient is checked again in a transaction before an alert is created.
        patient = patient_ref.get(timeout=10).to_dict() or {}
        caregivers = patient.get('caregiverUids', [])
        if not isinstance(caregivers, list):
            return
        for uid in set(x for x in caregivers if isinstance(x, str) and SAFE_ID.fullmatch(x)):
            notice = db.collection('notifications').document(uid).collection('items').document(doc_id)

            @firestore.transactional
            def create(transaction):
                device = device_ref.get(transaction=transaction, timeout=10).to_dict() or {}
                access = access_ref.get(transaction=transaction, timeout=10).to_dict() or {}
                patient_scope = patient_ref.get(transaction=transaction, timeout=10).to_dict() or {}
                event = log_ref.get(transaction=transaction, timeout=10).to_dict() or {}
                existing = notice.get(transaction=transaction, timeout=10)
                if (device.get('cameraSessionId') != publisher.session or device.get('patientUid') != job.patient_uid
                        or access.get('patientUid') != job.patient_uid or patient_scope.get('deviceId') != job.device_id
                        or uid not in patient_scope.get('caregiverUids', []) or event.get('patientUid') != job.patient_uid
                        or event.get('deviceId') != job.device_id or event.get('timestamp') is None
                        or abs(event['timestamp'].timestamp() - job.event_at) > .001 or existing.exists):
                    return False
                transaction.create(notice, {'title': 'Person detected',
                    'body': 'A person was detected near a medication event. Open the photo to review.',
                    'type': 'person_detected', 'patientUid': job.patient_uid, 'deviceId': job.device_id,
                    'logId': job.log_id, 'photoId': key, 'isRead': False,
                    'capturedAt': datetime.fromtimestamp(job.captured_at, timezone.utc),
                    'createdAt': firestore.SERVER_TIMESTAMP})
                return True

            if not create(db.transaction(max_attempts=3)):
                continue
            try:
                profile = db.collection('users').document(uid).get(timeout=10).to_dict() or {}
                if (profile.get('preferences') or {}).get('pushNotifications') is False:
                    continue
                tokens = db.collection('pushTokens').document(uid).collection('items').limit(10).stream(timeout=10)
                for item in tokens:
                    token = (item.to_dict() or {}).get('token')
                    if isinstance(token, str) and token:
                        try:
                            messaging.send(messaging.Message(token=token,
                                notification=messaging.Notification(title='SmartDose update', body='Open SmartDose Alerts to review an update.'),
                                android=messaging.AndroidConfig(
                                    priority='high',
                                    notification=messaging.AndroidNotification(channel_id='smartdose_alerts'),
                                ),
                                data={'recipientUid': uid, 'patientUid': job.patient_uid,
                                      'deviceId': job.device_id, 'logId': job.log_id,
                                      'type': 'person_detected'}))
                        except Exception as error:
                            LOG.warning('Push delivery failed (%s)', type(error).__name__)
            except Exception as error:
                LOG.warning('Caregiver push unavailable (%s); in-app alert remains', type(error).__name__)

    def run():
        while not stop.is_set():
            try:
                log_id, data, token = jobs.get(timeout=1)
            except queue.Empty:
                continue
            stamp = data.get('timestamp')
            if isinstance(stamp, datetime) and stamp.tzinfo is not None:
                stop.wait(max(0, min(15, stamp.timestamp() + 11 - time.time())))
            if stop.is_set():
                break
            def process_event():
                job = select_event(log_id, data, publisher.patient_uid, config.device_id, detections, time.time(), gate=gate)
                if job is not None:
                    try:
                        process(job)
                    except Exception as error:
                        LOG.warning('Person capture notification failed (%s)', type(error).__name__)
            if gate:
                gate.execute(token, process_event)
            else:
                process_event()

    since = datetime.now(timezone.utc) - timedelta(seconds=60)
    query = (log_collection.where(filter=FieldFilter('deviceId', '==', config.device_id))
             .where(filter=FieldFilter('createdAt', '>=', since))
             .order_by('createdAt', direction='DESCENDING').limit(100))
    def changed(_documents, changes, _read_time):
        for change in changes:
            if change.type.name == 'ADDED':
                token = gate.token() if gate else None
                if gate and token is None:
                    continue
                try:
                    jobs.put_nowait((change.document.id, change.document.to_dict(), token))
                except queue.Full:
                    LOG.warning('Person capture queue full; event skipped')
    watch = query.on_snapshot(changed)
    thread = threading.Thread(target=run, daemon=True, name='person-events')
    thread.start()
    class Events:
        def close(self):
            watch.unsubscribe()
            stop.set()
            thread.join(timeout=3)
    return Events()
