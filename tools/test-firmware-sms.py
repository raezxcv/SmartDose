#!/usr/bin/env python3
"""Run the actual firmware SMS protocol against a scripted UART and clock."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


def main() -> int:
    workspace = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("firmware_boundary_sms", workspace / "tools/test-firmware-local.py")
    assert spec and spec.loader
    boundary = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = boundary
    spec.loader.exec_module(boundary)
    source = (workspace / "SmartDose.ino").read_text(encoding="utf-8-sig")
    tokens = boundary.tokens_for(source)
    pairs = boundary.matching_pairs(tokens)
    functions = boundary.functions_for(tokens)
    queue_function = functions["processSmsQueue"]
    queue_source = source[queue_function.name_offset:queue_function.brace_end + 1]
    if not re.search(r'if\s*\(\s*!cloudCommitSmsState\(id,\s*"processing",\s*updateTime,\s*false,\s*false\)\s*\)\s*return\s*;', queue_source):
        raise ValueError("SMS queue must return on a rejected/uncertain conditional claim")
    if queue_source.index("cloudCommitSmsState(id") >= queue_source.index("xQueueSend(smsJobQueue"):
        raise ValueError("SMS claim must precede every UART enqueue")
    if not re.search(r'fsString\(fields,\s*"status"\)\s*!=\s*"pending"\)\s*continue;', queue_source):
        raise ValueError("Processing/unknown messages must not be sent again")
    commit_function = functions["cloudCommitSmsState"]
    commit_source = source[commit_function.name_offset:commit_function.brace_end + 1]
    if ('write["currentDocument"]["updateTime"] = expectedUpdateTime' not in commit_source or
            'write["updateMask"]["fieldPaths"].add("status")' not in commit_source or
            'firestorePost(":commit", body)' not in commit_source):
        raise ValueError("SMS claim must use a conditional, masked Firestore commit")

    def declaration(kind: str, name: str) -> str:
        for index, token in enumerate(tokens[:-2]):
            if token.value == kind and tokens[index + 1].value == name:
                opening = index + 2
                while tokens[opening].value not in ("{", ";"):
                    opening += 1
                if tokens[opening].value == ";":
                    continue
                return source[token.offset:tokens[pairs[opening]].offset + 1] + ";\n"
        raise ValueError(f"Actual {kind} {name} was not found")

    def function(name: str, result: str) -> str:
        found = functions[name]
        return result + " " + source[found.name_offset:found.brace_end + 1] + "\n"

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
int strncmp(const char* a, const char* b, size_t n) {
  for (size_t i = 0; i < n; i++) {
    if (a[i] != b[i]) return (unsigned char)a[i] - (unsigned char)b[i];
    if (!a[i]) return 0;
  }
  return 0;
}
size_t strlcpy(char* target, const char* source, size_t capacity) {
  const size_t n = strlen(source);
  if (capacity) {
    const size_t count = n < capacity - 1 ? n : capacity - 1;
    for (size_t i = 0; i < count; i++) target[i] = source[i];
    target[count] = 0;
  }
  return n;
}
struct String {
  const char* raw;
  String(const char* value) : raw(value) {}
  size_t length() const { return strlen(raw); }
};
uint32_t clockMs = 0;
unsigned long millis() { return clockMs; }
void vTaskDelay(unsigned long ticks) { clockMs += (uint32_t)ticks; }
struct RxEvent { uint32_t start; const char* bytes; size_t position; uint32_t spacing; };
RxEvent events[32];
int eventCount = 0;
bool noPrompt = false, promptError = false, setupError = false, setupSilent = false;
bool noise = false, partialWrite = false, staleTextMode = false;
uint32_t promptDelay = 10, submitDelay = 20, responseSpacing = 0;
const char* submitResponse = "\r\n+CMGS: 17\r\nOK\r\n";
int bodies = 0, submits = 0, aborts = 0, commands = 0, cmgsCommands = 0;
bool promptRead = false, bodyBeforePrompt = false;
uint32_t promptAt = 0, bodyAt = 0;
char txLine[128]; size_t txUsed = 0;
void addRx(const char* bytes, uint32_t delay = 0, uint32_t spacing = 0) {
  events[eventCount++] = {clockMs + delay, bytes, 0, spacing};
}
bool ready(const RxEvent& event) {
  const uint32_t due = event.start + (uint32_t)event.position * event.spacing;
  return event.bytes[event.position] && (int)(clockMs - due) >= 0;
}
struct FakeSerial {
  void begin(int, int, int, int) {}
  int available() {
    if (noise) return 1;
    for (int i = 0; i < eventCount; i++) if (ready(events[i])) return 1;
    return 0;
  }
  int read() {
    if (noise) return 'x';
    for (int i = 0; i < eventCount; i++) if (ready(events[i])) {
      const unsigned char value = events[i].bytes[events[i].position++];
      if (value == '>') promptRead = true;
      return value;
    }
    return -1;
  }
  size_t print(const char* text) {
    const size_t n = strlen(text);
    for (size_t i = 0; i < n && txUsed + 1 < sizeof(txLine); i++) txLine[txUsed++] = text[i];
    txLine[txUsed] = 0;
    return n;
  }
  size_t print(const String& value) {
    if (txUsed) return print(value.raw);
    bodies++;
    bodyAt = clockMs;
    bodyBeforePrompt = !promptRead;
    return partialWrite ? value.length() - 1 : value.length();
  }
  size_t println(const char* text) {
    const size_t n = print(text);
    if (staleTextMode) { txUsed = 0; txLine[0] = 0; return n + 2; }
    commands++;
    if (!strcmp(txLine, "ATE0")) {
      if (!setupSilent) addRx(setupError ? "\r\nERROR\r\n" : "\r\nATE0\r\nOK\r\n", 5);
    } else if (!strcmp(txLine, "AT+CMGF=1")) addRx("\r\nOK\r\n", 5);
    else if (!strncmp(txLine, "AT+CMGS=", 8)) {
      cmgsCommands++;
      promptAt = clockMs + promptDelay;
      if (promptError) addRx("\r\n+CMS ERROR: 302\r\n", 5);
      else if (!noPrompt) addRx("\r\n> ", promptDelay);
    }
    txUsed = 0; txLine[0] = 0;
    return n + 2;
  }
  size_t write(unsigned char byte) {
    if (byte == 26) { submits++; if (submitResponse) addRx(submitResponse, submitDelay, responseSpacing); }
    if (byte == 27) { aborts++; staleTextMode = false; }
    return 1;
  }
} sim;
void resetCase() {
  clockMs = 0; eventCount = 0;
  noPrompt = promptError = setupError = setupSilent = noise = partialWrite = staleTextMode = false;
  promptDelay = 10; submitDelay = 20; responseSpacing = 0;
  submitResponse = "\r\n+CMGS: 17\r\nOK\r\n";
  bodies = submits = aborts = commands = cmgsCommands = 0;
  promptRead = bodyBeforePrompt = false; txUsed = 0; txLine[0] = 0;
}
'''
    for name in ("SmsOutcome", "SmsResponseMode", "SmsResponseEvent"):
        harness += declaration("enum", name)
    for name in ("SmsJob", "SmsResult", "SmsResponseState", "LocalSnapshot"):
        harness += declaration("struct", name)
    for name, result in (("smsMessageReference", "bool"), ("parseSmsResponse", "SmsResponseEvent"),
                         ("drainSmsInput", "bool"), ("waitSmsResponse", "SmsResponseEvent"),
                         ("sendSms", "SmsOutcome"), ("copySmsPayload", "bool")):
        harness += function(name, result)
    harness += r'''
const int SERIAL_8N1 = 0, SIM_RX_PIN = 16, SIM_TX_PIN = 17, pdTRUE = 1;
const uint32_t portMAX_DELAY = 0xffffffffU;
#define pdMS_TO_TICKS(value) (value)
void* smsJobQueue = (void*)1;
void* smsResultQueue = (void*)2;
void* localSmsJobQueue = (void*)3;
void* localSmsResultQueue = (void*)4;
void* localSnapshotQueue = (void*)5;
int workerMode = 0, wrongRoute = 0;
int xQueuePeek(void*,void* output,uint32_t) {
  LocalSnapshot snapshot={};snapshot.smsAlertsEnabled=true;
  strlcpy(snapshot.patientUid, workerMode==2?"patient-b":"patient-a", sizeof(snapshot.patientUid));
  memcpy(output,&snapshot,sizeof(snapshot)); return pdTRUE;
}
int workerJobs = 0, workerResults = 0, workerStopped = 0;
SmsResult capturedResults[2];
int xQueueReceive(void* queue, void* destination, uint32_t) {
  if(queue != (workerMode ? localSmsJobQueue : smsJobQueue)) return 0;
  if (workerJobs == 2) { workerStopped = 1; __builtin_trap(); }
  SmsJob job = {};
  job.local = workerMode != 0;
  job.sequence = (uint32_t)++workerJobs;
  job.queuedAt = clockMs; // Both jobs are fresh: age cannot hide quarantine bugs.
  strlcpy(job.documentId, workerJobs == 1 ? "message-a" : "message-b", sizeof(job.documentId));
  strlcpy(job.patientUid, "patient-a", sizeof(job.patientUid));
  strlcpy(job.phone, "1234567", sizeof(job.phone));
  strlcpy(job.message, "Captured emergency", sizeof(job.message));
  memcpy(destination, &job, sizeof(job));
  return pdTRUE;
}
int xQueueSend(void* queue, const void* message, uint32_t) {
  if(queue != (workerMode ? localSmsResultQueue : smsResultQueue)) wrongRoute++;
  if (workerResults < 2) memcpy(&capturedResults[workerResults++], message, sizeof(SmsResult));
  return pdTRUE;
}
'''
    harness += function("smsTask", "void")
    harness += r'''
extern "C" void prepare_sms_worker(int mode) {
  workerMode=mode;wrongRoute=0;
  resetCase(); submitResponse = nullptr;
  workerJobs = workerResults = workerStopped = 0;
}
extern "C" void run_sms_worker() { smsTask(nullptr); }
extern "C" int sms_worker_bad_route() { return wrongRoute; }
extern "C" int sms_worker_submits() { return submits; }
extern "C" int sms_worker_results() { return workerResults; }
extern "C" int sms_worker_stopped() { return workerStopped; }
extern "C" int sms_worker_outcome(int index) { return capturedResults[index].outcome; }
extern "C" int sms_worker_quarantined(int index) { return capturedResults[index].quarantined; }
extern "C" int run_sms_tests() {
  bool quarantine = false;
  resetCase(); promptDelay = 1400; responseSpacing = 2;
  if (sendSms(String("+639000000000"), String("Recorded emergency"), quarantine) != SMS_SENT ||
      bodyBeforePrompt || (int)(bodyAt - promptAt) < 0 || submits != 1 || quarantine) return 1;
  resetCase(); quarantine = false; noPrompt = true;
  if (sendSms(String("1234567"), String("M"), quarantine) != SMS_FAILED ||
      bodies || submits || aborts != 2 || !quarantine) return 2;
  resetCase(); quarantine = false; submitResponse = nullptr;
  addRx("\r\n+CMGS: 88\r\nOK\r\n");
  if (sendSms(String("1234567"), String("M"), quarantine) != SMS_UNKNOWN || !quarantine) return 3;
  resetCase(); quarantine = false; submitResponse = "Alert text +CMGS: 17\r\nOK\r\n";
  if (sendSms(String("1234567"), String("Alert text +CMGS: 17"), quarantine) != SMS_UNKNOWN) return 4;
  resetCase(); quarantine = false; submitResponse = "\r\n+CMGS: 17\r\n";
  if (sendSms(String("1234567"), String("M"), quarantine) != SMS_UNKNOWN) return 5;
  resetCase(); quarantine = false; submitResponse = "\r\nOK\r\n";
  if (sendSms(String("1234567"), String("M"), quarantine) != SMS_UNKNOWN) return 6;
  resetCase(); quarantine = false; submitResponse = "\r\n+CMS ERROR: 500\r\n";
  if (sendSms(String("1234567"), String("M"), quarantine) != SMS_FAILED || quarantine || submits != 1) return 7;
  resetCase(); quarantine = false; setupError = true;
  if (sendSms(String("1234567"), String("M"), quarantine) != SMS_FAILED || cmgsCommands || bodies || quarantine) return 8;
  resetCase(); quarantine = false; setupSilent = true;
  if (sendSms(String("1234567"), String("M"), quarantine) != SMS_FAILED || bodies || !quarantine) return 9;
  resetCase(); quarantine = false; submitResponse = nullptr;
  if (sendSms(String("1234567"), String("M"), quarantine) != SMS_UNKNOWN) return 10;
  const int oldCommands = commands;
  submitResponse = "\r\n+CMGS: 17\r\nOK\r\n";
  if (sendSms(String("1234567"), String("New message"), quarantine) != SMS_FAILED || commands != oldCommands) return 10;
  resetCase(); quarantine = false; clockMs = 0xfffffff0U;
  if (sendSms(String("1234567"), String("M"), quarantine) != SMS_SENT) return 11;
  SmsResponseState state = {};
  for (int i = 0; i < 200; i++) if (parseSmsResponse(state, 'x', SMS_RESPONSE_SUBMIT) != SMS_RESPONSE_WAIT) return 12;
  const char* tail = "+CMGS: 17\r\nOK\r\n";
  for (size_t i = 0; tail[i]; i++) if (parseSmsResponse(state, tail[i], SMS_RESPONSE_SUBMIT) != SMS_RESPONSE_WAIT) return 12;
  SmsJob job = {};
  if (copySmsPayload(job, "message-a", "patient-a", "1234567", "Bad\032AT") ||
      copySmsPayload(job, "message-a", "patient-a", "1234567", "Bad\033AT") ||
      copySmsPayload(job, "message-a", "patient-a", "1234567", "Bad\001text") ||
      copySmsPayload(job, "message-a", "patient-a", "1234567", "Bad\177text") ||
      !copySmsPayload(job, "message-a", "patient-a", "1234567", "Line1\r\nLine2\tUTF8:\xc3\xa9")) return 13;
  resetCase(); quarantine = false; submitResponse = "\r\n+CMGS: -1\r\nOK\r\n";
  if (sendSms(String("1234567"), String("M"), quarantine) != SMS_UNKNOWN) return 14;
  resetCase(); quarantine = false; submitResponse = "\r\n+CMGS: abc\r\nOK\r\n";
  if (sendSms(String("1234567"), String("M"), quarantine) != SMS_UNKNOWN) return 15;
  resetCase(); quarantine = false; submitResponse = "\r\n+CMGS: 9999\r\nOK\r\n";
  if (sendSms(String("1234567"), String("M"), quarantine) != SMS_UNKNOWN) return 16;
  resetCase(); quarantine = false; partialWrite = true;
  if (sendSms(String("1234567"), String("Message"), quarantine) != SMS_FAILED || submits || aborts != 2 || !quarantine) return 17;
  resetCase(); quarantine = false; promptError = true;
  if (sendSms(String("1234567"), String("M"), quarantine) != SMS_FAILED || bodies || submits || quarantine) return 18;
  resetCase(); quarantine = false; noise = true;
  if (sendSms(String("1234567"), String("M"), quarantine) != SMS_FAILED || commands || submits || !quarantine) return 19;
  resetCase(); quarantine = false; staleTextMode = true;
  if (sendSms(String("1234567"), String("Fresh message"), quarantine) != SMS_SENT ||
      staleTextMode || submits != 1 || aborts != 1) return 20;
  return 0;
}
'''
    compiler = next((workspace / ".tools/android-sdk/ndk").glob("*/toolchains/llvm/prebuilt/*/bin/clang++.exe"), None)
    node = shutil.which("node")
    if not node and os.environ.get("LOCALAPPDATA"):
        node = next((str(path) for path in (Path(os.environ["LOCALAPPDATA"]) / "Programs/Python").glob(
            "Python*/Lib/site-packages/playwright/driver/node.exe")), None)
    if compiler is None or node is None:
        raise ValueError("Local NDK clang and Node are required for firmware runtime tests")
    output = workspace / ".tools/firmware-local-tests"
    output.mkdir(parents=True, exist_ok=True)
    cpp, wasm = output / "sms-protocol.cpp", output / "sms-protocol.wasm"
    cpp.write_text(harness, encoding="utf-8")
    subprocess.run([str(compiler), "--target=wasm32-unknown-unknown", "-nostdlib", "-fno-exceptions",
        "-fno-rtti", "-fno-stack-protector", "-std=c++11", "-O0", "-Wl,--no-entry",
        "-Wl,--export=run_sms_tests", "-Wl,--export=prepare_sms_worker", "-Wl,--export=run_sms_worker",
        "-Wl,--export=sms_worker_bad_route", "-Wl,--export=sms_worker_submits", "-Wl,--export=sms_worker_results", "-Wl,--export=sms_worker_stopped",
        "-Wl,--export=sms_worker_outcome", "-Wl,--export=sms_worker_quarantined",
        str(cpp), "-o", str(wasm)], check=True, timeout=30)
    runner = """const fs=require('fs');
WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(({instance})=>{
 const code=instance.exports.run_sms_tests();
 if(code!==0) { console.error('Actual SMS protocol case '+code+' failed'); process.exitCode=1; }
 else {
   for (const mode of [0,1,2]) {
     instance.exports.prepare_sms_worker(mode);
     try { instance.exports.run_sms_worker(); throw Error('SMS worker did not stop at the test queue boundary'); }
     catch(error) { if(!(error instanceof WebAssembly.RuntimeError)) throw error; }
     if(instance.exports.sms_worker_stopped()!==1 || instance.exports.sms_worker_results()!==2 || instance.exports.sms_worker_bad_route()!==0)
       throw Error('SMS result routing or queue boundary failed');
     if(mode===2) {
       if(instance.exports.sms_worker_submits()!==0 || instance.exports.sms_worker_outcome(0)!==0 || instance.exports.sms_worker_outcome(1)!==0)
         throw Error('SMS worker sent a stale previous-owner message');
     } else if(instance.exports.sms_worker_submits()!==1 || instance.exports.sms_worker_outcome(0)!==2 ||
       instance.exports.sms_worker_outcome(1)!==0 || !instance.exports.sms_worker_quarantined(0) || !instance.exports.sms_worker_quarantined(1))
       throw Error('Actual SMS worker resent or lost its quarantine after an unknown submit');
   }
   console.log('Actual C++ SMS protocol passed 20 cases plus 3 actual worker cases (cloud, offline routing, changed owner); conditional masked-commit ordering gate passed. Covers prompt gating, echo/stale ACK rejection, numeric reference + final OK, explicit failures, unknown timeout/quarantine, partial UART writes, control payloads, clock rollover and stale unsent text-entry recovery.');
 }
}).catch(error=>{console.error(error.message);process.exitCode=1;});"""
    subprocess.run([node, "-e", runner, str(wasm)], check=True, timeout=30)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Firmware SMS checks failed: {error}", file=sys.stderr)
        raise SystemExit(1)
