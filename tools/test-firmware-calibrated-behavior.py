#!/usr/bin/env python3
"""Execute the integrated sketch's calibrated motion with simulated GPIO only."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("calibrated_parser", root / "tools/test-firmware-local.py")
    parser = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = parser
    spec.loader.exec_module(parser)
    source = (root / "SmartDose.ino").read_text(encoding="utf-8-sig")
    tokens = parser.tokens_for(source)
    pairs = parser.matching_pairs(tokens)
    functions = parser.functions_for(tokens)
    required = ("wiggleDispenseServo", "executeRefillCycle", "playDispenseCompletionChime",
                "logIdleServoState", "logServoMotion", "resetReasonLabel")
    missing = [name for name in required if name not in functions]
    if missing:
        print("Missing calibrated hardware behavior: " + ", ".join(missing), file=sys.stderr)
        return 1

    def constant(name: str) -> str:
        for index, token in enumerate(tokens):
            if token.value == name and tokens[index - 2].value == "const":
                end = next(i for i in range(index, len(tokens)) if tokens[i].value == ";")
                return source[tokens[index - 2].offset:tokens[end].offset + 1] + "\n"
        raise ValueError("Missing calibration constant " + name)

    def function(name: str, result: str) -> str:
        found = functions[name]
        return result + " " + source[found.name_offset:found.brace_end + 1] + "\n"

    harness = r'''
using uint32_t=unsigned int;
using uint8_t=unsigned char;
const int HIGH=1,LOW=0,BUZZER_PIN=12,LDR_PIN=34,LDR_ACTIVE_LEVEL=HIGH;
const int SERVO1_PIN=13,SERVO2_PIN=4;
const int LOCAL_OUTBOX_CAPACITY=4;
enum esp_reset_reason_t {
  ESP_RST_UNKNOWN,ESP_RST_POWERON,ESP_RST_EXT,ESP_RST_SW,ESP_RST_PANIC,
  ESP_RST_INT_WDT,ESP_RST_TASK_WDT,ESP_RST_WDT,ESP_RST_DEEPSLEEP,
  ESP_RST_BROWNOUT,ESP_RST_SDIO,ESP_RST_USB,ESP_RST_JTAG,ESP_RST_EFUSE,
  ESP_RST_PWR_GLITCH,ESP_RST_CPU_LOCKUP
};
int constrain(int x,int low,int high){return x<low?low:x>high?high:x;}
int max(int a,int b){return a>b?a:b;}
struct String {
  const char* value;
  String():value(""){} String(const char* s):value(s){} String(int):value("number"){}
};
bool equal(const char* a,const char* b){while(*a&&*a==*b){a++;b++;}return *a==*b;}
bool operator==(const String& a,const char* b){return equal(a.value,b);}
String operator+(const char*,const String&){return String();}
String operator+(const String&,const char*){return String();}
String operator+(const String&,const String&){return String();}
int retryScreens=0, returningScreens=0, lcdFlushes=0, lcdRecoveries=0;
struct Display {void clear(){} void setCursor(int,int){} void print(const char* text){if(equal(text,"Retry C"))retryScreens++;if(equal(text,"Returning home"))returningScreens++;} void print(int){}} lcd;
enum LocalEventKind {EV_DISPENSE,EV_REFILL,EV_SOS};
struct {int count=0;} localOutbox;
bool isOperationActive=false,motionWaiting=false,localRefillBusy=false,carouselHomed=true,monitorPillDrop=false,pillDropLatched=false;
bool hallActive=true; int currentSlot=1; bool magnetPresent(){return hallActive;}
bool localLoaded[11]={}; int compartmentStock[11]={};
String lastDispenseError,lastLcdLine1,lastLcdLine2;
void clearLcdDisplay(){lastLcdLine1="";lastLcdLine2="";}
bool motionGateGranted=true,scheduleWindowValid=true,rtcEpochValid=true;
bool activeScheduleContext=true;unsigned activeScheduleDay=0,activeScheduleMinute=0;
struct HardwareRequest{unsigned scheduledDay=0,scheduledMinute=0;};
bool scheduleRequestInWindow(const HardwareRequest&,unsigned){return scheduleWindowValid;}
bool readRtcEpoch(unsigned& utc){utc=1800000000u;return rtcEpochValid;}
long time(void*){return 1800000000;}
struct MotionNetworkGuard{bool acquire(){return motionGateGranted;}};
uint32_t clockMs=0,detectAt=0;
uint32_t lastServoDiagnosticMillis=0;
bool servoDiagnosticReported=false;
int pwmReads=0;
bool detectDuringRetryLog=false;
struct {int messages=0;void println(const char*){messages++;}void printf(const char* fmt,...){messages++;if(equal(fmt,"[Dispense] Retry C%d attempt 2/2.\n"))retryScreens++;if(equal(fmt,"[Homing] Returning home after C%d dispense.\n"))returningScreens++;if(detectDuringRetryLog && monitorPillDrop && retryScreens) pillDropLatched=true;}} Serial;
struct {unsigned int getFreeHeap(){return 100000;}} ESP;
unsigned int uxTaskGetStackHighWaterMark(void*){return 4096;}
uint32_t ledcReadFreq(int){pwmReads++;return 50;}
uint32_t ledcRead(int){pwmReads++;return 7864;}
int scenario=0,homeCalls=0,failHomeCall=0,moveCalls=0,movedSlot=0;
int saved=0,eventCount=0,eventSlot=0,eventQty=0,eventKind=-1,sosServices=0;
bool eventVerified=false,eventBusy=false,monitorDuringSave=false,automaticPaused=false;
bool& localAutomaticPaused=automaticPaused;
bool queueEventOk=true, persistHoldOk=true, persistClearOk=true;
int outboxDuringHome=-1;
String eventStatus;
int tones[32]={},toneCount=0,badGateOpens=0,gateOpens=0;
int dispenseWrites[4096]={},dispenseWriteCount=0;
int mainStrokes=0;
int digitalRead(int pin);
struct Servo {
  bool gate=false; int angle=180;
  void write(int next){
    if(!gate && angle==180 && next==179)mainStrokes++;
    angle=next;
    if(!gate){dispenseWrites[dispenseWriteCount++]=next;}
    else if(next==90){gateOpens++;if(!pillDropLatched && digitalRead(LDR_PIN)!=LDR_ACTIVE_LEVEL)badGateOpens++;}
  }
  int read(){return angle;}
} dispenseServo,gateServo;
uint32_t millis(){return clockMs;}
int digitalRead(int pin){
  if(pin!=LDR_PIN)return LOW;
  if(scenario==2)return HIGH;
  if(scenario==4 && clockMs>=4740)return HIGH;
  return LOW; // Interrupt latch below also covers a short pulse already gone.
}
void waitForLocalHardware(uint32_t duration){
  for(uint32_t i=0;i<duration;i++){
    clockMs++;sosServices++;
    if(monitorPillDrop && detectAt && clockMs>=detectAt &&
       (scenario!=3 || gateOpens==0) &&
       (scenario!=5 || (mainStrokes>gateOpens*2 && mainStrokes%2==0)))pillDropLatched=true;
  }
}
void serviceLocalEmergencyButton(){sosServices++;}
void tone(int,int frequency,int){tones[toneCount++]=frequency;}
void publishLocalSnapshot(){}
void updateLCDDisplay(){lcdFlushes++;}
void requestLcdRecovery(){lcdRecoveries++;}
void showLocalNotice(const String&,const String&,uint32_t=1200){}
bool persistAutomaticPause(bool value){automaticPaused=value;return value?persistHoldOk:persistClearOk;}
bool homeCarousel(){homeCalls++;if(homeCalls==1&&outboxDuringHome>=0)localOutbox.count=outboxDuringHome;carouselHomed=homeCalls!=failHomeCall;return carouselHomed;}
void moveToSlot(int slot){moveCalls++;movedSlot=slot;}
void markLocalStockChanged(int){saved++;if(monitorPillDrop)monitorDuringSave=true;}
bool queueLocalEvent(LocalEventKind kind,int slot,int qty,const String& status,
                     bool verified,const String&,const String&){
  eventCount++;eventKind=kind;eventSlot=slot;eventQty=qty;eventStatus=status;
  eventVerified=verified;eventBusy=isOperationActive||localRefillBusy;
  return queueEventOk && localOutbox.count < (kind==EV_SOS?LOCAL_OUTBOX_CAPACITY:LOCAL_OUTBOX_CAPACITY-1);
}
'''
    for name in ("GATE_CLOSED", "GATE_OPEN", "WIGGLE_MIN_DEG", "WIGGLE_MAX_DEG", "WIGGLE_CYCLES", "WIGGLE_CYCLES_C10", "WIGGLE_STEP_MS", "LDR_WAIT_MS", "slotDispenseAngles"):
        harness += constant(name)
    for name, result in (("smoothServoMove", "void"), ("wiggleDispenseServo", "void"),
                         ("resetReasonLabel", "const char*"),
                         ("logIdleServoState", "void"), ("logServoMotion", "void"),
                         ("playDispenseCompletionChime", "void"), ("executeDispenseCycle", "bool"),
                         ("executeRefillCycle", "bool")):
        harness += function(name, result)
    harness += r'''
void reset(){
  isOperationActive=false;motionWaiting=false;localRefillBusy=false;motionGateGranted=true;scheduleWindowValid=true;rtcEpochValid=true;activeScheduleContext=true;carouselHomed=true;hallActive=true;currentSlot=1;monitorPillDrop=pillDropLatched=false;
  for(int i=0;i<11;i++){localLoaded[i]=true;compartmentStock[i]=10;}
  clockMs=detectAt=0;scenario=homeCalls=failHomeCall=moveCalls=movedSlot=0;
  saved=eventCount=eventQty=eventSlot=sosServices=0;eventKind=-1;
  toneCount=badGateOpens=gateOpens=dispenseWriteCount=0;
  mainStrokes=retryScreens=returningScreens=lcdFlushes=lcdRecoveries=0;
  detectDuringRetryLog=false;
  localOutbox.count=0;eventVerified=eventBusy=monitorDuringSave=automaticPaused=false;
  queueEventOk=persistHoldOk=persistClearOk=true;outboxDuringHome=-1;
  dispenseServo.angle=180;gateServo.gate=true;gateServo.angle=180;
}
extern "C" int run_calibrated_tests(){
  reset();wiggleDispenseServo(180,WIGGLE_CYCLES);
  if(dispenseWriteCount!=15 || clockMs!=1120 || dispenseServo.angle!=180)return 1;
  for(int i=0;i<14;i++)if(dispenseWrites[i]!=(i%2?180:165))return 2;
  reset();pillDropLatched=true;wiggleDispenseServo(180,WIGGLE_CYCLES);
  if(dispenseWriteCount!=1 || clockMs)return 3;
  reset();scenario=2;wiggleDispenseServo(180,WIGGLE_CYCLES);
  if(dispenseWriteCount!=1 || clockMs)return 4;
  reset();monitorPillDrop=true;detectAt=40;wiggleDispenseServo(180,WIGGLE_CYCLES);
  if(clockMs!=80 || dispenseWriteCount!=2 || dispenseWrites[1]!=180)return 5;
  reset();playDispenseCompletionChime();
  if(toneCount!=3 || tones[0]!=523 || tones[1]!=659 || tones[2]!=784 || clockMs!=200 || sosServices<200)return 6;
  reset();detectAt=520;
  if(!executeDispenseCycle(1,1,"manual","") || compartmentStock[1]!=9 || homeCalls!=1 || moveCalls!=1 || returningScreens!=1 || lcdFlushes!=1 || lcdRecoveries!=1)return 7;
  if(gateOpens!=1 || badGateOpens || monitorDuringSave || monitorPillDrop || eventQty!=1 || !eventVerified || !eventBusy)return 8;
  if(toneCount!=4 || tones[0]!=1046 || tones[3]!=784 || isOperationActive || automaticPaused || mainStrokes!=1 || retryScreens)return 9;
  reset();
  if(executeDispenseCycle(1,1,"app","") || compartmentStock[1]!=10 || saved || gateOpens || eventQty || toneCount!=1 || tones[0]!=150)return 10;
  if(mainStrokes!=2 || retryScreens!=1 || !automaticPaused || !equal(eventStatus.value,"missed"))return 11;
  reset();detectAt=520;scenario=3;
  if(executeDispenseCycle(1,2,"scheduled","s") || compartmentStock[1]!=9 || eventQty!=1 || !equal(eventStatus.value,"partial") || gateOpens!=1)return 12;
  if(tones[toneCount-1]!=150 || !automaticPaused || mainStrokes!=3)return 13;
  reset();compartmentStock[1]=0;
  if(executeDispenseCycle(1,1,"manual","") || homeCalls || dispenseWriteCount || compartmentStock[1])return 14;
  reset();carouselHomed=false;failHomeCall=1;
  if(executeDispenseCycle(1,1,"manual","") || moveCalls || dispenseWriteCount || gateOpens || lcdRecoveries!=1)return 15;
  reset();detectAt=520;failHomeCall=1;
  if(executeDispenseCycle(1,1,"manual","") || compartmentStock[1]!=9 || !automaticPaused || tones[toneCount-1]!=150 || returningScreens!=1 || lcdFlushes!=1)return 16;
  reset();
  if(!executeRefillCycle(5,7) || compartmentStock[5]!=17 || saved!=1 || homeCalls || moveCalls || dispenseWriteCount || gateOpens)return 17;
  if(eventKind!=EV_REFILL || eventQty!=7 || eventSlot!=5 || !eventVerified || !eventBusy || isOperationActive || automaticPaused || tones[0]!=440)return 18;
  reset();failHomeCall=1;
  if(!executeRefillCycle(1,7) || homeCalls || moveCalls || saved!=1 || eventCount!=1 || compartmentStock[1]!=17)return 19;
  reset();failHomeCall=2;
  if(!executeRefillCycle(1,7) || homeCalls || moveCalls || compartmentStock[1]!=17 || saved!=1 || automaticPaused)return 20;
  reset();
  if(executeRefillCycle(0,1)||executeRefillCycle(11,1)||executeRefillCycle(1,0)||executeRefillCycle(1,101)||homeCalls||saved)return 21;
  reset();compartmentStock[1]=9999;
  if(executeRefillCycle(1,2)||homeCalls||saved||compartmentStock[1]!=9999)return 22;
  reset();localOutbox.count=LOCAL_OUTBOX_CAPACITY-1;
  if(executeRefillCycle(1,1)||homeCalls||saved||eventCount)return 23;
  reset();isOperationActive=true;
  if(executeRefillCycle(1,1)||homeCalls||saved)return 24;
  reset();detectAt=120;
  if(!executeDispenseCycle(1,1,"app","") || dispenseWriteCount!=63 || badGateOpens)return 25;
  reset();detectAt=520;
  if(!executeDispenseCycle(1,2,"rtc_schedule","s") || compartmentStock[1]!=8 || gateOpens!=2 || eventQty!=2 || badGateOpens)return 26;
  reset();queueEventOk=false;
  if(executeRefillCycle(1,7) || compartmentStock[1]!=17 || saved!=1 || !automaticPaused || tones[toneCount-1]!=150 || isOperationActive)return 27;
  reset();automaticPaused=true;
  if(!executeRefillCycle(1,7) || !automaticPaused || homeCalls || moveCalls || eventCount!=1)return 28;
  reset();Serial.messages=0;pwmReads=0;servoDiagnosticReported=false;
  isOperationActive=true;logIdleServoState();
  if(Serial.messages || pwmReads || dispenseWriteCount || gateOpens)return 29;
  isOperationActive=false;logIdleServoState();
  if(Serial.messages!=1 || pwmReads!=4 || dispenseWriteCount || gateOpens)return 30;
  clockMs=4999;logIdleServoState();
  if(Serial.messages!=1 || pwmReads!=4)return 31;
  clockMs=5000;logIdleServoState();
  if(Serial.messages!=2 || pwmReads!=8 || dispenseWriteCount || gateOpens)return 32;
  isOperationActive=true;clockMs=10000;logIdleServoState();
  if(Serial.messages!=2 || pwmReads!=8)return 33;
  isOperationActive=false;lastServoDiagnosticMillis=0xffffff00u;clockMs=0x1288u;logIdleServoState();
  if(Serial.messages!=3 || pwmReads!=12 || dispenseWriteCount || gateOpens)return 34;
  logServoMotion("refill",5,2);
  if(Serial.messages!=4 || pwmReads!=12 || dispenseWriteCount || gateOpens)return 35;
  const char* labels[]={"unknown","power on","external","software","panic",
    "int WDT","task WDT","watchdog","sleep","brownout","SDIO","USB",
    "JTAG","efuse","glitch","CPU lock"};
  for(int i=0;i<16;i++){
    const char* label=resetReasonLabel(esp_reset_reason_t(i));
    if(!equal(label,labels[i]))return 36;
    int length=0;while(label[length])length++;
    if(length+7>16)return 37; // The LCD prefix is "Reset: ".
  }
  if(!equal(resetReasonLabel(esp_reset_reason_t(99)),"unknown") || dispenseWriteCount || gateOpens)return 38;
  reset();detectAt=5140;
  if(!executeDispenseCycle(1,1,"manual","") || mainStrokes!=2 || retryScreens!=1 || gateOpens!=1 || badGateOpens || compartmentStock[1]!=9 || saved!=1 || eventQty!=1)return 39;
  reset();detectAt=4740;
  if(!executeDispenseCycle(1,1,"app","") || mainStrokes!=1 || retryScreens!=1 || gateOpens!=1 || badGateOpens || saved!=1 || monitorPillDrop)return 40;
  reset();scenario=4;
  if(!executeDispenseCycle(1,1,"emergency","") || mainStrokes!=1 || gateOpens!=1 || badGateOpens || eventQty!=1)return 41;
  reset();scenario=2;
  if(executeDispenseCycle(1,1,"manual","") || mainStrokes || gateOpens || saved || eventQty)return 42;
  reset();scenario=5;detectAt=1;
  if(!executeDispenseCycle(1,2,"scheduled","s") || mainStrokes!=4 || retryScreens!=2 || gateOpens!=2 || badGateOpens || compartmentStock[1]!=8 || saved!=2 || eventQty!=2)return 43;
  reset();scenario=5;detectAt=1;
  if(!executeDispenseCycle(1,5,"rtc_schedule","s") || mainStrokes!=10 || retryScreens!=5 || gateOpens!=5 || badGateOpens || compartmentStock[1]!=5 || saved!=5 || eventQty!=5)return 44;
  reset();detectAt=8392;
  if(!executeDispenseCycle(1,1,"manual","") || mainStrokes!=2 || gateOpens!=1 || badGateOpens || compartmentStock[1]!=9)return 45;
  reset();detectAt=4606;
  if(!executeDispenseCycle(1,1,"manual","") || mainStrokes!=1 || retryScreens || gateOpens!=1 || badGateOpens)return 46;
  reset();clockMs=0xfffff000u;const uint32_t rolloverStart=clockMs;
  if(executeDispenseCycle(1,1,"manual","") || mainStrokes!=2 || retryScreens!=1 || gateOpens || saved || monitorPillDrop || uint32_t(clockMs-rolloverStart)!=8392)return 47;
  reset();detectDuringRetryLog=true;
  if(!executeDispenseCycle(1,1,"manual","") || mainStrokes!=1 || gateOpens!=1 || badGateOpens || compartmentStock[1]!=9 || eventQty!=1)return 48;
  reset();scenario=5;detectAt=1;
  if(!executeDispenseCycle(4,5,"rtc_schedule","s") || mainStrokes!=10 || retryScreens!=5 || gateOpens!=5 || badGateOpens || compartmentStock[4]!=5 || eventQty!=5)return 49;
  reset();detectAt=520;
  if(!executeDispenseCycle(7,1,"emergency","") || movedSlot!=7 || mainStrokes!=1 || gateOpens!=1 || badGateOpens || compartmentStock[7]!=9)return 50;
  reset();hallActive=false;detectAt=520;
  if(!executeDispenseCycle(1,1,"manual","") || homeCalls!=1 || mainStrokes!=1)return 51;
  reset();detectAt=4000;
  if(!executeDispenseCycle(10,1,"manual","") || mainStrokes!=1 || retryScreens || gateOpens!=1 || badGateOpens)return 52;
  reset();wiggleDispenseServo(180,WIGGLE_CYCLES_C10);
  if(dispenseWriteCount!=15 || clockMs!=1120 || dispenseServo.angle!=180)return 53;
  reset();
  if(executeDispenseCycle(10,1,"emergency","") || mainStrokes!=2 || gateOpens || eventQty || !automaticPaused)return 54;
  reset();motionGateGranted=false;automaticPaused=true;
  if(executeDispenseCycle(1,1,"scheduled","schedule-1") || homeCalls || moveCalls || dispenseWriteCount || gateOpens || eventKind!=EV_DISPENSE || eventQty!=0 || !equal(eventStatus.value,"missed") || motionWaiting || isOperationActive)return 55;
  reset();motionGateGranted=false;
  if(executeDispenseCycle(1,1,"manual","") || homeCalls || moveCalls || dispenseWriteCount || gateOpens || eventCount || motionWaiting || isOperationActive)return 56;
  reset();scheduleWindowValid=false;automaticPaused=true;
  if(executeDispenseCycle(1,1,"scheduled","schedule-1") || homeCalls || moveCalls || dispenseWriteCount || gateOpens || eventKind!=EV_DISPENSE || !equal(eventStatus.value,"missed"))return 57;
  reset();rtcEpochValid=false;automaticPaused=true;
  if(executeDispenseCycle(1,1,"rtc_schedule","schedule-1") || homeCalls || moveCalls || dispenseWriteCount || gateOpens || eventKind!=EV_DISPENSE || !equal(eventStatus.value,"missed"))return 58;
  reset();activeScheduleContext=false;automaticPaused=true;
  if(executeDispenseCycle(1,1,"scheduled","schedule-1") || homeCalls || moveCalls || dispenseWriteCount || gateOpens || eventKind!=EV_DISPENSE || !equal(eventStatus.value,"missed"))return 59;
  reset();currentSlot=7;hallActive=false;detectAt=520;
  if(!executeDispenseCycle(4,1,"manual","") || homeCalls!=1 || movedSlot!=4)return 60;
  // An earlier uncertain dose must not be cleared by a later, unrelated
  // successful physical or app-triggered action.
  reset();automaticPaused=true;detectAt=520;
  if(!executeDispenseCycle(1,1,"manual","") || !automaticPaused)return 61;
  reset();automaticPaused=true;detectAt=520;
  if(!executeDispenseCycle(1,1,"app","") || !automaticPaused)return 62;
  reset();automaticPaused=true;detectAt=520;
  if(!executeDispenseCycle(7,1,"emergency","") || !automaticPaused)return 63;
  reset();automaticPaused=false;detectAt=520;
  if(!executeDispenseCycle(1,1,"manual","") || automaticPaused)return 64;
  reset();detectAt=520;queueEventOk=false;
  if(!executeDispenseCycle(1,1,"manual","") || !automaticPaused || gateOpens!=1)return 65;
  reset();detectAt=520;persistHoldOk=false;
  if(!executeDispenseCycle(1,1,"manual","") || !automaticPaused || gateOpens!=1)return 66;
  reset();detectAt=520;persistHoldOk=false;
  if(executeDispenseCycle(1,1,"scheduled","s") || !automaticPaused || homeCalls || moveCalls || gateOpens)return 67;
  reset();detectAt=520;persistClearOk=false;
  if(!executeDispenseCycle(1,1,"manual","") || !automaticPaused || gateOpens!=1)return 68;
  return 0;
}
'''
    compiler = next((root / ".tools/android-sdk/ndk").glob("*/toolchains/llvm/prebuilt/*/bin/clang++.exe"), None)
    node = shutil.which("node")
    if not node and os.environ.get("LOCALAPPDATA"):
        node = next((str(p) for p in (Path(os.environ["LOCALAPPDATA"]) / "Programs/Python").glob("Python*/Lib/site-packages/playwright/driver/node.exe")), None)
    if not compiler or not node:
        raise ValueError("Local NDK clang and Node are required")
    output = root / ".tools/firmware-local-tests"
    output.mkdir(parents=True, exist_ok=True)
    cpp, wasm = output / "calibrated-behavior.cpp", output / "calibrated-behavior.wasm"
    cpp.write_text(harness, encoding="utf-8")
    subprocess.run([str(compiler), "--target=wasm32-unknown-unknown", "-nostdlib", "-fno-exceptions", "-fno-rtti", "-fno-stack-protector", "-std=c++11", "-O0", "-Wl,--no-entry", "-Wl,--export=run_calibrated_tests", str(cpp), "-o", str(wasm)], check=True, timeout=30)
    runner = """const fs=require('fs');
WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(({instance})=>{
const code=instance.exports.run_calibrated_tests();
if(code){console.error('Calibrated hardware case '+code+' failed');process.exitCode=1;}
else console.log('Actual C++ calibrated hardware passed 68 cases: calibrated behavior and diagnostics, Hall-anchored step navigation, bounded two-attempt dispensing, first/late/latched/deadline/during-log detection, closed gate on two misses, partial quantities, automatic pause preservation under persistence and event errors, per-pill retry reset up to five pills, widest stroke and millis rollover.');
}).catch(e=>{console.error(e.message);process.exitCode=1;});"""
    subprocess.run([node, "-e", runner, str(wasm)], check=True, timeout=15)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Calibrated hardware checks failed: {error}", file=sys.stderr)
        raise SystemExit(1)
