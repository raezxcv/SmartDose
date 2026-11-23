// Arduino pin writes, sensor input, and wall-clock waits are simulated. Python
// inserts the sketch's actual servo ramp, wiggle, ISR and dispensing cycle.
using uint32_t = unsigned;
#define ARDUINO_ISR_ATTR
struct String {
  const char* str;
  String(const char* value = "") : str(value) {}
  String(int) : str("") {}
  bool operator==(const char* value) const {
    const char* a = str;
    while (*a && *a == *value) { ++a; ++value; }
    return *a == *value;
  }
};
String operator+(String a, String) { return a; }  // Only used for display text.
int constrain(int n, int low, int high) { return n < low ? low : n > high ? high : n; }
int max(int a, int b) { return a > b ? a : b; }

extern "C" void recordWrite(int channel, int angle, unsigned now, int armed, int hold);
extern "C" int ldrLevel(int armed);
extern "C" void waitElapsed(unsigned now, unsigned ms, int armed);
uint32_t elapsed = 1000;
uint32_t millis() { return elapsed; }
bool localAutomaticPaused, durableHold, preferencesReady = true, isOperationActive;
bool localLoaded[11], monitorPillDrop, pillDropLatched;
bool nvsWorks = true;
int compartmentStock[11], queuedQuantity = -1, queuedVerified, queuedOutcome, selectedSlot;
struct {
  int putBool(const char*, bool value) {
    if (!nvsWorks) return 0;
    durableHold = value;
    return 1;
  }
} localPreferences;
struct { int count; } localOutbox;
struct { void println(const char*) {} } Serial;
const int WL_CONNECTED = 3, LDR_PIN = 34, LDR_ACTIVE_LEVEL = 1;
struct { int status() { return WL_CONNECTED; } } WiFi;
const int LOCAL_OUTBOX_CAPACITY = 8, BUZZER_PIN = 12, EV_DISPENSE = 1;
// ACTUAL_CONSTANTS
struct Servo {
  int channel, angle = 180;
  int read() { return angle; }
  void write(int command) {
    angle = command;
    recordWrite(channel, command, elapsed, monitorPillDrop, durableHold);
  }
};
Servo dispenseServo{0}, gateServo{1};
int digitalRead(int) { return ldrLevel(monitorPillDrop); }
void waitForLocalHardware(uint32_t ms) {
  elapsed += ms;
  waitElapsed(elapsed, ms, monitorPillDrop);
}
String lastDispenseError, lastLcdLine1, lastLcdLine2;
void prepareLcdOperation(String, String) {}
void requestLcdRecovery() {}
void publishLocalSnapshot() {}
void logServoMotion(const char*, int, int) {}
void tone(int, int, int) {}
void playDispenseCompletionChime() {}
void markLocalStockChanged(int) {}
void serviceLocalEmergencyButton() {}
void showLocalNotice(String, String, uint32_t = 1200) {}
bool homeCarousel() { return true; }
void moveToSlot(int slot) { selectedSlot = slot; }
bool queueLocalEvent(int, int, int quantity, String status, bool verified, String, String) {
  queuedQuantity = quantity;
  queuedVerified = verified;
  queuedOutcome = status == "dispensed" ? 1 : status == "unconfirmed" ? 2 :
                  status == "dispense_blocked" ? 3 : 4;
  return true;
}

// ACTUAL_FUNCTIONS

extern "C" void pulse() { onPillDrop(); }
extern "C" void init(int slot, int paused, int nvs) {
  localLoaded[slot] = true;
  compartmentStock[slot] = 10;
  localAutomaticPaused = durableHold = paused;
  nvsWorks = nvs;
}
extern "C" int run(int slot, int source, int qty, int online) {
  const char* triggers[] = {"manual", "app", "emergency", "scheduled"};
  return executeDispenseCycle(slot, qty, triggers[source], "", online, millis());
}
extern "C" int quantity() { return queuedQuantity; }
extern "C" int outcome() { return queuedOutcome; }
extern "C" int verified() { return queuedVerified; }
extern "C" int slotAtRelease() { return selectedSlot; }
extern "C" int stock(int slot) { return compartmentStock[slot]; }
extern "C" int paused() { return localAutomaticPaused && durableHold; }
extern "C" int armed() { return monitorPillDrop; }
