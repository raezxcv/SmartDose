"""
SmartDose – Raspberry Pi USB Webcam MJPEG Live Stream Server
=============================================================

Camera:
    EMEET SmartCam C60E 4K USB Webcam
    /dev/video0

Protocol:
    MJPEG over HTTP

Internet:
    Cloudflare Quick Tunnel

Backend:
    Firebase Admin SDK / Firestore

Features:
    - USB webcam using OpenCV/V4L2
    - 1280x720 @ 30 FPS
    - MJPEG live stream
    - Multiple clients simultaneously
    - Cloudflare public HTTPS tunnel
    - Firestore streamUrl synchronization
    - Device heartbeat
    - Health endpoint
"""

import re
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import logging
from collections import deque

from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn

import cv2
from pill_detection import PillDetector, DetectionWorker
from training_capture import RawFrameBuffer
import firebase_admin
from firebase_admin import credentials, firestore


# =============================================================================
# CONFIG
# =============================================================================

SERVICE_ACCOUNT_KEY = "service_account_key.json"

DEVICE_ID = "SMARTDOSE_DEV_001"

# USB webcam
CAMERA_DEVICE = os.environ.get("SMARTDOSE_CAMERA_DEVICE", "/dev/video0")

# Camera settings
CAPTURE_WIDTH = 1280
CAPTURE_HEIGHT = 720
FPS = 30

# MJPEG HTTP server
HTTP_PORT = 8080
STREAM_WIDTH = max(1, int(os.environ.get("SMARTDOSE_STREAM_WIDTH", "480")))
STREAM_HEIGHT = max(1, int(os.environ.get("SMARTDOSE_STREAM_HEIGHT", "270")))
STREAM_FPS = max(1.0, float(os.environ.get("SMARTDOSE_STREAM_FPS", "10")))
CLIENT_WRITE_TIMEOUT = max(0.1, float(os.environ.get("SMARTDOSE_CLIENT_TIMEOUT", "5")))
JPEG_QUALITY = max(
    1,
    min(100, int(os.environ.get("SMARTDOSE_JPEG_QUALITY", "50"))),
)

# Prefer trained pill weights; auto mode falls back to labeled shape candidates.
_settings_path = os.path.join(os.path.dirname(__file__), "pill_detector.json")
_model_settings = {}
if os.path.isfile(_settings_path):
    with open(_settings_path, encoding="utf-8") as settings_file:
        _model_settings = json.load(settings_file)
    if not isinstance(_model_settings, dict):
        raise ValueError("pill_detector.json must contain a JSON object")
DETECTION_MODE = os.environ.get("SMARTDOSE_DETECTION_MODE", "auto").lower()
YOLO_MODEL_PATH = os.environ.get(
    "SMARTDOSE_YOLO_MODEL",
    os.path.join(os.path.dirname(__file__), "pill_detector.pt"),
)
YOLO_CONFIDENCE = float(os.environ.get("SMARTDOSE_YOLO_CONFIDENCE", _model_settings.get("confidence", 0.35)))
YOLO_IMAGE_SIZE = int(os.environ.get("SMARTDOSE_YOLO_IMGSZ", _model_settings.get("image_size", 640)))
YOLO_NMS_IOU = float(os.environ.get("SMARTDOSE_YOLO_IOU", _model_settings.get("nms_iou", 0.45)))
YOLO_GUIDED = os.environ.get(
    "SMARTDOSE_YOLO_GUIDED", str(_model_settings.get("guided", False))
).lower() in {"true", "1", "yes"}
YOLO_INFERENCE_INTERVAL = float(
    os.environ.get("SMARTDOSE_YOLO_INTERVAL", "0.5")
)


# =============================================================================
# LOGGING
# =============================================================================

logging.basicConfig(
    level=logging.INFO,
    format="[SmartDose %(asctime)s] %(message)s",
    datefmt="%H:%M:%S",
)

log = logging.getLogger(__name__)


# =============================================================================
# THREAD-SAFE FRAME BUFFER
# =============================================================================

