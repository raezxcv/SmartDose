/// Selects the patient a signed-in account is currently viewing.
/// This chooses UI context only; Firebase rules enforce access separately.
String? patientUidForAccount({
  required bool isCaregiver,
  String? currentUid,
  String? linkedPatientUid,
  String? selectedPatientUid,
}) {
  String? nonEmpty(String? value) {
    final trimmed = value?.trim();
    return trimmed == null || trimmed.isEmpty ? null : trimmed;
  }

  if (isCaregiver) {
    return nonEmpty(selectedPatientUid) ?? nonEmpty(linkedPatientUid);
  }
  return nonEmpty(currentUid);
}
