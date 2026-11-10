/// Old firmware used "taken" for an IR-confirmed release. Preserve its record
/// while displaying/counting that known hardware event as dispensed.
bool isLegacySensorRelease(Map<String, dynamic> record) =>
    record['status'] == 'taken' &&
    record['irVerified'] == true &&
    record['sourceEventId'] is String &&
    (record['sourceEventId'] as String).isNotEmpty &&
    (record['patientConfirmedBy'] == null ||
        record['patientConfirmedBy'] == '');

String doseOutcome(Map<String, dynamic> record) => isLegacySensorRelease(record)
    ? 'dispensed'
    : (record['status'] as String? ?? 'unknown').toLowerCase();

bool isRecordedIntake(Map<String, dynamic> record) =>
    const ['taken', 'late'].contains(doseOutcome(record));