class StreamingOutput:
    """
    Stores the latest JPEG frame.

    The camera thread writes frames here.
    Multiple HTTP clients read the latest frame.
    """

    def __init__(self):
        self.frame = None
        self.sequence = 0
        self.packet = None
        self.clients = 0
        self._published = deque(maxlen=60)
        self._cond = threading.Condition()

    def write(self, frame: bytes, captured_at=None):
        """
        Store the newest JPEG frame and notify all
        connected clients.
        """

        with self._cond:
            self.frame = frame
            self.sequence += 1
            # Build each multipart packet once, shared by every viewer.
            self.packet = (b"--frame\r\nContent-Type: image/jpeg\r\n"
                           + f"Content-Length: {len(frame)}\r\n".encode()
                           + f"X-Frame-Sequence: {self.sequence}\r\n".encode()
                           + f"X-Captured-At: {captured_at if captured_at is not None else time.time():.6f}\r\n\r\n".encode()
                           + frame + b"\r\n")
            self._published.append(time.monotonic())
            self._cond.notify_all()

    def wait_for_frame(self, last_sequence=0, multipart=False):
        """
        Wait until a frame is available.
        """

        with self._cond:

            while self.frame is None or self.sequence == last_sequence:
                self._cond.wait()

            return self.sequence, self.packet if multipart else self.frame

    def viewer(self, change):
        with self._cond:
            self.clients += change

    def stats(self):
        with self._cond:
            elapsed = self._published[-1] - self._published[0] if len(self._published) > 1 else 0
            return {"viewers": self.clients, "sequence": self.sequence,
                    "fps": round((len(self._published)-1)/elapsed, 2) if elapsed else 0,
                    "jpeg_bytes": len(self.frame) if self.frame else 0,
                    "last_frame_age_ms": round((time.monotonic()-self._published[-1])*1000, 1)
                    if self._published else None}


_output = StreamingOutput()
_raw_output = RawFrameBuffer()


# =============================================================================
# MJPEG HTTP SERVER
# =============================================================================

_BOUNDARY = b"frame"
_BOUNDARY_HDR = b"--frame\r\n"


class MJPEGHandler(BaseHTTPRequestHandler):

    def log_message(self, fmt, *args):
        # Disable normal HTTP logs
        pass

    def do_GET(self):

        if self.path in ("/stream", "/"):
            self._serve_stream()

        elif self.path == "/detections":
            self._serve_detections()

        elif self.path == "/snapshot.jpg":
            body = _raw_output.jpeg()
            if body is None:
                self.send_error(503, "No fresh camera frame available")
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        elif self.path == "/health":
            self._serve_health()

        else:
            self.send_error(404, "Not Found")

    # -------------------------------------------------------------------------
    # HEALTH CHECK
    # -------------------------------------------------------------------------

    def _serve_health(self):

        body = json.dumps({"status": "online", "stream": _output.stats(),
                           "detection_worker": _detector_worker.stats()
                           if _detector_worker is not None else None}).encode()

        self.send_response(200)

        self.send_header(
            "Content-Type",
            "application/json"
        )

        self.send_header(
            "Content-Length",
            str(len(body))
        )

        self.send_header(
            "Cache-Control",
            "no-cache"
        )

        self.end_headers()

        self.wfile.write(body)

    def _serve_detections(self):
        state = _detector.snapshot() if _detector is not None else {
            "mode": "off", "status": "Waiting for detector", "count": 0,
            "detections": [], "updated_at": None, "stale": True,
        }
        # Boxes use original capture pixels, before stream resizing.
        body = json.dumps(state).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    # -------------------------------------------------------------------------
    # MJPEG STREAM
    # -------------------------------------------------------------------------

    def _serve_stream(self):

        self.connection.setsockopt(
            socket.IPPROTO_TCP,
            socket.TCP_NODELAY,
            1,
        )
        # Bound queued video and stop stalled readers without affecting others.
        self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 32768)
        self.connection.settimeout(CLIENT_WRITE_TIMEOUT)

        self.send_response(200)

        self.send_header(
            "Age",
            "0"
        )

        self.send_header(
            "Cache-Control",
            "no-store, no-cache, private, no-transform"
        )

        self.send_header(
            "Pragma",
            "no-cache"
        )

        self.send_header(
            "Content-Type",
            "multipart/x-mixed-replace; boundary=frame"
        )
        self.send_header("X-Accel-Buffering", "no")

        self.end_headers()

        client_ip = self.client_address[0]

        log.info(
            f"Client connected: {client_ip}"
        )

        try:
            _output.viewer(1)

            last_sequence = 0

            while True:

                # Get latest camera frame
                last_sequence, packet = _output.wait_for_frame(last_sequence, multipart=True)
                self.wfile.write(packet)

        except (
            BrokenPipeError,
            ConnectionResetError,
            TimeoutError,
        ):

            log.info(
                f"Client disconnected: {client_ip}"
            )

        except Exception as exc:

            log.warning(
                f"Stream error ({client_ip}): {exc}"
            )
        finally:
            _output.viewer(-1)


