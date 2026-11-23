"""Create an isolated private candidate. Never edits the source or deploys."""
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'SmartDose_Pi_ConfigProbeV2' / 'SmartDose_Pi_ConfigProbeV2.ino'
TARGET = ROOT / 'SmartDose_Pi_MemoryCandidate'


def once(text, old, new):
    if text.count(old) != 1:
        raise ValueError('Unexpected source structure; no output written')
    return text.replace(old, new, 1)


def transform(text):
    text = once(text, 'first = "MEM KB" + attempt;', 'first = "MEMFIX M1" + attempt;')
    text = once(text, 'bool cloudReadCompartmentBatch(JsonDocument& response) {',
                'bool cloudReadCompartmentBatch(DynamicJsonDocument& response) {')
    old = '''  DynamicJsonDocument request(3072);
  JsonArray documents = request["documents"].to<JsonArray>();
  const String prefix = "projects/" + PROJECT_ID + "/databases/(default)/documents/compartments/";
  for (int slot = 1; slot <= 10; slot++) documents.add(prefix + DEVICE_ID + "_comp_" + String(slot));
  JsonArray mask = request["mask"]["fieldPaths"].to<JsonArray>();
  for (const char* field : {"patientUid", "deviceId", "compartmentNumber", "stockCount", "medicationName", "dosage"}) mask.add(field);
  String body; serializeJson(request, body);
  WiFiClientSecure client; HTTPClient http;'''
    new = '''  String body;
  {
    DynamicJsonDocument request(3072);
#if ARDUINOJSON_VERSION_MAJOR < 7
    if (request.capacity() < 3072) { configProbeRecord(4); return false; }
#endif
    JsonArray documents = request["documents"].to<JsonArray>();
    const String prefix = "projects/" + PROJECT_ID + "/databases/(default)/documents/compartments/";
    for (int slot = 1; slot <= 10; slot++) documents.add(prefix + DEVICE_ID + "_comp_" + String(slot));
    JsonArray mask = request["mask"]["fieldPaths"].to<JsonArray>();
    for (const char* field : {"patientUid", "deviceId", "compartmentNumber", "stockCount", "medicationName", "dosage"}) mask.add(field);
    const size_t expected = measureJson(request);
    const size_t serialized = serializeJson(request, body);
    // Never send a partial list or truncated body if memory allocation fails.
    if (request.overflowed() || documents.size() != 10 || mask.size() != 6 ||
        expected == 0 || serialized != expected || body.length() != expected) {
      configProbeRecord(4); return false;
    }
  } // Release the request pool before opening the TLS connection.
  WiFiClientSecure client; HTTPClient http;'''
    text = once(text, old, new)
    old = '''  bool ok = false;
  if (code == 200) {
    DeserializationError parseError = deserializeJson(response, http.getStream());
    configProbeWork.configProbeParse = uint8_t(parseError.code());
    ok = !parseError;
  }
  if (!ok) configProbeRecord(code == 200 ? 6 : 5);'''
    new = '''  bool ok = false;
  if (code == 200) {
    // ArduinoJson 6 allocates this pool immediately. Defer it until the TLS
    // handshake and HTTP headers succeed, while keeping full original capacity.
    response = DynamicJsonDocument(24576);
    bool allocated = true;
#if ARDUINOJSON_VERSION_MAJOR < 7
    allocated = response.capacity() >= 24576;
#endif
    if (!allocated) {
      configProbeWork.configProbeParse = uint8_t(DeserializationError::NoMemory);
    } else {
      DeserializationError parseError = deserializeJson(response, http.getStream());
      configProbeWork.configProbeParse = uint8_t(parseError.code());
      ok = !parseError && !response.overflowed();
      if (!parseError && response.overflowed())
        configProbeWork.configProbeParse = uint8_t(DeserializationError::NoMemory);
    }
  }
  if (!ok) configProbeRecord(code == 200 ? 6 : 5);'''
    text = once(text, old, new)
    text = once(text, '''  DynamicJsonDocument documents(24576);
  if (!cloudReadCompartmentBatch(documents)) return false;''', '''  {
  DynamicJsonDocument documents(0);
  if (!cloudReadCompartmentBatch(documents)) return false;''')
    text = once(text, '''  if (!completeCloudCompartmentSet(seen)) { configProbeRecord(7); return false; }
  if (!verifyHardwareAccess() || trustedPatientUid != owner)''', '''  if (!completeCloudCompartmentSet(seen)) { configProbeRecord(7); return false; }
  } // The verified values were copied into update; free JSON before owner recheck.
  if (!verifyHardwareAccess() || trustedPatientUid != owner)''')
    return text


def main():
    source = BASE.read_text(encoding='utf8')
    result = transform(source)
    if TARGET.exists():
        raise SystemExit('Target exists; no files overwritten')
    TARGET.mkdir()
    (TARGET / '.gitignore').write_text('*\n', encoding='utf8')
    (TARGET / 'SmartDose_Pi_MemoryCandidate.ino').write_text(result, encoding='utf8', newline='\n')
    shutil.copyfile(BASE.with_name('SmartDoseGatewaySecrets.h'), TARGET / 'SmartDoseGatewaySecrets.h')
    print('Isolated private candidate created; no deployment performed.')


if __name__ == '__main__':
    main()
