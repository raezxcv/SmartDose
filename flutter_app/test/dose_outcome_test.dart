import 'package:flutter_test/flutter_test.dart';
import 'package:smartdose/services/dose_outcome.dart';
import 'package:smartdose/services/medication_confirmation_service.dart';
import 'support/memory_firestore.dart';

void main() {
  test('legacy hardware taken with only IR evidence is a release, not intake',
      () {
    final event = {
      'status': 'taken',
      'irVerified': true,
      'sourceEventId': 'SD-0124-event'
    };
    expect(doseOutcome(event), 'dispensed');
    expect(isRecordedIntake(event), isFalse);
    expect(isRecordedIntake({...event, 'patientConfirmedBy': 'patient-a'}),
        isTrue);
    expect(isRecordedIntake({'status': 'taken'}), isTrue);
  });
  test(
      'patient can explicitly confirm legacy sensor release without changing its evidence',
      () async {
    final db = MemoryFirestore({
      'dispensingLogs/legacy': {
        'patientUid': 'patient-a',
        'status': 'taken',
        'irVerified': true,
        'sourceEventId': 'SD-0124-event'
      }
    });
    await MedicationConfirmationService(db).confirmTaken(
        logId: 'legacy', patientUid: 'patient-a', actorUid: 'patient-a');
    expect(db.documents['dispensingLogs/legacy']!['sourceEventId'],
        'SD-0124-event');
    expect(db.documents['dispensingLogs/legacy']!['patientConfirmedBy'],
        'patient-a');
    expect(doseOutcome(db.documents['dispensingLogs/legacy']!), 'taken');
    db.dispose();
  });
}
