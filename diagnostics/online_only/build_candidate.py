"""Build an isolated test candidate, with no access to devices or network.

Output contains the local private settings; never share it. This candidate
has not been clinically or physically validated and is not a release.
"""
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'diagnostics'))
from test_config_probe_static import function_source

BASE = ROOT / '.tools/SmartDose_Pi_StreamCandidate'
OUT = ROOT / '.tools/SmartDose_Pi_OnlineCandidate'
source = (BASE / 'SmartDose_Pi_StreamCandidate.ino').read_text(encoding='utf8')
patch_blocks = []


def once(old, new):
    global source
    if source.count(old) != 1:
        raise ValueError('expected one exact candidate anchor')
    patch_blocks.append({'before': old, 'after': new})
    source = source.replace(old, new, 1)


def replace_function(name, replacement):
    once(function_source(source, name), replacement)


once('  uint32_t scheduledMinute;\n  char commandId[129];',
     '  uint32_t scheduledMinute;\n  bool scheduleGatewayConfirmed;\n'
     '  uint32_t scheduleGatewayConfirmedAt;\n  char commandId[129];')

replace_function('checkOfflineSchedules', '''void checkOfflineSchedules() {
  // Keep the existing cadence for handling cache queue messages, but do not
  // start a dose from an offline cache. Saved claims and cache stay in NVS.
  if (millis() - lastOfflineScheduleTick < 1000 || isOperationActive) return;
  lastOfflineScheduleTick = millis();
  applyWorkflowScheduleCache();
}''')

old = '''  snapshot.offlineScheduleReady = localScheduleCacheReady && utc >= localScheduleCache.syncedUtc &&
      utc - localScheduleCache.syncedUtc <= 86400UL &&
      !strcmp(localScheduleCache.patientUid, localPatientUid.c_str());
  snapshot.offlineScheduleCount = localScheduleCacheReady ? localScheduleCache.count : 0;
  snapshot.offlineScheduleSyncedUtc = localScheduleCacheReady ? localScheduleCache.syncedUtc : 0;'''
once(old, '''  // Offline automatic schedules are intentionally disabled. Preserve records.
  snapshot.offlineScheduleReady = false;
  snapshot.offlineScheduleCount = 0;
  snapshot.offlineScheduleSyncedUtc = 0;''')

old_invalidation = function_source(source, 'invalidateOfflineScheduleCache')
replace_function('invalidateOfflineScheduleCache', '''void invalidateOfflineScheduleCache() {
  // The online-only candidate never executes a cached schedule. Do not clear
  // saved cache or claims merely because a remote query was malformed.
}''')

once('''  if (!cloudRunQuery("schedules", owner, schedules, nullptr, true, 49152)) {
    if (scheduleQueryMalformed) invalidateOfflineScheduleCache();
    return;
  }''', '''  if (!cloudRunQuery("schedules", owner, schedules, nullptr, true, 49152)) return;''')
once('''      })) { invalidateOfflineScheduleCache(); return; }''',
     '''      })) return;''')

guard = (ROOT / 'diagnostics/online_only/gateway_proof.h').read_text(encoding='utf8')
guard = guard.replace('#pragma once\n', '', 1)
once('void processHardwareRequest() {', guard + '\nvoid processHardwareRequest() {')

once('''bool executeDispenseCycle(int slot, int quantity, String triggerType, String scheduleId);''',
     '''bool executeDispenseCycle(int slot, int quantity, String triggerType, String scheduleId,
    bool scheduleGatewayConfirmed = false, uint32_t scheduleGatewayConfirmedAt = 0);''')
once('''bool executeDispenseCycle(int slot, int quantity, String triggerType, String scheduleId) {''',
     '''bool executeDispenseCycle(int slot, int quantity, String triggerType, String scheduleId,
    bool scheduleGatewayConfirmed, uint32_t scheduleGatewayConfirmedAt) {''')

before = '''  } else {
    activeCommandId = request.commandId;
    if (request.kind == HW_RESUME_SCHEDULES) {'''
