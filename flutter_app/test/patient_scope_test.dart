import 'package:flutter_test/flutter_test.dart';
import 'package:smartdose/services/patient_scope.dart';

void main() {
  test('caregiver device controls target the selected linked patient', () {
    expect(
      patientUidForAccount(
        isCaregiver: true,
        currentUid: 'caregiver-a',
        linkedPatientUid: 'stale-patient',
        selectedPatientUid: 'patient-a',
      ),
      'patient-a',
    );
  });

  test('caregiver never falls back to their own account when unlinked', () {
    expect(
      patientUidForAccount(
        isCaregiver: true,
        currentUid: 'caregiver-a',
        linkedPatientUid: ' ',
      ),
      isNull,
    );
    expect(
      patientUidForAccount(
        isCaregiver: true,
        currentUid: 'caregiver-a',
        linkedPatientUid: ' patient-a ',
      ),
      'patient-a',
    );
  });

  test('patient device controls stay on the signed-in patient', () {
    expect(
      patientUidForAccount(
        isCaregiver: false,
        currentUid: 'patient-a',
        selectedPatientUid: 'another-patient',
      ),
      'patient-a',
    );
  });
}
