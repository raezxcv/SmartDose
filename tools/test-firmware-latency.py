#!/usr/bin/env python3
"""Execute the sketch's pure batch/SMS validators without operating hardware."""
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
        "firmware_boundary", workspace / "tools/test-firmware-local.py")
    assert spec and spec.loader
    boundary = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = boundary
    spec.loader.exec_module(boundary)
    source = (workspace / "SmartDose.ino").read_text(encoding="utf-8-sig")
    tokens = boundary.tokens_for(source)
    pairs = boundary.matching_pairs(tokens)
    functions = boundary.functions_for(tokens)

    def struct(name: str) -> str:
        for index, token in enumerate(tokens[:-2]):
            if token.value == "struct" and tokens[index + 1].value == name:
                return source[token.offset:tokens[pairs[index + 2]].offset + 1] + ";\n"
        raise ValueError(f"Actual {name} declaration was not found")

    def function(name: str, return_type: str = "bool") -> str:
        found = functions[name]
        return return_type + " " + source[found.name_offset:found.brace_end + 1] + "\n"

    # These are libc equivalents only. The validation algorithms below are
    # extracted verbatim from the actual sketch rather than reimplemented.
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
size_t strlen(const char* text) { size_t n = 0; while (text[n]) n++; return n; }
int strcmp(const char* a, const char* b) {
  while (*a && *a == *b) { a++; b++; }
  return (unsigned char)*a - (unsigned char)*b;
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
    harness += struct("CloudConfigUpdate") + struct("SmsJob") + struct("LocalSnapshot")
    for name in ("acceptCloudCompartment", "completeCloudCompartmentSet", "copySmsPayload"):
        harness += function(name)
    # Run the actual cloud loop until its first scheduler yield. The stubs count
    # external calls; the production loop's restart latch must prevent new
    # commands, modem jobs, registration and authentication after ACK/reset wait.
    harness += r'''
#define pdMS_TO_TICKS(value) (value)
const int WL_CONNECTED = 3;
namespace std {enum memory_order {memory_order_acquire};}
bool simulatedMotionWanted=false;
struct FakeAtomic {bool load(std::memory_order){return simulatedMotionWanted;}} motionWanted;
bool tryBeginNetwork(){return !simulatedMotionWanted;}
void endNetworkGate(){}
struct TestWifi { int status() { return WL_CONNECTED; } } WiFi;
bool cloudRequestInFlight = false;
bool cloudRestartAwaitingHardware = false;
bool latchWhenResultProcessed = false;
int optionalCalls = 0, authCalls = 0, wifiCalls = 0, commandCalls = 0, yieldCalls = 0;
void* clockUpdateQueue = nullptr;
unsigned long millis() { return 1000; }
long time(void*) { return 1800000000; }
void connectWiFi() { wifiCalls++; }
bool ensureFirebaseAuth() { authCalls++; return true; }
void cloudPublishStatus() {}
void maybeRefreshHardwareAccess() {}
void serviceCloudHeartbeat(uint32_t&, bool&, bool&) {}
void serviceDeviceRegistration(uint32_t&, bool&, bool&) {}
void vTaskDelay(unsigned long) { yieldCalls++; __builtin_trap(); }
int xQueueOverwrite(void*, const void*) { return 1; }
void cloudProcessResult() {
  if (latchWhenResultProcessed) cloudRestartAwaitingHardware = true;
}
bool cloudSnapshot(LocalSnapshot& snapshot) { snapshot.busy = false; return true; }
void checkHardwareCommands() { commandCalls++; }
void deviceAutoRegister() { optionalCalls++; }
void pushHeartbeat() { optionalCalls++; }
void cloudProcessLocalEvent() { optionalCalls++; }
void cloudFlushDirtyStock() { optionalCalls++; }
void cloudProcessSmsResult() { optionalCalls++; }
void processSmsQueue() { optionalCalls++; }
void cloudPublishPairingChallenge() { optionalCalls++; }
void cloudDownloadEmergencyContacts() { optionalCalls++; }
bool downloadCloudConfig(uint32_t&) { optionalCalls++; return true; }
void setDeviceServerTime(const char*) { optionalCalls++; }
void checkAndExecuteDueSchedules() { optionalCalls++; }
'''
    harness += function("cloudTask", "void")
    harness += r'''
extern "C" void prepare_restart_case(int mode) {
  optionalCalls = authCalls = wifiCalls = commandCalls = yieldCalls = 0;
  cloudRequestInFlight = false;
  simulatedMotionWanted = mode == 3;
  cloudRestartAwaitingHardware = mode == 1;
  latchWhenResultProcessed = mode == 2;
}
extern "C" void run_cloud_iteration() { cloudTask(nullptr); }
extern "C" int restart_optional_calls() { return optionalCalls + commandCalls; }
extern "C" int restart_auth_calls() { return authCalls + wifiCalls; }
extern "C" int restart_yield_calls() { return yieldCalls; }
'''
    harness += r'''
extern "C" int run_latency_tests() {
  CloudConfigUpdate config = {};
  config.basedOnRevision = 17;
  strlcpy(config.patientUid, "patient-a", sizeof(config.patientUid));
  uint16_t seen = 0;
  const char* ids[] = {"", "SD-0124_comp_1", "SD-0124_comp_2", "SD-0124_comp_3",
    "SD-0124_comp_4", "SD-0124_comp_5", "SD-0124_comp_6", "SD-0124_comp_7",
    "SD-0124_comp_8", "SD-0124_comp_9", "SD-0124_comp_10"};
  for (int slot = 10; slot >= 1; slot--) {
    if (!acceptCloudCompartment(config, seen, slot, ids[slot], ids[slot],
        "patient-a", "SD-0124", "SD-0124", "Medication", "Recorded dose", slot)) return 1;
  }
  if (!completeCloudCompartmentSet(seen) || config.basedOnRevision != 17) return 2;
  if (config.stock[10] != 10 || !config.configured[10] || strcmp(config.names[10], "Medication")) return 3;
  if (acceptCloudCompartment(config, seen, 1, ids[1], ids[1], "patient-a", "SD-0124",
      "SD-0124", "Duplicate", "Dose", 99) || config.stock[1] != 1) return 4;
  seen = 0;
  if (acceptCloudCompartment(config, seen, 1, ids[1], ids[1], "patient-b", "SD-0124", "SD-0124", "M", "D", 1)) return 5;
  if (acceptCloudCompartment(config, seen, 1, ids[1], ids[1], "patient-a", "OTHER", "SD-0124", "M", "D", 1)) return 6;
  if (acceptCloudCompartment(config, seen, 1, "comp_1", ids[1], "patient-a", "SD-0124", "SD-0124", "M", "D", 1)) return 7;
  if (acceptCloudCompartment(config, seen, 1, ids[2], ids[1], "patient-a", "SD-0124", "SD-0124", "M", "D", 1)) return 8;
  if (acceptCloudCompartment(config, seen, 0, "x", "x", "patient-a", "SD-0124", "SD-0124", "M", "D", 1) ||
      acceptCloudCompartment(config, seen, 11, "x", "x", "patient-a", "SD-0124", "SD-0124", "M", "D", 1)) return 9;
  if (acceptCloudCompartment(config, seen, 1, ids[1], ids[1], "patient-a", "SD-0124", "SD-0124", "M", "D", -1)) return 10;
  char longName[82]; for (int i = 0; i < 81; i++) longName[i] = 'x'; longName[81] = 0;
  if (acceptCloudCompartment(config, seen, 1, ids[1], ids[1], "patient-a", "SD-0124", "SD-0124", longName, "D", 1)) return 11;
  if (completeCloudCompartmentSet(0) || completeCloudCompartmentSet(0x03fe) || completeCloudCompartmentSet(0x07ff)) return 12;
  if (!acceptCloudCompartment(config, seen, 1, ids[1], ids[1], "patient-a", "SD-0124", "SD-0124", "", "", 0) ||
      config.configured[1] || config.stock[1] != 0) return 13;
  SmsJob job = {}; job.sequence = 42; job.queuedAt = 99;
  if (!copySmsPayload(job, "message-a", "patient-a", "+639000000000", "Captured SOS") ||
      strcmp(job.patientUid, "patient-a") || strcmp(job.message, "Captured SOS") ||
      job.sequence != 42 || job.queuedAt != 99) return 14;
  char longPhone[33]; for (int i = 0; i < 32; i++) longPhone[i] = '1'; longPhone[32] = 0;
  char longMessage[482]; for (int i = 0; i < 481; i++) longMessage[i] = 'x'; longMessage[481] = 0;
  if (copySmsPayload(job, "message-a", "patient-a", longPhone, "M") ||
      copySmsPayload(job, "message-a", "patient-a", "+639000000000", longMessage)) return 15;
  if (copySmsPayload(job, "message-a", "patient-a", "123\";AT", "M") ||
      copySmsPayload(job, "message-a", "patient-a", "123\n456", "M") ||
      copySmsPayload(job, "message-a", "patient-a", "ALL_CONTACTS", "M")) return 16;
  if (copySmsPayload(job, "", "patient-a", "1234567", "M") ||
      copySmsPayload(job, "message-a", "", "1234567", "M") ||
      copySmsPayload(job, "message-a", "patient-a", "+", "M")) return 17;
  return 0;
}
'''
    compiler = next((workspace / ".tools/android-sdk/ndk").glob(
        "*/toolchains/llvm/prebuilt/*/bin/clang++.exe"), None)
    node = shutil.which("node")
    if not node and os.environ.get("LOCALAPPDATA"):
        node = next((str(path) for path in
            (Path(os.environ["LOCALAPPDATA"]) / "Programs/Python").glob(
                "Python*/Lib/site-packages/playwright/driver/node.exe")), None)
    if compiler is None or node is None:
        raise ValueError("Local NDK clang and Node are required for firmware runtime tests")
    output = workspace / ".tools/firmware-local-tests"
    output.mkdir(parents=True, exist_ok=True)
    cpp = output / "latency-validation.cpp"
    wasm = output / "latency-validation.wasm"
    cpp.write_text(harness, encoding="utf-8")
    subprocess.run([str(compiler), "--target=wasm32-unknown-unknown", "-nostdlib",
        "-fno-exceptions", "-fno-rtti", "-fno-stack-protector", "-std=c++11", "-O0",
        "-Wl,--no-entry", "-Wl,--export=run_latency_tests",
        "-Wl,--export=prepare_restart_case", "-Wl,--export=run_cloud_iteration",
        "-Wl,--export=restart_optional_calls", "-Wl,--export=restart_auth_calls",
        "-Wl,--export=restart_yield_calls",
        str(cpp), "-o", str(wasm)],
        check=True, timeout=30)
    runner = """const fs=require('fs');
WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(({instance})=>{
 const code=instance.exports.run_latency_tests();
 if(code!==0){console.error('Actual firmware validator case '+code+' failed');process.exitCode=1;}
 else {
   for (const mode of [1,2,3]) {
     instance.exports.prepare_restart_case(mode);
     try { instance.exports.run_cloud_iteration(); throw Error('Cloud task did not yield'); }
     catch(error) { if(!(error instanceof WebAssembly.RuntimeError)) throw error; }
     if(instance.exports.restart_yield_calls()!==1) throw Error('Cloud loop trapped before the expected scheduler yield');
     if(instance.exports.restart_optional_calls()!==0) throw Error('Restart latch allowed a new command/background job');
     if((mode===1 || mode===3) && instance.exports.restart_auth_calls()!==0) throw Error('Latched restart entered Wi-Fi/authentication');
   }
   console.log('Actual C++ validators passed 17 payload/config cases and 3 cloud-loop restart/motion-gate cases: unordered/all10 canonical slots, missing/duplicate/foreign records, stock/revision integrity, SMS identity/length/AT-injection rejection, and no new work after restart ACK.');
 }
}).catch(error=>{console.error(error.message);process.exitCode=1;});"""
    subprocess.run([node, "-e", runner, str(wasm)], check=True, timeout=15)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Firmware latency checks failed: {error}", file=sys.stderr)
        raise SystemExit(1)
