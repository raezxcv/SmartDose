"""Bounded, owner-scoped cleanup for SmartDose history and managed Pi photos.

Uses the Firestore storage metric rather than interpreting write-quota errors as
storage exhaustion. It never touches the ESP32's unsent event queue.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import logging
import os
import re
import shutil
import threading
import time

LOG = logging.getLogger("smartdose.retention")
LIMIT = 1024 ** 3
THRESHOLD = .95
METRIC_MAX_AGE = 600
MIN_AGE = timedelta(days=1)
PHOTO_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}\.jpg$")


def parse_storage_metric(body, now):
    points = []
    for series in body.get("timeSeries", []):
        for point in series.get("points", []):
            try:
                timestamp = datetime.fromisoformat(point["interval"]["endTime"].replace("Z", "+00:00"))
                value = int(point["value"]["int64Value"])
                age = (now - timestamp).total_seconds()
                if 0 <= value and -30 <= age <= METRIC_MAX_AGE:
                    points.append((timestamp, value))
            except (ValueError, TypeError, KeyError):
                continue
    return max(points, default=None, key=lambda item: item[0])


def oldest_managed_photo(root, patient, device, now):
    """Only files in the verified owner's exact folder are eligible."""
    if not all(re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value or "") for value in (patient, device)):
        return None
    root = Path(root)
    folder = root / patient / device
    if any(p.is_symlink() for p in (root, root / patient, folder)) or not folder.is_dir():
        return None
    found = []
    for path in folder.iterdir():
        try:
            if PHOTO_ID.fullmatch(path.name) and not path.is_symlink() and path.is_file():
                modified = path.stat().st_mtime
                if modified <= now - MIN_AGE.total_seconds():
                    found.append((modified, path.name, path))
        except OSError:
            continue
    return min(found, default=(None, None, None))[2]


class Retention:
    def __init__(self, config, publisher, metric, state_path, photo_root):
        self.config, self.publisher, self.metric = config, publisher, metric
        self.state_path, self.photo_root = Path(state_path), Path(photo_root)
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def start(self):
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread.is_alive():
            self.thread.join(timeout=2)

    def reserve_sample(self, sample, now):
        """Persist before deletion, so restart/stale metrics cannot cause a purge."""
        try:
            previous = json.loads(self.state_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            previous = {}
        except (OSError, ValueError):
            raise RuntimeError("Retention checkpoint unreadable; cleanup stopped")
        # Monitoring data can lag by several minutes. After an attempt, wait for
        # a measurement taken after that attempt, including across restarts.
        if sample <= previous.get("attemptedAt", ""):
            return False
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as file:
            json.dump({"sample": sample, "attemptedAt": now.isoformat()}, file)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, self.state_path)
        return True

    def bound(self, transaction):
        db = self.publisher.database
        current = db.collection("devices").document(self.config.device_id).get(transaction=transaction, timeout=10).to_dict() or {}
        grant = db.collection("hardwareAccess").document(self.config.device_id).get(transaction=transaction, timeout=10).to_dict() or {}
        owner = self.publisher.patient_uid
        if not owner or current.get("patientUid") != owner or grant.get("patientUid") != owner or current.get("cameraSessionId") != self.publisher.session:
            raise RuntimeError("Device binding changed; cleanup stopped")
        return owner

    def delete_oldest_history(self, now):
        from firebase_admin import firestore
        from google.cloud.firestore_v1.base_query import FieldFilter
        db = self.publisher.database
        owner = self.publisher.patient_uid
        if not owner or self.stop.is_set():
            return False
        query = (db.collection("dispensingLogs")
                 .where(filter=FieldFilter("patientUid", "==", owner))
                 .where(filter=FieldFilter("deviceId", "==", self.config.device_id))
                 .order_by("timestamp").limit(1))
        records = list(query.stream(timeout=15))
        if not records:
            return False
        selected = records[0]
        data = selected.to_dict() or {}
        event_time = data.get("timestamp")
        if not isinstance(event_time, datetime) or event_time.tzinfo is None or event_time > now - MIN_AGE:
            return False
        # A cloud photo must not be orphaned or deleted from an unrelated bucket.
        # This Spark release has no accessible Firebase Storage bucket.
        if data.get("capturedPhotoPath") or data.get("capturedPhotoUrl"):
            LOG.warning("Oldest history has a cloud photo; leaving it intact until photo storage is available")
            return False

        @firestore.transactional
        def delete(transaction):
            if self.stop.is_set():
                return False
            actual_owner = self.bound(transaction)
            latest = selected.reference.get(transaction=transaction, timeout=10)
            fields = latest.to_dict() or {}
            if (not latest.exists or latest.update_time != selected.update_time
                    or fields.get("patientUid") != actual_owner
                    or fields.get("deviceId") != self.config.device_id):
                return False
            transaction.delete(selected.reference)
            return True
        return delete(db.transaction(max_attempts=3))

    def delete_oldest_photo(self, now):
        from firebase_admin import firestore
        db = self.publisher.database
        @firestore.transactional
        def verify(transaction):
            return self.bound(transaction)
        owner = verify(db.transaction(max_attempts=3))
        photo = oldest_managed_photo(self.photo_root, owner, self.config.device_id, now.timestamp())
        if not photo:
            return False
        # Re-check immediately before unlink, and never follow symlinks.
        if self.stop.is_set() or verify(db.transaction(max_attempts=3)) != owner or photo.is_symlink():
            return False
        photo.unlink()
        return True

    def cycle(self, now):
        try:
            sample = self.metric(now)
        except Exception as error:
            LOG.warning("Firestore storage monitoring unavailable (%s)", type(error).__name__)
            sample = None
        if sample and sample[1] >= LIMIT * THRESHOLD:
            if self.reserve_sample(sample[0].isoformat(), now):
                if self.delete_oldest_history(now):
                    LOG.info("Removed one old dispensing history record")
        # A Pi photo root is created only by a configured local-photo feature.
        if self.photo_root.is_dir():
            usage = shutil.disk_usage(self.photo_root)
            if usage.total and usage.used / usage.total >= THRESHOLD:
                if self.delete_oldest_photo(now):
                    LOG.info("Removed one old managed Pi photo")

    def run(self):
        while not self.stop.is_set():
            try:
                self.cycle(datetime.now(timezone.utc))
            except Exception as error:
                LOG.warning("Automatic cleanup paused (%s)", type(error).__name__)
            self.stop.wait(300)


def start_retention(config, publisher):
    from google.oauth2 import service_account
    from google.auth.transport.requests import AuthorizedSession
    credentials = service_account.Credentials.from_service_account_file(
        str(Path(config.credentials).expanduser()), scopes=["https://www.googleapis.com/auth/monitoring.read"])
    session = AuthorizedSession(credentials)
    def metric(now):
        response = session.get(
            f"https://monitoring.googleapis.com/v3/projects/{config.project_id}/timeSeries",
            params={"filter": 'metric.type="firestore.googleapis.com/storage/data_and_index_storage_bytes" '
                    'AND resource.type="firestore.googleapis.com/Database" AND resource.labels.database_id="(default)"',
                    "interval.startTime": (now - timedelta(minutes=15)).isoformat(),
                    "interval.endTime": now.isoformat(), "view": "FULL"}, timeout=15)
        response.raise_for_status()
        return parse_storage_metric(response.json(), now)
    root = Path(__file__).resolve().parent
    worker = Retention(config, publisher, metric, root / ".retention-state.json", root / "photos")
    worker.start()
    return worker
