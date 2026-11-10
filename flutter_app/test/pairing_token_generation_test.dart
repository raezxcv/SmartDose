// Test doubles intentionally implement Firebase's annotated interfaces.
// ignore_for_file: subtype_of_sealed_class

import 'dart:async';
import 'dart:convert';

import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smartdose/features/pairing/services/pairing_service.dart';

void main() {
  late _TokenFirestore database;

  setUp(() => database = _TokenFirestore());

  Future<PairingTokenModel> generate(PairingService service) =>
      service.generatePairingToken(
        patientUid: 'new-patient',
        patientName: 'New Patient',
        patientEmail: 'patient@example.invalid',
      );

  test('new patient receives a matching QR only after the token is saved',
      () async {
    final write = Completer<void>();
    database.write = () => write.future;
    var returned = false;
    final future = generate(PairingService(firestore: database)).then((token) {
      returned = true;
      return token;
    });
    await Future<void>.delayed(Duration.zero);
    expect(returned, isFalse);
    expect(database.writes, hasLength(1));

    write.complete();
    final token = await future;
    final stored = database.writes.single;
    expect(stored.id, token.tokenId);
    expect(stored.data['patientUid'], 'new-patient');
    expect(stored.data['pairingCode'], token.pairingCode);
    expect(stored.data['isUsed'], isFalse);
    expect((stored.data['expiresAt'] as Timestamp).toDate(), token.expiresAt);
    expect(token.pairingCode,
        matches(RegExp(r'^SPD-[2-9A-HJ-NP-Z]{4}-[2-9A-HJ-NP-Z]{4}$')));
    expect(
        jsonDecode(token.qrPayload), containsPair('patientUid', 'new-patient'));
    expect(jsonDecode(token.qrPayload), containsPair('tokenId', stored.id));
  });

  test('denied write surfaces the error instead of returning an unusable QR',
      () async {
    database.write = () async => throw FirebaseException(
        plugin: 'cloud_firestore', code: 'permission-denied');

    await expectLater(
      generate(PairingService(firestore: database)),
      throwsA(isA<FirebaseException>()
          .having((error) => error.code, 'code', 'permission-denied')),
    );
  });

  test('unconfirmed offline write has a bounded wait and no returned token',
      () async {
    final write = Completer<void>();
    database.write = () => write.future;
    final service = PairingService(
      firestore: database,
      pairingTokenWriteTimeout: const Duration(milliseconds: 10),
    );

    await expectLater(generate(service), throwsA(isA<TimeoutException>()));
    write.complete();
  });

  test('retry after a failed write saves a fresh usable token', () async {
    var attempts = 0;
    database.write = () async {
      if (++attempts == 1) {
        throw FirebaseException(plugin: 'cloud_firestore', code: 'unavailable');
      }
    };
    final service = PairingService(firestore: database);
    await expectLater(generate(service), throwsA(isA<FirebaseException>()));

    final token = await generate(service);
    expect(database.writes, hasLength(2));
    expect(database.writes.first.id, isNot(token.tokenId));
    expect(database.writes.last.id, token.tokenId);
    expect(database.writes.last.data['pairingCode'], token.pairingCode);
  });

  test('empty patient identity cannot create a token', () async {
    await expectLater(
      PairingService(firestore: database).generatePairingToken(
        patientUid: '',
        patientName: 'Patient',
        patientEmail: '',
      ),
      throwsStateError,
    );
    expect(database.writes, isEmpty);
  });
}

class _TokenWrite {
  final String id;
  final Map<String, dynamic> data;
  _TokenWrite(this.id, this.data);
}

class _TokenFirestore implements FirebaseFirestore {
  final writes = <_TokenWrite>[];
  Future<void> Function() write = () async {};

  @override
  CollectionReference<Map<String, dynamic>> collection(String path) {
    expect(path, 'pairing_tokens');
    return _TokenCollection(this);
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _TokenCollection implements CollectionReference<Map<String, dynamic>> {
  final _TokenFirestore database;
  _TokenCollection(this.database);

  @override
  DocumentReference<Map<String, dynamic>> doc([String? path]) {
    expect(path, isNotNull);
    return _TokenDocument(database, path!);
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _TokenDocument implements DocumentReference<Map<String, dynamic>> {
  final _TokenFirestore database;
  @override
  final String id;
  _TokenDocument(this.database, this.id);

  @override
  Future<void> set(Map<String, dynamic> data, [SetOptions? options]) {
    database.writes.add(_TokenWrite(id, Map<String, dynamic>.from(data)));
    return database.write();
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}