# =============================================================================
# MULTI-CLIENT HTTP SERVER
# =============================================================================

class _ReusableServer(
    ThreadingMixIn,
    HTTPServer
):

    """
    Threaded HTTP server.

    Each connected client gets its own thread.

    This allows multiple phones/tablets/computers
    to watch the camera simultaneously.
    """

    allow_reuse_address = True

    # Client threads automatically terminate
    # when the main server exits.
    daemon_threads = True


# =============================================================================
# USB CAMERA
# =============================================================================

_camera = None
_detector = None
_detector_worker = None


def _load_detector():
    global _detector, _detector_worker
    cv2.setNumThreads(1)
    _detector = PillDetector(
        YOLO_MODEL_PATH, mode=DETECTION_MODE,
        confidence=YOLO_CONFIDENCE, interval=YOLO_INFERENCE_INTERVAL,
        image_size=YOLO_IMAGE_SIZE,
        nms_iou=YOLO_NMS_IOU,
        guided=YOLO_GUIDED,
    )
    if _detector.mode != "off":
        _detector_worker = DetectionWorker(_detector)


def _annotate_pills(frame, capture_frame=None):
    if _detector_worker is not None:
        _detector_worker.submit(capture_frame if capture_frame is not None else frame)
        if capture_frame is not None:
            return _detector.draw(frame, source_shape=capture_frame.shape)
        return _detector.draw(frame)
    return _detector.annotate(frame) if _detector is not None else frame


def start_camera():

    """
    Open the EMEET USB webcam using V4L2/OpenCV.
    """

    global _camera

    log.info(
        f"Opening USB camera: {CAMERA_DEVICE}"
    )

    _camera = cv2.VideoCapture(
        CAMERA_DEVICE,
        cv2.CAP_V4L2
    )

    if not _camera.isOpened():

        raise RuntimeError(
            f"Cannot open camera {CAMERA_DEVICE}"
        )

    # Use MJPEG format from USB webcam
    _camera.set(
        cv2.CAP_PROP_FOURCC,
        cv2.VideoWriter_fourcc(*"MJPG")
    )

    _camera.set(
        cv2.CAP_PROP_BUFFERSIZE,
        1
    )

    # Resolution
    _camera.set(
        cv2.CAP_PROP_FRAME_WIDTH,
        CAPTURE_WIDTH
    )

    _camera.set(
        cv2.CAP_PROP_FRAME_HEIGHT,
        CAPTURE_HEIGHT
    )

    # FPS
    _camera.set(
        cv2.CAP_PROP_FPS,
        FPS
    )

    # Read actual camera settings
    actual_width = int(
        _camera.get(
            cv2.CAP_PROP_FRAME_WIDTH
        )
    )

    actual_height = int(
        _camera.get(
            cv2.CAP_PROP_FRAME_HEIGHT
        )
    )

    actual_fps = _camera.get(
        cv2.CAP_PROP_FPS
    )

    log.info(
        f"Camera opened: "
        f"{actual_width}x{actual_height} @ "
        f"{actual_fps:.1f} fps"
    )

    return _camera


# =============================================================================
# CAMERA CAPTURE LOOP
# =============================================================================

