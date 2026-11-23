// Run the actual generated dispense cycle against a simulated chute, servo,
// and nonvolatile hold. The substitutions are inserted by the Python test.
using uint32_t = unsigned int;
using size_t = decltype(sizeof(0));
extern "C" int strncmp(const char* a, const char* b, size_t count) {
  for (size_t i = 0; i < count; ++i) {
    if (a[i] != b[i] || !a[i]) return a[i] - b[i];
  }
  return 0;
}
struct String {
  const char* text;
  String(const char* value = "") : text(value) {}
  String(int) : text("") {}
  bool operator==(const char* other) const {
    const char* a = text;
    while (*a && *a == *other) { ++a; ++other; }
    return *a == *other;
  }
};
String operator+(String a, String) { return a; }  // LCD concatenation only
int max(int a, int b) { return a > b ? a : b; }
uint32_t clockMs = 1000;
uint32_t millis() { return clockMs; }
const int WL_CONNECTED = 3, LDR_PIN = 34, LDR_ACTIVE_LEVEL = 1;
const int BUZZER_PIN = 12, HIGH = 1, LOW = 0;
const int LOCAL_OUTBOX_CAPACITY = 8, EV_DISPENSE = 1;
// ACTUAL_CALIBRATION
int currentSlot = 1;
int abs(int value) { return value < 0 ? -value : value; }
bool localLoaded[11], isOperationActive, localAutomaticPaused;
int compartmentStock[11];
bool preferencesReady = true, nvsWritable = true, durableHold;
struct {
  int putBool(const char*, bool value) {
    if (!nvsWritable) return 0;
    durableHold = value;
    return 1;
  }
} localPreferences;
struct { int count; } localOutbox;
struct { int status() const {return WL_CONNECTED;} } WiFi;
struct { void println(const char*) {} } Serial;
String lastDispenseError, lastLcdLine1, lastLcdLine2;
String logStatus, topNotice, bottomNotice;
int loggedQuantity = -1, loggedSlot, stockChanges, changedStockSlot;
String loggedTrigger;
bool loggedVerified, monitorPillDrop, pillDropLatched;
int sensorPlan, strokeCount, returnCount, gateOpens, motionCalls, homeCalls;
int physicalPieces, releaseSlot, strokeAngle, activeReadCount;
int pinDirection, pinEnable = HIGH, stepPulses;
bool motionWithoutHold, badServoCommand, badStepperCommand;
int trace[96], traceLength;
const int BTN_PINS[4] = {26, 27, 14, 32};
int buttonMask;
bool busyButtonSuppressed[4];
struct { bool stable; } buttonStates[4];
enum { MODE_SELECT_MENU, MODE_DISPENSE, MODE_REFILL, MODE_SYSTEM_INFO };
enum { DISP_SELECT_SLOT, DISP_SELECT_QTY };
enum { REFILL_SELECT_SLOT, REFILL_SELECT_QTY };
int selectedModeIndex = 1, selectedSlot = 1, dispenseQty = 1, refillQty = 1;
int currentMainMode = MODE_SELECT_MENU, dispState = DISP_SELECT_SLOT, refillState = REFILL_SELECT_SLOT;
uint32_t noticeUntil;
bool sampleLocalButton(int index, bool pressed, uint32_t, bool) {
  buttonStates[index].stable = pressed;
  return pressed;
}
void triggerEmergencySOS() {}
bool executeRefillCycle(int, int) { return true; }
bool executeDispenseCycle(int, int, String, String, bool = false, uint32_t = 0);
void traceMotion(int operation) {
  if (traceLength < 96) trace[traceLength++] = operation;
}
struct Servo {
  int angle;
  int read() const { return angle; }
  void write(int next) {
    traceMotion(1000 + next);
    if (next == GATE_OPEN) ++gateOpens;
    angle = next;
  }
} dispenseServo, gateServo;

