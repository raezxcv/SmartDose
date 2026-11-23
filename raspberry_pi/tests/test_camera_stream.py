import http.client
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import camera_stream as camera

JPEG = b'\xff\xd8camera-frame\xff\xd9'


class ConfigTests(unittest.TestCase):
    def test_default_matches_dispenser_and_project(self):
        with patch.dict(os.environ, {}, clear=True):
            config = camera.Config.from_env()
        self.assertEqual(config.device_id, 'SD-0124')
        self.assertEqual(config.project_id, 'smart-pill-dispenser-baa02')
        self.assertTrue(Path(config.credentials).is_absolute())

    def test_invalid_configuration_rejected(self):
        for name, value in [('SMARTDOSE_CAMERA_FPS', '0'),
                            ('SMARTDOSE_DEVICE_ID', '../other'),
                            ('SMARTDOSE_PUBLIC_URL', 'https://user:pass@host'),
                            ('SMARTDOSE_PUBLIC_URL', 'https://host/stream?token=x')]:
            with self.subTest(name=name, value=value), patch.dict(os.environ, {name: value}, clear=True):
                with self.assertRaises(ValueError):
                    camera.Config.from_env()

    def test_foreign_project_key_rejected_before_sdk_access(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'key.json'
            path.write_text(json.dumps({'project_id': 'other-project'}))
            with self.assertRaisesRegex(RuntimeError, 'another Firebase project'):
                camera.firebase_publisher(camera.Config(credentials=str(path)))


class RuntimeTests(unittest.TestCase):
    def test_runtime_ignores_old_sleep_request_and_starts_camera(self):
        # The Pi has its own process and camera; substitute only its IO while
        # exercising the real publisher against a stale Firebase sleep request.
        writes = []
        device = {'patientUid': 'p', 'standbyRequested': True,
                  'standbyRequestId': 'old', 'standbyEspCapable': True}
        def commit(callback):
            update = callback(device, {'patientUid': 'p'})
            writes.append(update)
            return update
        publisher = camera.CameraPublisher('SD-0124', commit, 'server-time', 'session')
        stop = MagicMock()
        stop.is_set.return_value = True
        fake_cv2 = MagicMock()
        with patch.dict(sys.modules, {'cv2': fake_cv2, 'ultralytics': None,
                                    'retention': MagicMock(), 'evidence_capture': MagicMock()}), \
             patch.object(camera.signal, 'signal'), \
             patch.object(camera.threading, 'Event', return_value=stop), \
             patch.object(camera.threading, 'Thread') as thread, \
             patch.object(camera, 'firebase_publisher', return_value=publisher), \
             patch.object(camera, 'make_server'), \
             patch.object(camera, 'Tunnel'), \
             patch.object(camera, 'create_detector', return_value=(None, None)):
            thread.return_value.is_alive.return_value = False
            camera.run(camera.Config())
        self.assertTrue(writes)
        self.assertFalse(any(key.startswith('standby') for key in writes[0]))
        camera_thread = thread.call_args_list[0].kwargs
        self.assertIsNone(camera_thread['kwargs'].get('standby'))
        self.assertIsNotNone(camera_thread['kwargs']['gate'])


class BufferTests(unittest.TestCase):
    def test_wait_needs_new_frame_not_the_same_frame_in_a_busy_loop(self):
        frames = camera.FrameBuffer()
        frames.write(JPEG)
        sequence, image = frames.wait()
        self.assertEqual(image, JPEG)
        self.assertIsNone(frames.wait(sequence, timeout=.02))
        frames.write(JPEG + b'next')
        self.assertEqual(frames.wait(sequence)[0], sequence + 1)

    def test_stale_frames_are_not_healthy_or_returned_as_new(self):
        now = [1]
        frames = camera.FrameBuffer(clock=lambda: now[0])
        self.assertFalse(frames.fresh())
        frames.write(JPEG)
        self.assertTrue(frames.fresh())
        now[0] += camera.FRESH_SECONDS
        self.assertFalse(frames.fresh())
        self.assertIsNone(frames.wait(timeout=0))

    def test_shutdown_wakes_waiters_and_stops_writes(self):
        frames = camera.FrameBuffer()
        results = []
        waiter = threading.Thread(target=lambda: results.append(frames.wait(timeout=30)))
        waiter.start()
        frames.close()
        waiter.join(timeout=1)
        self.assertFalse(waiter.is_alive())
        self.assertEqual(results, [None])
        frames.write(JPEG)
        self.assertEqual(frames.sequence, 0)


class CaptureTests(unittest.TestCase):
    def test_detection_is_asynchronous_and_overlay_reaches_stream(self):
        stop = threading.Event()
        frames = camera.FrameBuffer()
        cv2 = MagicMock()
        capture = cv2.VideoCapture.return_value
        capture.isOpened.return_value = True
        raw = MagicMock()
        raw.copy.return_value = 'overlay-copy'
        capture.read.return_value = (True, raw)
        detector, worker = MagicMock(), MagicMock()
        detector.draw.return_value = 'annotated'
        jpeg = MagicMock()
        jpeg.tobytes.return_value = JPEG
        def encode(*args):
            stop.set()
            return True, jpeg
        cv2.imencode.side_effect = encode
        camera.camera_loop(camera.Config(), frames, stop, cv2, detector, worker)
        worker.submit.assert_called_once_with(raw)
        detector.draw.assert_called_once_with('overlay-copy')
        self.assertEqual(cv2.imencode.call_args.args[1], 'annotated')
        self.assertEqual(frames.wait(timeout=0)[1], JPEG)

    def test_detection_failure_does_not_stop_camera(self):
        stop = threading.Event()
        frames = camera.FrameBuffer()
        cv2 = MagicMock()
        capture = cv2.VideoCapture.return_value
        capture.isOpened.return_value = True
        capture.read.return_value = (True, 'raw')
        detector, worker = MagicMock(), MagicMock()
        worker.submit.side_effect = RuntimeError('inference unavailable')
        jpeg = MagicMock()
        jpeg.tobytes.return_value = JPEG
        def encode(*args):
            stop.set()
            return True, jpeg
        cv2.imencode.side_effect = encode
        camera.camera_loop(camera.Config(), frames, stop, cv2, detector, worker)
        self.assertEqual(cv2.imencode.call_args.args[1], 'raw')
        self.assertEqual(frames.wait(timeout=0)[1], JPEG)

    def test_camera_recovers_after_constructor_failure(self):
        stop = threading.Event()
        frames = camera.FrameBuffer()
        cv2 = MagicMock()
        capture = MagicMock()
        capture.isOpened.return_value = True
        capture.read.return_value = (True, 'raw-image')
        cv2.VideoCapture.side_effect = [OSError('USB unavailable'), capture]
        jpeg = MagicMock()
        jpeg.tobytes.return_value = JPEG
        def encode(*args):
            stop.set()
            return True, jpeg
        cv2.imencode.side_effect = encode
        with patch.object(stop, 'wait', return_value=False):
            camera.camera_loop(camera.Config(), frames, stop, cv2)
        self.assertEqual(cv2.VideoCapture.call_count, 2)
        capture.release.assert_called_once()
        self.assertEqual(frames.wait(timeout=0)[1], JPEG)

    def test_failed_read_releases_and_reopens_camera(self):
        stop = threading.Event()
        frames = camera.FrameBuffer()
        cv2 = MagicMock()
        first, second = MagicMock(), MagicMock()
        first.read.return_value = (False, None)
        second.read.return_value = (True, 'image')
        cv2.VideoCapture.side_effect = [first, second]
        jpeg = MagicMock()
        jpeg.tobytes.return_value = JPEG
        def encode(*args):
            stop.set()
            return True, jpeg
        cv2.imencode.side_effect = encode
        with patch.object(stop, 'wait', return_value=False):
            camera.camera_loop(camera.Config(), frames, stop, cv2)
        first.release.assert_called_once()
        second.release.assert_called_once()
        self.assertTrue(frames.fresh())


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.now = [1]
        self.frames = camera.FrameBuffer(clock=lambda: self.now[0])
        self.frames.write(JPEG)
        self.authorized = [True]
        self.server = camera.make_server(self.frames, 'test-token', 0, '127.0.0.1',
                                         is_authorized=lambda: self.authorized[0])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.connections = []

    def tearDown(self):
        self.frames.close()
        for client in self.connections:
            client.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=1)

    def get(self, route):
        client = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=2)
        self.connections.append(client)
        client.request('GET', route)
        return client.getresponse()

    def read_frame(self, response):
        self.assertEqual(response.readline(), b'--frame\r\n')
        headers = {}
        while (line := response.readline()) != b'\r\n':
            key, value = line.decode().split(':', 1)
            headers[key.lower()] = value.strip()
        body = response.read(int(headers['content-length']))
        self.assertEqual(response.read(2), b'\r\n')
        return body

    def test_video_and_snapshots_require_token(self):
        for path in ['/stream', '/snapshot?token=wrong', '/snapshot?token=%C3%A9', '/detections', '/detections?token=wrong']:
            response = self.get(path)
            self.assertEqual(response.status, 403)
            self.assertNotIn(JPEG, response.read())

    def test_person_photo_requires_token_and_current_binding(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=1)
        self.server = camera.make_server(self.frames, 'test-token', 0, '127.0.0.1',
                                         is_authorized=lambda: self.authorized[0],
                                         photo_lookup=lambda key: JPEG if key == 'a' * 64 else None)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        path = '/photos/' + 'a' * 64 + '.jpg'
        self.assertEqual(self.get(path).status, 403)
        response = self.get(path + '?token=test-token')
        self.assertEqual(response.status, 200)
        self.assertEqual(response.read(), JPEG)
        self.authorized[0] = False
        self.assertEqual(self.get(path + '?token=test-token').status, 503)

    def test_snapshot_and_health(self):
        photo = self.get('/snapshot?token=test-token')
        self.assertEqual(photo.status, 200)
        self.assertEqual(photo.getheader('Content-Type'), 'image/jpeg')
        self.assertEqual(photo.read(), JPEG)
        health = self.get('/health')
        self.assertEqual(health.status, 200)
        self.assertEqual(json.loads(health.read()), {'cameraOnline': True})

    def test_two_live_viewers_do_not_block_health_or_snapshot(self):
        first = self.get('/stream?token=test-token')
        second = self.get('/stream?token=test-token')
        self.assertEqual((first.status, second.status), (200, 200))
        self.assertEqual(self.read_frame(first), JPEG)
        self.assertEqual(self.read_frame(second), JPEG)
        self.assertEqual(self.get('/health').status, 200)
        self.assertEqual(self.get('/snapshot?token=test-token').read(), JPEG)
        new = b'\xff\xd8new-frame\xff\xd9'
        self.frames.write(new)
        self.assertEqual(self.read_frame(first), new)
        self.assertEqual(self.read_frame(second), new)

    def test_stalled_camera_has_no_successful_snapshot(self):
        self.now[0] += camera.FRESH_SECONDS + 1
        self.assertEqual(self.get('/health').status, 503)
        response = self.get('/snapshot?token=test-token')
        self.assertEqual(response.status, 503)
        self.assertNotIn(JPEG, response.read())

    def test_blueprint_stream_alias_keeps_token_check(self):
        response = self.get('/stream.mjpg?token=test-token')
        self.assertEqual(response.status, 200)
        self.assertEqual(self.read_frame(response), JPEG)

    def test_expired_binding_stops_existing_stream_and_new_snapshots(self):
        response = self.get('/stream?token=test-token')
        self.assertEqual(self.read_frame(response), JPEG)
        self.authorized[0] = False
        self.frames.write(JPEG + b'next')
        self.assertEqual(response.read(), b'')
        self.assertEqual(self.get('/snapshot?token=test-token').status, 503)
        self.assertEqual(self.get('/health').status, 503)


