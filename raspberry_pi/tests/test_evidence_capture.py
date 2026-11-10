from datetime import datetime, timezone
import os
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import camera_stream as camera
import evidence_capture as evidence


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.now = 1800000000.0
        self.wall = [self.now]
        self.frames = camera.FrameBuffer(wall_clock=lambda: self.wall[0])
        self.frames.write(b'event-jpeg')
        self.data = {'deviceId': 'SD-0124', 'patientUid': 'patient-a', 'status': 'dispensed',
                     'eventTimeKnown': True, 'timestamp': datetime.fromtimestamp(self.now, timezone.utc)}

    def job(self, data=None, now=None):
        return evidence.capture_job('event-1', data or self.data, 'patient-a', 'SD-0124',
                                    self.frames, self.now if now is None else now)

    def test_original_event_frame_is_selected_instead_of_latest_video_frame(self):
        self.wall[0] += 10
        self.frames.write(b'later-jpeg')
        job = self.job(now=self.now + 10)
        self.assertEqual(job.jpeg, b'event-jpeg')
        self.assertEqual(job.captured_at, self.now)
        self.assertEqual(evidence.object_path(job), 'dispense_captures/patient-a/SD-0124/event-1.jpg')

    def test_old_offline_event_never_gets_a_new_photo(self):
        self.assertIsNone(self.job(now=self.now + 7200))
        data = dict(self.data, timestamp=datetime.fromtimestamp(self.now - 10, timezone.utc))
        self.assertIsNone(self.job(data))

    def test_unknown_clock_future_event_or_different_patient_is_rejected(self):
        for field, value in [('patientUid', 'other'), ('deviceId', 'other'),
                             ('eventTimeKnown', False), ('timestamp', None),
                             ('timestamp', datetime.fromtimestamp(self.now + 10, timezone.utc)),
                             ('captureState', 'ready')]:
            with self.subTest(field=field):
                self.assertIsNone(self.job(dict(self.data, **{field: value})))

    def test_history_is_bounded_by_time_and_memory(self):
        for second in range(65):
            self.wall[0] = self.now + second
            self.frames.write(bytes(300000))
        self.assertLessEqual(self.frames.history_bytes, 16 * 1024 * 1024)
        self.assertLessEqual(len(self.frames.history), 61)
        self.assertIsNone(self.frames.sample_at(self.now))
        self.frames.close()
        self.assertIsNone(self.frames.sample_at(self.wall[0]))

    def test_upload_retries_keep_original_frame_and_duplicate_callbacks_do_not_requeue(self):
        calls = []
        finished = threading.Event()
        def save(job, jpeg):
            calls.append((job.captured_at, jpeg))
            if len(calls) < 3:
                raise OSError('Simulated temporary upload failure')
            finished.set()
        worker = evidence.CaptureWorker(save, annotate=lambda job: job.jpeg + b'-stamped')
        with patch.object(worker.stop_event, 'wait', return_value=False):
            worker.start()
            self.assertTrue(worker.submit(self.job()))
            self.assertFalse(worker.submit(self.job()))
            self.assertTrue(finished.wait(timeout=2))
            worker.close()
        self.assertEqual(calls, [(self.now, b'event-jpeg-stamped')] * 3)

    def test_real_opencv_watermark_preserves_jpeg_and_dimensions(self):
        import cv2
        import numpy as np
        raw = np.zeros((240, 640, 3), dtype=np.uint8)
        ok, encoded = cv2.imencode('.jpg', raw)
        self.assertTrue(ok)
        job = evidence.CaptureJob('event-1', 'patient-a', 'SD-0124', self.now, self.now, encoded.tobytes())
        stamped = evidence.watermark(job)
        decoded = cv2.imdecode(np.frombuffer(stamped, dtype=np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(decoded.shape, raw.shape)
        self.assertGreater(int(np.sum(decoded)), 0)
        self.assertTrue(stamped.startswith(b'\xff\xd8'))


@unittest.skipUnless(os.getenv('FIRESTORE_EMULATOR_HOST') and os.getenv('FIREBASE_STORAGE_EMULATOR_HOST'),
                     'Local Firestore + Storage emulators only')
class EvidenceIntegrationTests(unittest.TestCase):
    def test_real_watch_uploads_private_event_frame_and_links_the_same_log(self):
        import cv2
        import numpy as np
        from google.auth.credentials import AnonymousCredentials
        from google.oauth2.credentials import Credentials
        from google.cloud import firestore, storage
        project = 'demo-smartdose-rules'
        self.assertTrue(os.environ['FIRESTORE_EMULATOR_HOST'].startswith('127.0.0.1:'))
        self.assertTrue(os.environ['FIREBASE_STORAGE_EMULATOR_HOST'].startswith('127.0.0.1:'))
        db = firestore.Client(project=project, credentials=AnonymousCredentials())
        config = camera.Config(device_id='SD-PI-EVIDENCE', storage_bucket=project + '.appspot.com')
        device = db.collection('devices').document(config.device_id)
        access = db.collection('hardwareAccess').document(config.device_id)
        log = db.collection('dispensingLogs').document('pi-event-evidence-test')
        device.set({'patientUid': 'pi-evidence-patient', 'lastHeartbeat': 'esp-preserved'})
        access.set({'patientUid': 'pi-evidence-patient'})
        publisher = camera.publisher_for_database(config, db, firestore)
        publisher.publish('https://camera.invalid', 'test-token', True)
        now = time.time()
        frames = camera.FrameBuffer(wall_clock=lambda: now)
        ok, jpeg = cv2.imencode('.jpg', np.zeros((240, 640, 3), dtype=np.uint8))
        self.assertTrue(ok)
        frames.write(jpeg.tobytes())
        bucket = None
        watcher = None
        path = f'dispense_captures/pi-evidence-patient/{config.device_id}/{log.id}.jpg'
        try:
            with patch.dict(os.environ, {'STORAGE_EMULATOR_HOST': 'http://' + os.environ['FIREBASE_STORAGE_EMULATOR_HOST']}):
                client = storage.Client(project=project, credentials=Credentials('owner'))
                bucket = client.bucket(config.storage_bucket)
                watcher = evidence.start_evidence(config, publisher, frames, bucket=bucket)
                log.set({'patientUid': 'pi-evidence-patient', 'deviceId': config.device_id,
                         'status': 'dispensed', 'irVerified': True, 'quantity': 1,
                         'eventTimeKnown': True, 'timestamp': datetime.fromtimestamp(now, timezone.utc),
                         'createdAt': firestore.SERVER_TIMESTAMP})
                deadline = time.monotonic() + 15
                data = {}
                while time.monotonic() < deadline:
                    data = log.get().to_dict()
                    if data.get('captureState') == 'ready':
                        break
                    time.sleep(.1)
                self.assertEqual(data.get('capturedPhotoPath'), path)
                self.assertEqual(data['status'], 'dispensed')
                self.assertEqual(data['quantity'], 1)
                self.assertNotIn('capturedPhotoUrl', data)
                self.assertLess(abs(data['photoEventOffsetSeconds']), 2)
                blob = bucket.blob(path)
                blob.reload()
                self.assertNotIn('firebaseStorageDownloadTokens', blob.metadata or {})
                self.assertEqual(blob.metadata['patientUid'], 'pi-evidence-patient')
                self.assertTrue(blob.download_as_bytes().startswith(b'\xff\xd8'))
                self.assertEqual(device.get().to_dict()['lastHeartbeat'], 'esp-preserved')
        finally:
            if watcher:
                watcher.close()
            frames.close()
            if bucket:
                with patch.dict(os.environ, {'STORAGE_EMULATOR_HOST': 'http://' + os.environ['FIREBASE_STORAGE_EMULATOR_HOST']}):
                    from google.api_core.exceptions import NotFound
                    try:
                        bucket.blob(path).delete()
                    except NotFound:
                        pass
            log.delete()
            device.delete()
            access.delete()
            db.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