void prepareLcdOperation(String, String) {}
void requestLcdRecovery() {}
void publishLocalSnapshot() {}
void logServoMotion(const char*, int, int) {}
void tone(int, int, int) {}
void playDispenseCompletionChime() {}
void markLocalStockChanged(int slot) { ++stockChanges; changedStockSlot = slot; traceMotion(3000 + slot); }
void serviceLocalEmergencyButton() {}
void showLocalNotice(String top, String bottom, uint32_t = 1200) {
  topNotice = top; bottomNotice = bottom;
}
bool homeCarousel() { ++homeCalls; currentSlot = 1; traceMotion(1); return true; }
void digitalWrite(int pin, int value) {
  if (pin == ENABLE_PIN) pinEnable = value;
  else if (pin == DIR_PIN) pinDirection = value;
  else badStepperCommand = true;
  traceMotion(20 + pin * 2 + value);
}
void pulseStepper(unsigned int delayUs, uint32_t index) {
  ++motionCalls;
  if (delayUs != STEP_DELAY_US || index != uint32_t(stepPulses) ||
      pinEnable != LOW || pinDirection != HIGH) badStepperCommand = true;
  ++stepPulses;
}
int digitalRead(int pin) {
  for (int i = 0; i < 4; ++i)
    if (pin == BTN_PINS[i]) return (buttonMask & (1 << i)) ? LOW : HIGH;
  ++activeReadCount;
  return sensorPlan == 4 || (sensorPlan == 5 && monitorPillDrop);
}
void smoothServoMove(Servo& servo, int start, int target, int delayMs) {
  motionWithoutHold |= !durableHold;
  badServoCommand |= &servo != &dispenseServo || servo.angle != start || delayMs != 3;
  traceMotion(2000 + target);
  servo.angle = target;
  if (target == 180) { ++returnCount; return; }
  ++strokeCount;
  strokeAngle = target; releaseSlot = currentSlot;
  physicalPieces += sensorPlan == 7 ? 2 : 1;
  const bool edge = sensorPlan == 1 || (sensorPlan == 2 && strokeCount == 1) || sensorPlan == 7;
  if (monitorPillDrop && edge) pillDropLatched = true;
}
void waitForLocalHardware(uint32_t ms) {
  clockMs += ms;
  if (sensorPlan == 6 && monitorPillDrop && returnCount && ms == 1)
    pillDropLatched = true;
}
bool queueLocalEvent(int, int slot, int quantity, String status, bool verified, String trigger, String) {
  loggedSlot = slot; loggedTrigger = trigger;
  loggedQuantity = quantity; logStatus = status; loggedVerified = verified; return true;
}

// ACTUAL_FUNCTIONS

extern "C" int run_test(int test) {
  dispenseServo.angle = 180;
  localLoaded[10] = true; compartmentStock[10] = 5;
  const char* trigger = "emergency";
  int quantity = 1;
  switch (test) {
    case 1: quantity = 3; break;                       // missed all edges
    case 2: sensorPlan = 1; break;                     // during stroke
    case 3: quantity = 3; sensorPlan = 2; break;       // second stroke uncertain
    case 4: localAutomaticPaused = durableHold = true; break;
    case 5: nvsWritable = false; trigger = "manual"; break;
    case 6: sensorPlan = 4; break;                     // stuck active
    case 7: sensorPlan = 5; break;                     // edge before stroke
    case 8: sensorPlan = 6; trigger = "scheduled"; break; // edge after stroke
    case 9: sensorPlan = 7; break;                     // two pieces, one edge
    case 10: localAutomaticPaused = durableHold = true; trigger = "manual"; break;
    case 11: localAutomaticPaused = durableHold = true; trigger = "scheduled"; break;
    case 12: nvsWritable = false; break;
    default: return 80;
  }
  bool ok = executeDispenseCycle(10, quantity, trigger, "test", true, millis());
  if (monitorPillDrop || motionWithoutHold) return 1;
  if (test == 1 || test == 3) {
    const int confirmed = test == 1 ? 0 : 1;
    if (ok || strokeCount != confirmed + 1 || returnCount != strokeCount || gateOpens != confirmed) return 2;
    if (loggedQuantity != confirmed || loggedVerified != (confirmed != 0) || !(logStatus == "unconfirmed")) return 3;
    if (!durableHold || !localAutomaticPaused || compartmentStock[10] != 5 - confirmed) return 4;
    if (!(topNotice == "Drop unconfirmed") || !(bottomNotice == "Check tray+stock")) return 5;
    int oldHomes = homeCalls;
    // Simulate reloading the persisted autoHold on boot, then a second request.
    localAutomaticPaused = durableHold;
    if (executeDispenseCycle(10, 1, "emergency", "second", true, millis())) return 6;
    if (homeCalls != oldHomes || physicalPieces != confirmed + 1) return 7;
  } else if (test == 2 || test == 8 || test == 9) {
    if (!ok || strokeCount != 1 || returnCount != 1 || gateOpens != 1) return 8;
    if (loggedQuantity != 1 || !loggedVerified || !(logStatus == "dispensed")) return 9;
    if (durableHold || localAutomaticPaused || compartmentStock[10] != 4) return 10;
    if (physicalPieces != (test == 9 ? 2 : 1)) return 11;
  } else if (test == 6 || test == 7) {
    if (ok || strokeCount || returnCount || gateOpens || !durableHold) return 12;
    if (loggedQuantity != 0 || !(logStatus == "dispense_blocked")) return 13;
  } else if (ok || homeCalls || motionCalls || strokeCount || gateOpens || !localAutomaticPaused) {
    return 14;
  }
  return 0;
}

