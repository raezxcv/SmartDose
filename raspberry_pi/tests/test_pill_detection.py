import json
import threading
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.request import urlopen

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pill_detection import PillDetector, find_candidates


class PillDetectionTests(unittest.TestCase):
    def scene(self):
        frame = np.full((480, 640, 3), 230, dtype=np.uint8)
        # Contrasting tablet and capsule with a plain background.
        cv2.circle(frame, (160, 220), 25, (40, 80, 180), -1)
        cv2.ellipse(frame, (400, 260), (50, 20), 25, 0, 360, (180, 70, 40), -1)
        return frame

    def test_two_candidates_and_empty_scene(self):
        detections, _ = find_candidates(self.scene())
        self.assertEqual(len(detections), 2)
        for item, center in zip(detections, [(160, 220), (400, 260)]):
            x1, y1, x2, y2 = item['box']
            self.assertTrue(x1 < center[0] < x2 and y1 < center[1] < y2)
            self.assertIsNone(item['confidence'])
        self.assertEqual(find_candidates(np.zeros((480, 640, 3), np.uint8))[0], [])

    def test_rectangles_and_border_objects_are_rejected(self):
        frame = np.full((480, 640, 3), 230, dtype=np.uint8)
        cv2.rectangle(frame, (100, 100), (200, 150), (0, 0, 0), -1)
        cv2.circle(frame, (0, 300), 25, (0, 0, 0), -1)
        self.assertEqual(find_candidates(frame)[0], [])

    def test_automatic_fallback_and_clear_after_removal(self):
        detector = PillDetector('/missing/pill.pt', interval=0)
        self.assertEqual(detector.mode, 'contour')
        self.assertTrue(detector.snapshot()['stale'])
        detector.annotate(self.scene())
        self.assertEqual(detector.snapshot()['count'], 2)
        self.assertFalse(detector.snapshot()['stale'])
        detector.annotate(np.full((480, 640, 3), 230, np.uint8))
        self.assertEqual(detector.snapshot()['count'], 0)

    def test_strict_yolo_mode_does_not_claim_active_detection(self):
        detector = PillDetector('/missing/pill.pt', mode='yolo')
        self.assertEqual(detector.mode, 'off')
        self.assertEqual(detector.snapshot()['status'], 'Pill model unavailable')

    def test_interval_and_snapshot_isolation(self):
        detector = PillDetector('', mode='contour', interval=10)
        with patch('pill_detection.find_candidates', wraps=find_candidates) as find:
            detector.annotate(self.scene())
            detector.annotate(self.scene())
            self.assertEqual(find.call_count, 1)
        state = detector.snapshot()
        state['detections'][0]['box'][0] = -999
        self.assertNotEqual(detector.snapshot()['detections'][0]['box'][0], -999)
        with patch('pill_detection.time.monotonic', return_value=detector._last_run + 31):
            self.assertTrue(detector.snapshot()['stale'])

    def test_inference_failure_clears_previous_boxes(self):
        detector = PillDetector('', mode='contour', interval=0)
        detector.annotate(self.scene())
        with self.assertLogs('pill_detection', level='ERROR'), patch(
            'pill_detection.find_candidates', side_effect=RuntimeError('test')
        ):
            detector.annotate(self.scene())
        self.assertEqual(detector.snapshot()['count'], 0)
        self.assertEqual(detector.snapshot()['status'], 'Detection error')

    def test_yolo_filters_non_pill_classes(self):
        class Tensor:
            def __init__(self, values):
                self.values = values
            def cpu(self):
                return self
            def tolist(self):
                return self.values

        names = {0: 'pill', 1: 'person'}
        boxes = SimpleNamespace(xyxy=Tensor([[10, 20, 30, 40], [50, 60, 70, 80]]),
                                cls=Tensor([0, 1]), conf=Tensor([0.9, 0.95]))
        calls = []
        def predict(**kwargs):
            calls.append(kwargs)
            return [SimpleNamespace(boxes=boxes, names=names)]
        model = SimpleNamespace(names=names, predict=predict)
        with patch('pill_detection.Path.is_file', return_value=True), patch.dict(
            sys.modules, {'ultralytics': SimpleNamespace(YOLO=lambda path: model)}
        ):
            detector = PillDetector('pill.pt', mode='yolo', interval=0,
                                    image_size=384, guided=True)
        detector.annotate(self.scene())
        state = detector.snapshot()
        self.assertEqual(state['mode'], 'yolo')
        self.assertEqual(state['count'], 1)
        self.assertEqual(state['detections'][0]['confidence'], 0.9)
        self.assertEqual(state['region'], [192, 120, 448, 360])
        self.assertEqual(state['detections'][0]['box'], [202, 140, 222, 160])
        self.assertEqual(calls[0]['source'].shape[:2], (240, 256))
        self.assertEqual(calls[0]['imgsz'], 384)
        self.assertEqual(calls[0]['iou'], 0.45)

    def test_generic_yolo_model_is_rejected(self):
        model = SimpleNamespace(names={0: 'person'})
        with patch('pill_detection.Path.is_file', return_value=True), patch.dict(
            sys.modules, {'ultralytics': SimpleNamespace(YOLO=lambda path: model)}
        ):
            detector = PillDetector('generic.pt', mode='yolo')
        self.assertEqual(detector.mode, 'off')

    def test_detection_endpoint(self):
        import camera_stream
        detector = PillDetector('', mode='contour', interval=0)
        detector.annotate(self.scene())
        server = camera_stream.make_server(camera_stream.FrameBuffer(), 'token', 0, '127.0.0.1', detection_status=detector.snapshot)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urlopen(f'http://127.0.0.1:{server.server_port}/detections?token=token') as response:
                state = json.load(response)
                self.assertEqual(state['count'], 2)
                self.assertEqual(state['mode'], 'contour')
                self.assertEqual(response.headers['Cache-Control'], 'no-store')
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == '__main__':
    unittest.main()
