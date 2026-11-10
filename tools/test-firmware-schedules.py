#!/usr/bin/env python3
"""Run the sketch's actual C++ schedule guards without networking or actuating."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys


def main() -> int:
    workspace = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "firmware_schedule_boundary", workspace / "tools/test-firmware-local.py")
    assert spec and spec.loader
    boundary = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = boundary
    spec.loader.exec_module(boundary)
    source = (workspace / "SmartDose.ino").read_text(encoding="utf-8-sig")
    tokens = boundary.tokens_for(source)
    pairs = boundary.matching_pairs(tokens)
    functions = boundary.functions_for(tokens)
    schedule_calls = boundary.calls_in(functions["checkAndExecuteDueSchedules"])
    call_offsets: dict[str, list[int]] = {}
    for name, _receiver, offset in schedule_calls:
        call_offsets.setdefault(name, []).append(offset)
    reads = call_offsets.get("rtdbGet", [])
    config = call_offsets.get("downloadCloudConfigChecked", [])
    refresh = call_offsets.get("firestoreGet", [])
    claims = call_offsets.get("rtdbPut", [])
    queues = call_offsets.get("xQueueSend", [])
    if not (len(reads) == 2 and len(config) == 1 and len(refresh) == 1 and
            len(claims) == 1 and len(queues) == 1 and
            reads[0] < config[0] < refresh[0] < reads[1] < claims[0] < queues[0]):
        raise ValueError("Schedule flow must skip dispatched rows before configuration, then retain the final dedup check/claim before queueing")
    print("Schedule flow gate passed: early dispatched-row skip precedes configuration; fresh schedule validation and final dedup claim precede queueing.")

    def actual_struct(name: str) -> str:
        for index, token in enumerate(tokens[:-2]):
            if token.value == "struct" and tokens[index + 1].value == name:
                return source[token.offset:tokens[pairs[index + 2]].offset + 1] + ";\n"
        raise ValueError(f"Actual {name} declaration not found")

    def actual_function(name: str, result: str = "bool") -> str:
        function = functions[name]
        return result + " " + source[function.name_offset:function.brace_end + 1] + "\n"

    harness = r'''
using uint32_t = unsigned int;
using uint16_t = unsigned short;
using uint8_t = unsigned char;
using size_t = unsigned long;
extern "C" void* memset(void* target, int byte, size_t count) {
  auto* out = (unsigned char*)target;
  for (size_t i = 0; i < count; i++) out[i] = (unsigned char)byte;
  return target;
}
extern "C" void* memcpy(void* target, const void* source, size_t count) {
  auto* out = (unsigned char*)target;
  auto* in = (const unsigned char*)source;
  for (size_t i = 0; i < count; i++) out[i] = in[i];
  return target;
}
size_t strlen(const char* text) { size_t count = 0; while (text[count]) count++; return count; }
int strcmp(const char* a, const char* b) {
  while (*a && *a == *b) { a++; b++; }
  return (unsigned char)*a - (unsigned char)*b;
}
int strncmp(const char* a, const char* b, size_t count) {
  for (size_t i = 0; i < count; i++) {
    if (a[i] != b[i]) return (unsigned char)a[i] - (unsigned char)b[i];
    if (!a[i]) return 0;
  }
  return 0;
}
size_t strlcpy(char* target, const char* source, size_t capacity) {
  const size_t length = strlen(source);
  if (capacity) {
    const size_t count = length < capacity - 1 ? length : capacity - 1;
    for (size_t i = 0; i < count; i++) target[i] = source[i];
    target[count] = 0;
  }
  return length;
}
'''
    harness += actual_struct("CloudConfigUpdate") + actual_struct("ScheduleSnapshot")
    for name, result in [
        ("parseScheduleSlot", "int"),
        ("captureScheduleSnapshot", "bool"),
        ("scheduleMatchesConfiguration", "bool"),
        ("sameScheduleVersion", "bool"),
        ("scheduleWindowOpen", "bool"),
    ]:
        harness += actual_function(name, result)
    harness += actual_struct("LocalSnapshot")
    # Execute the actual worker loop over simulated scheduler yields. Stubs
    # represent completed hardware/network operations; the production loop
    # decides how often another co-due schedule is allowed to be scanned.
    harness += r'''
#define pdMS_TO_TICKS(value) (value)
const int WL_CONNECTED = 3;
namespace std {enum memory_order {memory_order_acquire};}
struct FakeAtomic {bool load(std::memory_order){return false;}} motionWanted;
bool tryBeginNetwork(){return true;}void endNetworkGate(){}
struct TestWifi { int status() { return WL_CONNECTED; } } WiFi;
bool cloudRequestInFlight = false, cloudRestartAwaitingHardware = false;
void* clockUpdateQueue = nullptr;
uint32_t simulatedMillis = 1000, elapsedMillis = 0, actionStartedAt = 0;
int scheduleStarts = 0, scheduleFinishes = 0, scheduleScans = 0;
int backgroundCalls = 0, heartbeatCalls = 0, commandProbes = 0;
int actionKind = 0, scheduleLimit = 10;
bool remotePending = false, remoteFinished = false, priorityViolation = false;
unsigned long millis() { return simulatedMillis; }
long time(void*) { return 1800000000; }
void vTaskDelay(unsigned long value) {
  simulatedMillis += uint32_t(value);
  elapsedMillis += uint32_t(value);
  if (elapsedMillis >= 12000) __builtin_trap();
}
void connectWiFi() {}
bool ensureFirebaseAuth() { return true; }
void cloudPublishStatus() {}
void maybeRefreshHardwareAccess() {}
void serviceCloudHeartbeat(uint32_t&, bool& attempted, bool&) { if (!attempted) { attempted=true; heartbeatCalls++; } }
void serviceDeviceRegistration(uint32_t&, bool&, bool& registered) { if (!registered) { registered=true; backgroundCalls++; } }
int xQueueOverwrite(void*, const void*) { return 1; }
void cloudProcessResult() {
  if (cloudRequestInFlight && uint32_t(simulatedMillis - actionStartedAt) >= 100) {
    if (actionKind == 1) scheduleFinishes++;
    if (actionKind == 2) remoteFinished = true;
    cloudRequestInFlight = false;
    actionKind = 0;
  }
}
bool cloudSnapshot(LocalSnapshot& snapshot) { snapshot.busy = false; return true; }
void checkHardwareCommands() {
  commandProbes++;
  if (remotePending) {
    remotePending = false;
    cloudRequestInFlight = true;
    actionKind = 2;
    actionStartedAt = simulatedMillis;
  }
}
void deviceAutoRegister() { backgroundCalls++; }
void pushHeartbeat() { heartbeatCalls++; }
void cloudProcessLocalEvent() { backgroundCalls++; }
void cloudFlushDirtyStock() { backgroundCalls++; }
void cloudProcessSmsResult() { backgroundCalls++; }
void processSmsQueue() { backgroundCalls++; }
void cloudPublishPairingChallenge() { backgroundCalls++; }
void cloudDownloadEmergencyContacts() { backgroundCalls++; }
bool downloadCloudConfig(uint32_t&) { backgroundCalls++; return true; }
void setDeviceServerTime(const char*) { backgroundCalls++; }
void checkAndExecuteDueSchedules() {
  scheduleScans++;
  if (remotePending || actionKind == 2) priorityViolation = true;
  if (scheduleStarts < scheduleLimit) {
    scheduleStarts++;
    cloudRequestInFlight = true;
    actionKind = 1;
    actionStartedAt = simulatedMillis;
  }
}
'''
    harness += actual_function("cloudTask", "void")
    harness += r'''
extern "C" void prepare_cadence_case(int mode) {
  simulatedMillis = mode == 3 ? 0xFFFFFF00U : 1000;
  elapsedMillis = actionStartedAt = 0;
  scheduleStarts = scheduleFinishes = scheduleScans = 0;
  backgroundCalls = heartbeatCalls = commandProbes = 0;
  actionKind = 0;
  scheduleLimit = mode == 4 ? 1 : 10;
  cloudRequestInFlight = cloudRestartAwaitingHardware = false;
  remotePending = mode == 2;
  remoteFinished = priorityViolation = false;
}
extern "C" void run_cadence_case() { cloudTask(nullptr); }
extern "C" int cadence_starts() { return scheduleStarts; }
extern "C" int cadence_finishes() { return scheduleFinishes; }
extern "C" int cadence_scans() { return scheduleScans; }
extern "C" int cadence_background() { return backgroundCalls; }
extern "C" int cadence_heartbeat() { return heartbeatCalls; }
extern "C" int cadence_commands() { return commandProbes; }
extern "C" int cadence_remote_ok() { return remoteFinished && !priorityViolation; }
'''
    harness += r'''
bool validSchedule(ScheduleSnapshot& schedule) {
  return captureScheduleSnapshot(schedule, true, true, 1, "schedule-a",
    "patient-a", "SD-0124", "Recorded medicine", "Recorded dose", "Daily",
    "2026-10-26T00:00:00Z", "2026-10-26T00:00:01.123456Z");
}

extern "C" int run_schedule_tests() {
  CloudConfigUpdate config = {};
  config.basedOnRevision = 19;
  strlcpy(config.patientUid, "patient-a", sizeof(config.patientUid));
  strlcpy(config.names[1], "Recorded medicine", sizeof(config.names[1]));
  strlcpy(config.dosages[1], "Recorded dose", sizeof(config.dosages[1]));
  config.configured[1] = true;
  config.stock[1] = 10;
  ScheduleSnapshot original = {};
  if (!validSchedule(original) || !scheduleMatchesConfiguration(original, "patient-a", "SD-0124", config)) return 1;
  if (config.basedOnRevision != 19 || config.stock[1] != 10) return 2;

  ScheduleSnapshot current = original;
  if (!sameScheduleVersion(original, current)) return 3;
  current.deviceId[0] = 0;
  if (scheduleMatchesConfiguration(current, "patient-a", "SD-0124", config) || sameScheduleVersion(original, current)) return 4;
  current = original; strlcpy(current.deviceId, "SD-OTHER", sizeof(current.deviceId));
  if (scheduleMatchesConfiguration(current, "patient-a", "SD-0124", config) || sameScheduleVersion(original, current)) return 5;
  current = original; strlcpy(current.patientUid, "patient-b", sizeof(current.patientUid));
  if (scheduleMatchesConfiguration(current, "patient-a", "SD-0124", config) || sameScheduleVersion(original, current)) return 6;

  CloudConfigUpdate changed = config;
  strlcpy(changed.names[1], "Replacement medicine", sizeof(changed.names[1]));
  if (scheduleMatchesConfiguration(original, "patient-a", "SD-0124", changed)) return 7;
  changed = config; strlcpy(changed.dosages[1], "Changed dose", sizeof(changed.dosages[1]));
  if (scheduleMatchesConfiguration(original, "patient-a", "SD-0124", changed)) return 8;
  changed = config; changed.configured[1] = false;
  if (scheduleMatchesConfiguration(original, "patient-a", "SD-0124", changed)) return 9;
  changed = config; strlcpy(changed.patientUid, "patient-b", sizeof(changed.patientUid));
  if (scheduleMatchesConfiguration(original, "patient-a", "SD-0124", changed)) return 10;

  current = original; current.exists = false;
  if (sameScheduleVersion(original, current)) return 11;
  current = original; current.active = false;
  if (sameScheduleVersion(original, current) || scheduleMatchesConfiguration(current, "patient-a", "SD-0124", config)) return 12;
  current = original; strlcpy(current.updateTime, "2026-10-26T00:00:02.123456Z", sizeof(current.updateTime));
  if (sameScheduleVersion(original, current)) return 13;
  current = original; strlcpy(current.scheduledTime, "2026-10-26T01:00:00Z", sizeof(current.scheduledTime));
  if (sameScheduleVersion(original, current)) return 14;
  current = original; strlcpy(current.frequency, "Weekly", sizeof(current.frequency));
  if (sameScheduleVersion(original, current)) return 15;
  current = original; current.slot = 2;
  if (sameScheduleVersion(original, current)) return 16;
  current = original; strlcpy(current.medicationName, "Other medicine", sizeof(current.medicationName));
  if (sameScheduleVersion(original, current)) return 17;
  current = original; strlcpy(current.dosage, "Other dose", sizeof(current.dosage));
  if (sameScheduleVersion(original, current)) return 18;
  current = original; strlcpy(current.id, "schedule-b", sizeof(current.id));
  if (sameScheduleVersion(original, current)) return 19;

  if (parseScheduleSlot("C1") != 1 || parseScheduleSlot("Compartment 10") != 10 || parseScheduleSlot("2") != 2) return 20;
  for (const char* malformed : {"C0", "C11", "C1extra", "Compartment 3 trailing", "-1", "", "C1.0"}) {
    if (parseScheduleSlot(malformed) != 0) return 21;
  }
  ScheduleSnapshot invalid = {};
  if (captureScheduleSnapshot(invalid, true, true, 1, "schedule-a", "patient-a", "",
      "Recorded medicine", "Recorded dose", "Daily", "2026-10-26T00:00:00Z", "2026-10-26T00:00:01Z")) return 22;
  char oversized[82]; for (int i = 0; i < 81; i++) oversized[i] = 'x'; oversized[81] = 0;
  if (captureScheduleSnapshot(invalid, true, true, 1, "schedule-a", "patient-a", "SD-0124",
      oversized, "Recorded dose", "Daily", "2026-10-26T00:00:00Z", "2026-10-26T00:00:01Z")) return 23;
  if (captureScheduleSnapshot(invalid, true, true, 1, "schedule/a", "patient-a", "SD-0124",
      "Recorded medicine", "Recorded dose", "Daily", "2026-10-26T00:00:00Z", "2026-10-26T00:00:01Z")) return 24;

  if (!scheduleWindowOpen(1000, 1000, 480, 480) || !scheduleWindowOpen(1000, 1000, 480, 484)) return 25;
  if (scheduleWindowOpen(1000, 1000, 480, 479) || scheduleWindowOpen(1000, 1000, 480, 485)) return 26;
  if (scheduleWindowOpen(1000, 1001, 1439, 0)) return 27;
  if (scheduleWindowOpen(1000, 1000, 1440, 1440) || scheduleWindowOpen(1000, 1000, -1, 0)) return 28;
  // A configuration fetch or RTDB claim that finishes outside the permitted
  // minute window must not turn into a late physical request.
  if (!scheduleWindowOpen(1000, 1000, 480, 484) || scheduleWindowOpen(1000, 1000, 480, 486)) return 29;
  return 0;
}
'''
    # Avoid depending on a hosted standard library in the freestanding harness.
    harness = harness.replace(
        'for (const char* malformed : {"C0", "C11", "C1extra", "Compartment 3 trailing", "-1", "", "C1.0"}) {',
        'const char* malformedSlots[] = {"C0", "C11", "C1extra", "Compartment 3 trailing", "-1", "", "C1.0"};\n'
        '  for (const char* malformed : malformedSlots) {')
    compiler = next((workspace / ".tools/android-sdk/ndk").glob(
        "*/toolchains/llvm/prebuilt/*/bin/clang++.exe"), None)
    node = shutil.which("node")
    if not node and os.environ.get("LOCALAPPDATA"):
        node = next((str(candidate) for candidate in
            (Path(os.environ["LOCALAPPDATA"]) / "Programs/Python").glob(
                "Python*/Lib/site-packages/playwright/driver/node.exe")), None)
    if compiler is None or node is None:
        raise ValueError("Local NDK clang and Node are required for schedule runtime tests")
    output = workspace / ".tools/firmware-schedule-tests"
    output.mkdir(parents=True, exist_ok=True)
    cpp, wasm = output / "schedule-validation.cpp", output / "schedule-validation.wasm"
    cpp.write_text(harness, encoding="utf-8")
    subprocess.run([str(compiler), "--target=wasm32-unknown-unknown", "-nostdlib",
        "-fno-exceptions", "-fno-rtti", "-fno-stack-protector", "-std=c++11", "-O0",
        "-Wl,--no-entry", "-Wl,--export=run_schedule_tests",
        "-Wl,--export=prepare_cadence_case", "-Wl,--export=run_cadence_case",
        "-Wl,--export=cadence_starts", "-Wl,--export=cadence_finishes",
        "-Wl,--export=cadence_scans", "-Wl,--export=cadence_background",
        "-Wl,--export=cadence_heartbeat", "-Wl,--export=cadence_commands",
        "-Wl,--export=cadence_remote_ok", str(cpp), "-o", str(wasm)],
        check=True, timeout=30)
    runner = """const fs=require('fs');
WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(({instance})=>{
 const code=instance.exports.run_schedule_tests();
 if(code!==0){console.error('Actual schedule guard case '+code+' failed');process.exitCode=1;}
 else {
   for (const mode of [1,2,3,4]) {
     instance.exports.prepare_cadence_case(mode);
     try { instance.exports.run_cadence_case(); throw Error('Cloud loop did not yield'); }
     catch(error) { if(!(error instanceof WebAssembly.RuntimeError)) throw error; }
     const expected=mode===4?1:10;
     if(instance.exports.cadence_starts()!==expected || instance.exports.cadence_finishes()!==expected)
       throw Error('Co-due schedules were throttled or overlapped, mode '+mode);
     if(instance.exports.cadence_background()===0 || instance.exports.cadence_heartbeat()===0 || instance.exports.cadence_commands()===0)
       throw Error('Schedule follow-up starved command/heartbeat/background work');
     if(mode===2 && instance.exports.cadence_remote_ok()!==1) throw Error('Schedule scan bypassed a pending remote command');
     if(mode===4 && instance.exports.cadence_scans()!==2) throw Error('Empty follow-up failed to restore the normal scan interval');
   }
   console.log('Actual C++ schedule tests passed 29 guard cases and 4 cloud-loop cadence cases: exact device/owner, medication/dose/version, cancellation, slots, late/midnight windows, ten co-due completions, remote priority, background fairness and millis rollover.');
 }
}).catch(error=>{console.error(error.message);process.exitCode=1;});"""
    subprocess.run([node, "-e", runner, str(wasm)], check=True, timeout=15)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Firmware schedule checks failed: {error}", file=sys.stderr)
        raise SystemExit(1)