extern "C" int motion_trace_length() { return traceLength; }
extern "C" int motion_trace_entry(int i) { return trace[i]; }

void pressButtons(int mask) {
  buttonMask = mask;
  handleButtons();
  buttonMask = 0;
  handleButtons();
}

extern "C" int run_manual_menu(int slot, int exitPrevious) {
  // Start at C1 in the main menu. Use genuine menu button events to
  // confirm five pieces or abandon a five-piece selection, then re-enter.
  const int next = 1, prev = 2, confirm = 8;
  sensorPlan = 1; dispenseServo.angle = 180;
  for (int i = 1; i <= 10; ++i) { localLoaded[i] = true; compartmentStock[i] = 20; }
  pressButtons(confirm);
  pressButtons(confirm);
  pressButtons(prev); // 1 -> 5
  if (dispState != DISP_SELECT_QTY || dispenseQty != 5) return 1;
  if (exitPrevious) {
    pressButtons(next | prev);
  } else {
    pressButtons(confirm);
    if (strokeCount != 5 || loggedSlot != 1 || loggedQuantity != 5) return 2;
  }
  if (currentMainMode != MODE_SELECT_MENU) return 3;
  const int previousStrokes = strokeCount;
  pressButtons(confirm); // Enter manual dispense again.
  for (int i = 1; i < slot; ++i) pressButtons(next);
  pressButtons(confirm); // Enter quantity selector for this slot.
  if (dispState != DISP_SELECT_QTY || dispenseQty != 1) return 4;
  if (strokeCount != previousStrokes) return 5;
  // Exercise all allowed values; the operator's deliberate adjustment still works.
  for (int qty = 2; qty <= 5; ++qty) {
    pressButtons(next);
    if (dispenseQty != qty) return 6;
  }
  pressButtons(next);
  if (dispenseQty != 1) return 7;
  int chosenQty = (slot - 1) % 5 + 1;
  for (int qty = 1; qty < chosenQty; ++qty) pressButtons(next);
  pressButtons(confirm);
  if (loggedSlot != slot || loggedQuantity != chosenQty || !(loggedTrigger == "manual") ||
      strokeCount != previousStrokes + chosenQty || currentMainMode != MODE_SELECT_MENU) return 8;
  return 0;
}

extern "C" int run_slot(int slot, int source, int hasEdge) {
  const char* triggers[] = {"manual", "emergency", "scheduled"};
  const char* trigger = triggers[source];
  const char* labels[] = {"", "C1", "C2", "C3", "C4", "C5", "C6", "C7", "C8", "C9", "C10"};
  const char* longLabels[] = {"", "Compartment 1", "Compartment 2", "Compartment 3",
      "Compartment 4", "Compartment 5", "Compartment 6", "Compartment 7",
      "Compartment 8", "Compartment 9", "Compartment 10"};
  if (parseScheduleSlot(labels[slot]) != slot || parseScheduleSlot(longLabels[slot]) != slot)
    return 1;
  sensorPlan = hasEdge;
  dispenseServo.angle = 180;
  for (int i = 1; i <= 10; ++i) { localLoaded[i] = true; compartmentStock[i] = 20 + i; }
  const bool ok = executeDispenseCycle(slot, 1, trigger, "", source == 2, millis());
  if (ok != bool(hasEdge) || monitorPillDrop || motionWithoutHold) return 2;
  const int expectedAngle = slot == 1 ? 147 : baselineDispenseAngles[slot];
  if (strokeCount != 1 || returnCount != 1 || releaseSlot != slot ||
      strokeAngle != expectedAngle || badServoCommand) return 3;
  if (stepPulses != baselineSteps[slot] || badStepperCommand || currentSlot != 1 || homeCalls != 2) return 4;
  if (gateOpens != hasEdge || gateServo.angle != GATE_CLOSED || dispenseServo.angle != 180) return 5;
  for (int i = 1; i <= 10; ++i)
    if (compartmentStock[i] != 20 + i - (i == slot ? hasEdge : 0)) return 6;
  if (stockChanges != hasEdge || (hasEdge && changedStockSlot != slot)) return 7;
  if (loggedQuantity != hasEdge || loggedVerified != bool(hasEdge) ||
      loggedSlot != slot || !(loggedTrigger == trigger)) return 8;
  if (localAutomaticPaused != !hasEdge || durableHold != !hasEdge ||
      !(logStatus == (hasEdge ? "dispensed" : "unconfirmed"))) return 9;
  if (!hasEdge) {
    // All three input routes share the same hold. No added actuation
    // is allowed even if a different source makes the next request.
    int before = traceLength;
    for (int next = 0; next < 3; ++next)
      if (executeDispenseCycle(slot, 1, triggers[next], "", true, millis()) || traceLength != before)
        return 10;
  }
  return 0;
}
