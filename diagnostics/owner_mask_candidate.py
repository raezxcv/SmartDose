"""Construct a local-only test candidate; never upload or contact devices."""
from test_config_probe_static import function_source


def derive(source):
    before = function_source(source, 'fetchPatientUid')
    expected = '''bool fetchPatientUid() {
  DynamicJsonDocument document(4096);
  if (!firestoreGet("devices/" + DEVICE_ID, document)) { hardwareAccessReady = false; return false; }
  JsonObject fields = document["fields"].as<JsonObject>();
  patientUid = fsString(fields, "patientUid");
  return true;
}'''
    after = '''bool fetchPatientUid() {
  // Only patientUid is needed for authorization; the full device document
  // nearly fills the previous pool. Continue to verify RTDB ownership too.
  DynamicJsonDocument document(2048);
#if ARDUINOJSON_VERSION_MAJOR < 7
  if (document.capacity() < 2048) { hardwareAccessReady = false; return false; }
#endif
  if (!firestoreGet("devices/" + DEVICE_ID + "?mask.fieldPaths=patientUid", document)) { hardwareAccessReady = false; return false; }
  JsonObject fields = document["fields"].as<JsonObject>();
  patientUid = fsString(fields, "patientUid");
  return true;
}'''
    if before != expected or source.count(before) != 1:
        raise ValueError('Owner fetch changed; refusing to derive candidate')
    return source.replace(before, after, 1)