def camera_loop():

    """
    Continuously capture frames from USB webcam.

    Frames are converted to JPEG and placed into
    the shared frame buffer.
    """

    global _camera
    frame_interval = 1.0 / STREAM_FPS
    next_publish_at = time.monotonic()

    while True:

        if _camera is None:

            time.sleep(1)

            continue

        ret, frame = _camera.read()

        if not ret:

            log.warning(
                "Could not read frame from USB camera"
            )

            time.sleep(0.1)

            continue

        now = time.monotonic()
        if now < next_publish_at:
            continue
        next_publish_at += frame_interval
        if next_publish_at < now:
            next_publish_at = now + frame_interval
        captured_at = time.time()

        _raw_output.write(frame)
        capture_frame = frame

        if frame.shape[1] != STREAM_WIDTH or frame.shape[0] != STREAM_HEIGHT:
            frame = cv2.resize(
                frame,
                (STREAM_WIDTH, STREAM_HEIGHT),
                interpolation=cv2.INTER_AREA,
            )
        # Draw at display resolution so labels remain readable on small streams.
        frame = _annotate_pills(frame, capture_frame=capture_frame)

        # Encode OpenCV frame to JPEG
        success, encoded = cv2.imencode(
            ".jpg",
            frame,
            [
                cv2.IMWRITE_JPEG_QUALITY,
                JPEG_QUALITY
            ]
        )

        if not success:

            log.warning(
                "Failed to encode camera frame"
            )

            continue

        # Convert JPEG to bytes
        jpeg_bytes = encoded.tobytes()

        # Store frame for all connected clients
        _output.write(
            jpeg_bytes, captured_at=captured_at,
        )


# =============================================================================
# CLOUDFLARE QUICK TUNNEL
# =============================================================================

_tunnel_process = None


def _drain_tunnel_output(proc):
    # Keep consuming after finding the URL, so a full log pipe cannot stall it.
    for line in proc.stdout:
        log.debug("cloudflared | %s", line.rstrip())


