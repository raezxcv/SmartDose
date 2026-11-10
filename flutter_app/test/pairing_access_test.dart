// Test doubles intentionally implement Firebase's annotated interfaces.
// ignore_for_file: subtype_of_sealed_class

import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smartdose/features/pairing/services/pairing_service.dart';

void main() {
  late _MemoryFirestore database;

  setUp(() {
    database = _MemoryFirestore({
      'users/patient-a': {'role': 'patient', 'name': 'Patient'},
      'users/caregiver-a': {'role': 'caregiver', 'phone': '+639000000000'},
      'patients/patient-a': {'caregiverIds': <String>[]},
      'pairing_requests/request-a': {
        'patientUid': 'patient-a',
        'patientName': 'Patient',
        'caregiverUid': 'caregiver-a',
        'caregiverName': 'Caregiver',
        'caregiverEmail': 'caregiver@example.invalid',
        'status': 'pending',
      },
    });
  });

  Future<void> approve(PairingService service) => service.approvePairingRequest(
        'request-a',
        {'patientUid': 'forged-patient', 'caregiverUid': 'forged-caregiver'},
      );

  void seedRelationship({String id = 'request-a'}) {
    database.documents['pairings/$id'] = {
      'patientUid': 'patient-a',
      'caregiverUid': 'caregiver-a',
      'status': 'active',
    };
    database.documents['users/patient-a']!.addAll({
      'linkedCaregiverUid': 'caregiver-a',
      'linkedCaregiverName': 'Caregiver',
      'pairingId': id,
    });
    database.documents['users/caregiver-a']!.addAll({
      'linkedPatientUid': 'patient-a',
      'linkedPatientName': 'Patient',
      'pairingId': id,
    });
    database.documents['contacts/pairing_$id'] = {
      'patientUid': 'patient-a',
      'caregiverUid': 'caregiver-a',
    };
  }

  test('patient approval uses the stored request and grants its caregiver access',
      () async {
    var grants = 0;
    final service = PairingService(
      firestore: database,
      grantAccess: ({required patientUid, required caregiverUid}) async {
        grants++;
        expect(patientUid, 'patient-a');
        expect(caregiverUid, 'caregiver-a');
        expect(database.documents['pairings/request-a']!['status'], 'active');
      },
    );

    await approve(service);

    expect(grants, 1);
    expect(database.documents['users/patient-a']!['pairingId'], 'request-a');
    expect(database.documents['users/caregiver-a']!['linkedPatientUid'],
        'patient-a');
    expect(database.documents['pairing_requests/request-a']!['status'], 'approved');
  });

  test('failed access sync reports failure and approval retries without duplicates',
      () async {
    var attempts = 0;
    final service = PairingService(
      firestore: database,
      grantAccess: ({required patientUid, required caregiverUid}) async {
        if (++attempts == 1) throw StateError('Access sync unavailable');
      },
    );

    await expectLater(approve(service), throwsStateError);
    await approve(service);

    expect(attempts, 2);
    expect(database.documents.keys.where((key) => key.startsWith('pairings/')),
        ['pairings/request-a']);
    expect(database.documents.keys.where((key) => key.startsWith('contacts/')),
        ['contacts/pairing_request-a']);
  });

  test('retry repairs access for the same legacy pairing without adding another',
      () async {
    seedRelationship(id: 'legacy-random-id');
    var granted = false;
    final service = PairingService(
      firestore: database,
      grantAccess: ({required patientUid, required caregiverUid}) async {
        granted = true;
      },
    );

    await approve(service);

    expect(granted, isTrue);
    expect(database.documents.containsKey('pairings/request-a'), isFalse);
    expect(database.documents['users/caregiver-a']!['pairingId'],
        'legacy-random-id');
  });

  test('rejected request cannot be turned into a hardware grant', () async {
    database.documents['pairing_requests/request-a']!['status'] = 'rejected';
    var grants = 0;
    final service = PairingService(
      firestore: database,
      grantAccess: ({required patientUid, required caregiverUid}) async {
        grants++;
      },
    );

    await expectLater(approve(service), throwsException);
    expect(grants, 0);
    expect(database.documents.containsKey('pairings/request-a'), isFalse);
  });

  test('approval preserves an existing relationship with another caregiver',
      () async {
    database.documents['pairings/existing'] = {
      'patientUid': 'patient-a',
      'caregiverUid': 'other-caregiver',
      'status': 'active',
    };
    var grants = 0;
    final service = PairingService(
      firestore: database,
      grantAccess: ({required patientUid, required caregiverUid}) async {
        grants++;
      },
    );

    await expectLater(approve(service), throwsException);
    expect(grants, 0);
    expect(database.documents['pairings/existing']!['caregiverUid'],
        'other-caregiver');
  });

  test('failed revocation cannot be bypassed by removing the pairing', () async {
    seedRelationship();
    final service = PairingService(
      firestore: database,
      revokeAccess: ({required patientUid, required caregiverUid}) async {
        throw StateError('Revocation unavailable');
      },
    );

    await expectLater(service.removePairing('request-a'), throwsStateError);

    expect(database.documents.containsKey('pairings/request-a'), isTrue);
    expect(database.documents['users/patient-a']!['linkedCaregiverUid'],
        'caregiver-a');
    expect(database.documents.containsKey('contacts/pairing_request-a'), isTrue);
  });

  test('unlink revokes hardware first, then removes links and SMS recipients',
      () async {
    seedRelationship();
    var revoked = false;
    final service = PairingService(
      firestore: database,
      revokeAccess: ({required patientUid, required caregiverUid}) async {
        expect(database.documents.containsKey('pairings/request-a'), isTrue);
        expect(patientUid, 'patient-a');
        expect(caregiverUid, 'caregiver-a');
        revoked = true;
      },
    );

    await service.removePairing('request-a');

    expect(revoked, isTrue);
    expect(database.documents.containsKey('pairings/request-a'), isFalse);
    expect(database.documents['users/patient-a']!.containsKey('pairingId'),
        isFalse);
    expect(database.documents['users/caregiver-a']!.containsKey('linkedPatientUid'),
        isFalse);
    expect(database.documents.containsKey('contacts/pairing_request-a'), isFalse);
    expect(database.documents['pairing_requests/request-a']!['status'], 'unlinked');
  });

  test('unlink rejects mismatched caller details before revoking another person',
      () async {
    seedRelationship();
    var revocations = 0;
    final service = PairingService(
      firestore: database,
      revokeAccess: ({required patientUid, required caregiverUid}) async {
        revocations++;
      },
    );

    await expectLater(
      service.unlinkPairing(
        pairingId: 'request-a',
        patientUid: 'patient-a',
        caregiverUid: 'other-caregiver',
      ),
      throwsException,
    );
    expect(revocations, 0);
    expect(database.documents.containsKey('pairings/request-a'), isTrue);
  });

  test('linking a dispenser cannot restore revoked caregiver access', () async {
    seedRelationship();
    database.documents['devices/SD-0124'] = {
      'patientUid': 'patient-a',
      'isOnline': false,
    };
    database.documents['patientHardwareAccess/patient-a'] = {
      'deviceId': 'SD-0124',
      'deviceUid': 'device-auth-a',
      'caregiverUids': <String>[],
    };
    var grants = 0;
    final service = PairingService(
      firestore: database,
      grantAccess: ({required patientUid, required caregiverUid}) async {
        grants++;
      },
    );

    await service.linkDeviceToPatient(
      deviceId: 'SD-0124',
      patientUid: 'patient-a',
      patientName: 'Patient',
    );

    expect(grants, 0);
    expect(database.documents['patientHardwareAccess/patient-a']!['caregiverUids'],
        isEmpty);
    expect(database.documents['patientHardwareAccess/patient-a']!['deviceUid'],
        'device-auth-a');
    expect(database.documents['users/patient-a']!['deviceId'], 'SD-0124');
    expect(database.documents['pairings/request-a']!['status'], 'active');
    expect(database.documents['compartments/SD-0124_comp_10']!['patientUid'],
        'patient-a');
    expect(database.documents['compartments/SD-0124_comp_10']!['deviceId'],
        'SD-0124');
  });
}

