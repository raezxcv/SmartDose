import sys
import http.client
import json
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import camera_stream as camera
import camera_standby as standby
from person_capture import DetectionBuffer, select_event
from person_capture import PersonWorker
from evidence_capture import CaptureWorker, CaptureJob, capture_job
from datetime import datetime, timezone
from pill_detection import PillDetector


class StandbyControlTests(unittest.TestCase):
    def test_activity_pause_waits_for_existing_work_and_rejects_stale_work(self):
        gate = standby.ActivityGate()
        token = gate.token()
        started, release, finished = threading.Event(), threading.Event(), threading.Event()
        thread = threading.Thread(target=lambda: (gate.execute(token, lambda: (started.set(), release.wait(2))), finished.set()))
        thread.start()
        self.assertTrue(started.wait(1))
        self.assertFalse(gate.pause(.01))
        self.assertFalse(gate.execute(token, lambda: self.fail('paused work executed')))
        release.set()
        self.assertTrue(finished.wait(1))
        self.assertTrue(gate.pause(.1))
        gate.resume()
        self.assertFalse(gate.execute(token, lambda: self.fail('old work executed')))
        observed = []
        self.assertTrue(gate.execute(gate.token(), lambda: observed.append(True)))
        self.assertEqual(observed, [True])
        thread.join(1)

    def test_frame_waiter_is_released_when_standby_starts(self):
        frames = camera.FrameBuffer()
        result = []
        waiter = threading.Thread(target=lambda: result.append(frames.wait(timeout=2)))
        waiter.start()
        time.sleep(.02)
        frames.suspend()
        waiter.join(.5)
        self.assertFalse(waiter.is_alive())
        self.assertEqual(result, [None])

    def test_http_does_not_send_a_frame_fetched_before_sleep_after_wake(self):
        for route in ('/snapshot?token=token', '/stream?token=token'):
            with self.subTest(route=route):
                fetched, release = threading.Event(), threading.Event()
                class DelayedFrames(camera.FrameBuffer):
                    def wait(self, after=0, timeout=camera.FRESH_SECONDS):
                        frame = super().wait(after, timeout)
                        if frame is not None and not fetched.is_set():
                            fetched.set()
                            if not release.wait(2):
                                raise RuntimeError('test did not release frame')
                        return frame
                frames, gate = DelayedFrames(), standby.ActivityGate()
                frames.write(b'old-frame')
                server = camera.make_server(frames, 'token', 0, host='127.0.0.1', gate=gate)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                output, failures = [], []
                def get_response():
                    try:
                        connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=4)
                        connection.request('GET', route)
                        response = connection.getresponse()
                        if route.startswith('/stream') and response.status == 200:
                            boundary = response.readline()
                            data = boundary
                            if boundary:
                                length = None
                                while (line := response.readline()) != b'\r\n':
                                    data += line
                                    if line.lower().startswith(b'content-length:'):
                                        length = int(line.split(b':', 1)[1])
                                if length is None:
                                    raise RuntimeError('missing frame length')
                                data += response.read(length)
                        else:
                            data = response.read()
                        output.append((response.status, data))
                        connection.close()
                    except Exception as error:
                        failures.append(error)
                request = threading.Thread(target=get_response)
                request.start()
                try:
                    self.assertTrue(fetched.wait(1))
                    self.assertTrue(gate.pause(.2))
                    frames.suspend()
                    gate.resume()
                    frames.resume()
                    frames.write(b'new-frame')
                    release.set()
                    request.join(3)
                    self.assertFalse(request.is_alive())
                    self.assertEqual(failures, [])
                    self.assertEqual(len(output), 1)
                    self.assertNotIn(b'old-frame', output[0][1])
                    if route.startswith('/snapshot'):
                        self.assertEqual(output[0][0], 503)
                finally:
                    release.set()
                    frames.close()
                    request.join(3)
                    server.shutdown()
                    server.server_close()
                    thread.join(2)

    def test_http_never_reports_fresh_camera_or_detections_while_gate_paused(self):
        gate, frames = standby.ActivityGate(), camera.FrameBuffer()
        frames.write(b'old')
        server = camera.make_server(frames, 'token', 0, host='127.0.0.1',
                                    gate=gate, detection_status=lambda: {'count': 3})
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            self.assertTrue(gate.pause(.1))
            connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=2)
            connection.request('GET', '/health')
            response = connection.getresponse()
            self.assertEqual(response.status, 503)
            self.assertFalse(json.loads(response.read())['cameraOnline'])
            connection.close()
            connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=2)
            connection.request('GET', '/detections?token=token')
            response = connection.getresponse()
            self.assertEqual(json.loads(response.read())['status'], 'Camera standby')
            connection.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(2)

    def test_control_only_acknowledges_current_requested_transition(self):
        control = standby.StandbyControl()
        self.assertIsNone(control.acknowledgement())
        self.assertFalse(control.observe({'standbyRequested': True, 'standbyRequestId': ''}))
        self.assertTrue(control.observe({'standbyRequested': True, 'standbyRequestId': 'sleep-1'}))
        self.assertIsNone(control.acknowledgement())
        self.assertFalse(control.complete('old', True))
        self.assertTrue(control.complete('sleep-1', True))
        self.assertEqual(control.acknowledgement(), ('sleep-1', True))
        self.assertTrue(control.observe({'standbyRequested': False, 'standbyRequestId': 'wake-2'}))
        self.assertIsNone(control.acknowledgement())
        self.assertFalse(control.complete('sleep-1', True))
        self.assertTrue(control.complete('wake-2', False))
        self.assertEqual(control.acknowledgement(), ('wake-2', False))

    def test_sleep_lease_expires_without_fresh_esp_confirmation(self):
        clock = [10.0]
        control = standby.StandbyControl(clock=lambda: clock[0])
        control.observe({'standbyRequested': True, 'standbyRequestId': 'one'}, lease_seconds=2)
        self.assertTrue(control.complete('one', True))
        clock[0] = 12.1
        self.assertIsNone(control.request())
        self.assertIsNone(control.acknowledgement())
        self.assertFalse(control.complete('one', True))

    def test_pause_flushes_camera_frames_and_requires_new_frame_after_wake(self):
        frames = camera.FrameBuffer()
        frames.write(b'old')
        self.assertTrue(frames.fresh())
        frames.suspend()
        self.assertFalse(frames.fresh())
        self.assertIsNone(frames.sample_at(time.time(), 10))
        frames.write(b'must-not-be-recorded')
        self.assertIsNone(frames.wait(timeout=.01))
        frames.resume()
        self.assertFalse(frames.fresh())
        frames.write(b'new')
        self.assertEqual(frames.wait(timeout=.1)[1], b'new')

    def test_person_detection_buffer_is_cleared_on_standby(self):
        frames = DetectionBuffer()
        frames.add(10, b'old', True)
        frames.suspend()
        self.assertIsNone(frames.nearest(10, 10))
        frames.add(11, b'ignored', True)
        frames.resume()
        self.assertIsNone(frames.nearest(11, 10))
        frames.add(12, b'new', True)
        self.assertEqual(frames.nearest(12, 1), (12, b'new'))

    def test_camera_releases_before_sleep_ack_and_wake_needs_new_frame(self):
        control, gate = standby.StandbyControl(), standby.ActivityGate()
        frames, detections = camera.FrameBuffer(), DetectionBuffer()
        stop = threading.Event()
        can_capture = threading.Event()
        can_capture.set()
        cameras = []
        class Capture:
            def __init__(self):
                self.released = False
                cameras.append(self)
            def set(self, *_): pass
            def isOpened(self): return not self.released
            def read(self):
                time.sleep(.01)
                if not can_capture.is_set(): return False, None
                return True, MagicMock()
            def release(self): self.released = True
        cv2 = MagicMock()
        cv2.VideoCapture.side_effect = lambda *_: Capture()
        cv2.imencode.return_value = (True, MagicMock(tobytes=lambda: b'jpeg'))
        thread = threading.Thread(target=camera.camera_loop, args=(camera.Config(fps=60),
            frames, stop, cv2), kwargs={'standby': control, 'gate': gate, 'detections': detections})
        thread.start()
        try:
            deadline = time.monotonic() + 2
            while not frames.fresh() and time.monotonic() < deadline: time.sleep(.01)
            self.assertTrue(frames.fresh())
            self.assertTrue(control.observe({'standbyRequested': True, 'standbyRequestId': 'sleep'}))
            deadline = time.monotonic() + 2
            while control.acknowledgement() != ('sleep', True) and time.monotonic() < deadline: time.sleep(.01)
            self.assertEqual(control.acknowledgement(), ('sleep', True))
            self.assertTrue(cameras[0].released)
            self.assertFalse(frames.fresh())
            can_capture.clear()
            self.assertTrue(control.observe({'standbyRequested': False, 'standbyRequestId': 'wake'}))
            time.sleep(.1)
            self.assertIsNone(control.acknowledgement())
            can_capture.set()
            deadline = time.monotonic() + 4
            while control.acknowledgement() != ('wake', False) and time.monotonic() < deadline: time.sleep(.01)
            self.assertEqual(control.acknowledgement(), ('wake', False))
            self.assertTrue(frames.fresh())
        finally:
            stop.set()
            thread.join(3)
            self.assertFalse(thread.is_alive())

    def test_camera_does_not_ack_sleep_until_inflight_work_finishes(self):
        control, gate = standby.StandbyControl(), standby.ActivityGate()
        frames = camera.FrameBuffer()
        stop, started, release = threading.Event(), threading.Event(), threading.Event()
        work = threading.Thread(target=lambda: gate.execute(gate.token(), lambda: (started.set(), release.wait(2))))
        work.start()
        self.assertTrue(started.wait(1))
        control.observe({'standbyRequested': True, 'standbyRequestId': 'sleep'})
        thread = threading.Thread(target=camera.camera_loop, args=(camera.Config(), frames, stop, MagicMock()),
                                  kwargs={'standby': control, 'gate': gate})
        thread.start()
        try:
            time.sleep(.15)
            self.assertIsNone(control.acknowledgement())
            release.set()
            deadline = time.monotonic() + 2
            while control.acknowledgement() is None and time.monotonic() < deadline: time.sleep(.01)
            self.assertEqual(control.acknowledgement(), ('sleep', True))
        finally:
            release.set()
            stop.set()
            work.join(2)
            thread.join(2)
            self.assertFalse(thread.is_alive())

    def test_person_inference_is_quiesced_before_standby(self):
        gate = standby.ActivityGate()
        frames = DetectionBuffer()
        started, finish = threading.Event(), threading.Event()
        model, cv2, image = MagicMock(), MagicMock(), MagicMock()
        def predict(**_):
            started.set()
            finish.wait(2)
            return [MagicMock(boxes=[])]
        model.predict.side_effect = predict
        worker = PersonWorker(model, cv2, frames, gate=gate)
        try:
            worker.submit(image, time.time())
            self.assertTrue(started.wait(1))
            self.assertFalse(gate.pause(.01))
            finish.set()
            self.assertTrue(gate.pause(1))
            worker.submit(image, time.time())
            self.assertEqual(model.predict.call_count, 1)
        finally:
            finish.set()
            worker.close()

    def test_queued_evidence_does_not_upload_after_standby(self):
        gate = standby.ActivityGate()
        saved = []
        worker = CaptureWorker(lambda job, data: saved.append(job.log_id),
                               annotate=lambda job: job.jpeg, gate=gate)
        job = CaptureJob('log', 'patient', 'SD-0124', 1, 1, b'jpeg')
        self.assertTrue(worker.submit(job))
        self.assertTrue(gate.pause(.1))
        gate.resume()
        worker.start()
        try:
            time.sleep(.1)
            self.assertEqual(saved, [])
        finally:
            worker.close()

    def test_event_from_standby_cannot_use_new_frame_after_wake(self):
        clock = [100.0]
        gate = standby.ActivityGate(wall_clock=lambda: clock[0])
        gate.pause(.1)
        clock[0] = 102.0
        gate.resume()
        frames = camera.FrameBuffer(wall_clock=lambda: 102.1)
        frames.write(b'new')
        people = DetectionBuffer()
        people.add(102.1, b'new-person', True)
        event = {'patientUid': 'patient', 'deviceId': 'SD-0124',
                 'status': 'dispensed', 'eventTimeKnown': True,
                 'timestamp': datetime.fromtimestamp(101.5, timezone.utc)}
        self.assertIsNone(capture_job('event', event, 'patient', 'SD-0124', frames, 102.1, gate=gate))
        self.assertIsNone(select_event('event', event, 'patient', 'SD-0124', people, 102.1, gate=gate))

    def test_pill_detection_snapshot_is_reset_on_standby(self):
        detector = PillDetector('/missing', mode='off')
        detector._last_run = time.monotonic()
        detector._snapshot.update(count=1, detections=[{'box': [1, 2, 3, 4]}])
        detector.reset()
        snapshot = detector.snapshot()
        self.assertEqual(snapshot['count'], 0)
        self.assertEqual(snapshot['detections'], [])
        self.assertTrue(snapshot['stale'])


