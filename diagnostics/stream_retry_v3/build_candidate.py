"""Create a LOCAL experiment from M2; NEVER uploads or alters the baseline.

The output copies private local settings into .tools and must not be shared.
This experimental candidate is not verified for medication use.
"""
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / 'SmartDose_Pi_BoundedMemoryCandidate'
OUT = ROOT / '.tools' / 'SmartDose_Pi_StreamCandidate'
source = (BASE / 'SmartDose_Pi_BoundedMemoryCandidate.ino').read_text(encoding='utf-8')


def once(before, after):
    global source
    if source.count(before) != 1:
        raise ValueError('missing or ambiguous patch anchor')
    source = source.replace(before, after, 1)


def replace_in_function(signature, before, after):
    global source
    start = source.index(signature)
    open_brace = source.index('{', start)
    depth = 0
    for end in range(open_brace, len(source)):
        if source[end] == '{': depth += 1
        if source[end] == '}':
            depth -= 1
            if not depth: break
    else: raise ValueError('unclosed function')
    section = source[start:end + 1]
    if section.count(before) != 1:
        raise ValueError('missing or ambiguous function patch')
    source = source[:start] + section.replace(before, after, 1) + source[end + 1:]


reader = (ROOT / 'diagnostics/stream_retry_v3/reader.h').read_text(encoding='utf-8').replace('#pragma once\n', '')
schema = (ROOT / 'diagnostics/stream_retry_v3/schema.h').read_text(encoding='utf-8').replace('#pragma once\n', '')
helper = r'''
// Fixed-length JSON response experiment. No write or dose is retried here.
struct JsonReadClock { uint32_t operator()() const { return millis(); } };
struct JsonReadYield { void operator()() const { vTaskDelay(1); } };
bool readFixedJson(HTTPClient& http, WiFiClientSecure& client, JsonDocument& doc,
                   uint8_t* parseCode = nullptr, bool requireEtag = false) {
  const size_t length = stream_retry_v3::validHeaders(http, requireEtag);
  if (!length) { if (parseCode) *parseCode = uint8_t(DeserializationError::IncompleteInput); return false; }
  // Bound socket operations too; transport may still block beyond a software
  // deadline on some ESP core versions, so verify on the actual device.
  client.setConnectionTimeout(2500);
  stream_retry_v3::Reader<WiFiClientSecure, JsonReadClock, JsonReadYield> reader(
      client, length, millis(), 5000, 15000, JsonReadClock{}, JsonReadYield{});
  DeserializationError error = deserializeJson(doc, reader);
  if (parseCode) *parseCode = uint8_t(error.code());
  const bool ok = !error && !doc.overflowed() && reader.finish();
  if (!ok) {
    if (parseCode && !error) *parseCode = uint8_t(DeserializationError::IncompleteInput);
    doc.clear();
  }
  return ok;
}
'''
once('bool ensureFirebaseAuth() {', reader + '\n' + schema + '\n' + helper + '\nbool ensureFirebaseAuth() {')

for sig in ('bool firestoreGet(const String& path, JsonDocument& doc) {',
            'bool rtdbGet(const String& path, JsonDocument& doc) {'):
    replace_in_function(sig, '  int code = http.GET();', '  http.collectAllHeaders(true);\n  int code = http.GET();')
    replace_in_function(sig, '''    DeserializationError parseError = deserializeJson(doc, http.getStream());
    if (configProbeActive) configProbeWork.configProbeParse = uint8_t(parseError.code());
    ok = !parseError;''', '''    uint8_t parseCode = 0;
    ok = readFixedJson(http, client, doc, &parseCode);
    if (configProbeActive) configProbeWork.configProbeParse = parseCode;''')

replace_in_function('bool claimHardwareCommand(const String& path, JsonDocument& command) {',
    '  const char* headers[] = {"ETag"};\n  http.collectHeaders(headers, 1); http.addHeader("X-Firebase-ETag", "true");',
    '  http.collectAllHeaders(true); http.addHeader("X-Firebase-ETag", "true");')
replace_in_function('bool claimHardwareCommand(const String& path, JsonDocument& command) {',
    '  bool parsed = code == 200 && !deserializeJson(command, http.getStream());',
    '  bool parsed = code == 200 && readFixedJson(http, client, command, nullptr, true);')

replace_in_function('bool cloudReadCompartmentBatch(DynamicJsonDocument& response) {',
    '  int code = http.POST(body);', '  http.collectAllHeaders(true);\n  int code = http.POST(body);')
replace_in_function('bool cloudReadCompartmentBatch(DynamicJsonDocument& response) {', '''      DeserializationError parseError = deserializeJson(response, http.getStream());
      configProbeWork.configProbeParse = uint8_t(parseError.code());
      ok = !parseError && !response.overflowed();
      if (!parseError && response.overflowed())
        configProbeWork.configProbeParse = uint8_t(DeserializationError::NoMemory);''', '''      ok = readFixedJson(http, client, response, &configProbeWork.configProbeParse);''')

# Keep non-schedule query behavior (including the SMS queue) unchanged.
sig = '''bool cloudRunQuery(const String& collection, const String& owner, DynamicJsonDocument& response,
                   const char* status, bool activeOnly, size_t deferredCapacity) {'''
start = source.index(sig)
brace = source.index('{', start); depth = 0
for end in range(brace, len(source)):
    if source[end] == '{': depth += 1
    if source[end] == '}':
        depth -= 1
        if not depth: break
