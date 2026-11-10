"""Private, event-time camera evidence. A photo never confirms ingestion."""
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
import logging
import queue
import re
import threading
import time

LOG = logging.getLogger("smartdose.evidence")


def epoch(value):
    if isinstance(value, datetime):
        return value.timestamp() if value.tzinfo else None
    return None


@dataclass(frozen=True)
class CaptureJob:
    log_id: str
    patient_uid: str
    device_id: str
    event_at: float
    captured_at: float
    jpeg: bytes


def capture_job(log_id, data, patient_uid, device_id, frames, now, gate=None):
    if (not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", log_id) or log_id in (".", "..")
            or data.get("patientUid") != patient_uid or data.get("deviceId") != device_id
            or data.get("captureState") == "ready"
            or data.get("eventTimeKnown") is False
            or data.get("status") not in ("dispensed", "taken", "partial", "missed", "failed")):
        return None
    event_at = epoch(data.get("timestamp"))
    if event_at is None or (gate is not None and not gate.accepts_event(event_at)) or not -5 <= now - event_at <= 60:
        return None
    sample = frames.sample_at(event_at, tolerance=2)
    if sample is None:
        return None
    captured_at, jpeg = sample
    return CaptureJob(log_id, patient_uid, device_id, event_at, captured_at, jpeg)


def object_path(job):
    # UIDs come from the verified binding, never from a user-supplied storage URL.
    for value in (job.patient_uid, job.device_id, job.log_id):
        if not value or "/" in value or value in (".", ".."):
            raise ValueError("Invalid capture scope")
    return f"dispense_captures/{job.patient_uid}/{job.device_id}/{job.log_id}.jpg"


