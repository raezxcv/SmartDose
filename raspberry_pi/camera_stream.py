#!/usr/bin/env python3
"""SmartDose USB camera bridge. Firestore holds the route, never video frames.

Run with start_stream.sh. This process never writes ESP32 telemetry or commands.
Imports for Pi-only dependencies are deferred so protocol tests need no hardware.
"""
from __future__ import annotations

from dataclasses import dataclass
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
import hmac
import json
import logging
import os
import queue
import re
import secrets
import shutil
import signal
import subprocess
import threading
import time

LOG = logging.getLogger("smartdose.camera")
FRESH_SECONDS = 10


@dataclass(frozen=True)
class Config:
    device_id: str = "SD-0124"
    project_id: str = "smart-pill-dispenser-baa02"
    camera_device: str = "/dev/video0"
    width: int = 1280
    height: int = 720
    fps: int = 15
    port: int = 8080
    public_url: str = ""
    storage_bucket: str = "smart-pill-dispenser-baa02.firebasestorage.app"
    credentials: str = str(Path(__file__).resolve().with_name("service_account_key.json"))

    @classmethod
    def from_env(cls):
        value = cls(
            device_id=os.getenv("SMARTDOSE_DEVICE_ID", cls.device_id).strip(),
            project_id=os.getenv("SMARTDOSE_PROJECT_ID", cls.project_id).strip(),
            camera_device=os.getenv("SMARTDOSE_CAMERA_DEVICE", cls.camera_device),
            width=int(os.getenv("SMARTDOSE_CAMERA_WIDTH", cls.width)),
            height=int(os.getenv("SMARTDOSE_CAMERA_HEIGHT", cls.height)),
            fps=int(os.getenv("SMARTDOSE_CAMERA_FPS", cls.fps)),
            port=int(os.getenv("SMARTDOSE_CAMERA_PORT", cls.port)),
            public_url=os.getenv("SMARTDOSE_PUBLIC_URL", "").rstrip("/"),
            storage_bucket=os.getenv("SMARTDOSE_STORAGE_BUCKET", cls.storage_bucket),
            credentials=os.getenv("GOOGLE_APPLICATION_CREDENTIALS", cls.credentials),
        )
        if not re.fullmatch(r"[A-Za-z0-9_-]{3,80}", value.device_id):
            raise ValueError("Invalid SMARTDOSE_DEVICE_ID")
        if not (0 < value.port < 65536 and 1 <= value.fps <= 60
                and 1 <= value.width <= 4096 and 1 <= value.height <= 2160):
            raise ValueError("Invalid camera dimensions, FPS or port")
        if value.public_url:
            parts = urlsplit(value.public_url)
            if (parts.scheme not in ("http", "https") or not parts.hostname
                    or parts.username or parts.password or parts.query or parts.fragment
                    or parts.path not in ("", "/")):
                raise ValueError("SMARTDOSE_PUBLIC_URL must be an HTTP(S) origin")
        return value


class FrameBuffer:
    def __init__(self, clock=time.monotonic, wall_clock=time.time):
        self.condition = threading.Condition()
        self.clock = clock
        self.wall_clock = wall_clock
        self.history = deque()
        self.history_bytes = 0
        self.sequence = 0
        self.frame = None
        self.last_frame = None
        self.closed = False
        self.suspended = False

    def write(self, frame):
        with self.condition:
            if not self.closed and not self.suspended:
                self.sequence += 1
                self.frame = bytes(frame)
                self.last_frame = self.clock()
                epoch = self.wall_clock()
                if not self.history or epoch - self.history[-1][0] >= .5:
                    self.history.append((epoch, self.frame))
                    self.history_bytes += len(self.frame)
                while self.history and (epoch - self.history[0][0] > 60
                                        or self.history_bytes > 16 * 1024 * 1024):
                    self.history_bytes -= len(self.history.popleft()[1])
                self.condition.notify_all()

    def sample_at(self, epoch, tolerance=2):
        with self.condition:
            if self.closed or self.suspended or not self.history:
                return None
            sample = min(self.history, key=lambda item: abs(item[0] - epoch))
            return sample if abs(sample[0] - epoch) <= tolerance else None

    def fresh(self):
        with self.condition:
            return (not self.closed and not self.suspended and self.last_frame is not None
                    and 0 <= self.clock() - self.last_frame < FRESH_SECONDS)

    def wait(self, after=0, timeout=FRESH_SECONDS):
        with self.condition:
            self.condition.wait_for(
                lambda: self.closed or self.suspended or self.sequence > after, timeout=timeout)
            if self.closed or self.suspended or self.sequence <= after or not self.fresh():
                return None
            return self.sequence, self.frame

    def suspend(self):
        with self.condition:
            self.suspended = True
            self.frame = self.last_frame = None
            self.history.clear()
            self.history_bytes = 0
            self.condition.notify_all()

    def resume(self):
        with self.condition:
            self.suspended = False
            self.condition.notify_all()

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.notify_all()