class PublisherTests(unittest.TestCase):
    def setUp(self):
        self.device = {'patientUid': 'patient-a', 'isOnline': True,
                       'lastHeartbeat': 'esp32-heartbeat', 'status': 'ready'}
        self.access = {'patientUid': 'patient-a'}

    def commit(self, callback):
        fields = callback(dict(self.device), dict(self.access))
        self.device.update(fields)
        return fields

    def publisher(self, session='one'):
        return camera.CameraPublisher('SD-0124', self.commit, 'server-time', session)

    def test_only_camera_fields_written_and_token_on_both_routes(self):
        original = dict(self.device)
        self.publisher().publish('https://pi.invalid', 'private', True)
        for name, value in original.items():
            self.assertEqual(self.device[name], value)
        self.assertTrue(self.device['cameraOnline'])
        self.assertEqual(self.device['cameraDeviceId'], 'SD-0124')
        self.assertEqual(self.device['cameraStreamUrl'], 'https://pi.invalid/stream?token=private')
        self.assertEqual(self.device['cameraSnapshotUrl'], 'https://pi.invalid/snapshot?token=private')
        self.assertTrue(all(name.startswith('camera') for name in self.device.keys() - original.keys()))

    def test_unassigned_or_mismatched_owner_cannot_publish(self):
        for access in [{}, {'patientUid': 'patient-b'}]:
            self.access = access
            with self.assertRaises(camera.BindingChanged):
                self.publisher().publish('https://pi.invalid', 'token', True)
        self.assertNotIn('cameraStreamUrl', self.device)

    def test_old_shutdown_cannot_clear_new_session(self):
        first, second = self.publisher(), self.publisher('two')
        first.publish('https://old.invalid', 'one', True)
        second.publish('https://new.invalid', 'two', True)
        with self.assertRaises(camera.BindingChanged):
            first.publish('', 'one', False, closing=True)
        self.assertEqual(self.device['cameraSessionId'], 'two')
        self.assertTrue(self.device['cameraOnline'])

    def test_patient_transfer_stops_old_publication(self):
        publisher = self.publisher()
        publisher.publish('https://pi.invalid', 'token', True)
        self.device['patientUid'] = self.access['patientUid'] = 'patient-b'
        with self.assertRaises(camera.BindingChanged):
            publisher.publish('https://pi.invalid', 'token', True)
        self.assertEqual(self.device['cameraPatientUid'], 'patient-a')

    def test_missing_route_or_stale_camera_never_online(self):
        publisher = self.publisher()
        publisher.publish('', 'token', True)
        self.assertFalse(self.device['cameraOnline'])
        publisher.publish('https://pi.invalid', 'token', False)
        self.assertFalse(self.device['cameraOnline'])
        publisher.publish('', 'token', False, closing=True)
        self.assertIsNone(self.device['cameraStreamUrl'])


