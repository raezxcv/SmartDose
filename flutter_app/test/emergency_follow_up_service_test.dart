// SDK test doubles intentionally extend Firebase's annotated interfaces.
// ignore_for_file: subtype_of_sealed_class
import 'dart:async';

import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smartdose/services/emergency_follow_up_service.dart';
import 'support/memory_firestore.dart';

Map<String, Map<String, dynamic>> fixtures() => {
      'emergencyRequests/command-a': {
        'patientUid': 'patient-a',
        'status': 'requested'
      },
      'patientHardwareAccess/patient-a': {
        'caregiverUids': ['caregiver-a']
      },
      'contacts/patient-number': {
        'patientUid': 'patient-a',
        'phone': '+639000000003',
        'name': 'Patient'
      },
      'contacts/revoked': {
        'patientUid': 'patient-a',
        'phone': '+639000000004',
        'caregiverUid': 'former-caregiver'
      },
      'contacts/contact-a': {
        'patientUid': 'patient-a',
        'phone': '+639000000001',
        'name': 'Test Contact',
        'caregiverUid': 'caregiver-a'
      },
      'contacts/foreign': {
        'patientUid': 'other-patient',
        'phone': '+639000000002'
      },
    };

Future<void> flush() async {
  for (var i = 0; i < 5; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

void main() {
  test(
      'confirmed outcome saves while slow contact reads continue independently',
      () async {
    final pending = Completer<QuerySnapshot<Map<String, dynamic>>>();
    final database = _SlowContactsFirestore(fixtures())
      ..pendingContacts = pending.future;
    final errors = <Object>[];
    final service =
        EmergencyFollowUpService(firestore: database, onError: errors.add);
    service.confirmed(
        commandId: 'command-a',
        patientUid: 'patient-a',
        patientName: 'Test Patient',
        deviceId: 'SD-0124');
    await flush();
    expect(database.documents['emergencyRequests/command-a']!['status'],
        'completed');
    expect(
        database.documents.keys.where((path) => path.startsWith('sms_queue/')),
        isEmpty);
    pending.complete(
        MemoryQuery(database, 'contacts', {'patientUid': 'patient-a'})
            .snapshot());
    await flush();
    expect(
        database.documents['sms_queue/emergency_command-a_contact-a']![
            'patientUid'],
        'patient-a');
    expect(
        database
            .documents['sms_queue/emergency_command-a_contact-a']!['deviceId'],
        'SD-0124');
    expect(
        database.documents.containsKey('sms_queue/emergency_command-a_foreign'),
        isFalse);
    expect(
        database.documents
            .containsKey('sms_queue/emergency_command-a_patient-number'),
        isFalse);
    expect(
        database.documents.containsKey('sms_queue/emergency_command-a_revoked'),
        isFalse);
    expect(errors, isEmpty);
    database.dispose();
  });

  test(
      'stalled follow-up reports failure without changing confirmed hardware outcome',
      () async {
    final database = _SlowContactsFirestore(fixtures())
      ..pendingContacts =
          Completer<QuerySnapshot<Map<String, dynamic>>>().future;
    final errors = <Object>[];
    EmergencyFollowUpService(
            firestore: database,
            onError: errors.add,
            timeout: const Duration(milliseconds: 10))
        .confirmed(
            commandId: 'command-a',
            patientUid: 'patient-a',
            patientName: 'Test Patient',
            deviceId: 'SD-0124');
    await Future<void>.delayed(const Duration(milliseconds: 30));
    expect(database.documents['emergencyRequests/command-a']!['status'],
        'completed');
    expect(errors, [isA<TimeoutException>()]);
    database.dispose();
  });

  test('unknown hardware result records unknown and queues no success alerts',
      () async {
    final database = MemoryFirestore(fixtures());
    EmergencyFollowUpService(firestore: database)
        .recordOutcome('command-a', 'unknown');
    await flush();
    expect(database.documents['emergencyRequests/command-a']!['status'],
        'unknown');
    expect(database.writes, ['emergencyRequests/command-a']);
    database.dispose();
  });

  test(
      'caregiver follow-up uses the captured patient for messages and notification',
      () async {
    final database = MemoryFirestore(fixtures());
    final errors = <Object>[];
    EmergencyFollowUpService(firestore: database, onError: errors.add)
        .confirmed(
            commandId: 'command-a',
            patientUid: 'patient-a',
            patientName: 'Test Patient',
            deviceId: 'SD-0124',
            caregiverName: 'Test Caregiver');
    await flush();
    expect(
        database
            .documents['sms_queue/emergency_command-a_contact-a']!['status'],
        'pending');
    expect(
        database.documents[
            'notifications/patient-a/items/emergency_command-a']!['body'],
        contains('Test Caregiver'));
    expect(
        database.documents.keys
            .where((path) => path.startsWith('notifications/other-patient')),
        isEmpty);
    expect(errors, isEmpty);
    database.dispose();
  });
}

class _SlowContactsFirestore extends MemoryFirestore {
  Future<QuerySnapshot<Map<String, dynamic>>>? pendingContacts;
  _SlowContactsFirestore(super.documents);

  @override
  CollectionReference<Map<String, dynamic>> collection(String path) =>
      path == 'contacts'
          ? _SlowContactsCollection(this, path)
          : MemoryCollection(this, path);
}

class _SlowContactsCollection extends MemoryCollection {
  _SlowContactsCollection(_SlowContactsFirestore super.database, super.path);

  @override
  Query<Map<String, dynamic>> where(Object field,
          {Object? isEqualTo,
          Object? isNotEqualTo,
          Object? isLessThan,
          Object? isLessThanOrEqualTo,
          Object? isGreaterThan,
          Object? isGreaterThanOrEqualTo,
          Object? arrayContains,
          Iterable<Object?>? arrayContainsAny,
          Iterable<Object?>? whereIn,
          Iterable<Object?>? whereNotIn,
          bool? isNull}) =>
      _SlowContactsQuery(database as _SlowContactsFirestore, path,
          {field as String: isEqualTo});
}

class _SlowContactsQuery extends MemoryQuery {
  _SlowContactsQuery(
      _SlowContactsFirestore super.database, super.path, super.filters);

  @override
  Future<QuerySnapshot<Map<String, dynamic>>> get([GetOptions? options]) =>
      (database as _SlowContactsFirestore).pendingContacts ??
      Future.value(snapshot());
}
