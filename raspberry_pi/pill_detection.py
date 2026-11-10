"""Pill overlays: trained YOLO weights or an explicitly labeled shape heuristic."""

import logging
import threading
import time
from pathlib import Path

import cv2
import numpy as np


log = logging.getLogger(__name__)
PILL_CLASSES = {"pill", "pills", "tablet", "tablets", "capsule", "capsules"}


def center_region(frame):
    height, width = frame.shape[:2]
    return (int(width * 0.3), int(height * 0.25),
            int(width * 0.7), int(height * 0.75))


def find_candidates(frame):
    """Find separate round/oval objects against a uniform contrasting surface.

    This is shape segmentation, not medication recognition. Reject textured
    backgrounds rather than suggesting that arbitrary scene objects are pills.
    """
    height, width = frame.shape[:2]
    scale = min(1.0, 640 / max(height, width))
    small = cv2.resize(frame, None, fx=scale, fy=scale)
    lab = cv2.cvtColor(cv2.GaussianBlur(small, (5, 5), 0), cv2.COLOR_BGR2LAB)
    lab = lab.astype(np.float32)
    border = np.concatenate((lab[0], lab[-1], lab[:, 0], lab[:, -1]))
    background = np.median(border, axis=0)
    variation = np.linalg.norm(border - background, axis=1)
    if np.percentile(variation, 90) > 25:
        return [], "Use a plain contrasting background"

    distance = np.linalg.norm(lab - background, axis=2)
    mask = (distance > max(30, float(np.percentile(variation, 95)) + 15)).astype(np.uint8) * 255
    kernel = np.ones((3, 3), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    candidates = []
    sh, sw = mask.shape
    for contour in contours:
        area = cv2.contourArea(contour)
        if not 0.0005 * sh * sw <= area <= 0.12 * sh * sw:
            continue
        x, y, w, h = cv2.boundingRect(contour)
        if x <= 1 or y <= 1 or x + w >= sw - 1 or y + h >= sh - 1:
            continue
        (_, _), (rw, rh), _ = cv2.minAreaRect(contour)
        if min(rw, rh) < 5 or max(rw, rh) / min(rw, rh) > 4:
            continue
        hull_area = cv2.contourArea(cv2.convexHull(contour))
        perimeter = cv2.arcLength(contour, True)
        if not hull_area or not perimeter:
            continue
        solidity = area / hull_area
        circularity = 4 * np.pi * area / perimeter ** 2
        fill = area / (rw * rh)
        if solidity < 0.9 or circularity < 0.45 or not 0.65 <= fill <= 0.9:
            continue
        candidates.append({
            "box": [round(v / scale) for v in (x, y, x + w, y + h)],
            "label": "Pill candidate",
            "confidence": None,
        })
    return sorted(candidates, key=lambda item: item["box"]), "Shape candidates only"


class PillDetector:
    def __init__(self, model_path, mode="auto", confidence=0.35, interval=0.2,
                 image_size=640, nms_iou=0.45, guided=False):
        if mode not in {"auto", "yolo", "contour", "off"}:
            raise ValueError("SMARTDOSE_DETECTION_MODE must be auto, yolo, contour, or off")
        if not 0 <= confidence <= 1 or not np.isfinite(confidence):
            raise ValueError("YOLO confidence must be between 0 and 1")
        if interval < 0 or not np.isfinite(interval):
            raise ValueError("Inference interval must be finite and nonnegative")
        self.confidence = confidence
        if image_size < 32:
            raise ValueError("YOLO image size must be at least 32")
        self.image_size = image_size
        self.guided = guided
        if not 0 < nms_iou <= 1 or not np.isfinite(nms_iou):
            raise ValueError("YOLO overlap threshold must be greater than 0 and at most 1")
        self.nms_iou = nms_iou
        self.interval = interval
        self.model = None
        self.mode = "off"
        self._lock = threading.Lock()
        self._last_run = None
        self._snapshot = {"mode": "off", "status": "Detection disabled", "count": 0,
                          "detections": [], "updated_at": None, "region": None}
        if mode == "off":
            return
        if mode in {"auto", "yolo"}:
            try:
                if not Path(model_path).is_file():
                    raise FileNotFoundError(f"Pill weights missing: {model_path}")
                from ultralytics import YOLO
                self.model = YOLO(str(model_path))
                names = self.model.names
                labels = names.values() if isinstance(names, dict) else names
                if not any(str(name).lower() in PILL_CLASSES for name in labels):
                    raise ValueError("Model must contain a pill, tablet, or capsule class")
                self.mode = "yolo"
            except Exception as exc:
                self.model = None
                log.warning("Pill model unavailable: %s", exc)
                if mode == "yolo":
                    self._snapshot["status"] = "Pill model unavailable"
                    return
        if self.model is None:
            self.mode = "contour"
            log.info("Using shape candidates; place pills separately on a plain background")
        self._snapshot.update(mode=self.mode, status="Waiting for camera")

    def snapshot(self):
        with self._lock:
            snapshot = {**self._snapshot,
                        "region": list(self._snapshot["region"])
                        if self._snapshot["region"] is not None else None,
                        "detections": [dict(item, box=list(item["box"]))
                                       for item in self._snapshot["detections"]]}
            age = None if self._last_run is None else time.monotonic() - self._last_run
        snapshot["stale"] = age is None or age > max(2.0, self.interval * 3)
        return snapshot

    def reset(self):
        """Forget prior detections before a camera standby is acknowledged."""
        with self._lock:
            self._last_run = None
            self._snapshot = {"mode": self.mode,
                              "status": "Detection disabled" if self.mode == "off" else "Waiting for camera",
                              "count": 0, "detections": [], "updated_at": None, "region": None}

    def infer(self, frame):
        now = time.monotonic()
        region = center_region(frame) if self.mode == "yolo" and self.guided else None
        if self.mode != "off" and (self._last_run is None or now - self._last_run >= self.interval):
            try:
                if self.mode == "yolo":
                    source = frame
                    if region is not None:
                        left, top, right, bottom = region
                        source = frame[top:bottom, left:right]
                    result = self.model.predict(source=source, conf=self.confidence,
                                                imgsz=self.image_size, iou=self.nms_iou,
                                                verbose=False)[0]
                    detections = []
                    if result.boxes is not None:
                        for box, cls, confidence in zip(result.boxes.xyxy.cpu().tolist(),
                                                        result.boxes.cls.cpu().tolist(),
                                                        result.boxes.conf.cpu().tolist()):
                            label = str(result.names[int(cls)])
                            if label.lower() in PILL_CLASSES:
                                if region is not None:
                                    box = [value + region[index % 2]
                                           for index, value in enumerate(box)]
                                detections.append({"box": box, "label": label,
                                                   "confidence": confidence})
                    status = "Hold pill inside guide" if region is not None else "Pill detection active"
                else:
                    detections, status = find_candidates(frame)
            except Exception:
                log.exception("Pill inference failed")
                detections, status = [], "Detection error"
            with self._lock:
                self._last_run = time.monotonic()
                self._snapshot = {"mode": self.mode, "status": status,
                                  "count": len(detections), "detections": detections,
                                  "updated_at": time.time(),
                                  "region": list(region) if region is not None else None}

        return self.snapshot()

    def draw(self, frame, source_shape=None):
        region = center_region(frame) if self.mode == "yolo" and self.guided else None
        state = self.snapshot()
        if state["stale"] and self.mode != "off":
            state.update(detections=[], count=0, status="Waiting for fresh detection")
        color = (0, 200, 255) if self.mode == "contour" else (40, 200, 70)
        if region is not None:
            left, top, right, bottom = region
            cv2.rectangle(frame, (left, top), (right, bottom), (255, 180, 50), 2)
        for item in state["detections"]:
            scale_x = frame.shape[1] / source_shape[1] if source_shape is not None else 1
            scale_y = frame.shape[0] / source_shape[0] if source_shape is not None else 1
            x1, y1, x2, y2 = (int(v * (scale_x if index % 2 == 0 else scale_y))
                              for index, v in enumerate(item["box"]))
            label = item["label"]
            if item["confidence"] is not None:
                label += f" {item['confidence']:.0%}"
            cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
            cv2.putText(frame, label, (x1, max(55, y1 - 8)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2, cv2.LINE_AA)
        noun = "Candidates" if self.mode == "contour" else "Pills"
        text = f"{noun}: {state['count']} | {state['status']}"
        cv2.rectangle(frame, (0, 0), (frame.shape[1], 35), (20, 20, 20), -1)
        cv2.putText(frame, text, (10, 24), cv2.FONT_HERSHEY_SIMPLEX,
                    0.55, color, 1, cv2.LINE_AA)
        return frame


    def annotate(self, frame):
        """Synchronous helper for training checks and offline evaluation."""
        self.infer(frame)
        return self.draw(frame)


class DetectionWorker:
    """One inference worker shared by all viewers, with one replaceable pending frame."""

    def __init__(self, detector, gate=None):
        self.detector = detector
        self.gate = gate
        self._condition = threading.Condition()
        self._pending = None
        self._stopped = False
        self._processed = 0
        self._replaced = 0
        self._duration_ms = None
        self._thread = threading.Thread(target=self._run, name="pill-inference", daemon=True)
        self._thread.start()

    def submit(self, frame):
        token = self.gate.token() if self.gate else None
        if self.gate and token is None:
            return
        with self._condition:
            if self._stopped:
                return
            if self._pending is not None:
                self._replaced += 1
            self._pending = (frame.copy(), token)
            self._condition.notify()

    def _run(self):
        next_run = 0.0
        while True:
            with self._condition:
                while not self._stopped:
                    delay = next_run - time.monotonic()
                    if self._pending is not None and delay <= 0:
                        break
                    self._condition.wait(timeout=max(delay, 0.001) if self._pending is not None else None)
                if self._stopped:
                    return
                (frame, token), self._pending = self._pending, None
            started = time.monotonic()
            try:
                if self.gate:
                    self.gate.execute(token, lambda: self.detector.infer(frame))
                else:
                    self.detector.infer(frame)
            except Exception:
                log.exception("Detection worker failed on a frame")
            finished = time.monotonic()
            with self._condition:
                self._processed += 1
                self._duration_ms = (finished - started) * 1000
            next_run = finished + self.detector.interval

    def stats(self):
        with self._condition:
            return {"processed_frames": self._processed,
                    "replaced_frames": self._replaced,
                    "pending_frames": int(self._pending is not None),
                    "last_inference_ms": self._duration_ms}

    def close(self):
        with self._condition:
            self._stopped = True
            self._pending = None
            self._condition.notify_all()
        self._thread.join(timeout=2)