def make_server(frames, token, port, host="0.0.0.0", is_authorized=lambda: True, detection_status=lambda: None, photo_lookup=lambda key: None, gate=None):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # Paths contain camera tokens; never put them in logs.

        def reply(self, status, body, content_type):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.connection.settimeout(10)
            route = urlsplit(self.path)
            if route.path == "/stream.mjpg":
                route = route._replace(path="/stream")
            if route.path == "/health":
                def report_health():
                    healthy = frames.fresh() and is_authorized()
                    self.reply(200 if healthy else 503,
                               json.dumps({"cameraOnline": healthy}).encode(),
                               "application/json")
                if gate is None:
                    report_health()
                elif not gate.execute(gate.token(), report_health):
                    self.reply(503, b'{"cameraOnline": false}', "application/json")
                return
            photo = re.fullmatch(r'/photos/([a-f0-9]{64})\.jpg', route.path)
            if route.path not in ("/stream", "/snapshot", "/detections") and not photo:
                self.reply(404, b"Not found", "text/plain")
                return
            supplied = parse_qs(route.query).get("token", [""])[0]
            if not hmac.compare_digest(supplied.encode(), token.encode()):
                self.reply(403, b"Camera access required", "text/plain")
                return
            if not is_authorized():
                self.reply(503, b"Camera binding is not current", "text/plain")
                return
            if photo:
                data = photo_lookup(photo.group(1))
                self.reply(200 if data is not None else 404, data or b"Photo unavailable", "image/jpeg" if data is not None else "text/plain")
                return
            if route.path == "/detections":
                def report_detections():
                    state = detection_status()
                    self.reply(200, json.dumps(state or {"mode": "off", "status": "Detection unavailable", "stale": True}).encode(), "application/json")
                if gate is None:
                    report_detections()
                elif not gate.execute(gate.token(), report_detections):
                    self.reply(200, b'{"mode":"off","status":"Camera standby","stale":true}', "application/json")
                return
            # Bind the frame wait to the current standby generation. A request
            # paused after fetching an old frame must not send it after wake.
            frame_token = gate.token() if gate is not None else None
            if gate is not None and frame_token is None:
                self.reply(503, b"Camera is in standby", "text/plain")
                return
            frame = frames.wait(timeout=1)
            if frame is None:
                self.reply(503, b"Camera has no fresh frame", "text/plain")
                return
            if route.path == "/snapshot":
                if gate is None:
                    self.reply(200, frame[1], "image/jpeg")
                else:
                    if not gate.execute(frame_token, lambda: self.reply(200, frame[1], "image/jpeg")):
                        self.reply(503, b"Camera state changed", "text/plain")
                return
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            try:
                while frame is not None and is_authorized():
                    sequence, jpeg = frame
                    def send_frame():
                        self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                         + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n")
                        self.wfile.flush()
                    if gate is None:
                        send_frame()
                    elif not gate.execute(frame_token, send_frame):
                        break
                    if gate is not None:
                        frame_token = gate.token()
                        if frame_token is None:
                            break
                    frame = frames.wait(after=sequence)
            except (OSError, TimeoutError):
                pass  # A slow/disconnected viewer must not stop other viewers.

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    return Server((host, port), Handler)


def create_detector(gate=None):
    """Use the Pi's trained model and settings; keep inference off the capture thread."""
    from pill_detection import PillDetector, DetectionWorker
    directory = Path(__file__).resolve().parent
    settings_file = directory / "pill_detector.json"
    settings = json.loads(settings_file.read_text(encoding="utf-8")) if settings_file.is_file() else {}
    detector = PillDetector(
        os.getenv("SMARTDOSE_YOLO_MODEL", str(directory / "pill_detector.pt")),
        mode=os.getenv("SMARTDOSE_DETECTION_MODE", "auto").lower(),
        confidence=float(os.getenv("SMARTDOSE_YOLO_CONFIDENCE", settings.get("confidence", .35))),
        interval=float(os.getenv("SMARTDOSE_YOLO_INTERVAL", .5)),
        image_size=int(os.getenv("SMARTDOSE_YOLO_IMGSZ", settings.get("image_size", 640))),
        nms_iou=float(os.getenv("SMARTDOSE_YOLO_IOU", settings.get("nms_iou", .45))),
        guided=os.getenv("SMARTDOSE_YOLO_GUIDED", str(settings.get("guided", False))).lower() in {"true", "1", "yes"},
    )
    return detector, DetectionWorker(detector, gate=gate) if detector.mode != "off" else None


