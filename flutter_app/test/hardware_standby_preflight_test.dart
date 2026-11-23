import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:smartdose/services/hardware_service.dart';

void main() {
  final now = DateTime.utc(2026, 11, 9, 8);
  final awake = <String, dynamic>{
    'isOnline': true,
    'patientUid': 'patient',
    'lastHeartbeat': Timestamp.fromDate(now),
    'firmwareVersion': 'v3.4.38',
    'standbyEspCapable': true,
    'standbyEspLastSeen': Timestamp.fromDate(now),
    'standbyEspStateKnown': true,
    'standbyRequested': false,
    'standbyRequestId': 'wake-1',
    'standbyEspActive': false,
    'standbyEspRequestId': 'wake-1',
    'cameraOnline': false,
  };

  final blocked = <String, Map<String, dynamic>>{
    'standby requested': {'standbyRequested': true},
    'standby active': {'standbyEspActive': true},
    'state unknown': {'standbyEspStateKnown': false},
    'stale ESP acknowledgement': {
      'standbyEspLastSeen':
          Timestamp.fromDate(now.subtract(const Duration(seconds: 90))),
    },
    'different wake acknowledgement': {'standbyEspRequestId': 'older'},
    'missing request id': {'standbyRequestId': null},
    'missing capability': {'standbyEspCapable': null},
  };

  test('legacy firmware can dispense with stale standby capability data', () async {
    var writes = 0;
    final service = HardwareService(
      readDevice: (_) async => {
        ...awake,
        'firmwareVersion': 'v3.4.35',
        'standbyEspLastSeen': Timestamp.fromDate(now.subtract(const Duration(days: 2))),
      },
      getIdToken: (_) async => 'test',
      now: () => now,
      newId: () => 'test',
      client: MockClient((request) async {
        if (request.method == 'PUT') {
          writes++;
          return http.Response('{}', 200);
        }
        if (request.url.path.endsWith('emergency_test.json')) {
          return http.Response('{"id":"emergency_test","status":"completed"}', 200);
        }
        return http.Response('null', 200);
      }),
    );
    await service.sendCommand(
      deviceId: 'SD-0124',
      expectedPatientUid: 'patient',
      type: 'emergency',
      slot: 1,
      quantity: 1,
    );
    expect(writes, 1);
  });

  for (final version in [null, 'broken']) {
    test('unknown firmware $version with stale standby state blocks dispense', () async {
      var requests = 0;
      final service = HardwareService(
        readDevice: (_) async => {
          ...awake,
          'firmwareVersion': version,
          'standbyEspLastSeen': Timestamp.fromDate(now.subtract(const Duration(days: 2))),
        },
        getIdToken: (_) async => 'test',
        now: () => now,
        newId: () => 'test',
        client: MockClient((request) async {
          requests++;
          return http.Response('null', 200);
        }),
      );
      await expectLater(
        service.sendCommand(
          deviceId: 'SD-0124',
          expectedPatientUid: 'patient',
          type: 'dispense',
          slot: 1,
          quantity: 1,
        ),
        throwsA(isA<HardwareCommandException>()),
      );
      expect(requests, 0);
    });
  }

  for (final entry in blocked.entries) {
    for (final command in ['emergency', 'dispense']) {
      test('$command does not queue with ${entry.key}', () async {
        var httpRequests = 0;
        var prepared = false;
        final service = HardwareService(
          readDevice: (_) async => {...awake, ...entry.value},
          getIdToken: (_) async => 'test',
          now: () => now,
          newId: () => 'test',
          client: MockClient((request) async {
            httpRequests++;
            if (request.method == 'PUT') return http.Response('{}', 200);
            if (request.url.path.endsWith('test.json')) {
              final id = command == 'emergency' ? 'emergency_test' : 'test';
              return http.Response('{"id":"$id","status":"completed"}', 200);
            }
            return http.Response('null', 200);
          }),
        );
        await expectLater(
          service.sendCommand(
            deviceId: 'SD-0124',
            expectedPatientUid: 'patient',
            type: command,
            slot: 1,
            quantity: 1,
            beforeSend: (_) async => prepared = true,
          ),
          throwsA(isA<HardwareCommandException>()),
        );
        expect(prepared, isFalse);
        expect(httpRequests, 0);
      });
    }
  }

  test('confirmed awake ESP can dispense when camera is offline', () async {
    var writes = 0;
    final service = HardwareService(
      readDevice: (_) async => awake,
      getIdToken: (_) async => 'test',
      now: () => now,
      newId: () => 'test',
      client: MockClient((request) async {
        if (request.method == 'PUT') {
          writes++;
          return http.Response('{}', 200);
        }
        if (request.url.path.endsWith('emergency_test.json')) {
          return http.Response(
              '{"id":"emergency_test","status":"completed"}', 200);
        }
        return http.Response('null', 200);
      }),
    );
    await service.sendCommand(
        deviceId: 'SD-0124',
        expectedPatientUid: 'patient',
        type: 'emergency',
        slot: 1,
        quantity: 1);
    expect(writes, 1);
  });
}