class FakeProcess:
    def __init__(self, output=''):
        self.stdout = io.StringIO(output)
        self.returncode = None
        self.terminated = False
    def poll(self):
        return self.returncode
    def terminate(self):
        self.terminated = True
        self.returncode = 0
    def wait(self, timeout=None):
        return self.returncode


class TunnelTests(unittest.TestCase):
    def test_silent_process_times_out_and_is_terminated(self):
        process = FakeProcess()
        tunnel = camera.Tunnel(8080, process_factory=lambda *a, **kw: process)
        start = time.monotonic()
        with self.assertRaises(RuntimeError):
            tunnel.start(threading.Event(), timeout=.04)
        self.assertLess(time.monotonic() - start, 1)
        self.assertTrue(process.terminated)
        self.assertFalse(tunnel.alive())

    def test_dead_tunnel_restarts_with_new_url_and_cleans_up(self):
        first = FakeProcess('url https://first.trycloudflare.com hello\n')
        second = FakeProcess('https://second.trycloudflare.com\n')
        processes = iter([first, second])
        tunnel = camera.Tunnel(8080, process_factory=lambda *a, **kw: next(processes))
        self.assertEqual(tunnel.start(threading.Event()), 'https://first.trycloudflare.com')
        first.returncode = 1
        self.assertFalse(tunnel.alive())
        self.assertEqual(tunnel.start(threading.Event()), 'https://second.trycloudflare.com')
        tunnel.close()
        self.assertTrue(second.terminated)
        self.assertEqual(tunnel.url, '')