def camera_loop(config, frames, stop, cv2, detector=None, worker=None, person_worker=None,
                standby=None, gate=None, detections=None):
    """Reopen a disconnected USB webcam; bound frame rate and JPEG bandwidth."""
    suspended = False
    while not stop.is_set():
        request = standby.request() if standby else None
        if request is not None and request[1]:
            if not suspended:
                frames.suspend()
                if detections is not None:
                    detections.suspend()
                suspended = True
            if gate is None or gate.pause(.1):
                if detector is not None and standby.acknowledgement() != request:
                    detector.reset()
                standby.complete(request[0], True)
            stop.wait(.1)
            continue
        if suspended:
            # A rapid wake must wait until work from before standby has exited.
            if gate is not None and not gate.pause(.1):
                stop.wait(.1)
                continue
            if gate is not None:
                gate.resume()
            if detections is not None:
                detections.resume()
            frames.resume()
            suspended = False
        capture = None
        try:
            capture = cv2.VideoCapture(config.camera_device, cv2.CAP_V4L2)
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, config.width)
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, config.height)
            capture.set(cv2.CAP_PROP_FPS, config.fps)
            capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            while not stop.is_set() and capture.isOpened():
                request = standby.request() if standby else None
                if request is not None and request[1]:
                    break
                started = time.monotonic()
                ok, image = capture.read()
                if not ok:
                    break
                request = standby.request() if standby else None
                if request is not None and request[1]:
                    break
                if person_worker is not None:
                    person_worker.submit(image, time.time())
                if worker is not None:
                    try:
                        worker.submit(image)
                        image = detector.draw(image.copy())
                    except Exception:
                        LOG.warning("Pill detection unavailable for this frame; video continues")
                ok, jpeg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 75])
                if ok:
                    frames.write(jpeg.tobytes())
                    if standby and request is not None and not request[1]:
                        standby.complete(request[0], False)
                stop.wait(max(0, 1 / config.fps - (time.monotonic() - started)))
        except Exception:
            LOG.warning("Camera read failed; reopening USB camera")
        finally:
            if capture is not None:
                capture.release()
        if standby and standby.request() is not None and standby.request()[1]:
            continue
        stop.wait(2)


class BindingChanged(RuntimeError):
    def __init__(self, message, retryable=False):
        super().__init__(message)
        self.retryable = retryable


def camera_fields(device_id, patient_uid, session, base_url, token, online, timestamp):
    def address(path):
        return base_url.rstrip("/") + path + "?" + urlencode({"token": token}) if base_url else None
    return {
        "cameraDeviceId": device_id, "cameraPatientUid": patient_uid,
        "cameraSessionId": session, "cameraOnline": bool(online and base_url),
        "cameraLastSeen": timestamp, "cameraStreamUrl": address("/stream"),
        "cameraSnapshotUrl": address("/snapshot"), "cameraVersion": "1.4.0",
    }


