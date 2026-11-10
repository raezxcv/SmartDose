import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:smartdose/services/caregiver_access_service.dart';

void main() {
  late List<String> operations;
  late List<String> caregivers;
  late String caller;
  late int responseCode;
  late List<http.Request> requests;
  late CaregiverAccessService service;

  setUp(() {
    operations = [];
    caregivers = [];
    caller = 'patient-a';
    responseCode = 200;
    requests = [];
    service = CaregiverAccessService(
      currentUid: () => caller,
      getIdToken: (refresh) async => refresh ? 'fresh-token' : 'id-token',
      readAccess: (_) async => {
        'deviceId': 'SD-0124',
        'caregiverUids': caregivers,
      },
      writeCaregivers: (_, uids) async {
        operations.add('firestore');
        caregivers = uids;
      },
      client: MockClient((request) async {
        operations.add('realtime');
        requests.add(request);
        return http.Response('null', responseCode);
      }),
    );
  });

  test('patient approval grants only the selected caregiver in both stores',
      () async {
    await service.grantForPatient(
        patientUid: 'patient-a', caregiverUid: 'caregiver-a');
    expect(caregivers, ['caregiver-a']);
    expect(operations, ['firestore', 'realtime']);
    expect(requests.single.url.path,
        '/hardware/SD-0124/access/caregiverUids.json');
    expect(requests.single.url.queryParameters['auth'], 'id-token');
    expect(jsonDecode(requests.single.body), {'caregiver-a': true});
  });

  test('caregiver and strangers cannot approve their own access', () async {
    for (final uid in ['caregiver-a', 'unrelated-user']) {
      caller = uid;
      await expectLater(
          service.grantForPatient(patientUid: 'patient-a', caregiverUid: uid),
          throwsStateError);
    }
    expect(operations, isEmpty);
  });

  test('unlink revokes hardware before removing the Firestore grant', () async {
    caregivers = ['caregiver-a'];
    caller = 'caregiver-a';
    await service.revokeForPatient(
        patientUid: 'patient-a', caregiverUid: 'caregiver-a');
    expect(operations, ['realtime', 'firestore']);
    expect(requests.single.url.path,
        '/hardware/SD-0124/access/caregiverUids/caregiver-a.json');
    expect(jsonDecode(requests.single.body), isNull);
    expect(caregivers, isEmpty);
  });

  test('failed hardware revocation keeps the Firestore grant for a retry',
      () async {
    caregivers = ['caregiver-a'];
    responseCode = 403;
    await expectLater(
        service.revokeForPatient(
            patientUid: 'patient-a', caregiverUid: 'caregiver-a'),
        throwsStateError);
    expect(operations, ['realtime']);
    expect(caregivers, ['caregiver-a']);
  });

  test('explicit approval is retryable without duplicating caregiver grants', () async {
    await service.grantForPatient(
        patientUid: 'patient-a', caregiverUid: 'caregiver-a');
    await service.grantForPatient(
        patientUid: 'patient-a', caregiverUid: 'caregiver-a');
    expect(caregivers, ['caregiver-a']);
    expect(jsonDecode(requests.last.body), {'caregiver-a': true});
  });

  test('pairing before device assignment does not create a device grant',
      () async {
    final noDevice = CaregiverAccessService(
      currentUid: () => 'patient-a',
      readAccess: (_) async => null,
      readPatientDevice: (_) async => null,
      writeCaregivers: (_, __) async => fail('No assignment must be created'),
      client: MockClient((_) async {
        fail('No hardware access must be written');
      }),
    );
    await noDevice.grantForPatient(
        patientUid: 'patient-a', caregiverUid: 'caregiver-a');
  });

  test('missing access metadata for a linked dispenser blocks unlink',
      () async {
    final incomplete = CaregiverAccessService(
      currentUid: () => 'patient-a',
      readAccess: (_) async => null,
      readPatientDevice: (_) async => 'SD-0124',
    );
    await expectLater(
        incomplete.revokeForPatient(
            patientUid: 'patient-a', caregiverUid: 'caregiver-a'),
        throwsStateError);
  });

  test('rejected authentication refreshes once without dropping authorization',
      () async {
    final refreshes = <bool>[];
    var attempts = 0;
    final refreshed = CaregiverAccessService(
      currentUid: () => 'patient-a',
      readAccess: (_) async => {'deviceId': 'SD-0124'},
      writeCaregivers: (_, __) async {},
      getIdToken: (refresh) async {
        refreshes.add(refresh);
        return refresh ? 'new' : 'old';
      },
      client: MockClient((request) async {
        attempts++;
        expect(
            request.url.queryParameters['auth'], attempts == 1 ? 'old' : 'new');
        return http.Response('null', attempts == 1 ? 401 : 200);
      }),
    );
    await refreshed.grantForPatient(
        patientUid: 'patient-a', caregiverUid: 'caregiver-a');
    expect(refreshes, [false, true]);
    expect(attempts, 2);
  });
}
