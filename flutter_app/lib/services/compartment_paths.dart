/// A slot belongs to one physical dispenser, regardless of its current patient.
String compartmentDocumentId(String deviceId, int slot) {
  final cleanId = deviceId.trim().toUpperCase();
  if (!RegExp(r'^(SD-[A-Z0-9]{3,8}|SMARTDOSE[A-Z0-9_-]*)$').hasMatch(cleanId)) {
    throw ArgumentError('A valid linked SmartDose device is required.');
  }
  if (slot < 1 || slot > 10) {
    throw RangeError.range(slot, 1, 10, 'slot');
  }
  return '${cleanId}_comp_$slot';
}