class CameraPublisher:
    """Publication is atomic with the protected hardware binding.

    commit(callback) runs callback(device, access) in a Firestore transaction.
    The callback returns camera-only fields. Tests use an in-memory transaction.
    """
    def __init__(self, device_id, commit, timestamp, session=None, standby=None):
        self.device_id = device_id
        self.commit = commit
        self.timestamp = timestamp
        self.session = session or secrets.token_urlsafe(24)
        self.patient_uid = None
        self.claimed = False
        self.last_verified_at = None
        self.standby = standby

    def publish(self, base_url, token, online, closing=False):
        observed = None
        accepted = False
        lease_deadline = None
        def update(device, access):
            nonlocal observed, accepted, lease_deadline
            owner = (access or {}).get("patientUid")
            if not device or not isinstance(owner, str) or not owner or device.get("patientUid") != owner:
                raise BindingChanged("Device must already be assigned to its patient", retryable=True)
            if self.patient_uid is not None and self.patient_uid != owner:
                raise BindingChanged("Patient changed; restart camera for the new binding", retryable=True)
            if self.claimed and device.get("cameraSessionId") != self.session:
                raise BindingChanged("A newer camera session owns this device")
            fields = camera_fields(self.device_id, owner, self.session,
                                   base_url, token, online and not closing, self.timestamp)
            if self.standby is not None:
                observed = self.standby.parse(device)
                lease = (self.standby.esp_sleep_lease(device, observed[0])
                         if observed and observed[1] else None)
                accepted = bool(observed and (not observed[1] or (lease is not None and lease > 0)))
                lease_deadline = time.monotonic() + lease if observed and observed[1] and accepted else None
                fields['standbyCameraCapable'] = not closing
                fields['standbyCameraLastSeen'] = self.timestamp
                ack = self.standby.acknowledgement()
                if not closing and accepted and ack is not None and ack == observed:
                    fields['standbyCameraRequestId'], fields['standbyCameraActive'] = ack
                else:
                    # Invalidate a prior process/session acknowledgement until
                    # this process has physically confirmed the same request.
                    fields['standbyCameraRequestId'] = None
                    fields['standbyCameraActive'] = None
            return fields
        result = self.commit(update)
        if self.standby is not None and not closing:
            remaining = max(0, lease_deadline - time.monotonic()) if lease_deadline is not None else None
            if observed is not None and accepted and (not observed[1] or remaining > 0):
                self.standby.observe({'standbyRequestId': observed[0], 'standbyRequested': observed[1]},
                                     lease_seconds=remaining)
            else:
                self.standby.defer_sleep()
        self.patient_uid = result["cameraPatientUid"]
        self.claimed = True
        self.last_verified_at = None if closing else time.monotonic()


def firebase_publisher(config):
    key_path = Path(config.credentials).expanduser()
    if not key_path.is_file():
        raise RuntimeError("Missing Pi service_account_key.json; see raspberry_pi/README.md")
    key = json.loads(key_path.read_text(encoding="utf-8"))
    if key.get("project_id") != config.project_id:
        raise RuntimeError("Pi credentials belong to another Firebase project")
    import firebase_admin
    from firebase_admin import credentials, firestore
    app = firebase_admin.initialize_app(credentials.Certificate(str(key_path)),
                                       {"projectId": config.project_id})
    db = firestore.client(app=app)
    return publisher_for_database(config, db, firestore)


def publisher_for_database(config, db, firestore):
    device_ref = db.collection("devices").document(config.device_id)
    access_ref = db.collection("hardwareAccess").document(config.device_id)

    @firestore.transactional
    def transact(transaction, callback):
        device = device_ref.get(transaction=transaction, timeout=10).to_dict()
        access = access_ref.get(transaction=transaction, timeout=10).to_dict()
        fields = callback(device, access)
        transaction.update(device_ref, fields)
        return fields

    publisher = CameraPublisher(config.device_id,
                                lambda callback: transact(db.transaction(max_attempts=3), callback),
                                firestore.SERVER_TIMESTAMP)
    publisher.database = db
    return publisher


