"""Build a local candidate; never upload or contact a device."""
from pathlib import Path
from test_config_probe_static import function_source

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / '.tools/SmartDose_Pi_OwnerMaskCandidate/SmartDose_Pi_OwnerMaskCandidate.ino'
DEST = ROOT / '.tools/SmartDose_Pi_ScopedCommandsCandidate/SmartDose_Pi_ScopedCommandsCandidate.ino'


def replace_once(source, before, after):
    if source.count(before) != 1: raise ValueError('unexpected source; refusing candidate')
    return source.replace(before, after, 1)


def derive(source):
    before = '''  DynamicJsonDocument access(4096);
  if (configProbeActive) configProbeWork.configProbeAccess = 2;
  if (!rtdbGet("/hardware/" + DEVICE_ID + "/access", access) ||
      !access["patientUid"].is<const char*>()) {
    if (configProbeActive) configProbeCaptureMemory();
    return false;
  }
  String owner = access["patientUid"].as<String>();'''
    after = '''  String owner;
  {
    DynamicJsonDocument access(4096);
    if (configProbeActive) configProbeWork.configProbeAccess = 2;
    if (!rtdbGet("/hardware/" + DEVICE_ID + "/access", access) ||
        !access["patientUid"].is<const char*>()) {
      if (configProbeActive) configProbeCaptureMemory();
      return false;
    }
    owner = access["patientUid"].as<String>();
  } // Release RTDB JSON before device-document TLS handshake.
'''.rstrip()
    source = replace_once(source, before, after)
    helper = '''// Read pending IDs only. Allocate the parse pool after the TLS handshake and
// discard the document before the owner check, claim, or configuration read.
bool readPendingCommandIds(const String& base, String (&ids)[10], size_t& count) {
  count = 0;
  if (WiFi.status() != WL_CONNECTED) return false;
  WiFiClientSecure client; HTTPClient http;
  if (!beginFirebaseRequest(http, client, rtdbUrl(base + "?orderBy=%22status%22&equalTo=%22pending%22&limitToFirst=10"))) return false;
  http.collectAllHeaders(true);
  int code = http.GET();
  checkFirebaseAuthResponse(code);
  bool ok = false;
  if (code == 200) {
    DynamicJsonDocument pending(8192);
#if ARDUINOJSON_VERSION_MAJOR < 7
    if (pending.capacity() < 8192) { http.end(); return false; }
#endif
    ok = readFixedJson(http, client, pending);
    if (!ok) piGatewayRecordParseFailure();
    if (ok && !pending.isNull()) {
      if (!pending.is<JsonObject>() || pending.size() > 10) ok = false;
      else for (JsonPair item : pending.as<JsonObject>()) {
        String id = item.key().c_str();
        if (!id.length() || id.length() >= sizeof(cloudRequest.commandId)) continue;
        ids[count++] = id;
      }
    }
  }
  http.end();
  return ok;
}

'''
    source = replace_once(source, 'void checkHardwareCommands() {', helper + 'void checkHardwareCommands() {')
    before = '''  DynamicJsonDocument pending(8192);
  if (!rtdbGet(base + "?orderBy=%22status%22&equalTo=%22pending%22&limitToFirst=10", pending)) return;
  if (pending.isNull() || (pending.is<JsonObject>() && pending.size() == 0)) return;
  if (!pending.is<JsonObject>() || !verifyHardwareAccess()) return;
  if (cloudQueueHasUnfinishedCommand()) return; // Never start another action after an unknown prior outcome.
  const String owner = trustedPatientUid;
  for (JsonPair item : pending.as<JsonObject>()) {
    String id = item.key().c_str();
    if (!id.length() || id.length() >= sizeof(cloudRequest.commandId)) continue;
    DynamicJsonDocument command(2048);
    if (!claimHardwareCommand(base + "/" + id, command)) continue;
    HardwareRequest request = {};
    cloudCopy(request.commandId, sizeof(request.commandId), id);
    cloudCopy(request.patientUid, sizeof(request.patientUid), command["patientUid"].as<String>());
    String type = command["type"] | "";
    double requested = command["requestedAt"] | 0.0;
    double age = double(time(nullptr)) * 1000.0 - requested;
    String error;'''
    after = '''  String ids[10]; size_t count = 0;
  if (!readPendingCommandIds(base, ids, count) || !count || !verifyHardwareAccess()) return;
  if (cloudQueueHasUnfinishedCommand()) return; // Never start another action after an unknown prior outcome.
  const String owner = trustedPatientUid;
  for (size_t i = 0; i < count; ++i) {
    String id = ids[i];
    HardwareRequest request = {};
    String error;
    double requested = 0;
    {
    DynamicJsonDocument command(2048);
    // A failed CAS may have committed despite a lost response. Stop this scan.
    if (!claimHardwareCommand(base + "/" + id, command)) return;
    cloudCopy(request.commandId, sizeof(request.commandId), id);
    cloudCopy(request.patientUid, sizeof(request.patientUid), command["patientUid"].as<String>());
    String type = command["type"] | "";
    requested = command["requestedAt"] | 0.0;
    double age = double(time(nullptr)) * 1000.0 - requested;'''
    source = replace_once(source, before, after)
    source = replace_once(source, '    else error = "Unsupported command type.";\n    if (error.isEmpty() && request.kind',
                          '    else error = "Unsupported command type.";\n    } // Release claimed JSON before fetching configuration.\n    if (error.isEmpty() && request.kind')
    return source


if __name__ == '__main__':
    DEST.parent.mkdir(parents=True, exist_ok=True)
    DEST.write_text(derive(SOURCE.read_text(encoding='utf-8')), encoding='utf-8', newline='\n')
    print('Local candidate generated; no upload performed.')
