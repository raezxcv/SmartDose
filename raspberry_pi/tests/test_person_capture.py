from datetime import datetime, timezone
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from person_capture import DetectionBuffer, PersonWorker, photo_id, read_photo, select_event, start_events


class PersonCaptureTests(unittest.TestCase):
    def setUp(self):
        self.frames = DetectionBuffer()
        self.frames.add(1000, b'person', True)
        self.event = {'patientUid': 'p1', 'deviceId': 'SD-0124', 'eventTimeKnown': True,
                      'timestamp': datetime.fromtimestamp(1000, timezone.utc), 'status': 'dispensed'}

    def test_only_matching_person_at_event_is_selected(self):
        job = select_event('event1', self.event, 'p1', 'SD-0124', self.frames, 1002)
        self.assertEqual(job.jpeg, b'person')
        self.assertEqual(job.captured_at, 1000)

    def test_unknown_old_and_foreign_events_do_not_get_new_photos(self):
        for updates in ({'patientUid': 'p2'}, {'deviceId': 'other'}, {'eventTimeKnown': False},
                        {'timestamp': None}, {'status': 'refilled'}):
            with self.subTest(updates=updates):
                self.assertIsNone(select_event('event1', dict(self.event, **updates), 'p1', 'SD-0124', self.frames, 1002))
        self.assertIsNone(select_event('event1', self.event, 'p1', 'SD-0124', self.frames, 1100))

    def test_detection_outside_window_or_nonperson_never_selected(self):
        empty = DetectionBuffer()
        empty.add(1000, b'empty', False)
        empty.add(1020, b'late', True)
        self.assertIsNone(select_event('event1', self.event, 'p1', 'SD-0124', empty, 1001))

    def test_buffer_is_bounded_and_old_results_expire(self):
        for i in range(200):
            self.frames.add(1001 + i, b'x' * 100000, True)
        self.assertLessEqual(self.frames.bytes, 8 * 1024 * 1024)
        self.assertIsNone(self.frames.nearest(1000, 10))

    def test_photo_id_is_deterministic_and_safe_for_a_file_name(self):
        self.assertEqual(photo_id('event.1'), photo_id('event.1'))
        self.assertNotEqual(photo_id('event.1'), photo_id('event.2'))
        self.assertRegex(photo_id('event.1'), r'^[a-f0-9]{64}$')

    def test_local_photo_lookup_is_scoped_and_rejects_bad_names(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / 'p1' / 'SD-0124'
            folder.mkdir(parents=True)
            (folder / (photo_id('event1') + '.jpg')).write_bytes(b'picture')
            self.assertEqual(read_photo(root, 'p1', 'SD-0124', photo_id('event1')), b'picture')
            self.assertIsNone(read_photo(root, 'p2', 'SD-0124', photo_id('event1')))
            self.assertIsNone(read_photo(root, 'p1', 'SD-0124', '../event1'))

    def test_person_worker_keeps_captured_frame_and_does_not_claim_identity(self):
        model, cv2, image = MagicMock(), MagicMock(), MagicMock()
        result = MagicMock()
        result.boxes = [object()]
        model.predict.return_value = [result]
        encoded = MagicMock()
        encoded.tobytes.return_value = b'person-image'
        cv2.imencode.return_value = (True, encoded)
        done = threading.Event()
        original_add = self.frames.add
        def add(*args):
            original_add(*args)
            done.set()
        self.frames.add = add
        worker = PersonWorker(model, cv2, self.frames)
        try:
            worker.submit(image, 1001)
            self.assertTrue(done.wait(3))
            self.assertEqual(self.frames.nearest(1001, .1), (1001, b'person-image'))
            self.assertEqual(model.predict.call_args.kwargs['classes'], [0])
        finally:
            worker.close()


@unittest.skipUnless(os.getenv('FIRESTORE_EMULATOR_HOST'), 'Local Firestore emulator only')
class PersonFirestoreTests(unittest.TestCase):
    def test_recent_person_event_creates_caregiver_alert_once(self):
        from google.auth.credentials import AnonymousCredentials
        from google.cloud import firestore
        import camera_stream as camera
        from firebase_admin import messaging
        db = firestore.Client(project='demo-smartdose-rules', credentials=AnonymousCredentials())
        device, patient, caregiver = 'PERSON-DEVICE', 'person-patient', 'person-caregiver'
        doc_id = 'person-event-test'
        refs = [db.collection('devices').document(device), db.collection('hardwareAccess').document(device),
                db.collection('patientHardwareAccess').document(patient), db.collection('dispensingLogs').document(doc_id),
                db.collection('notifications').document(caregiver).collection('items').document('person_' + photo_id(doc_id)),
                db.collection('pushTokens').document(caregiver).collection('items').document('test-installation')]
        now = time.time() - 12
        refs[0].set({'patientUid': patient})
        refs[1].set({'patientUid': patient})
        refs[2].set({'deviceId': device, 'caregiverUids': [caregiver]})
        refs[5].set({'token': 'simulated-token'})
        config = camera.Config(device_id=device)
        publisher = camera.publisher_for_database(config, db, firestore)
        publisher.publish('https://test.invalid', 'token', True)
        buffer = DetectionBuffer()
        buffer.add(now, b'event-frame', True)
        refs[3].set({'patientUid': patient, 'deviceId': device, 'status': 'dispensed',
                     'eventTimeKnown': True, 'timestamp': datetime.fromtimestamp(now, timezone.utc),
                     'createdAt': firestore.SERVER_TIMESTAMP})
        with tempfile.TemporaryDirectory() as root, patch.object(messaging, 'send') as send:
            events = start_events(config, publisher, buffer, root)
            try:
                end = time.monotonic() + 15
                while time.monotonic() < end and not refs[4].get().exists:
                    time.sleep(.2)
                notice = refs[4].get().to_dict()
                self.assertEqual(notice['title'], 'Person detected')
                self.assertEqual(notice['patientUid'], patient)
                self.assertEqual(read_photo(root, patient, device, notice['photoId']), b'event-frame')
                end = time.monotonic() + 5
                while time.monotonic() < end and not send.called:
                    time.sleep(.1)
                self.assertEqual(send.call_args.args[0].data['recipientUid'], caregiver)
                self.assertEqual(send.call_args.args[0].data['patientUid'], patient)
            finally:
                events.close()
                for ref in reversed(refs):
                    ref.delete()
                db.close()


if __name__ == '__main__':
    unittest.main()