class Tunnel:
    """Separate log reader: a silent cloudflared process cannot defeat timeout."""
    def __init__(self, port, executable="cloudflared", process_factory=subprocess.Popen):
        self.port, self.executable = port, executable
        self.process_factory = process_factory
        self.process = None
        self.url = ""

    def start(self, stop, timeout=40):
        self.close()
        process = self.process_factory(
            [self.executable, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.port}"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        self.process = process
        lines = queue.Queue(maxsize=100)

        def read():
            try:
                for line in process.stdout:
                    match = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com\b", line)
                    if match:
                        try:
                            lines.put_nowait(match.group(0))
                        except queue.Full:
                            pass
            finally:
                process.stdout.close()

        threading.Thread(target=read, daemon=True).start()
        deadline = time.monotonic() + timeout
        while not stop.is_set() and time.monotonic() < deadline and process.poll() is None:
            try:
                self.url = lines.get(timeout=min(.2, max(.001, deadline - time.monotonic())))
                return self.url
            except queue.Empty:
                pass
        self.close()
        raise RuntimeError("Camera tunnel did not start; retrying")

    def alive(self):
        return bool(self.url and self.process is not None and self.process.poll() is None)

    def close(self):
        process, self.process = self.process, None
        self.url = ""
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def run(config):
    import cv2
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    # Keep the shared work gate for camera/detection concurrency; this runtime
    # intentionally does not subscribe to remote standby requests.
    from camera_standby import ActivityGate
    gate = ActivityGate()
    publisher = firebase_publisher(config)
    token = secrets.token_urlsafe(32)
    frames = FrameBuffer()
    detector = worker = person_worker = None
    from person_capture import DetectionBuffer, read_photo
    detection_frames = DetectionBuffer()
    photo_root = Path(__file__).resolve().parent / 'photos'
    # Bind first. A duplicate launch on this Pi must not steal the active
    # session and then fail because the original process owns this port.
    server = make_server(frames, token, config.port,
                         is_authorized=lambda: publisher.last_verified_at is not None
                         and time.monotonic() - publisher.last_verified_at < 90,
                         detection_status=lambda: detector.snapshot() if detector else None,
                         photo_lookup=lambda key: read_photo(photo_root, publisher.patient_uid, config.device_id, key),
                         gate=gate)
    tunnel = Tunnel(config.port, shutil.which("cloudflared") or "cloudflared")
    try:
        detector, worker = create_detector(gate=gate)
    except Exception as error:
        LOG.warning("Pill detection unavailable (%s); video continues", type(error).__name__)
    try:
        from ultralytics import YOLO
        from person_capture import PersonWorker
        model_path = Path(__file__).resolve().with_name('yolo11n.pt')
        if not model_path.is_file():
            raise FileNotFoundError('Pretrained person model missing')
        person_model = YOLO(str(model_path))
        if person_model.names.get(0) != 'person':
            raise ValueError('Unexpected person model labels')
        person_worker = PersonWorker(person_model, cv2, detection_frames, gate=gate)
    except Exception as error:
        LOG.warning('Person detection unavailable (%s); video continues', type(error).__name__)
    camera = threading.Thread(target=camera_loop, args=(config, frames, stop, cv2, detector, worker, person_worker),
                              kwargs={'gate': gate, 'detections': detection_frames}, daemon=True)
    serving = threading.Thread(target=server.serve_forever, daemon=True)
    evidence = None
    retention = None
    person_events = None
    try:
        publisher.publish("", token, False)
        camera.start()
        serving.start()
        if person_worker is not None:
            try:
                from person_capture import start_events
                person_events = start_events(config, publisher, detection_frames, photo_root, gate=gate)
            except Exception as error:
                LOG.warning('Person event watch unavailable (%s); video continues', type(error).__name__)
        try:
            from retention import start_retention
            retention = start_retention(config, publisher)
        except Exception as error:
            LOG.warning("Automatic cleanup unavailable (%s); video continues", type(error).__name__)
        try:
            from evidence_capture import start_evidence
            evidence = start_evidence(config, publisher, frames, gate=gate)
        except Exception as error:
            LOG.warning("Automatic photos unavailable (%s); video continues", type(error).__name__)
        LOG.info("Camera bridge started for %s on port %s", config.device_id, config.port)
        while not stop.is_set():
            try:
                base = config.public_url
                if not base:
                    if not tunnel.alive():
                        publisher.publish("", token, False)
                        try:
                            base = tunnel.start(stop)
                        except (RuntimeError, OSError):
                            LOG.warning("Camera tunnel unavailable; check Pi internet/cloudflared")
                    else:
                        base = tunnel.url
                publisher.publish(base, token, frames.fresh())
            except BindingChanged:
                raise
            except Exception as error:
                LOG.warning("Camera heartbeat failed (%s); retrying in 15s", type(error).__name__)
            stop.wait(15)
    except BindingChanged as error:
        LOG.error("%s", error)
        if error.retryable:
            raise  # systemd restarts after a first pairing or changed owner.
    except Exception as error:
        LOG.error("Camera bridge stopped (%s); check credentials/network", type(error).__name__)
        raise
    finally:
        stop.set()
        frames.close()
        if person_events is not None:
            person_events.close()
        if evidence is not None:
            evidence.close()
        if retention is not None:
            retention.close()
        tunnel.close()
        if serving.is_alive():
            server.shutdown()
        server.server_close()
        if camera.is_alive():
            camera.join(timeout=3)
        if worker is not None:
            worker.close()
        if person_worker is not None:
            person_worker.close()
        if publisher.claimed:
            try:
                publisher.publish("", token, False, closing=True)
            except Exception:
                pass  # Never clear a newer session or a reassigned patient's camera.


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    run(Config.from_env())