def watermark(job):
    import cv2
    import numpy as np
    image = cv2.imdecode(np.frombuffer(job.jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("Invalid JPEG frame")
    captured = datetime.fromtimestamp(job.captured_at, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    cv2.putText(image, f"SmartDose {job.device_id} | {captured}",
                (12, max(22, image.shape[0] - 16)), cv2.FONT_HERSHEY_SIMPLEX,
                .5, (255, 255, 255), 2, cv2.LINE_AA)
    ok, result = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        raise ValueError("JPEG encoding failed")
    return result.tobytes()


class CaptureWorker:
    def __init__(self, save, annotate=watermark, gate=None):
        self.save = save
        self.annotate = annotate
        self.gate = gate
        self.jobs = queue.Queue(maxsize=32)
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.seen = set()

    def start(self):
        self.thread.start()

    def submit(self, job):
        if job is None or job.log_id in self.seen:
            return False
        token = self.gate.token() if self.gate else None
        if self.gate and token is None:
            return False
        try:
            self.jobs.put_nowait((job, token))
            self.seen.add(job.log_id)
            return True
        except queue.Full:
            LOG.warning("Capture backlog full; no unrelated frame will be substituted")
            return False

    def run(self):
        while not self.stop_event.is_set():
            try:
                job, token = self.jobs.get(timeout=.2)
            except queue.Empty:
                continue
            try:
                def capture():
                    jpeg = self.annotate(job)
                    # Freeze the original event-time frame across upload retries.
                    for attempt in range(3):
                        try:
                            self.save(job, jpeg)
                            break
                        except Exception as error:
                            LOG.warning("Capture upload failed (%s)", type(error).__name__)
                            if attempt == 2 or self.stop_event.wait(2 ** (attempt + 1)):
                                break
                if self.gate:
                    self.gate.execute(token, capture)
                else:
                    capture()
            except Exception as error:
                LOG.warning("Capture frame rejected (%s)", type(error).__name__)
            finally:
                self.jobs.task_done()
                # Bound duplicate tracking by the watcher window, not device lifetime.
                if len(self.seen) > 1024:
                    self.seen = {job.log_id}

    def close(self):
        self.stop_event.set()
        if self.thread.is_alive():
            self.thread.join(timeout=2)


def start_evidence(config, publisher, frames, bucket=None, gate=None):
    from firebase_admin import firestore, storage
    from google.api_core.exceptions import PreconditionFailed
    from google.cloud.firestore_v1.base_query import FieldFilter
    db = publisher.database
    bucket = bucket if bucket is not None else storage.bucket(config.storage_bucket)
    device = db.collection("devices").document(config.device_id)
    access = db.collection("hardwareAccess").document(config.device_id)

    def bound(transaction):
        current = device.get(transaction=transaction, timeout=10).to_dict() or {}
        grant = access.get(transaction=transaction, timeout=10).to_dict() or {}
        if (current.get("cameraSessionId") != publisher.session
                or current.get("patientUid") != publisher.patient_uid
                or grant.get("patientUid") != publisher.patient_uid):
            raise RuntimeError("Camera binding changed")

    def save(job, jpeg):
        reference = db.collection("dispensingLogs").document(job.log_id)

        @firestore.transactional
        def check(transaction, result=None):
            bound(transaction)
            data = reference.get(transaction=transaction, timeout=10).to_dict() or {}
            if (data.get("patientUid") != job.patient_uid or data.get("deviceId") != job.device_id
                    or epoch(data.get("timestamp")) != job.event_at):
                raise RuntimeError("Capture log scope changed")
            if data.get("captureState") == "ready":
                return False
            if result is not None:
                transaction.update(reference, result)
            return True

        if not check(db.transaction(max_attempts=3)):
            return
        path = object_path(job)
        blob = bucket.blob(path)
        blob.metadata = {"logId": job.log_id, "patientUid": job.patient_uid, "deviceId": job.device_id,
                         "capturedAt": str(job.captured_at), "eventAt": str(job.event_at)}
        try:
            blob.upload_from_string(jpeg, content_type="image/jpeg",
                                    if_generation_match=0, timeout=15)
        except PreconditionFailed:
            blob.reload(timeout=15)
            metadata = blob.metadata or {}
            if (metadata.get("logId") != job.log_id or metadata.get("patientUid") != job.patient_uid
                    or metadata.get("deviceId") != job.device_id
                    or abs(float(metadata.get("eventAt", -1)) - job.event_at) > .001
                    or abs(float(metadata.get("capturedAt", -1)) - job.event_at) > 2):
                raise RuntimeError("Capture object scope mismatch")
        # No public URL, download token or bucket ACL is created.
        captured_at = float((blob.metadata or {}).get("capturedAt", job.captured_at))
        check(db.transaction(max_attempts=3), {
            "captureState": "ready", "capturedPhotoPath": path,
            "photoCapturedAt": datetime.fromtimestamp(captured_at, timezone.utc),
            "photoEventOffsetSeconds": captured_at - job.event_at,
            "photoEvidenceType": "event_time_chute_frame",
            "photoUpdatedAt": firestore.SERVER_TIMESTAMP,
        })

    worker = CaptureWorker(save, gate=gate)
    worker.start()
    # A bounded initial window avoids downloading an entire patient's history.
    since = datetime.now(timezone.utc) - timedelta(seconds=60)
    query = (db.collection("dispensingLogs")
             .where(filter=FieldFilter("deviceId", "==", config.device_id))
             .where(filter=FieldFilter("createdAt", ">=", since))
             .order_by("createdAt", direction="DESCENDING").limit(100))

    def changed(_documents, changes, _read_time):
        for change in changes:
            if change.type.name != "ADDED":
                continue
            doc = change.document
            token = gate.token() if gate else None
            def submit_event():
                worker.submit(capture_job(doc.id, doc.to_dict(), publisher.patient_uid,
                                          config.device_id, frames, time.time(), gate=gate))
            if gate:
                gate.execute(token, submit_event)
            else:
                submit_event()

    watch = query.on_snapshot(changed)

    class Evidence:
        def close(self):
            watch.unsubscribe()
            worker.close()
    return Evidence()