after = '''  } else if (request.kind == HW_SCHEDULE &&
             !online_only::freshGatewayProof(request.scheduleGatewayConfirmed,
                 request.scheduleGatewayConfirmedAt, millis(), WiFi.status() == WL_CONNECTED)) {
    strlcpy(result.error, "Schedule paused: recent Pi and cloud connection not confirmed; no action performed.", sizeof(result.error));
    showLocalNotice("Schedule paused", "No dose released", 5000);
    Serial.println("[Schedule] Pi/cloud confirmation expired; no dose released.");
    // The cloud dispatch marker remains set: do not retry this occurrence.
    // This experimental path currently has no durable app-visible alert.
  } else {
    activeCommandId = request.commandId;
    if (request.kind == HW_RESUME_SCHEDULES) {'''
once(before, after)

once('''      } else {
        result.ok = executeDispenseCycle(request.slot, request.quantity,
            request.kind == HW_SCHEDULE ? "scheduled" : request.kind == HW_EMERGENCY ? "emergency" : "app", request.scheduleId);''',
     '''      } else if (request.kind == HW_SCHEDULE &&
                 !online_only::freshGatewayProof(request.scheduleGatewayConfirmed,
                     request.scheduleGatewayConfirmedAt, millis(), WiFi.status() == WL_CONNECTED)) {
        strlcpy(result.error, "Schedule paused after local claim: Pi/cloud confirmation expired; no action performed.", sizeof(result.error));
        showLocalNotice("Schedule paused", "No dose released", 5000);
        Serial.println("[Schedule] Confirmation expired after claim; no dose released.");
      } else {
        result.ok = executeDispenseCycle(request.slot, request.quantity,
            request.kind == HW_SCHEDULE ? "scheduled" : request.kind == HW_EMERGENCY ? "emergency" : "app", request.scheduleId,
            request.scheduleGatewayConfirmed, request.scheduleGatewayConfirmedAt);''')

once('''  logServoMotion("dispense", slot, quantity);
  if (!homeCarousel()) {''', '''  logServoMotion("dispense", slot, quantity);
  // NVS, LCD, and snapshot work above can take time. Recheck immediately
  // before first scheduled motion. Once motion begins, complete the cycle.
  if (triggerType == "scheduled" &&
      !online_only::freshGatewayProof(scheduleGatewayConfirmed, scheduleGatewayConfirmedAt,
                                     millis(), WiFi.status() == WL_CONNECTED)) {
    lastDispenseError = "Schedule paused before motion: Pi/cloud confirmation expired; no action performed.";
    isOperationActive = false;
    showLocalNotice("Schedule paused", "No dose released", 5000);
    Serial.println("[Schedule] Confirmation expired before motion; no dose released.");
    publishLocalSnapshot();
    return false;
  }
  if (!homeCarousel()) {''')

original_put = function_source(source, 'rtdbPut')
helper = '''// Scheduled markers must never fall back to direct Firebase: a successful
// Pi-routed Firebase response is the freshness evidence for this one request.
bool rtdbPutScheduleMarker(const String& path, uint32_t& confirmedAt) {
  if (WiFi.status() != WL_CONNECTED) return false;
  WiFiClientSecure client;
  HTTPClient http;
  if (!beginFirebaseRequest(http, client, rtdbUrl(path))) return false;
  if (!piGatewayRequestInFlight) { http.end(); return false; }
  http.addHeader("Content-Type", "application/json");
  int code = http.PUT("true");
  checkFirebaseAuthResponse(code);
  const bool verified = code >= 200 && code < 300 && piGatewayResponseWasGateway;
  if (verified) confirmedAt = millis();
  http.end();
  return verified;
}'''
once(original_put, original_put + '\n\n' + helper)

once('''    if (!rtdbPut(dedupPath, "true")) return;
    DateTime queueTime''', '''    if (!rtdbPutScheduleMarker(dedupPath, request.scheduleGatewayConfirmedAt)) return;
    request.scheduleGatewayConfirmed = true;
    DateTime queueTime''')

once('''  queueOfflineScheduleCache(schedules, owner);
  DateTime now''', '''  // No RTC cache is used for automatic doses in online-only mode.
  DateTime now''')

OUT.mkdir(parents=True, exist_ok=True)
(OUT / 'SmartDose_Pi_OnlineCandidate.ino').write_text(source, encoding='utf8', newline='\n')
shutil.copyfile(BASE / 'SmartDoseGatewaySecrets.h', OUT / 'SmartDoseGatewaySecrets.h')
print('Local online-only candidate created; no device was contacted or uploaded.')
