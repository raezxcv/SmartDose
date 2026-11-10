import 'dart:async';

import 'package:firebase_core/firebase_core.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:qr_flutter/qr_flutter.dart';
import 'package:smartdose/features/pairing/screens/linked_account_screen.dart';
import 'package:smartdose/features/pairing/screens/pair_caregiver_screen.dart';
import 'package:smartdose/features/pairing/services/pairing_service.dart';

PairingTokenModel tokenFor(String uid) => PairingTokenModel(
      tokenId: 'token-$uid',
      patientUid: uid,
      patientName: 'New patient',
      patientEmail: 'new@example.invalid',
      pairingCode: 'CODE-$uid',
      expiresAt: DateTime.now().add(const Duration(minutes: 10)),
      qrPayload: '{"type":"pairing_token","patientUid":"$uid"}',
    );

class TestPairingService extends PairingService {
  Stream<List<Map<String, dynamic>>> Function(String) relationships =
      (_) => Stream.value([]);
  Future<PairingTokenModel> Function(String) createToken =
      (uid) async => tokenFor(uid);
  int tokensRequested = 0;

  @override
  Stream<List<Map<String, dynamic>>> getConnectedCaregiversStream(String uid) =>
      relationships(uid);
  @override
  Stream<List<Map<String, dynamic>>> getPendingRequestsStream(String uid) =>
      Stream.value([]);
  @override
  Future<PairingTokenModel> generatePairingToken({
    required String patientUid,
    required String patientName,
    required String patientEmail,
  }) {
    tokensRequested++;
    return createToken(patientUid);
  }
}

Widget qrScreen(TestPairingService service, {String? Function()? uid}) =>
    MaterialApp(
        home: PairCaregiverScreen(
      pairingService: service,
      currentUserUid: uid ?? () => 'new-patient',
      patientName: 'New patient',
      patientEmail: 'new@example.invalid',
      loadTimeout: const Duration(seconds: 1),
    ));

Future<void> disposeScreen(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox.shrink());
}