// A small in-memory store exercises workflow ordering and failed-sync retries.
// Security authorization is covered independently by the Firebase rule emulator.
class _MemoryFirestore implements FirebaseFirestore {
  final Map<String, Map<String, dynamic>> documents;
  _MemoryFirestore(this.documents);

  @override
  dynamic noSuchMethod(Invocation invocation) {
    if (invocation.memberName == #collection) {
      return _MemoryCollection(this, invocation.positionalArguments.first as String);
    }
    if (invocation.memberName == #batch) return _MemoryBatch(this);
    return super.noSuchMethod(invocation);
  }

  void write(String path, Map<String, dynamic> values, {bool merge = false}) {
    final target = merge ? {...?documents[path]} : <String, dynamic>{};
    for (final entry in values.entries) {
      if (entry.value == FieldValue.delete()) {
        target.remove(entry.key);
      } else {
        target[entry.key] = entry.value == FieldValue.serverTimestamp()
            ? Timestamp.now()
            : entry.value;
      }
    }
    documents[path] = target;
  }
}

class _MemoryQuery implements Query<Map<String, dynamic>> {
  final _MemoryFirestore database;
  final String path;
  final Map<String, dynamic> filters;
  _MemoryQuery(this.database, this.path, [this.filters = const {}]);

  @override
  dynamic noSuchMethod(Invocation invocation) {
    if (invocation.memberName == #where) {
      return _MemoryQuery(database, path, {
        ...filters,
        invocation.positionalArguments.first as String:
            invocation.namedArguments[#isEqualTo],
      });
    }
    if (invocation.memberName == #limit) return this;
    if (invocation.memberName == #get) {
      final docs = <QueryDocumentSnapshot<Map<String, dynamic>>>[];
      for (final entry in database.documents.entries) {
        if (!entry.key.startsWith('$path/') ||
            entry.key.substring(path.length + 1).contains('/')) {
          continue;
        }
        if (filters.entries.every((filter) => entry.value[filter.key] == filter.value)) {
          docs.add(_MemoryQueryDocument(database, entry.key));
        }
      }
      return Future<QuerySnapshot<Map<String, dynamic>>>.value(_MemoryQuerySnapshot(docs));
    }
    return super.noSuchMethod(invocation);
  }
}

class _MemoryCollection extends _MemoryQuery
    implements CollectionReference<Map<String, dynamic>> {
  _MemoryCollection(super.database, super.path);

  @override
  dynamic noSuchMethod(Invocation invocation) {
    if (invocation.memberName == #doc) {
      return _MemoryDocument(database, '$path/${invocation.positionalArguments.first}');
    }
    return super.noSuchMethod(invocation);
  }
}

class _MemoryDocument implements DocumentReference<Map<String, dynamic>> {
  final _MemoryFirestore database;
  final String documentPath;
  _MemoryDocument(this.database, this.documentPath);

  @override
  dynamic noSuchMethod(Invocation invocation) {
    if (invocation.memberName == #id) return documentPath.split('/').last;
    if (invocation.memberName == #path) return documentPath;
    if (invocation.memberName == #get) {
      return Future<DocumentSnapshot<Map<String, dynamic>>>.value(
          _MemoryDocumentSnapshot(database, documentPath));
    }
    if (invocation.memberName == #collection) {
      return _MemoryCollection(database, '$documentPath/${invocation.positionalArguments.first}');
    }
    if (invocation.memberName == #set || invocation.memberName == #update) {
      final args = invocation.positionalArguments;
      final merge = invocation.memberName == #update ||
          (args.length > 1 && (args[1] as SetOptions?)?.merge == true);
      database.write(documentPath, Map<String, dynamic>.from(args.first as Map), merge: merge);
      return Future<void>.value();
    }
    if (invocation.memberName == #delete) {
      database.documents.remove(documentPath);
      return Future<void>.value();
    }
    return super.noSuchMethod(invocation);
  }
}

class _MemoryDocumentSnapshot implements DocumentSnapshot<Map<String, dynamic>> {
  final _MemoryFirestore database;
  final String path;
  _MemoryDocumentSnapshot(this.database, this.path);

  @override
  dynamic noSuchMethod(Invocation invocation) {
    if (invocation.memberName == #id) return path.split('/').last;
    if (invocation.memberName == #exists) return database.documents.containsKey(path);
    if (invocation.memberName == #reference) return _MemoryDocument(database, path);
    if (invocation.memberName == #data) return database.documents[path];
    return super.noSuchMethod(invocation);
  }
}

class _MemoryQueryDocument extends _MemoryDocumentSnapshot
    implements QueryDocumentSnapshot<Map<String, dynamic>> {
  _MemoryQueryDocument(super.database, super.path);
}

class _MemoryQuerySnapshot implements QuerySnapshot<Map<String, dynamic>> {
  final List<QueryDocumentSnapshot<Map<String, dynamic>>> documents;
  _MemoryQuerySnapshot(this.documents);

  @override
  dynamic noSuchMethod(Invocation invocation) {
    if (invocation.memberName == #docs) return documents;
    return super.noSuchMethod(invocation);
  }
}

class _MemoryBatch implements WriteBatch {
  final _MemoryFirestore database;
  final List<void Function()> writes = [];
  _MemoryBatch(this.database);

  @override
  dynamic noSuchMethod(Invocation invocation) {
    if (invocation.memberName == #commit) {
      for (final write in writes) {
        write();
      }
      return Future<void>.value();
    }
    final args = invocation.positionalArguments;
    final ref = args.first as _MemoryDocument;
    if (invocation.memberName == #delete) {
      writes.add(() => database.documents.remove(ref.documentPath));
      return null;
    }
    if (invocation.memberName == #set || invocation.memberName == #update) {
      final merge = invocation.memberName == #update ||
          (args.length > 2 && (args[2] as SetOptions?)?.merge == true);
      writes.add(() => database.write(ref.documentPath,
          Map<String, dynamic>.from(args[1] as Map), merge: merge));
      return null;
    }
    return super.noSuchMethod(invocation);
  }
}