else: raise ValueError('unclosed query function')
original = source[start:end + 1]
legacy = original.replace('bool cloudRunQuery(', 'bool cloudRunQueryLegacy(', 1)
candidate = original
candidate = candidate.replace('  DynamicJsonDocument request(2048);',
    '  if (collection != "schedules") return cloudRunQueryLegacy(collection, owner, response, status, activeOnly, deferredCapacity);\n  scheduleQueryMalformed = false;\n  String body;\n  {\n  DynamicJsonDocument request(2048);', 1)
candidate = candidate.replace('  String body; serializeJson(request, body);', '''  const size_t wanted = measureJson(request);
  const size_t written = serializeJson(request, body);
  if (request.overflowed() || filters.size() != 3 || !wanted || written != wanted || body.length() != wanted) return false;
  } // Release the request pool before the TLS handshake.''', 1)
candidate = candidate.replace('  int code = http.POST(body); checkFirebaseAuthResponse(code);',
    '  http.collectAllHeaders(true);\n  int code = http.POST(body); checkFirebaseAuthResponse(code);', 1)
candidate = candidate.replace('    response = DynamicJsonDocument(deferredCapacity);', '''    response = DynamicJsonDocument(16384);
#if ARDUINOJSON_VERSION_MAJOR < 7
    if (response.capacity() < 16384) response = DynamicJsonDocument(12288);
#endif''', 1)
candidate = candidate.replace('    if (response.capacity() < deferredCapacity) {', '    if (response.capacity() < 12288) {', 1)
candidate = candidate.replace('    if (response.capacity() < 12288) {\n      piGatewayRecordParseFailure();',
    '    if (response.capacity() < 12288) {\n      scheduleQueryMalformed = true;\n      piGatewayRecordParseFailure();', 1)
candidate = candidate.replace('  bool ok = code == 200 && !deserializeJson(response, http.getStream()) && !response.overflowed();',
    '  bool ok = code == 200 && readFixedJson(http, client, response);', 1)
candidate = candidate.replace('  if (code == 200 && !ok) piGatewayRecordParseFailure();',
    '  if (code == 200 && !ok) { scheduleQueryMalformed = true; piGatewayRecordParseFailure(); }', 1)
if candidate == original or any(candidate.count(anchor) != 1 for anchor in ('http.collectAllHeaders(true);', 'readFixedJson(http, client, response)', 'filters.size() != 3')):
    raise ValueError('schedule query patch failed')
source = source[:start] + 'static bool scheduleQueryMalformed = false;\n' + legacy + '\n\n' + candidate + source[end + 1:]

once('void queueOfflineScheduleCache(JsonDocument& documents, const String& owner) {\n  static ScheduleCacheUpdate update = {};', '''// Worker owns this reusable transfer; NVS remains owned by the main task.
static ScheduleCacheUpdate scheduleCacheTransfer = {};
void invalidateOfflineScheduleCache() {
  scheduleCacheTransfer = {};
  if (scheduleCacheQueue) xQueueOverwrite(scheduleCacheQueue, &scheduleCacheTransfer);
}
void queueOfflineScheduleCache(JsonDocument& documents, const String& owner) {
  ScheduleCacheUpdate& update = scheduleCacheTransfer;''')
replace_in_function('void queueOfflineScheduleCache(JsonDocument& documents, const String& owner) {',
    '  if (!rtdbGet("/hardware/" + DEVICE_ID + "/dispatched/" + day, dispatched)) {',
    '  if (!rtdbGet("/hardware/" + DEVICE_ID + "/dispatched/" + day, dispatched) || !stream_retry_v3::validDispatchedDay(dispatched)) {')

replace_in_function('void checkAndExecuteDueSchedules() {',
    '  if (!cloudRunQuery("schedules", owner, schedules, nullptr, true, 49152)) return;', '''  if (!cloudRunQuery("schedules", owner, schedules, nullptr, true, 49152)) {
    if (scheduleQueryMalformed) invalidateOfflineScheduleCache();
    return;
  }
  if (!stream_retry_v3::validScheduleQuery(schedules, [&](JsonObject document) {
        ScheduleSnapshot candidate = {};
        return readCloudSchedule(document, candidate) && candidate.active &&
            !strcmp(candidate.patientUid, owner.c_str()) && !strcmp(candidate.deviceId, DEVICE_ID.c_str());
      })) { invalidateOfflineScheduleCache(); return; }''')
replace_in_function('void checkAndExecuteDueSchedules() {',
    '    if (!rtdbGet(dedupPath, alreadyDispatched)) return;',
    '    if (!rtdbGet(dedupPath, alreadyDispatched) || !stream_retry_v3::validDispatchMarker(alreadyDispatched)) return;')
replace_in_function('void checkAndExecuteDueSchedules() {',
    '    if (!rtdbGet(dedupPath, prior) || (prior.is<bool>() && prior.as<bool>())) continue;',
    '    if (!rtdbGet(dedupPath, prior) || !stream_retry_v3::validDispatchMarker(prior)) return;\n    if (prior.is<bool>() && prior.as<bool>()) continue;')

once('first = "MEMFIX M2" + attempt;', 'first = "STREAM V3" + attempt;')
OUT.mkdir(parents=True, exist_ok=True)
(OUT / 'SmartDose_Pi_StreamCandidate.ino').write_text(source, encoding='utf-8', newline='\n')
shutil.copyfile(BASE / 'SmartDoseGatewaySecrets.h', OUT / 'SmartDoseGatewaySecrets.h')
print('Local experimental candidate generated; not uploaded.')
