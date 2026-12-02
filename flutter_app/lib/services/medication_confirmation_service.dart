import 'dart:async';
import 'dart:convert';
import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:http/http.dart' as http;
import 'dose_outcome.dart';

typedef ServerConfirmTaken = Future<void> Function({
  required String logId,
  required String patientUid,
  required String actorUid,
});

const String _workerConfirmTakenUrl =
    'https://smartdose-p0sx.onrender.com/confirm-taken';

Future<void> confirmDoseTakenViaServer({
  required String logId,
  required String patientUid,
  required String actorUid,
}) async {
  final user = FirebaseAuth.instance.currentUser;
  if (user == null || user.uid != actorUid || actorUid != patientUid) {
    throw StateError('Only the patient can confirm medication taken.');
  }
  final idToken = await user.getIdToken();
  if (idToken == null || idToken.isEmpty) {
    throw FirebaseException(
      plugin: 'smartdose_worker',
      code: 'unauthenticated',
      message: 'Authentication token unavailable.',
    );
  }
  final response = await http
      .post(
        Uri.parse(_workerConfirmTakenUrl),
        headers: {
          'Authorization': 'Bearer $idToken',
          'Content-Type': 'application/json',
        },
        body: jsonEncode({'logId': logId}),
      )
      .timeout(const Duration(seconds: 25));
  if (response.statusCode >= 200 && response.statusCode < 300) {
    return;
  }
  if (response.statusCode == 409) {
    throw StateError('Only a dispensed dose can be marked taken.');
  }
  if (response.statusCode == 401 || response.statusCode == 403) {
    throw StateError('Only the patient can confirm medication taken.');
  }
  throw FirebaseException(
    plugin: 'smartdose_worker',
    code: 'http-${response.statusCode}',
    message: 'Server confirmation failed (${response.statusCode}).',
  );
}

class MedicationConfirmationService {
  final FirebaseFirestore firestore;
  final Duration timeout;
  final ServerConfirmTaken? serverConfirm;
  MedicationConfirmationService(
    this.firestore, {
    this.timeout = const Duration(seconds: 10),
    this.serverConfirm,
  });

  Future<void> confirmTaken(
      {required String logId,
      required String patientUid,
      required String actorUid}) async {
    if (actorUid != patientUid || logId.isEmpty || logId.contains('/')) {
      throw StateError('Only the patient can confirm medication taken.');
    }
    final reference = firestore.collection('dispensingLogs').doc(logId);
    try {
      final snapshot = await reference
          .get(const GetOptions(source: Source.server))
          .timeout(timeout);
      final record = snapshot.data();
      if (record?['patientUid'] != patientUid) {
        throw StateError('The medication record belongs to a different patient.');
      }
      if (record?['status'] == 'taken' &&
          record?['patientConfirmedBy'] == actorUid) {
        if (serverConfirm != null) {
          unawaited(serverConfirm!(
                  logId: logId, patientUid: patientUid, actorUid: actorUid)
              .catchError((Object _) {}));
        }
        return;
      }
      if (record == null || doseOutcome(record) != 'dispensed') {
        throw StateError('Only a dispensed dose can be marked taken.');
      }
      await reference.update({
        'status': 'taken',
        'patientConfirmedBy': actorUid,
        'patientConfirmedAt': FieldValue.serverTimestamp()
      }).timeout(timeout);
      if (serverConfirm != null) {
        unawaited(serverConfirm!(
                logId: logId, patientUid: patientUid, actorUid: actorUid)
            .catchError((Object _) {}));
      }
    } on FirebaseException {
      if (serverConfirm == null) rethrow;
      await serverConfirm!(
          logId: logId, patientUid: patientUid, actorUid: actorUid);
    } on TimeoutException {
      if (serverConfirm == null) rethrow;
      await serverConfirm!(
          logId: logId, patientUid: patientUid, actorUid: actorUid);
    }
  }
}
