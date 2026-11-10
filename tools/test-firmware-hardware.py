#!/usr/bin/env python3
"""Run actual sketch busy-input and saved-event validation code without GPIO."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys


def main() -> int:
    workspace = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("hardware_boundary", workspace / "tools/test-firmware-local.py")
    assert spec and spec.loader
    boundary = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = boundary
    spec.loader.exec_module(boundary)
    source = (workspace / "SmartDose.ino").read_text(encoding="utf-8-sig")
    tokens = boundary.tokens_for(source)
    pairs = boundary.matching_pairs(tokens)
    functions = boundary.functions_for(tokens)

    def declaration(kind: str, name: str) -> str:
        for index, token in enumerate(tokens[:-2]):
            if token.value == kind and tokens[index + 1].value == name:
                opening = next(i for i in range(index + 2, len(tokens)) if tokens[i].value in {"{", ";"})
                if tokens[opening].value != "{":
                    continue  # A forward declaration is not the struct body.
                return source[token.offset:tokens[pairs[opening]].offset + 1] + ";\n"
        raise ValueError(f"Actual {kind} {name} was not found")

    def function(name: str, return_type: str) -> str:
        found = functions[name]
        return return_type + " " + source[found.name_offset:found.brace_end + 1] + "\n"

    harness = r'''
using uint32_t = unsigned int;
using uint8_t = unsigned char;
using int64_t = long long;
using size_t = unsigned long;
const uint32_t UINT32_MAX = 0xffffffffu;
const int LOW = 0, HIGH = 1;
const int BTN_PINS[4] = {26, 27, 14, 32};
const int STEP_PIN = 25;
const int BUZZER_PIN = 12;
int clickTones=0;
void tone(int,int frequency,int) { if(frequency==2000)clickTones++; }
const uint8_t LOCAL_OUTBOX_CAPACITY = 4;
using uint64_t=unsigned long long;
const uint32_t LOCAL_OFFSET_SECONDS=28800;
extern "C" void* memset(void* target, int byte, size_t count) {
  auto* p = (unsigned char*)target;
  for(size_t i=0;i<count;i++) p[i]=(unsigned char)byte;
  return target;
}
extern "C" void* memcpy(void* target, const void* data, size_t count) {
  auto* p=(unsigned char*)target; auto* q=(const unsigned char*)data;
  for(size_t i=0;i<count;i++) p[i]=q[i];
  return target;
}
size_t strlen(const char* text) { size_t n=0; while(text[n])n++; return n; }
size_t strlcpy(char* target,const char* text,size_t capacity) {
  const size_t length=strlen(text);
  if(capacity) { size_t n=length<capacity-1?length:capacity-1;for(size_t i=0;i<n;i++)target[i]=text[i];target[n]=0; }
  return length;
}
void copy(char* out,const char* text) { while((*out++=*text++)){} }
bool same(const char* a,const char* b) { while(*a && *a==*b){a++;b++;} return *a==*b; }
'''
    for kind, name in (("enum", "LocalEventKind"), ("enum", "HardwareRequestKind"), ("struct", "DebouncedButton"), ("struct", "LocalEvent"), ("struct", "StoredOutbox"), ("struct", "HardwareRequest"), ("struct", "HardwareResult"), ("enum", "MainMode"), ("enum", "DispenseSubState"), ("enum", "RefillSubState")):
        harness += declaration(kind, name)
    harness += r'''
DebouncedButton buttonStates[4] = {};
bool busyButtonSuppressed[4] = {};
bool isOperationActive=false,motionWaiting=false,monitorPillDrop=false,localSosPending=false;
bool testInitializationReady=true;
bool initializationReady(){return testInitializationReady;}
bool activeScheduleContext=false,observedScheduleContext=false;uint32_t activeScheduleDay=0,activeScheduleMinute=0,observedScheduleDay=0,observedScheduleMinute=0;
uint32_t localSosCapturedMillis=0;
int64_t localSosCapturedEpoch=0;
uint32_t clockMs=0,caseStart=0;
unsigned int partialMicros=0;
int scenario=0,sosCount=0,badCriticalWrites=0,dispenses=0,refills=0,stepWrites=0;
int testButtonMask=0,lastRefillSlot=0,lastRefillQty=0;
uint32_t persistedSosMillis=0;
bool reenter=false;
unsigned long millis() { return clockMs; }
long time(void*) { return 1800000000; }
void delay(unsigned long value) { clockMs+=value; }
using TickType_t=unsigned long;
#define pdMS_TO_TICKS(x) (x)
void vTaskDelay(TickType_t ticks){delay(ticks);}
struct MotionNetworkGuard{bool acquire(){return true;}};
void delayMicroseconds(unsigned long value) {
  partialMicros+=value; clockMs+=partialMicros/1000; partialMicros%=1000;
}
int digitalRead(int pin) {
  const uint32_t elapsed=clockMs-caseStart;
  int mask=0;
  if(scenario==1 && elapsed>=10 && elapsed<110) mask=4;
  if(scenario==2 && elapsed>=10 && elapsed<600) mask=4;
  if(scenario==3 && ((elapsed>=5 && elapsed<150)||(elapsed>=200 && elapsed<260))) mask=8;
  if(scenario==4 && elapsed>=5 && elapsed<150) mask=3;
  if(scenario==5 && elapsed>=100 && elapsed<200) mask=4;
  if(scenario==6)mask=testButtonMask;
  for(int i=0;i<4;i++) if(pin==BTN_PINS[i]) return mask&(1<<i)?LOW:HIGH;
  return HIGH;
}
void digitalWrite(int pin,int value) { if(pin==STEP_PIN && value==HIGH) stepWrites++; }
class Servo { public: int writes=0,value=0; void write(int next) { writes++;value=next; } int read(){return value;} };
class String {
  char data[192]={};
  public: String(){} String(const char* value){strlcpy(data,value,sizeof(data));} String(int){}
  const char* c_str()const{return data;}
};
bool operator!=(const String& a,const String& b) { return !same(a.c_str(),b.c_str()); }
String operator+(const char*,const String&) { return String(); }
String operator+(const String&,const char*) { return String(); }
void serviceLocalEmergencyButton();
void triggerEmergencySOS() {
  if(monitorPillDrop) badCriticalWrites++;
  sosCount++;
  persistedSosMillis=localSosPending?localSosCapturedMillis:clockMs;
  if(reenter) serviceLocalEmergencyButton();
  localSosPending=false;
}
MainMode currentMainMode=MODE_SELECT_MENU;
DispenseSubState dispState=DISP_SELECT_SLOT;
RefillSubState refillState=REFILL_SELECT_SLOT;
int refillQty=1;
int selectedModeIndex=1,selectedSlot=1,dispenseQty=1;
int compartmentStock[11]={}; bool localLoaded[11]={}; uint32_t noticeUntil=0;
void markLocalStockChanged(int) { refills++; }
void showLocalNotice(const String&,const String&,uint32_t=1200) {}
bool executeDispenseCycle(int,int,String,String) { dispenses++;observedScheduleContext=activeScheduleContext;observedScheduleDay=activeScheduleDay;observedScheduleMinute=activeScheduleMinute;return true; }
bool executeRefillCycle(int slot,int qty) {refills++;lastRefillSlot=slot;lastRefillQty=qty;return true;}
const int pdTRUE=1;
void* hardwareRequestQueue=(void*)1;
void* hardwareResultQueue=(void*)2;
HardwareRequest queuedRequest={}; HardwareResult queuedResult={};
bool requestAvailable=false;
int resultCount=0;
uint32_t lastAppliedConfigBase=42;
String localPatientUid="patient-a",activeCommandId,lastDispenseError;
bool compartmentConfigured[11]={};
bool localAutomaticPaused=false;
bool persistAutomaticPause(bool value) { localAutomaticPaused=value; return true; }
bool claimLocalSchedule(const char*,uint32_t) { return true; }
Servo dispenseServo;
struct TestSerial { void println(const char*){} } Serial;
void publishLocalSnapshot(){}
void logServoMotion(const char*,int,int){}
int xQueueReceive(void* queue,void* output,int) {
  if(queue!=hardwareRequestQueue || !requestAvailable)return 0;
  memcpy(output,&queuedRequest,sizeof(queuedRequest));requestAvailable=false;return pdTRUE;
}
int xQueueSend(void* queue,const void* input,int) {
  if(queue!=hardwareResultQueue)return 0;
  memcpy(&queuedResult,input,sizeof(queuedResult));resultCount++;return pdTRUE;
}
'''
    for name, result in (("sampleButton", "bool"), ("sampleLocalButton", "bool"), ("serviceLocalEmergencyButton", "void"), ("waitForLocalHardware", "void"), ("pulseStepper", "void"), ("smoothServoMove", "void"), ("handleButtons", "void"), ("boundedLocalEventString", "bool"), ("validStoredLocalEvent", "bool"), ("filterStoredLocalEvents", "uint8_t"), ("scheduleRequestInWindow", "bool"), ("processHardwareRequest", "void")):
        harness += function(name, result)
    harness += r'''
void reset(int kind,uint32_t start=0) {
  memset(buttonStates,0,sizeof(buttonStates)); memset(busyButtonSuppressed,0,sizeof(busyButtonSuppressed));
  scenario=kind; clockMs=caseStart=start; partialMicros=0;
  sosCount=badCriticalWrites=dispenses=refills=stepWrites=0;
  isOperationActive=true; testInitializationReady=true; monitorPillDrop=localSosPending=reenter=false;
  currentMainMode=MODE_SELECT_MENU; dispState=DISP_SELECT_SLOT;
  selectedSlot=1; selectedModeIndex=1; dispenseQty=1;
  refillState=REFILL_SELECT_SLOT;refillQty=1;
  testButtonMask=lastRefillSlot=lastRefillQty=clickTones=0;
}
void pressButton(int index) {
  testButtonMask=1<<index;handleButtons();delay(31);handleButtons();
  testButtonMask=0;handleButtons();delay(31);handleButtons();
}
LocalEvent event(const char* id="SD-0124-00000001-00000001") {
  LocalEvent value={}; value.kind=EV_DISPENSE; value.slot=1; value.quantity=1; value.stock=14;
  copy(value.id,id); copy(value.patientUid,"patient-a"); copy(value.medicationName,"Saved medication");
  copy(value.dosage,"Saved dose"); copy(value.status,"taken"); copy(value.triggerType,"manual");
  return value;
}
void prepareRequest(HardwareRequestKind kind) {
  reset(0);isOperationActive=false;activeScheduleContext=observedScheduleContext=false;resultCount=0;queuedRequest={};queuedResult={};
  dispenseServo.writes=0;localPatientUid="patient-a";lastAppliedConfigBase=42;
  queuedRequest.kind=kind;queuedRequest.slot=1;queuedRequest.quantity=1;queuedRequest.angle=90;
  queuedRequest.queuedAt=clockMs;queuedRequest.configRevision=42;
  queuedRequest.scheduledDay=((1800000000UL+28800UL)/86400UL)*86400UL;
  queuedRequest.scheduledMinute=((1800000000UL+28800UL)%86400UL)/60;
  copy(queuedRequest.commandId,"command-a");copy(queuedRequest.patientUid,"patient-a");
  copy(queuedRequest.scheduleId,"schedule-a");
  compartmentConfigured[1]=true;requestAvailable=true;
}
bool resultBound() {
  return resultCount==1 && queuedResult.kind==queuedRequest.kind &&
    same(queuedResult.commandId,queuedRequest.commandId) &&
    same(queuedResult.patientUid,queuedRequest.patientUid) &&
    same(queuedResult.scheduleId,queuedRequest.scheduleId);
}
extern "C" int run_hardware_tests() {
  reset(1); waitForLocalHardware(400);
  if(sosCount!=1 || badCriticalWrites || localSosPending) return 1;
  reset(2); waitForLocalHardware(500); waitForLocalHardware(50);
  if(sosCount!=1) return 2;
  reset(2); monitorPillDrop=true; waitForLocalHardware(400);
  if(sosCount || !localSosPending || localSosCapturedMillis!=40) return 3;
  monitorPillDrop=false; serviceLocalEmergencyButton(); serviceLocalEmergencyButton();
  if(sosCount!=1 || badCriticalWrites || persistedSosMillis!=40 || localSosPending) return 4;
  reset(1); reenter=true; waitForLocalHardware(400);
  if(sosCount!=1) return 5;
  reset(3); currentMainMode=MODE_DISPENSE; dispState=DISP_SELECT_QTY;
  waitForLocalHardware(100); isOperationActive=false;
  for(int i=0;i<95;i++){handleButtons();delay(1);}
  if(dispenses || currentMainMode!=MODE_DISPENSE) return 6;
  for(int i=0;i<100;i++){handleButtons();delay(1);}
  if(dispenses!=1) return 7;
  reset(4); currentMainMode=MODE_REFILL; waitForLocalHardware(100); isOperationActive=false;
  for(int i=0;i<45;i++){handleButtons();delay(1);}
  if(currentMainMode!=MODE_REFILL || selectedSlot!=1 || refills) return 8;
  reset(5); for(int i=0;i<500;i++) pulseStepper(800,i);
  if(sosCount!=1 || stepWrites!=500 || dispenses || refills) return 9;
  reset(5); Servo servo; smoothServoMove(servo,0,180,3);
  if(sosCount!=1 || servo.writes!=181 || dispenses || refills) return 10;
  reset(1,0xffffffd0u); waitForLocalHardware(200);
  if(sosCount!=1 || uint32_t(clockMs-caseStart)!=200) return 11;
  LocalEvent good=event();
  if(!validStoredLocalEvent(good,"SD-0124")) return 12;
  LocalEvent wrong=event("SD-9999-00000001-00000001");
  if(validStoredLocalEvent(wrong,"SD-0124")) return 13;
  wrong=event("SD-01240-00000001-00000001");
  if(validStoredLocalEvent(wrong,"SD-0124")) return 14;
  wrong=event("SD-0124-0000000Z-00000001");
  if(validStoredLocalEvent(wrong,"SD-0124")) return 15;
  wrong=good; memset(wrong.patientUid,'X',sizeof(wrong.patientUid));
  if(validStoredLocalEvent(wrong,"SD-0124")) return 16;
  wrong=good; memset(wrong.id,'X',sizeof(wrong.id));
  if(validStoredLocalEvent(wrong,"SD-0124")) return 17;
  LocalEvent sos=event("SD-0124-00000001-00000002"); sos.kind=EV_SOS;sos.slot=sos.quantity=0;sos.patientUid[0]=0;
  if(!validStoredLocalEvent(sos,"SD-0124")) return 18;
  StoredOutbox saved={}; saved.count=4;saved.entries[0]=good;saved.entries[1]=wrong;saved.entries[2]=sos;
  saved.entries[3]=event("SD-9999-00000001-00000003");
  if(filterStoredLocalEvents(saved,"SD-0124")!=2 || saved.count!=2 || saved.dropped!=2 ||
    !same(saved.entries[0].id,good.id) || !same(saved.entries[1].id,sos.id) ||
    !same(saved.entries[0].patientUid,"patient-a") || saved.entries[0].stock!=14) return 19;
  saved={};saved.count=1;saved.dropped=UINT32_MAX;saved.entries[0]=wrong;
  if(filterStoredLocalEvents(saved,"SD-0124")!=1 || saved.count || saved.dropped!=UINT32_MAX) return 20;
  prepareRequest(HW_SYNC);processHardwareRequest();
  if(!resultBound() || !queuedResult.ok || dispenses || dispenseServo.writes) return 21;
  prepareRequest(HW_SCHEDULE);queuedRequest.slot=11;processHardwareRequest();
  if(!resultBound() || queuedResult.ok || !queuedResult.error[0] || dispenses || dispenseServo.writes) return 22;
  prepareRequest(HW_SCHEDULE);clockMs=10001;processHardwareRequest();
  if(!resultBound() || queuedResult.ok || dispenses || dispenseServo.writes) return 23;
  prepareRequest(HW_SCHEDULE);localPatientUid="other-patient";processHardwareRequest();
  if(!resultBound() || queuedResult.ok || dispenses || dispenseServo.writes) return 24;
  prepareRequest(HW_SCHEDULE);processHardwareRequest();processHardwareRequest();
  if(!resultBound() || !queuedResult.ok || dispenses!=1 || dispenseServo.writes || !observedScheduleContext || activeScheduleContext || observedScheduleDay!=queuedRequest.scheduledDay || observedScheduleMinute!=queuedRequest.scheduledMinute) return 25;
  prepareRequest(HW_SERVO);processHardwareRequest();
  if(!resultBound() || !queuedResult.ok || dispenses || dispenseServo.writes!=91) return 26;
  prepareRequest(HW_SYNC);isOperationActive=true;processHardwareRequest();
  if(!requestAvailable || resultCount) return 27;
  isOperationActive=false;processHardwareRequest();
  if(!resultBound() || !queuedResult.ok) return 28;
  prepareRequest(HW_SYNC);clockMs=0x10;queuedRequest.queuedAt=0xfffffff0u;processHardwareRequest();
  if(!resultBound() || !queuedResult.ok) return 29;
  reset(6);isOperationActive=false;selectedModeIndex=2;
  pressButton(3);
  if(currentMainMode!=MODE_REFILL || refillState!=REFILL_SELECT_SLOT || refills)return 30;
  pressButton(0);pressButton(3);
  if(selectedSlot!=2 || refillState!=REFILL_SELECT_QTY || refillQty!=1 || refills)return 31;
  pressButton(1);
  if(refillQty!=100)return 32;
  pressButton(0);pressButton(0);pressButton(3);
  if(refills!=1 || lastRefillSlot!=2 || lastRefillQty!=2 || currentMainMode!=MODE_SELECT_MENU || refillState!=REFILL_SELECT_SLOT)return 33;
  reset(6);isOperationActive=false;pressButton(0);
  if(clickTones!=1)return 34;
  testButtonMask=1;handleButtons();delay(31);handleButtons();delay(100);handleButtons();
  if(clickTones!=2)return 35;
  reset(6);pressButton(3);
  if(clickTones || refills || dispenses)return 36;
  reset(6);isOperationActive=false;currentMainMode=MODE_REFILL;refillState=REFILL_SELECT_QTY;
  testButtonMask=3;handleButtons();delay(31);handleButtons();
  if(currentMainMode!=MODE_SELECT_MENU || refillState!=REFILL_SELECT_SLOT)return 37;
  reset(6);isOperationActive=false;testInitializationReady=false;pressButton(3);
  if(currentMainMode!=MODE_SELECT_MENU || dispenses || refills)return 38;
  pressButton(2);if(sosCount!=1)return 39;
  testInitializationReady=true;pressButton(3);
  if(currentMainMode!=MODE_DISPENSE)return 40;
  // A button held while not homed must not fire when homing completes.
  reset(6);isOperationActive=false;testInitializationReady=false;testButtonMask=8;
  handleButtons();delay(31);handleButtons();testInitializationReady=true;
  handleButtons();delay(31);handleButtons();
  if(currentMainMode!=MODE_SELECT_MENU || dispenses || refills)return 41;
  testButtonMask=0;handleButtons();delay(31);handleButtons();pressButton(3);
  if(currentMainMode!=MODE_DISPENSE || dispenses || refills)return 42;
  return 0;
}
'''
    compiler = next((workspace / ".tools/android-sdk/ndk").glob("*/toolchains/llvm/prebuilt/*/bin/clang++.exe"), None)
    node = shutil.which("node")
    if not node and os.environ.get("LOCALAPPDATA"):
        node = next((str(path) for path in (Path(os.environ["LOCALAPPDATA"]) / "Programs/Python").glob("Python*/Lib/site-packages/playwright/driver/node.exe")), None)
    if compiler is None or node is None:
        raise ValueError("Local NDK clang and Node are required for firmware runtime tests")
    output = workspace / ".tools/firmware-local-tests"
    output.mkdir(parents=True, exist_ok=True)
    cpp, wasm = output / "hardware-validation.cpp", output / "hardware-validation.wasm"
    cpp.write_text(harness, encoding="utf-8")
    subprocess.run([str(compiler), "--target=wasm32-unknown-unknown", "-nostdlib", "-fno-exceptions", "-fno-rtti", "-fno-stack-protector", "-std=c++11", "-O0", "-Wl,--no-entry", "-Wl,--export=run_hardware_tests", str(cpp), "-o", str(wasm)], check=True, timeout=30)
    runner = """const fs=require('fs');
WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(({instance})=>{
 const code=instance.exports.run_hardware_tests();
 if(code!==0){console.error('Actual firmware hardware case '+code+' failed');process.exitCode=1;}
 else console.log('Actual C++ hardware passed 42 cases: SOS during waits/stepper/servo, deferred drop-window persistence, held-key/reentrancy/rollover, busy Confirm/back-chord suppression, saved-event identity/bounds/filtering, queued request identity/expiry/ownership, refill slot/quantity/wrap/confirm/back and accepted-button click feedback.');
}).catch(error=>{console.error(error.message);process.exitCode=1;});"""
    subprocess.run([node, "-e", runner, str(wasm)], check=True, timeout=15)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Firmware hardware checks failed: {error}", file=sys.stderr)
        raise SystemExit(1)