void main() {
  testWidgets('a new unpaired patient displays their saved QR and pairing code',
      (tester) async {
    final service = TestPairingService();
    await tester.pumpWidget(qrScreen(service));
    await tester.pump();
    expect(find.byType(QrImageView), findsOneWidget);
    expect(find.text('CODE-new-patient'), findsOneWidget);
    expect(service.tokensRequested, 1);
    expect(tester.takeException(), isNull);
    await disposeScreen(tester);
  });

  testWidgets(
      'new patient can open their QR from the linked-account empty state',
      (tester) async {
    final service = TestPairingService();
    await tester.pumpWidget(MaterialApp(
        home: LinkedAccountScreen(
      pairingService: service,
      currentUserUid: () => 'new-patient',
      loadTimeout: const Duration(seconds: 1),
    )));
    await tester.pump();
    await tester.ensureVisible(find.text('Display Pairing QR Code'));
    await tester.tap(find.text('Display Pairing QR Code'));
    await tester.pumpAndSettle();
    expect(find.byType(QrImageView), findsOneWidget);
    expect(find.text('CODE-new-patient'), findsOneWidget);
    await disposeScreen(tester);
  });

  testWidgets(
      'a silent pairing lookup stops loading and never invents an invite',
      (tester) async {
    final updates = StreamController<List<Map<String, dynamic>>>();
    final service = TestPairingService()..relationships = (_) => updates.stream;
    await tester.pumpWidget(qrScreen(service));
    await tester.pump(const Duration(seconds: 1));
    expect(find.text('Could not load pairing'), findsOneWidget);
    expect(find.text('Retry'), findsOneWidget);
    expect(find.byType(QrImageView), findsNothing);
    expect(service.tokensRequested, 0);
    await disposeScreen(tester);
    unawaited(updates.close());
  });

  testWidgets(
      'failed pairing lookup offers retry and then displays a fresh patient QR',
      (tester) async {
    final updates = StreamController<List<Map<String, dynamic>>>();
    var attempt = 0;
    final service = TestPairingService()
      ..relationships =
          (_) => ++attempt == 1 ? updates.stream : Stream.value([]);
    await tester.pumpWidget(qrScreen(service));
    updates.addError(FirebaseException(
        plugin: 'cloud_firestore', code: 'permission-denied'));
    await tester.pump();
    expect(find.text('Could not load pairing'), findsOneWidget);
    await tester.tap(find.text('Retry'));
    await tester.pump();
    expect(find.byType(QrImageView), findsOneWidget);
    expect(attempt, 2);
    await disposeScreen(tester);
    unawaited(updates.close());
  });

  testWidgets(
      'token creation timeout displays retry and ignores the late token',
      (tester) async {
    final pending = Completer<PairingTokenModel>();
    var attempt = 0;
    final service = TestPairingService()
      ..createToken = (uid) =>
          ++attempt == 1 ? pending.future : Future.value(tokenFor(uid));
    await tester.pumpWidget(qrScreen(service));
    await tester.pump();
    await tester.pump(const Duration(seconds: 1));
    expect(find.text('Retry QR code'), findsOneWidget);
    expect(find.byType(QrImageView), findsNothing);
    await tester.tap(find.text('Retry QR code'));
    await tester.pump();
    expect(find.byType(QrImageView), findsOneWidget);
    pending.complete(tokenFor('late-old-token'));
    await tester.pump();
    expect(find.text('CODE-late-old-token'), findsNothing);
    expect(find.text('CODE-new-patient'), findsOneWidget);
    await disposeScreen(tester);
  });

  testWidgets('denied token creation shows a visible patient message and retry',
      (tester) async {
    var attempt = 0;
    final service = TestPairingService()
      ..createToken = (uid) async {
        if (++attempt == 1) {
          throw FirebaseException(
              plugin: 'cloud_firestore', code: 'permission-denied');
        }
        return tokenFor(uid);
      };
    await tester.pumpWidget(qrScreen(service));
    await tester.pump();
    expect(find.textContaining('Sign in again as the patient'), findsOneWidget);
    await tester.tap(find.text('Retry QR code'));
    await tester.pump();
    expect(find.byType(QrImageView), findsOneWidget);
    await disposeScreen(tester);
  });

  testWidgets(
      'a connected patient keeps the existing caregiver instead of a new invite',
      (tester) async {
    final service = TestPairingService()
      ..relationships = (_) => Stream.value([
            {
              'status': 'active',
              'caregiverName': 'Existing caregiver',
              'caregiverEmail': 'caregiver@example.invalid'
            }
          ]);
    await tester.pumpWidget(qrScreen(service));
    await tester.pump();
    expect(find.text('Caregiver Connected'), findsOneWidget);
    expect(find.byType(QrImageView), findsNothing);
    expect(service.tokensRequested, 0);
    await disposeScreen(tester);
  });

  testWidgets(
      'switching patient accounts discards a late token from the old patient',
      (tester) async {
    var uid = 'old-patient';
    final pending = Completer<PairingTokenModel>();
    final service = TestPairingService()
      ..createToken = (patientUid) => patientUid == 'old-patient'
          ? pending.future
          : Future.value(tokenFor(patientUid));
    await tester.pumpWidget(qrScreen(service, uid: () => uid));
    await tester.pump();
    uid = 'new-patient';
    await tester.pumpWidget(qrScreen(service, uid: () => uid));
    await tester.pump();
    expect(find.text('CODE-new-patient'), findsOneWidget);
    pending.complete(tokenFor('old-patient'));
    await tester.pump();
    expect(find.text('CODE-old-patient'), findsNothing);
    expect(find.text('CODE-new-patient'), findsOneWidget);
    await disposeScreen(tester);
  });

  testWidgets('linked-account lookup has a bounded error and retry state',
      (tester) async {
    final updates = StreamController<List<Map<String, dynamic>>>();
    final service = TestPairingService()..relationships = (_) => updates.stream;
    await tester.pumpWidget(MaterialApp(
        home: LinkedAccountScreen(
      pairingService: service,
      currentUserUid: () => 'new-patient',
      loadTimeout: const Duration(seconds: 1),
    )));
    await tester.pump(const Duration(seconds: 1));
    expect(find.textContaining('Checking your linked account took too long'),
        findsOneWidget);
    expect(find.text('Retry'), findsOneWidget);
    expect(find.text('Display Pairing QR Code'), findsNothing);
    await disposeScreen(tester);
    unawaited(updates.close());
  });
}