class StartupTests(unittest.TestCase):
    def test_busy_port_does_not_replace_active_firestore_session(self):
        publisher = MagicMock()
        with patch.dict(sys.modules, {'cv2': MagicMock()}), \
                patch.object(camera.signal, 'signal'), \
                patch.object(camera, 'firebase_publisher', return_value=publisher), \
                patch.object(camera, 'make_server', side_effect=OSError('port in use')):
            with self.assertRaises(OSError):
                camera.run(camera.Config())
        publisher.publish.assert_not_called()

    def test_unassigned_device_releases_listening_socket_without_claiming(self):
        publisher = MagicMock(claimed=False)
        publisher.publish.side_effect = camera.BindingChanged('unassigned', retryable=True)
        frames = camera.FrameBuffer()
        server = camera.make_server(frames, 'token', 0, '127.0.0.1')
        with patch.dict(sys.modules, {'cv2': MagicMock()}), \
                patch.object(camera.signal, 'signal'), \
                patch.object(camera, 'firebase_publisher', return_value=publisher), \
                patch.object(camera, 'make_server', return_value=server):
            with self.assertRaises(camera.BindingChanged):
                camera.run(camera.Config())
        self.assertEqual(server.fileno(), -1)
        publisher.publish.assert_called_once()


@unittest.skipUnless(os.getenv('FIRESTORE_EMULATOR_HOST'), 'Local Firestore emulator only')
class FirestoreIntegrationTests(unittest.TestCase):
    def setUp(self):
        from google.auth.credentials import AnonymousCredentials
        from google.cloud import firestore
        self.firestore = firestore
        self.db = firestore.Client(project='demo-smartdose-rules', credentials=AnonymousCredentials())
        self.config = camera.Config(device_id='CAMERA-TEST-DEVICE')
        self.device = self.db.collection('devices').document(self.config.device_id)
        self.access = self.db.collection('hardwareAccess').document(self.config.device_id)
        self.device.set({'patientUid': 'camera-test-patient', 'isOnline': True,
                         'lastHeartbeat': 'esp-untouched'})
        self.access.set({'patientUid': 'camera-test-patient'})

    def tearDown(self):
        self.device.delete()
        self.access.delete()
        self.db.close()

    def publisher(self):
        return camera.publisher_for_database(self.config, self.db, self.firestore)

    def test_real_sdk_transaction_resolves_server_timestamp_and_preserves_esp(self):
        publisher = self.publisher()
        publisher.publish('https://camera.invalid', 'test', True)
        result = self.device.get().to_dict()
        self.assertEqual(result['lastHeartbeat'], 'esp-untouched')
        self.assertTrue(result['cameraOnline'])
        self.assertIsNotNone(result['cameraLastSeen'].tzinfo)
        self.assertEqual(result['cameraPatientUid'], 'camera-test-patient')

    def test_real_transaction_rejects_new_owner_and_old_session_cleanup(self):
        first, second = self.publisher(), self.publisher()
        first.publish('https://one.invalid', 'one', True)
        second.publish('https://two.invalid', 'two', True)
        with self.assertRaises(camera.BindingChanged):
            first.publish('', 'one', False, closing=True)
        self.assertEqual(self.device.get().to_dict()['cameraSessionId'], second.session)
        self.access.update({'patientUid': 'other'})
        with self.assertRaises(camera.BindingChanged):
            second.publish('https://two.invalid', 'two', True)


if __name__ == '__main__':
    unittest.main(verbosity=2)