class StandbyPublisherTests(unittest.TestCase):
    def setUp(self):
        self.device = {'patientUid': 'patient', 'standbyRequested': True, 'standbyRequestId': 'one',
                       'standbyEspStateKnown': True, 'standbyEspActive': True,
                       'standbyEspRequestId': 'one', 'standbyEspCapable': True,
                       'firmwareVersion': 'v3.4.38',
                       'standbyEspLastSeen': datetime.now(timezone.utc),
                       'lastHeartbeat': datetime.now(timezone.utc)}
        self.access = {'patientUid': 'patient'}
        self.control = standby.StandbyControl()
        def commit(callback):
            result = callback(dict(self.device), dict(self.access))
            self.device.update(result)
            return result
        self.publisher = camera.CameraPublisher('SD-0124', commit, 'server-time', 'session', standby=self.control)

    def test_capability_heartbeat_without_premature_ack(self):
        self.publisher.publish('https://pi.invalid', 'token', True)
        self.assertTrue(self.device['standbyCameraCapable'])
        self.assertEqual(self.device['standbyCameraLastSeen'], 'server-time')
        self.assertIsNone(self.device.get('standbyCameraRequestId'))
        self.assertEqual(self.control.request(), ('one', True))
        self.control.complete('one', True)
        self.publisher.publish('https://pi.invalid', 'token', False)
        self.assertEqual(self.device['standbyCameraRequestId'], 'one')
        self.assertTrue(self.device['standbyCameraActive'])

    def test_changed_request_never_receives_old_ack(self):
        self.publisher.publish('https://pi.invalid', 'token', True)
        self.control.complete('one', True)
        self.device.update(standbyRequested=False, standbyRequestId='two')
        self.publisher.publish('https://pi.invalid', 'token', False)
        self.assertIsNone(self.device.get('standbyCameraRequestId'))
        self.assertEqual(self.control.request(), ('two', False))

    def test_binding_change_never_acknowledges_or_applies_request(self):
        self.publisher.publish('https://pi.invalid', 'token', True)
        self.control.complete('one', True)
        self.access['patientUid'] = 'different'
        self.device.update(standbyRequested=False, standbyRequestId='two')
        with self.assertRaises(camera.BindingChanged):
            self.publisher.publish('https://pi.invalid', 'token', False)
        self.assertEqual(self.control.request(), ('one', True))
        self.assertIsNone(self.device.get('standbyCameraRequestId'))

    def test_absent_request_is_not_assumed_to_be_an_ack(self):
        self.device.pop('standbyRequested')
        self.device.pop('standbyRequestId')
        self.publisher.publish('https://pi.invalid', 'token', True)
        self.assertTrue(self.device['standbyCameraCapable'])
        self.assertIsNone(self.device.get('standbyCameraRequestId'))
        self.assertIsNone(self.control.request())

    def test_restart_clears_stale_ack_for_same_request_until_camera_reconfirms(self):
        self.device.update(standbyCameraActive=True, standbyCameraRequestId='one')
        self.publisher.publish('https://pi.invalid', 'token', True)
        self.assertIsNone(self.device.get('standbyCameraRequestId'))
        self.assertIsNone(self.device.get('standbyCameraActive'))

    def test_sleep_waits_for_fresh_matching_esp_standby_ack(self):
        from datetime import timedelta
        invalid = [
            {'standbyEspStateKnown': False},
            {'standbyEspActive': False},
            {'standbyEspRequestId': 'other'},
            {'standbyEspLastSeen': None},
            {'standbyEspLastSeen': datetime.now(timezone.utc) - timedelta(seconds=91)},
            {'standbyEspLastSeen': datetime.now(timezone.utc) + timedelta(seconds=30)},
            {'standbyEspCapable': False},
            {'firmwareVersion': '3.4.35'},
            {'firmwareVersion': '3.4.37'},
            {'firmwareVersion': '3.4.38-custom'},
        ]
        for fields in invalid:
            with self.subTest(fields=fields):
                original = {key: self.device[key] for key in fields}
                self.device.update(fields)
                self.publisher.publish('https://pi.invalid', 'token', True)
                self.assertIsNone(self.control.request())
                self.assertIsNone(self.device.get('standbyCameraRequestId'))
                self.device.update(original)
        self.publisher.publish('https://pi.invalid', 'token', True)
        self.assertEqual(self.control.request(), ('one', True))

    def test_esp_losing_fresh_ack_withdraws_pi_sleep(self):
        from datetime import timedelta
        self.publisher.publish('https://pi.invalid', 'token', True)
        self.control.complete('one', True)
        self.publisher.publish('https://pi.invalid', 'token', False)
        self.assertTrue(self.device['standbyCameraActive'])
        self.device['standbyEspLastSeen'] = datetime.now(timezone.utc) - timedelta(seconds=91)
        self.publisher.publish('https://pi.invalid', 'token', False)
        self.assertIsNone(self.control.request())
        self.assertIsNone(self.device.get('standbyCameraRequestId'))

    def test_downgrade_even_with_fresh_general_heartbeat_withdraws_sleep(self):
        self.publisher.publish('https://pi.invalid', 'token', True)
        self.control.complete('one', True)
        self.device.update(firmwareVersion='3.4.35', lastHeartbeat=datetime.now(timezone.utc))
        self.publisher.publish('https://pi.invalid', 'token', False)
        self.assertIsNone(self.control.request())
        self.assertIsNone(self.device.get('standbyCameraRequestId'))

    def test_fresh_legacy_heartbeat_does_not_refresh_standby_lease(self):
        from datetime import timedelta
        self.device.update(lastHeartbeat=datetime.now(timezone.utc),
                           standbyEspLastSeen=datetime.now(timezone.utc) - timedelta(seconds=91))
        self.publisher.publish('https://pi.invalid', 'token', True)
        self.assertIsNone(self.control.request())

    def test_newer_numeric_firmware_is_accepted(self):
        self.device['firmwareVersion'] = 'v3.4.100'
        self.publisher.publish('https://pi.invalid', 'token', True)
        self.assertEqual(self.control.request(), ('one', True))

    def test_wake_is_applied_even_if_esp_is_busy_or_offline(self):
        self.publisher.publish('https://pi.invalid', 'token', True)
        self.control.complete('one', True)
        self.device.update(standbyRequested=False, standbyRequestId='wake',
                           standbyEspStateKnown=False, standbyEspActive=False, lastHeartbeat=None)
        self.publisher.publish('https://pi.invalid', 'token', False)
        self.assertEqual(self.control.request(), ('wake', False))
        self.assertIsNone(self.device.get('standbyCameraRequestId'))

    def test_removed_or_malformed_request_fails_open_to_camera_awake(self):
        self.publisher.publish('https://pi.invalid', 'token', True)
        self.control.complete('one', True)
        self.device.pop('standbyRequestId')
        self.publisher.publish('https://pi.invalid', 'token', False)
        self.assertIsNone(self.control.request())
        self.assertIsNone(self.device.get('standbyCameraRequestId'))


if __name__ == '__main__':
    unittest.main()
