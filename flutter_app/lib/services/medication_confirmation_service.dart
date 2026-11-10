import 'package:cloud_firestore/cloud_firestore.dart';
import 'dose_outcome.dart';

class MedicationConfirmationService {
  final FirebaseFirestore firestore;
  final Duration timeout;
  MedicationConfirmationService(this.firestore,
      {this.timeout = const Duration(seconds: 10)});

  Future<void> confirmTaken(
      {required String logId,
      required String patientUid,
      required String actorUid}) async {
    if (actorUid != patientUid || logId.isEmpty || logId.contains('/')) {
      throw StateError('Only the patient can confirm medication taken.');
    }
    final reference = firestore.collection('dispensingLogs').doc(logId);
    final snapshot = await reference
        .get(const GetOptions(source: Source.server))
        .timeout(timeout);
    final record = snapshot.data();
    if (record?['patientUid'] != patientUid) {
      throw StateError('The medication record belongs to a different patient.');
    }
    if (record?['status'] == 'taken' &&
        record?['patientConfirmedBy'] == actorUid) {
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
  }
}
