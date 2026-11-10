import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smartdose/services/camera_connection.dart';

void main() {
  final now = DateTime.utc(2026, 10, 26, 12);
  Map<String, dynamic> record() => {
        'patientUid': 'patient-a',
        'cameraPatientUid': 'patient-a',
        'cameraDeviceId': 'SD-0124',
        'cameraOnline': true,
        'cameraLastSeen': Timestamp.fromDate(now),
        'cameraStreamUrl': 'https://camera.invalid/stream?token=private',
        'cameraSnapshotUrl': 'https://camera.invalid/snapshot?token=private',
        'isOnline': false,
        'lastHeartbeat':
            Timestamp.fromDate(now.subtract(const Duration(days: 1))),
      };
  CameraConnection connect(Map<String, dynamic> data) =>
      CameraConnection.fromDevice(data,
          patientUid: 'patient-a', deviceId: 'SD-0124', now: now);

  test('fresh Pi connects even when ESP32 is offline', () {
    expect(connect(record()).online, isTrue);
    expect(connect(record()).snapshot!.queryParameters['token'], 'private');
  });
  test('ESP32 heartbeat cannot replace a stale Pi heartbeat', () {
    final data = record()
      ..['isOnline'] = true
      ..['lastHeartbeat'] = Timestamp.fromDate(now)
      ..['cameraLastSeen'] =
          Timestamp.fromDate(now.subtract(const Duration(seconds: 91)));
    expect(connect(data).online, isFalse);
  });
  test('explicit camera offline does not fall back to legacy telemetry', () {
    final data = record()
      ..['cameraOnline'] = false
      ..['isOnline'] = true
      ..['lastSeen'] = Timestamp.fromDate(now)
      ..['streamUrl'] = 'https://old-camera.invalid/stream';
    expect(connect(data).online, isFalse);
    expect(connect(data).stream!.host, 'camera.invalid');
  });
  test('a reassigned patient cannot see the previous patient camera', () {
    for (final field in ['patientUid', 'cameraPatientUid', 'cameraDeviceId']) {
      expect(connect(record()..[field] = 'other').online, isFalse);
      expect(connect(record()..[field] = 'other').stream, isNull);
    }
  });
  test('malformed or unsafe routes cannot be used', () {
    for (final url in [
      '',
      'not a URL',
      'file:///stream',
      'https://user:password@camera.invalid/stream',
      'https://camera.invalid/stream#token'
    ]) {
      expect(connect(record()..['cameraStreamUrl'] = url).online, isFalse);
    }
  });
  test('snapshot derivation preserves token and rejects another origin', () {
    final data = record()
      ..['cameraSnapshotUrl'] = 'https://other.invalid/snapshot';
    expect(connect(data).snapshot.toString(),
        'https://camera.invalid/snapshot?token=private');
  });
  test('legacy Pi heartbeat works independently of old ESP heartbeat', () {
    final data = {
      'isOnline': true,
      'streamUrl': 'https://legacy.invalid/stream',
      'lastSeen': now.toIso8601String(),
      'lastHeartbeat': now.subtract(const Duration(days: 1)).toIso8601String(),
    };
    expect(connect(data).online, isTrue);
    data.remove('lastSeen');
    data['lastHeartbeat'] = now.toIso8601String();
    expect(connect(data).online, isFalse);
  });
  test('missing URL, heartbeat and future clock do not report online', () {
    for (final field in ['cameraStreamUrl', 'cameraLastSeen']) {
      expect(connect(record()..remove(field)).online, isFalse);
    }
    expect(
        connect(record()
              ..['cameraLastSeen'] =
                  now.add(const Duration(minutes: 2)).millisecondsSinceEpoch)
            .online,
        isFalse);
  });
}
