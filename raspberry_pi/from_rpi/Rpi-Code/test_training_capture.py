from email.message import Message
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from training_capture import RawFrameBuffer, collect


class CaptureTests(unittest.TestCase):
    def test_buffer_copies_original_and_rejects_stale_frames(self):
        buffer = RawFrameBuffer()
        self.assertIsNone(buffer.jpeg())
        frame = np.full((120, 160, 3), 200, np.uint8)
        buffer.write(frame)
        frame[:] = 0
        decoded = cv2.imdecode(np.frombuffer(buffer.jpeg(), np.uint8), cv2.IMREAD_COLOR)
        self.assertGreater(decoded.mean(), 190)
        with patch('training_capture.time.monotonic', return_value=buffer._captured_at + 3):
            self.assertIsNone(buffer.jpeg())

    def test_collect_saves_photo_and_manifest_without_inventing_boxes(self):
        buffer = RawFrameBuffer()
        buffer.write(np.full((120, 160, 3), 200, np.uint8))
        response = BytesIO(buffer.jpeg())
        response.headers = Message()
        response.headers['Content-Type'] = 'image/jpeg'
        with tempfile.TemporaryDirectory() as tmp, patch('training_capture.urlopen', return_value=response):
            directory = collect('pill', output=Path(tmp))
            manifest = json.loads((directory / 'session.json').read_text())
            self.assertEqual(manifest['label'], 'pill')
            self.assertTrue(manifest['annotation_required'])
            self.assertTrue((directory / '0001.jpg').is_file())
            self.assertEqual(list(directory.glob('*.txt')), [])

    def test_invalid_label_is_rejected(self):
        with self.assertRaises(ValueError):
            collect('../other')

    def test_invalid_image_saves_no_photo(self):
        response = BytesIO(b'not a jpeg')
        response.headers = Message()
        response.headers['Content-Type'] = 'image/jpeg'
        with tempfile.TemporaryDirectory() as tmp, patch('training_capture.urlopen', return_value=response):
            with self.assertRaises(RuntimeError):
                collect('pill', output=Path(tmp))
            self.assertEqual(list(Path(tmp).rglob('*.jpg')), [])


if __name__ == '__main__':
    unittest.main()
