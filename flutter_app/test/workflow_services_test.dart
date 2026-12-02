import 'dart:async';
import 'dart:convert';
import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:smartdose/services/device_provisioning_service.dart';
import 'package:smartdose/services/medication_confirmation_service.dart';
import 'package:smartdose/services/push_token_service.dart';
import 'package:smartdose/shared/widgets/push_notification_session.dart';
import 'support/memory_firestore.dart';

void main() {
  test('device PIN request uses current auth and checks the returned patient',
      () async {
    final requests = <http.Request>[];
    final service = DeviceProvisioningService(
        tokenProvider: () async => 'test-session-token',
        clientFactory: () => MockClient((request) async {
              requests.add(request);
              return http.Response(
                  jsonEncode({
                    'result': {'deviceId': 'SD-0124', 'patientUid': 'patient-a'}
                  }),
                  200);
            }));
    await service.claim(
        deviceId: 'SD-0124', patientUid: 'patient-a', pin: '012345');
    expect(
        requests.single.headers['Authorization'], 'Bearer test-session-token');
    expect(jsonDecode(requests.single.body), {
      'data': {
        'deviceId': 'SD-0124',
        'patientUid': 'patient-a',
        'pin': '012345'
      }
    });
    await expectLater(
        service.claim(
            deviceId: 'SD-0124', patientUid: 'patient-b', pin: '012345'),
        throwsStateError);
  });
  test('invalid PIN or missing auth never submits a hardware claim', () async {
    var requests = 0;
    final service = DeviceProvisioningService(
        tokenProvider: () async => null,
        clientFactory: () => MockClient((request) async {
              requests++;
              return http.Response('{}', 200);
            }));
    await expectLater(
        service.claim(deviceId: 'SD-0124', patientUid: 'patient-a', pin: '123'),
        throwsStateError);
    await expectLater(
        service.claim(
            deviceId: 'SD-0124', patientUid: 'patient-a', pin: '123456'),
        throwsStateError);
    expect(requests, 0);
  });
  test('server PIN errors are surfaced without fallback client-side grants',
      () async {
    final service = DeviceProvisioningService(
        tokenProvider: () async => 'token',
        clientFactory: () => MockClient((request) async => http.Response(
            jsonEncode({
              'error': {'message': 'The LCD code is incorrect.'}
            }),
            403)));
    await expectLater(
        service.claim(
            deviceId: 'SD-0124', patientUid: 'patient-a', pin: '123456'),
        throwsA(isA<StateError>().having(
            (error) => error.message, 'message', contains('LCD code'))));
  });

  test(
      'patient confirmation changes only confirmation fields and is idempotent',
      () async {
    final db = MemoryFirestore({
      'dispensingLogs/release': {
        'patientUid': 'patient-a',
        'status': 'dispensed',
        'irVerified': true,
        'quantity': 1,
        'capturedPhotoPath': 'private'
      }
    });
    final service = MedicationConfirmationService(db);
    await service.confirmTaken(
        logId: 'release', patientUid: 'patient-a', actorUid: 'patient-a');
    expect(db.documents['dispensingLogs/release']!['status'], 'taken');
    expect(db.documents['dispensingLogs/release']!['patientConfirmedBy'],
        'patient-a');
    expect(db.documents['dispensingLogs/release']!['quantity'], 1);
    final writes = db.writes.length;
    await service.confirmTaken(
        logId: 'release', patientUid: 'patient-a', actorUid: 'patient-a');
    expect(db.writes.length, writes);
    db.dispose();
  });
  test(
      'caregiver, unknown/partial outcome and another patient cannot confirm intake',
      () async {
    final db = MemoryFirestore({
      'dispensingLogs/release': {'patientUid': 'patient-a', 'status': 'partial'}
    });
    final service = MedicationConfirmationService(db);
    await expectLater(
        service.confirmTaken(
            logId: 'release', patientUid: 'patient-a', actorUid: 'caregiver-a'),
        throwsStateError);
    await expectLater(
        service.confirmTaken(
            logId: 'release', patientUid: 'patient-a', actorUid: 'patient-a'),
        throwsStateError);
    await expectLater(
        service.confirmTaken(
            logId: 'release', patientUid: 'patient-b', actorUid: 'patient-b'),
        throwsStateError);
    expect(db.writes, isEmpty);
    db.dispose();
  });

  test(
      'patient confirmation falls back to worker server on Firestore failure without bypassing StateError guards',
      () async {
    final db = MemoryFirestore({
      'dispensingLogs/release': {
        'patientUid': 'patient-a',
        'status': 'dispensed',
      },
      'dispensingLogs/partial': {
        'patientUid': 'patient-a',
        'status': 'partial',
      },
    })
      ..writeError = FirebaseException(
          plugin: 'cloud_firestore', code: 'permission-denied');

    var serverCalls = 0;
    final service = MedicationConfirmationService(
      db,
      serverConfirm: ({
        required String logId,
        required String patientUid,
        required String actorUid,
      }) async {
        serverCalls++;
        expect(logId, 'release');
        expect(patientUid, 'patient-a');
        expect(actorUid, 'patient-a');
      },
    );

    await service.confirmTaken(
        logId: 'release', patientUid: 'patient-a', actorUid: 'patient-a');
    expect(serverCalls, 1);

    await expectLater(
        service.confirmTaken(
            logId: 'partial', patientUid: 'patient-a', actorUid: 'patient-a'),
        throwsStateError);
    expect(serverCalls, 1);
    db.dispose();
  });

  test(
      'push token refresh remains private to the active session; stop deletes registration',
      () async {
    final db = MemoryFirestore({});
    final refresh = StreamController<String>.broadcast();
    var deleted = 0;
    final service = PushTokenService(
        firestore: db,
        requestPermission: () async => true,
        getToken: () async => 'INITIAL_TEST_TOKEN_123456789',
        deleteToken: () async {
          deleted++;
        },
        installationId: () async => 'test-install',
        tokenChanges: refresh.stream,
        platform: 'android');
    await service.start('patient-a');
    expect(db.documents['pushTokens/patient-a/items/test-install']!['token'],
        'INITIAL_TEST_TOKEN_123456789');
    refresh.add('REFRESHED_TEST_TOKEN_123456789');
    await Future<void>.delayed(Duration.zero);
    expect(db.documents['pushTokens/patient-a/items/test-install']!['token'],
        'REFRESHED_TEST_TOKEN_123456789');
    await service.stop();
    expect(deleted, 1);
    expect(db.documents.containsKey('pushTokens/patient-a/items/test-install'),
        isFalse);
    await refresh.close();
    db.dispose();
  });
  test('late token from an old account cannot register after account switching',
      () async {
    final db = MemoryFirestore({});
    final refresh = StreamController<String>.broadcast();
    final pending = Completer<String?>();
    var reads = 0;
    final service = PushTokenService(
        firestore: db,
        requestPermission: () async => true,
        getToken: () => reads++ == 0
            ? pending.future
            : Future.value('NEW_ACCOUNT_TOKEN_123456789'),
        deleteToken: () async {},
        installationId: () async => 'test-install',
        tokenChanges: refresh.stream,
        platform: 'android');
    final old = service.start('patient-a');
    await Future<void>.delayed(Duration.zero);
    await service.start('caregiver-b');
    pending.complete('OLD_ACCOUNT_TOKEN_123456789');
    await old;
    expect(db.documents.containsKey('pushTokens/patient-a/items/test-install'),
        isFalse);
    expect(db.documents['pushTokens/caregiver-b/items/test-install']!['token'],
        'NEW_ACCOUNT_TOKEN_123456789');
    await service.stop();
    await refresh.close();
    db.dispose();
  });
  test('push permission denial never blocks session startup or writes a token',
      () async {
    final db = MemoryFirestore({});
    final service = PushTokenService(
        firestore: db,
        requestPermission: () async => false,
        getToken: () async => throw StateError('Must not ask for token'),
        deleteToken: () async {},
        installationId: () async => 'test-install',
        tokenChanges: const Stream.empty(),
        platform: 'android');
    await service.start('patient-a');
    expect(db.writes, isEmpty);
    await service.stop();
    db.dispose();
  });
  test('delayed permission prompt still registers token and ensureRegistered recovers',
      () async {
    final db = MemoryFirestore({});
    var allow = false;
    final service = PushTokenService(
        firestore: db,
        timeout: const Duration(milliseconds: 20),
        requestPermission: () async {
          await Future<void>.delayed(const Duration(milliseconds: 50));
          return allow;
        },
        getToken: () async => 'DELAYED_TEST_TOKEN_123456789',
        deleteToken: () async {},
        installationId: () async => 'test-install',
        tokenChanges: const Stream.empty(),
        platform: 'android');
    await service.start('patient-a');
    expect(service.isRegistered, isFalse);
    allow = true;
    await service.ensureRegistered('patient-a');
    expect(service.isRegistered, isTrue);
    expect(db.documents['pushTokens/patient-a/items/test-install']!['token'],
        'DELAYED_TEST_TOKEN_123456789');
    await service.stop();
    db.dispose();
  });
  test('foreground alert messages distinguish reminder, stock, emergency, and fallback',
      () {
    expect(foregroundAlertMessage('reminder'), contains('confirm your dose'));
    expect(foregroundAlertMessage('stock'), contains('compartment stock'));
    expect(
        foregroundAlertMessage('stock',
            compartmentNumber: '3', stockCount: '10'),
        contains('C3, 10 remaining'));
    expect(foregroundAlertMessage('emergency'), contains('Emergency alert'));
    expect(foregroundAlertMessage('person_detected'), contains('Person detected'));
    expect(foregroundAlertMessage('dispense'), contains('dispense update'));
    expect(foregroundAlertMessage('taken'), contains('taken confirmed'));
    expect(foregroundAlertMessage('missed'), contains('Missed dose'));
    expect(foregroundAlertMessage(null), 'A SmartDose update is available.');
  });
}
