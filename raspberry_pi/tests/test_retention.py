from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch
import os
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import retention


class RetentionTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.now = datetime(2026, 10, 28, tzinfo=timezone.utc)
        self.publisher = SimpleNamespace(patient_uid='patient-a', session='session')
        self.worker = retention.Retention(SimpleNamespace(device_id='SD-0124'), self.publisher,
                                          lambda _: None, self.root / 'state.json', self.root / 'photos')

    def test_metric_rejects_stale_invalid_and_future_samples(self):
        def body(time, value='123'):
            return {'timeSeries': [{'points': [{'interval': {'endTime': time.isoformat()}, 'value': {'int64Value': value}}]}]}
        self.assertEqual(retention.parse_storage_metric(body(self.now - timedelta(minutes=4)), self.now)[1], 123)
        self.assertIsNone(retention.parse_storage_metric(body(self.now - timedelta(minutes=11)), self.now))
        self.assertIsNone(retention.parse_storage_metric(body(self.now + timedelta(minutes=2)), self.now))
        self.assertIsNone(retention.parse_storage_metric(body(self.now, 'bad'), self.now))

    def test_only_new_measurement_after_attempt_can_delete_next_record_even_after_restart(self):
        sample = self.now - timedelta(minutes=4)
        self.worker.metric = lambda _: (sample, retention.LIMIT)
        with patch.object(self.worker, 'delete_oldest_history', return_value=True) as delete:
            self.worker.cycle(self.now)
            self.worker.cycle(self.now + timedelta(minutes=5))
            self.assertEqual(delete.call_count, 1)
        newer = self.now + timedelta(seconds=1)
        self.worker.metric = lambda _: (newer, retention.LIMIT)
        with patch.object(self.worker, 'delete_oldest_history', return_value=True) as delete:
            self.worker.cycle(self.now + timedelta(minutes=6))
            self.assertEqual(delete.call_count, 1)

    def test_below_threshold_or_missing_metric_never_deletes_history(self):
        for reading in (None, (self.now, int(retention.LIMIT * .94))):
            self.worker.metric = lambda _, value=reading: value
            with patch.object(self.worker, 'delete_oldest_history') as delete:
                self.worker.cycle(self.now)
                delete.assert_not_called()

    def test_only_old_owned_managed_photos_are_selected(self):
        folder = self.root / 'photos/patient-a/SD-0124'
        folder.mkdir(parents=True)
        old, recent, unrelated = folder / 'old.jpg', folder / 'recent.jpg', folder / 'keep.txt'
        for path in (old, recent, unrelated):
            path.write_bytes(b'test')
        old_time = self.now.timestamp() - 200000
        os.utime(old, (old_time, old_time))
        os.utime(unrelated, (old_time - 100, old_time - 100))
        self.assertEqual(retention.oldest_managed_photo(self.root / 'photos', 'patient-a', 'SD-0124', self.now.timestamp()), old)
        self.assertIsNone(retention.oldest_managed_photo(self.root / 'photos', '../patient-a', 'SD-0124', self.now.timestamp()))


@skipUnless(os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith('127.0.0.1:'), 'Firestore emulator only')
class RetentionFirestoreTests(TestCase):
    def test_deletes_oldest_owned_record_only_and_stops_after_binding_changes(self):
        from google.auth.credentials import AnonymousCredentials
        from google.cloud import firestore
        db = firestore.Client(project='demo-smartdose-rules', credentials=AnonymousCredentials())
        now = datetime.now(timezone.utc)
        device = db.collection('devices').document('SD-RETENTION')
        access = db.collection('hardwareAccess').document('SD-RETENTION')
        docs = [db.collection('dispensingLogs').document(x) for x in ('retention-old', 'retention-new', 'retention-other')]
        device.set({'patientUid': 'retention-patient', 'cameraSessionId': 'session'})
        access.set({'patientUid': 'retention-patient'})
        for doc, patient, age in zip(docs, ('retention-patient', 'retention-patient', 'another-patient'), (10, 2, 20)):
            doc.set({'patientUid': patient, 'deviceId': 'SD-RETENTION', 'timestamp': now - timedelta(days=age)})
        try:
            with TemporaryDirectory() as folder:
                publisher = SimpleNamespace(database=db, patient_uid='retention-patient', session='session')
                worker = retention.Retention(SimpleNamespace(device_id='SD-RETENTION'), publisher, None,
                                             Path(folder) / 'state', Path(folder) / 'photos')
                photo = worker.photo_root / 'retention-patient/SD-RETENTION/old.jpg'
                photo.parent.mkdir(parents=True)
                photo.write_bytes(b'old photo')
                old_time = (now - timedelta(days=4)).timestamp()
                os.utime(photo, (old_time, old_time))
                self.assertTrue(worker.delete_oldest_photo(now))
                self.assertFalse(photo.exists())
                self.assertTrue(worker.delete_oldest_history(now))
                self.assertFalse(docs[0].get().exists)
                self.assertTrue(docs[1].get().exists)
                self.assertTrue(docs[2].get().exists)
                docs[1].update({'capturedPhotoPath': 'dispense_captures/retention-patient/SD-RETENTION/retention-new.jpg'})
                self.assertFalse(worker.delete_oldest_history(now))
                self.assertTrue(docs[1].get().exists)
                docs[1].update({'capturedPhotoPath': firestore.DELETE_FIELD})
                access.set({'patientUid': 'another-patient'})
                with self.assertRaises(RuntimeError):
                    worker.delete_oldest_history(now)
                self.assertTrue(docs[1].get().exists)
        finally:
            for doc in docs:
                doc.delete()
            device.delete()
            access.delete()
            db.close()
