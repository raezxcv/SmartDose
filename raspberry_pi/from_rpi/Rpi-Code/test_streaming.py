import http.client
import socket
import threading
import time
import unittest
from unittest.mock import patch

import cv2
import numpy as np

import camera_stream
from pill_detection import DetectionWorker


class StreamingTests(unittest.TestCase):
    def test_slow_inference_keeps_rendering_and_uses_latest_frame(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        processed = []

        class Detector:
            interval = 0
            def infer(self, frame):
                processed.append(int(frame[0, 0, 0]))
                if len(processed) == 1:
                    entered.set()
                    release.wait(2)
                else:
                    finished.set()
            def draw(self, frame):
                return frame

        detector = Detector()
        worker = DetectionWorker(detector)
        try:
            worker.submit(np.full((24, 32, 3), 1, np.uint8))
            self.assertTrue(entered.wait(1))
            with patch.object(camera_stream, '_detector_worker', worker), patch.object(
                camera_stream, '_detector', detector
            ):
                # Capture/rendering continue while the first inference is blocked.
                for value in (2, 3):
                    frame = np.full((24, 32, 3), value, np.uint8)
                    self.assertIs(camera_stream._annotate_pills(frame), frame)
                    frame[:] = 99
            self.assertEqual(worker.stats()['pending_frames'], 1)
            release.set()
            self.assertTrue(finished.wait(1))
            self.assertEqual(processed, [1, 3])
            self.assertEqual(worker.stats()['replaced_frames'], 1)
        finally:
            release.set()
            worker.close()
        self.assertFalse(worker._thread.is_alive())

    def test_frame_buffer_skips_old_frames_and_shares_packet(self):
        output = camera_stream.StreamingOutput()
        for value in range(3):
            output.write(bytes([value]), captured_at=123.5)
        self.assertEqual(output.wait_for_frame(1), (3, b'\x02'))
        _, first = output.wait_for_frame(1, multipart=True)
        _, second = output.wait_for_frame(1, multipart=True)
        self.assertIs(first, second)
        self.assertIn(b'X-Frame-Sequence: 3\r\n', first)
        self.assertIn(b'X-Captured-At: 123.500000\r\n', first)

    def test_display_overlay_scales_boxes_without_changing_api_coordinates(self):
        from pill_detection import PillDetector
        detector = PillDetector('', mode='contour', interval=0)
        detector._last_run = time.monotonic()
        detector._snapshot.update(detections=[{'box': [320, 240, 400, 320],
                                               'label': 'pill', 'confidence': .9}], count=1)
        frame = np.zeros((240, 320, 3), dtype=np.uint8)
        detector.draw(frame, source_shape=(480, 640, 3))
        self.assertTrue(frame[120, 160].any())
        self.assertTrue(frame[160, 200].any())
        self.assertEqual(detector.snapshot()['detections'][0]['box'], [320, 240, 400, 320])

    def test_stalled_viewer_does_not_hold_up_fast_viewers(self):
        output = camera_stream.StreamingOutput()
        server = camera_stream._ReusableServer(('127.0.0.1', 0), camera_stream.MJPEGHandler)
        stop = threading.Event()
        random = np.random.default_rng(1).integers(0, 256, (360, 640, 3), dtype=np.uint8)
        jpeg = cv2.imencode('.jpg', random)[1].tobytes()

        def publish():
            while not stop.wait(.025):
                output.write(jpeg)

        connections = []
        with patch.object(camera_stream, '_output', output), patch.object(
            camera_stream, 'CLIENT_WRITE_TIMEOUT', .25
        ):
            server_thread = threading.Thread(target=server.serve_forever, daemon=True)
            producer = threading.Thread(target=publish, daemon=True)
            server_thread.start()
            producer.start()
            slow = socket.socket()
            try:
                slow.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024)
                slow.connect(server.server_address)
                slow.sendall(b'GET /stream HTTP/1.0\r\nHost: localhost\r\n\r\n')
                for _ in range(2):
                    connection = http.client.HTTPConnection(*server.server_address, timeout=2)
                    connection.request('GET', '/stream')
                    response = connection.getresponse()
                    connections.append((connection, response))
                    self.assertEqual(response.getheader('X-Accel-Buffering'), 'no')
                    self.assertIn('no-transform', response.getheader('Cache-Control'))
                sequences = [[], []]
                for _ in range(12):
                    for index, (_, response) in enumerate(connections):
                        line = response.readline()
                        while line in (b'\r\n', b'\n'):
                            line = response.readline()
                        self.assertEqual(line, b'--frame\r\n')
                        headers = {}
                        while True:
                            line = response.readline()
                            if line == b'\r\n':
                                break
                            key, value = line.decode().strip().split(':', 1)
                            headers[key.lower()] = value.strip()
                        self.assertEqual(response.read(int(headers['content-length'])), jpeg)
                        sequences[index].append(int(headers['x-frame-sequence']))
                for values in sequences:
                    self.assertTrue(all(b > a for a, b in zip(values, values[1:])))
                deadline = time.monotonic() + 1
                while output.stats()['viewers'] > 2 and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertEqual(output.stats()['viewers'], 2)
            finally:
                slow.close()
                for connection, response in connections:
                    response.close()
                    connection.close()
                server.shutdown()
                server.server_close()
                stop.set()
                producer.join(1)
                server_thread.join(1)


if __name__ == '__main__':
    unittest.main()