def _start_cloudflare_tunnel(
    port: int
) -> str | None:

    """
    Start:

        cloudflared tunnel --url http://localhost:<port>

    and extract the public HTTPS URL.
    """

    global _tunnel_process
    try:

        proc = subprocess.Popen(
            [
                "cloudflared",
                "tunnel",
                "--url",
                f"http://localhost:{port}",
                "--no-autoupdate",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )

        _tunnel_process = proc
        url_re = re.compile(
            r"https://[a-z0-9\-]+\.trycloudflare\.com"
        )

        deadline = time.time() + 40

        for line in proc.stdout:

            line = line.rstrip()

            if line:

                log.info(
                    f"cloudflared | {line}"
                )

            match = url_re.search(
                line
            )

            if match:
                threading.Thread(target=_drain_tunnel_output, args=(proc,), daemon=True).start()
                return match.group(0)

            if time.time() > deadline:

                log.error(
                    "cloudflared tunnel URL "
                    "not received within 40 seconds"
                )

                break

    except FileNotFoundError:

        log.error(
            "cloudflared not found."
        )

        log.error(
            "Make sure cloudflared is installed."
        )

    except Exception as exc:

        log.error(
            f"Cloudflare startup error: {exc}"
        )

    return None


# =============================================================================
# FIREBASE
# =============================================================================

_db = None


def _init_firebase():

    global _db

    cred = credentials.Certificate(
        SERVICE_ACCOUNT_KEY
    )

    firebase_admin.initialize_app(
        cred
    )

    _db = firestore.client()

    log.info(
        "Firebase Admin SDK initialised"
    )


def _device_ref():

    return (
        _db
        .collection("devices")
        .document(DEVICE_ID)
    )


def _set_online(
    stream_url: str | None
):

    _device_ref().set(
        {
            "isOnline": (
                stream_url is not None
            ),

            "streamUrl": stream_url,

            "lastSeen":
                firestore.SERVER_TIMESTAMP,
        },
        merge=True,
    )


# =============================================================================
# HEARTBEAT
# =============================================================================

def _heartbeat_loop():

    """
    Update lastSeen every 60 seconds.
    """

    while True:

        time.sleep(60)

        try:

            _device_ref().update(
                {
                    "lastSeen":
                        firestore.SERVER_TIMESTAMP
                }
            )

        except Exception as exc:

            log.warning(
                f"Heartbeat error: {exc}"
            )


# =============================================================================
# SHUTDOWN
# =============================================================================

_server = None


def _shutdown(
    signum=None,
    frame=None
):

    log.info(
        "Shutting down SmartDose..."
    )
    if _detector_worker is not None:
        _detector_worker.close()
    if _tunnel_process is not None:
        _tunnel_process.terminate()

    # -------------------------------------------------------------------------
    # Firebase offline status
    # -------------------------------------------------------------------------

    try:

        _set_online(
            None
        )

    except Exception:

        pass

    # -------------------------------------------------------------------------
    # Stop camera
    # -------------------------------------------------------------------------

    global _camera

    if _camera is not None:

        try:

            _camera.release()

        except Exception:

            pass

        _camera = None

    # -------------------------------------------------------------------------
    # Stop HTTP server
    # -------------------------------------------------------------------------

    global _server

    if _server is not None:

        try:

            # shutdown must not block the signal handler
            threading.Thread(
                target=_server.shutdown,
                daemon=True
            ).start()

        except Exception:

            pass

    sys.exit(0)


# =============================================================================
# MAIN
# =============================================================================

def main():

    global _server

    # -------------------------------------------------------------------------
    # Signal handlers
    # -------------------------------------------------------------------------

    signal.signal(
        signal.SIGTERM,
        _shutdown
    )

    signal.signal(
        signal.SIGINT,
        _shutdown
    )

    log.info(
        "═══════════════════════════════════"
    )

    log.info(
        "  SmartDose USB Webcam Server"
    )

    log.info(
        "═══════════════════════════════════"
    )

    # -------------------------------------------------------------------------
    # 1. Firebase
    # -------------------------------------------------------------------------

    _init_firebase()

    # Mark device offline until stream is ready
    _set_online(
        None
    )

    # -------------------------------------------------------------------------
    # 2. USB Camera
    # -------------------------------------------------------------------------

    _load_detector()
    start_camera()

    log.info(
        f"Camera device: {CAMERA_DEVICE}"
    )

    # Start camera capture thread
    threading.Thread(
        target=camera_loop,
        daemon=True
    ).start()

    # -------------------------------------------------------------------------
    # 3. Threaded MJPEG HTTP Server
    # -------------------------------------------------------------------------

    _server = _ReusableServer(
        ("0.0.0.0", HTTP_PORT),
        MJPEGHandler
    )

    threading.Thread(
        target=_server.serve_forever,
        daemon=True
    ).start()

    log.info(
        f"MJPEG server → "
        f"http://localhost:{HTTP_PORT}/stream"
    )

    log.info(
        f"Health check → "
        f"http://localhost:{HTTP_PORT}/health"
    )

    # -------------------------------------------------------------------------
    # 4. Cloudflare Tunnel
    # -------------------------------------------------------------------------

    log.info(
        "Starting Cloudflare tunnel "
        "(may take up to 40 seconds)..."
    )

    base_url = _start_cloudflare_tunnel(
        HTTP_PORT
    )

    if base_url:

        stream_url = (
            f"{base_url}/stream"
        )

        log.info(
            f"✅ Public stream URL: "
            f"{stream_url}"
        )

    else:

        # Fallback to local IP
        local_ip = socket.gethostbyname(
            socket.gethostname()
        )

        stream_url = (
            f"http://{local_ip}:"
            f"{HTTP_PORT}/stream"
        )

        log.warning(
            "⚠️ Cloudflare tunnel failed."
        )

        log.warning(
            f"Local stream: {stream_url}"
        )

    # -------------------------------------------------------------------------
    # 5. Update Firestore
    # -------------------------------------------------------------------------

    _set_online(
        stream_url
    )

    log.info(
        f"Firestore updated → "
        f"devices/{DEVICE_ID}.streamUrl"
    )

    # -------------------------------------------------------------------------
    # 6. Heartbeat
    # -------------------------------------------------------------------------

    threading.Thread(
        target=_heartbeat_loop,
        daemon=True
    ).start()

    # -------------------------------------------------------------------------
    # 7. Keep server alive
    # -------------------------------------------------------------------------

    log.info(
        "Streaming. Multiple clients supported."
    )

    log.info(
        "Press Ctrl-C to stop."
    )

    signal.pause()


# =============================================================================
# ENTRY POINT
# =============================================================================

if __name__ == "__main__":

    main()
