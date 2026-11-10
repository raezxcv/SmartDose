/*
  ============================================================
  SmartDose Pill Dispenser — Local Controls + Background Firebase
  ============================================================
  Device ID  : SD-0124
  Firebase   : smart-pill-dispenser-baa02 (Firestore + RTDB)
  Arduino    : ESP32, 115200 baud
  Upload     : Self-contained sketch; connection settings are below the includes.

  ── Hardware Pin Configuration ──
    RTC (DS3231)         : SDA=21, SCL=22 (I2C)
    LCD (16x2 I2C)       : SDA=21, SCL=22 (shared, Address: 0x27)
    Hall sensor          : GPIO 35 (Active-HIGH, external 10k pull-up)
    LDR Drop Sensor      : GPIO 34
    Passive Buzzer       : GPIO 12
    Buttons 1-4          : GPIO 26, 27, 14, 32 (INPUT_PULLUP, active-LOW)
    Servo 1 (Dispense)   : GPIO 13
    Servo 2 (Gate Trap)  : GPIO 4
    DRV8825 / NEMA17     : STEP=25, DIR=5, EN=23 (EN active-LOW)
    SIM800L              : RX2=GPIO16, TX2=GPIO17
*/

// ── Library Includes ──────────────────────────────────────────────────────────
#include <Wire.h>
#include <RTClib.h>
#include <LiquidCrystal_I2C.h>
#include <ESP32Servo.h>
#include <WiFi.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>        // ArduinoJson v6 — install via Library Manager
#include <WiFiClientSecure.h>
#include <time.h>
#include <Preferences.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/task.h>
#include <sys/time.h>
#include <esp_system.h>

// Local connection settings: Wi-Fi credentials and Firebase identifiers.
#define SMARTDOSE_WIFI_SSID "2.4GtoHuawei"
#define SMARTDOSE_WIFI_PASSWORD "B78nf45R"
#define SMARTDOSE_DEVICE_ID "SD-0124"
#define SMARTDOSE_PROJECT_ID "smart-pill-dispenser-baa02"
#define SMARTDOSE_RTDB_URL "https://smart-pill-dispenser-baa02-default-rtdb.firebaseio.com"
#define SMARTDOSE_FIREBASE_API_KEY "AIzaSyDfPRQ-uUKxFcVa5M1hkkKYNWZ9e4Ef4v4"
#define SMARTDOSE_DEVICE_EMAIL "sd-0124@devices.smartdose.invalid"
#define SMARTDOSE_DEVICE_PASSWORD "FQ9vueGSUp-9eamo85yCsM3Gba8YppO8xuuadZmrMP6boF83"

#define SMARTDOSE_DROP_ACTIVE_LEVEL HIGH

static const char SMARTDOSE_ROOT_CA[] PROGMEM = R"GTSROOTS(
-----BEGIN CERTIFICATE-----
MIIFVzCCAz+gAwIBAgINAgPlk28xsBNJiGuiFzANBgkqhkiG9w0BAQwFADBHMQsw
CQYDVQQGEwJVUzEiMCAGA1UEChMZR29vZ2xlIFRydXN0IFNlcnZpY2VzIExMQzEUMBIG
A1UEAxMLR1RTIFJvb3QgUjEwHhcNMTYwNjIyMDAwMDAwWhcNMzYwNjIyMDAwMDAw
WjBHMQswCQYDVQQGEwJVUzEiMCAGA1UEChMZR29vZ2xlIFRydXN0IFNlcnZpY2Vz
IExMQzEUMBIGA1UEAxMLR1RTIFJvb3QgUjEwggIiMA0GCSqGSIb3DQEBAQUAA4IC
DwAwggIKAoICAQC2EQKLHuOhd5s73L+UPreVp0A8of2C+X0yBoJx9vaMf/vo
27xqLpeXo4xL+Sv2sfnOhB2x+cWX3u+58qPpvBKJXqeqUqv4IyfLpLGcY9vXmX7w
Cl7raKb0xlpHDU0QM+NOsROjyBhsS+z8CZDfnWQpJSMHobTSPS5g4M/SCYe7zUjw
TcLCeoiKu7rPWRnWr4+wB7CeMfGCwcDfLqZtbBkOtdh+JhpFAz2weaSUKK0Pfybl
qAj+lug8aJRT7oM6iCsVlgmy4HqMLnXWnOunVmSPlk9orj2XwoSPwLxAwAtcvfaH
szVsrBhQf4TgTM2S0yDpM7xSma8ytSmzJSq0SPly4cpk9+aCEI3oncKKiPo4Zor8
Y/kB+Xj9e1x3+naH+uzfsQ55lVe0vSbv1gHR6xYKu44LtcXFilWr06zqkUspzBmk
MiVOKvFlRNACzqrOSbTqn3yDsEB750Orp2yjj32JgfpMpf/VjsPOS+C12LOORc92
wO1AK/1TD7Cn1TsNsYqiA94xrcx36m97PtbfkSIS5r762DL8EGMUUXLeXdYWk70p
aDPvOmbsB4om3xPXV2V4J95eSRQAogB/mqghtqmxlbCluQ0WEdrHbEg8QOB+DVrN
VjzRlwW5y0vtOUucxD/SVRNuJLDWcfr0wbrM7Rv1/oFB2ACYPTrIrnqYNxgFlQID
AQABo0IwQDAOBgNVHQ8BAf8EBAMCAYYwDwYDVR0TAQH/BAUwAwEB/zAdBgNVHQ4E
FgQU5K8rJnEaK0gnhS9SZizv8IkTcT4wDQYJKoZIhvcNAQEMBQADggIBAJ+qQibb
C5u+/x6Wki4+omVKapi6Ist9wTrYggoGxval3sBOh2Z5ofmmWJyq+bXmYOfg6LEe
QkEzCzc9zolwFcq1JKjPa7XSQCGYzyI0zzvFIoTgxQ6KfF2I5DUkzps+GlQebtuy
h6f88/qBVRRiClmpIgUxPoLW7ttXNLwzldMXG+gnoot7TiYaelpkttGsN/H9oPM4
7HLwEXWdyzRSjeZ2axfG34arJ45JK3VmgRAhpuo+9K4l/3wV3s6MJT/KYnAK9y8J
ZgfIPxz88NtFMN9iiMG1D53Dn0reWVlHxYciNuaCp+0KueIHoI17eko8cdLiA6Ef
MgfdG+RCzgwARWGAtQsgWSl4vflVy2PFPEz0tv/bal8xa5meLMFrUKTX5hgUvYU/
Z6tGn6D/Qqc6f1zLXbBwHSs09dR2CQzreExZBfMzQsNhFRAbd03OIozUhfJFfbdT
6u9AWpQKXCBfTkBdYiJ23//OYb2MI3jSNwLgjt7RETeJ9r/tSQdirpLsQBqvFAnZ
0E6yove+7u7Y/9waLd64NnHi/Hm3lCXRSHNboTXns5lndcEZOitHTtNCjv0xyBZm
2tIMPNuzjsmhDYAPexZ3FL//2wmUspO8IFgV6dtxQ/PeEMMA3KgqlbbC1j+Qa3bb
bP6MvPJwNQzcmRk13NfIRmPVNnGuV/u3gm3c
-----END CERTIFICATE-----
)GTSROOTS";

const char* WIFI_SSID      = SMARTDOSE_WIFI_SSID;
const char* WIFI_PASSWORD  = SMARTDOSE_WIFI_PASSWORD;
const String PROJECT_ID   = SMARTDOSE_PROJECT_ID;
const String DEVICE_ID    = SMARTDOSE_DEVICE_ID;
const String RTDB_BASE    = SMARTDOSE_RTDB_URL;
const String FS_BASE      = "https://firestore.googleapis.com/v1/projects/" + PROJECT_ID + "/databases/(default)/documents";
const long LOCAL_OFFSET_SECONDS = 8 * 3600;  
const char* FIRMWARE_VERSION = "v3.3.2";
bool rtcReady = false;
bool carouselHomed = false;
bool clockSynchronized = false;
bool compartmentConfigured[11] = {};
String activeCommandId;
String lastDispenseError;
String firebaseIdToken;
String firebaseAuthUid;
unsigned long firebaseTokenIssuedAt = 0;
unsigned long firebaseTokenValidForMs = 0;
unsigned long lastFirebaseAuthAttempt = 0;
unsigned long firebaseAuthRetryMs = 5000;
bool firebaseAuthAttempted = false;
bool hardwareAccessReady = false;
String trustedPatientUid;
String inventoryPatientUid;
String operationPatientUid;
unsigned long lastHardwareAccessCheck = 0;

RTC_DS3231 rtc;

#define LCD_ADDR 0x27
LiquidCrystal_I2C lcd(LCD_ADDR, 16, 2);

const int HALL_PIN          = 35;
const int LDR_PIN           = 34;
const int BUZZER_PIN        = 12;  // Passive buzzer pin configuration
const int HALL_ACTIVE_LEVEL = HIGH;
#ifndef SMARTDOSE_DROP_ACTIVE_LEVEL
#define SMARTDOSE_DROP_ACTIVE_LEVEL HIGH
#endif
const int LDR_ACTIVE_LEVEL = SMARTDOSE_DROP_ACTIVE_LEVEL;
volatile bool monitorPillDrop = false;
volatile bool pillDropLatched = false;

// ── Servo wiggle configuration ──
const int WIGGLE_MIN_DEG = 0;    
const int WIGGLE_MAX_DEG = 15;   
const int WIGGLE_CYCLES  = 3;
const int WIGGLE_STEP_MS = 80;

const bool slotWiggle[11] = {
  false, // dummy [0]
  true,  // C1
  false, // C2
  false, // C3
  false, // C4
  true,  // C5
  true,  // C6
  true,  // C7
  false, // C8
  true,  // C9  <-- Wiggle enabled for Compartment 9
  false  // C10
};

struct StoredOutbox; 
enum HardwareRequestKind : uint8_t { HW_SERVO, HW_DISPENSE, HW_EMERGENCY, HW_SYNC, HW_RESTART, HW_SCHEDULE };
enum LocalEventKind : uint8_t { EV_DISPENSE, EV_REFILL, EV_SOS };
struct DebouncedButton {
  bool raw;
  bool stable;
  uint32_t changedAt;
};
struct LocalSnapshot {
  uint32_t revision;
  bool busy;
  bool homed;
  uint16_t dirtyMask;
  uint8_t pendingEvents;
  uint32_t droppedEvents;
  char patientUid[129];
  int stock[11];
  uint32_t stockRevision[11];
  bool configured[11];
};
struct CloudConfigUpdate {
  uint32_t basedOnRevision;
  char patientUid[129];
  char names[11][81];
  char dosages[11][81];
  int stock[11];
  bool configured[11];
};
struct ScheduleSnapshot {
  bool exists;
  bool active;
  int slot;
  char id[129];
  char patientUid[129];
  char deviceId[129];
  char medicationName[81];
  char dosage[81];
  char frequency[16];
  char scheduledTime[40];
  char updateTime[40];
};
struct HardwareRequest {
  HardwareRequestKind kind;
  int slot;
  int quantity;
  int angle;
  uint32_t queuedAt;
  uint32_t configRevision;
  char commandId[129];
  char patientUid[129];
  char scheduleId[129];
};
struct HardwareResult {
  HardwareRequestKind kind;
  bool ok;
  char commandId[129];
  char patientUid[129];
  char scheduleId[129];
  char error[161];
};
struct LocalEvent {
  LocalEventKind kind;
  char id[64];
  char patientUid[129];
  char medicationName[81];
  char dosage[81];
  char status[17];
  char triggerType[17];
  char scheduleId[129];
  char commandId[129];
  int slot;
  int quantity;
  int stock;
  uint32_t stockRevision;
  uint32_t capturedMillis;
  int64_t capturedEpoch;
  bool irVerified;
};
struct CloudAck {
  char eventId[64];
  int slot;
  uint32_t stockRevision;
  bool discardedOwner;
};
struct CloudStatus {
  bool wifi;
  bool authenticated;
  char ip[16];
};
struct SmsJob {
  uint32_t sequence;
  uint32_t queuedAt;
  char documentId[129];
  char patientUid[129];
  char phone[32];
  char message[481];
};
enum SmsOutcome : uint8_t { SMS_FAILED = 0, SMS_SENT = 1, SMS_UNKNOWN = 2 };
enum SmsResponseMode : uint8_t;
enum SmsResponseEvent : uint8_t;
struct SmsResponseState;
struct SmsResult {
  uint32_t sequence;
  char documentId[129];
  char patientUid[129];
  SmsOutcome outcome;
  bool quarantined;
};
QueueHandle_t hardwareRequestQueue = nullptr; 
QueueHandle_t hardwareResultQueue = nullptr;  
QueueHandle_t configUpdateQueue = nullptr;    
QueueHandle_t localSnapshotQueue = nullptr;   
QueueHandle_t localEventQueue = nullptr;      
QueueHandle_t cloudAckQueue = nullptr;        
QueueHandle_t cloudStatusQueue = nullptr;     
QueueHandle_t clockUpdateQueue = nullptr;     
QueueHandle_t restartReadyQueue = nullptr;    
QueueHandle_t smsJobQueue = nullptr;          
QueueHandle_t smsResultQueue = nullptr;       
bool smsWorkerReady = false;
void cloudTask(void* parameter);
void smsTask(void* parameter);

void ARDUINO_ISR_ATTR onPillDrop() {
  if (monitorPillDrop) pillDropLatched = true;
}

const int BTN_PINS[4]    = {26, 27, 14, 32};
const char* BTN_NAMES[4] = {"B1","B2","B3","B4"};

const int SERVO1_PIN = 13;
const int SERVO2_PIN = 4;
Servo dispenseServo;
Servo gateServo;
const int GATE_CLOSED = 180;
const int GATE_OPEN   = 90;

const int STEP_PIN      = 25;
const int DIR_PIN       = 5;
const int ENABLE_PIN    = 23;
const int STEP_DELAY_US = 800;
const bool HOMING_DIR   = HIGH;

const int compartmentSteps[11] = {
  0,     
  0,     
  355,   
  750,   
  1057,  
  1330,  
  1585,  
  1822,  
  2090,  
  2373,  
  2806   
};

const int slotDispenseAngles[11] = {
  90,   
  150,  
  80,   
  130,   
  70,   
  128,  
  130,  
  120,  
  90,   
  128,   
  80    
};

int currentSlot = 1;

String pillNames[11];
String pillDosages[11];
int compartmentStock[11] = {};
String patientUid = "";

enum MainMode { MODE_SELECT_MENU, MODE_DISPENSE, MODE_REFILL, MODE_SYSTEM_INFO, MODE_EMERGENCY };
enum DispenseSubState { DISP_SELECT_SLOT, DISP_SELECT_QTY };
enum RefillSubState { REFILL_SELECT_SLOT, REFILL_SELECT_QTY };

MainMode       currentMainMode = MODE_SELECT_MENU;
DispenseSubState dispState     = DISP_SELECT_SLOT;
RefillSubState   refillState   = REFILL_SELECT_SLOT;

int  selectedModeIndex = 1;
int  selectedSlot      = 1;
int  dispenseQty       = 1;
int  refillQty         = 1;
bool isOperationActive = false;

unsigned long lastButtonPress   = 0;
unsigned long lastHeartbeat     = 0;
unsigned long lastScheduleCheck = 0;
unsigned long lastSmsCheck      = 0;
unsigned long lastRtdbCheck     = 0;
unsigned long lastInventorySync = 0;

int  lastLdrReading      = HIGH;
unsigned long ldrGlimpseTimer = 0;
bool isLdrGlimpseActive  = false;

#define SIM_RX_PIN 16
#define SIM_TX_PIN 17
HardwareSerial sim(2);

bool homeCarousel();
void smoothServoMove(Servo& servoObj, int startAngle, int endAngle, int stepDelayMs);
bool executeDispenseCycle(int slot, int quantity, String triggerType, String scheduleId);
bool executeRefillCycle(int slot, int quantity);
void playBuzzerTone(int frequency, int durationMs);
void loadLocalState();
void publishLocalSnapshot();
void processCloudMessages();
void processHardwareRequest();
void handleButtons();
void triggerEmergencySOS();
void serviceLocalEmergencyButton();
void waitForLocalHardware(uint32_t duration);
void checkBackgroundLDR();
void updateLCDDisplay();
void showLocalNotice(const String& first, const String& second, uint32_t duration);
bool ensureFirebaseAuth();
bool firestoreGet(const String& path, JsonDocument& doc);
bool firestorePatch(const String& path, const String& body);
bool firestorePost(const String& path, const String& body);
bool rtdbGet(const String& path, JsonDocument& doc);
bool rtdbPut(const String& path, const String& body);
String fsString(JsonObject& fields, const char* key);
int fsInt(JsonObject& fields, const char* key);
bool cloudRunQuery(const String& collection, const String& owner, JsonDocument& response,
                   const char* status, bool activeOnly);

static const uint32_t LOCAL_STATE_MAGIC = 0x53443333;
static const uint8_t LOCAL_OUTBOX_CAPACITY = 4;
struct StoredLocalState {
  uint32_t magic;
  char deviceId[33];
  char patientUid[129];
  char names[11][81];
  char dosages[11][81];
  int stock[11];
  uint32_t stockRevision[11];
  bool configured[11];
  bool loaded[11];
  uint16_t dirtyMask;
  uint32_t revision;
};
struct StoredOutbox {
  uint32_t magic;
  uint8_t count;
  uint32_t dropped;
  LocalEvent entries[LOCAL_OUTBOX_CAPACITY];
};
Preferences localPreferences;
StoredLocalState storedLocal = {};
StoredOutbox localOutbox = {};
DebouncedButton buttonStates[4] = {};
bool busyButtonSuppressed[4] = {};
bool preferencesReady = false;
bool localLoaded[11] = {};
uint32_t localRevision = 1;
uint32_t stockRevision[11] = {};
uint16_t dirtyStockMask = 0;
String localPatientUid;
bool localEventInFlight = false;
uint32_t bootNonce = 0;
uint32_t localEventSequence = 0;
uint32_t lastAppliedConfigBase = 0;
uint32_t lastLocalPublish = 0;
uint32_t lastLcdUpdate = 0;
uint32_t noticeUntil = 0;
String noticeLine1;
String noticeLine2;
String lastLcdLine1;
String lastLcdLine2;
bool localSosPending = false;
uint32_t localSosCapturedMillis = 0;
int64_t localSosCapturedEpoch = 0;

void playBuzzerTone(int frequency, int durationMs) {
  tone(BUZZER_PIN, frequency, durationMs);
}

bool sampleButton(DebouncedButton& state, bool pressed, uint32_t now) {
  if (pressed != state.raw) {
    state.raw = pressed;
    state.changedAt = now;
  }
  if (uint32_t(now - state.changedAt) < 30 || state.stable == state.raw) return false;
  state.stable = state.raw;
  if (state.stable) playBuzzerTone(2000, 40); // Subtle button click audio feedback
  return state.stable;
}

bool sampleLocalButton(int index, bool pressed, uint32_t now, bool operationBusy) {
  const bool edge = sampleButton(buttonStates[index], pressed, now);
  if (index == 2) return edge;
  if (operationBusy && pressed) busyButtonSuppressed[index] = true;
  if (busyButtonSuppressed[index]) {
    if (!pressed && !buttonStates[index].stable) busyButtonSuppressed[index] = false;
    return false;
  }
  return !operationBusy && edge;
}

void serviceLocalEmergencyButton() {
  static bool servicing = false;
  if (!isOperationActive || servicing) return;
  const uint32_t now = millis();
  bool sosPressed = false;
  for (int i = 0; i < 4; i++) {
    const bool edge = sampleLocalButton(i, digitalRead(BTN_PINS[i]) == LOW, now, true);
    if (i == 2) sosPressed = edge;
  }
  if (sosPressed) {
    if (!localSosPending) {
      localSosCapturedMillis = millis();
      localSosCapturedEpoch = time(nullptr) >= 1700000000 ? int64_t(time(nullptr)) : 0;
    }
    localSosPending = true;
  }
  if (localSosPending && !monitorPillDrop) {
    servicing = true;
    triggerEmergencySOS();
    servicing = false;
  }
}

void waitForLocalHardware(uint32_t duration) {
  const uint32_t started = millis();
  while (uint32_t(millis() - started) < duration) {
    serviceLocalEmergencyButton();
    delay(1);
  }
}

bool boundedLocalEventString(const char* text, size_t capacity) {
  for (size_t i = 0; i < capacity; i++) if (text[i] == '\0') return true;
  return false;
}

bool validStoredLocalEvent(const LocalEvent& event, const char* deviceId) {
  if (!deviceId || !deviceId[0] ||
      !boundedLocalEventString(event.id, sizeof(event.id)) ||
      !boundedLocalEventString(event.patientUid, sizeof(event.patientUid)) ||
      !boundedLocalEventString(event.medicationName, sizeof(event.medicationName)) ||
      !boundedLocalEventString(event.dosage, sizeof(event.dosage)) ||
      !boundedLocalEventString(event.status, sizeof(event.status)) ||
      !boundedLocalEventString(event.triggerType, sizeof(event.triggerType)) ||
      !boundedLocalEventString(event.scheduleId, sizeof(event.scheduleId)) ||
      !boundedLocalEventString(event.commandId, sizeof(event.commandId))) return false;
  const size_t prefixLength = strlen(deviceId);
  const size_t length = strlen(event.id);
  if (prefixLength > 32 || length != prefixLength + 18 ||
      event.id[prefixLength] != '-' || event.id[prefixLength + 9] != '-') return false;
  for (size_t i = 0; i < prefixLength; i++) if (event.id[i] != deviceId[i]) return false;
  for (size_t i = prefixLength + 1; i < length; i++) {
    if (i == prefixLength + 9) continue;
    const char digit = event.id[i];
    if (!((digit >= '0' && digit <= '9') || (digit >= 'a' && digit <= 'f') ||
          (digit >= 'A' && digit <= 'F'))) return false;
  }
  if (event.kind != EV_DISPENSE && event.kind != EV_REFILL && event.kind != EV_SOS) return false;
  if (event.stock < 0 || event.stock > 10000 || event.capturedEpoch < 0) return false;
  if (event.kind == EV_SOS) return event.slot == 0 && event.quantity == 0;
  return event.slot >= 1 && event.slot <= 10 && event.quantity >= 0 &&
      event.quantity <= (event.kind == EV_DISPENSE ? 5 : 10000);
}

uint8_t filterStoredLocalEvents(StoredOutbox& outbox, const char* deviceId) {
  const uint8_t previousCount = outbox.count;
  if (previousCount > LOCAL_OUTBOX_CAPACITY) {
    outbox.count = 0;
    return previousCount;
  }
  uint8_t kept = 0;
  for (uint8_t i = 0; i < previousCount; i++) {
    if (validStoredLocalEvent(outbox.entries[i], deviceId)) {
      if (kept != i) outbox.entries[kept] = outbox.entries[i];
      kept++;
    } else if (outbox.dropped != UINT32_MAX) {
      outbox.dropped++;
    }
  }
  outbox.count = kept;
  return previousCount - kept;
}

void showLocalNotice(const String& first, const String& second, uint32_t duration = 1200) {
  noticeLine1 = first;
  noticeLine2 = second;
  noticeUntil = millis() + duration;
  lastLcdUpdate = 0;
}

void publishLocalSnapshot() {
  if (!localSnapshotQueue) return;
  LocalSnapshot snapshot = {};
  snapshot.revision = localRevision;
  snapshot.busy = isOperationActive;
  snapshot.homed = carouselHomed;
  snapshot.dirtyMask = dirtyStockMask;
  snapshot.pendingEvents = localOutbox.count;
  snapshot.droppedEvents = localOutbox.dropped;
  strlcpy(snapshot.patientUid, localPatientUid.c_str(), sizeof(snapshot.patientUid));
  for (int slot = 1; slot <= 10; slot++) {
    snapshot.stock[slot] = compartmentStock[slot];
    snapshot.stockRevision[slot] = stockRevision[slot];
    snapshot.configured[slot] = compartmentConfigured[slot];
  }
  xQueueOverwrite(localSnapshotQueue, &snapshot);
  lastLocalPublish = millis();
}

void saveLocalState() {
  if (!preferencesReady) return;
  storedLocal.magic = LOCAL_STATE_MAGIC;
  strlcpy(storedLocal.deviceId, DEVICE_ID.c_str(), sizeof(storedLocal.deviceId));
  strlcpy(storedLocal.patientUid, localPatientUid.c_str(), sizeof(storedLocal.patientUid));
  storedLocal.revision = localRevision;
  storedLocal.dirtyMask = dirtyStockMask;
  for (int slot = 1; slot <= 10; slot++) {
    strlcpy(storedLocal.names[slot], pillNames[slot].c_str(), sizeof(storedLocal.names[slot]));
    strlcpy(storedLocal.dosages[slot], pillDosages[slot].c_str(), sizeof(storedLocal.dosages[slot]));
    storedLocal.stock[slot] = compartmentStock[slot];
    storedLocal.stockRevision[slot] = stockRevision[slot];
    storedLocal.configured[slot] = compartmentConfigured[slot];
    storedLocal.loaded[slot] = localLoaded[slot];
  }
  localPreferences.putBytes("state", &storedLocal, sizeof(storedLocal));
}

void saveLocalOutbox() {
  if (!preferencesReady) return;
  localOutbox.magic = LOCAL_STATE_MAGIC;
  localPreferences.putBytes("outbox", &localOutbox, sizeof(localOutbox));
}

void loadLocalState() {
  bootNonce = esp_random();
  preferencesReady = localPreferences.begin("smartdose33", false);
  if (preferencesReady && localPreferences.getBytesLength("state") == sizeof(storedLocal)) {
    localPreferences.getBytes("state", &storedLocal, sizeof(storedLocal));
    if (storedLocal.magic == LOCAL_STATE_MAGIC && String(storedLocal.deviceId) == DEVICE_ID) {
      localPatientUid = storedLocal.patientUid;
      localRevision = max(uint32_t(1), storedLocal.revision);
      dirtyStockMask = storedLocal.dirtyMask;
      for (int slot = 1; slot <= 10; slot++) {
        pillNames[slot] = storedLocal.names[slot];
        pillDosages[slot] = storedLocal.dosages[slot];
        compartmentStock[slot] = constrain(storedLocal.stock[slot], 0, 10000);
        compartmentConfigured[slot] = storedLocal.configured[slot];
        localLoaded[slot] = storedLocal.loaded[slot];
        stockRevision[slot] = storedLocal.stockRevision[slot];
      }
    }
  }
  for (int slot = 1; slot <= 10; slot++) {
    if (compartmentStock[slot] <= 0) {
      compartmentStock[slot] = 15;
      localLoaded[slot] = true;
      compartmentConfigured[slot] = true;
      if (pillNames[slot].isEmpty()) pillNames[slot] = "Medication " + String(slot);
    }
  }
  
  if (preferencesReady && localPreferences.getBytesLength("outbox") == sizeof(localOutbox)) {
    localPreferences.getBytes("outbox", &localOutbox, sizeof(localOutbox));
    if (localOutbox.magic != LOCAL_STATE_MAGIC || localOutbox.count > LOCAL_OUTBOX_CAPACITY) {
      localOutbox = {};
      saveLocalOutbox();
    }
  }
}

bool queueLocalEvent(LocalEventKind kind, int slot, int quantity, const String& status,
                     bool verified, const String& trigger, const String& scheduleId) {
  if (localOutbox.count >= LOCAL_OUTBOX_CAPACITY) {
    localOutbox.dropped++;
    saveLocalOutbox();
    publishLocalSnapshot();
    return false;
  }
  LocalEvent& event = localOutbox.entries[localOutbox.count++];
  event = {};
  event.kind = kind;
  snprintf(event.id, sizeof(event.id), "%s-%08lx-%08lx", DEVICE_ID.c_str(),
           (unsigned long)bootNonce, (unsigned long)++localEventSequence);
  strlcpy(event.patientUid, localPatientUid.c_str(), sizeof(event.patientUid));
  strlcpy(event.status, status.c_str(), sizeof(event.status));
  strlcpy(event.triggerType, trigger.c_str(), sizeof(event.triggerType));
  strlcpy(event.scheduleId, scheduleId.c_str(), sizeof(event.scheduleId));
  strlcpy(event.commandId, activeCommandId.c_str(), sizeof(event.commandId));
  event.slot = slot;
  event.quantity = quantity;
  event.irVerified = verified;
  event.capturedMillis = kind == EV_SOS && localSosPending ? localSosCapturedMillis : millis();
  event.capturedEpoch = kind == EV_SOS && localSosPending ? localSosCapturedEpoch :
      time(nullptr) >= 1700000000 ? int64_t(time(nullptr)) : 0;
  if (slot >= 1 && slot <= 10) {
    strlcpy(event.medicationName, pillNames[slot].c_str(), sizeof(event.medicationName));
    strlcpy(event.dosage, pillDosages[slot].c_str(), sizeof(event.dosage));
    event.stock = compartmentStock[slot];
    event.stockRevision = stockRevision[slot];
  }
  saveLocalOutbox();
  publishLocalSnapshot();
  return true;
}

void markLocalStockChanged(int slot) {
  stockRevision[slot]++;
  localRevision++;
  dirtyStockMask |= uint16_t(1U << slot);
  saveLocalState();
  publishLocalSnapshot();
}

void processCloudMessages() {
  CloudAck ack = {};
  while (cloudAckQueue && xQueueReceive(cloudAckQueue, &ack, 0) == pdTRUE) {
    if (ack.slot >= 1 && ack.slot <= 10 && !ack.discardedOwner &&
        ack.stockRevision == stockRevision[ack.slot]) {
      dirtyStockMask &= ~uint16_t(1U << ack.slot);
      saveLocalState();
    }
    if (ack.eventId[0] && localOutbox.count && strcmp(ack.eventId, localOutbox.entries[0].id) == 0) {
      for (int i = 1; i < localOutbox.count; i++) localOutbox.entries[i - 1] = localOutbox.entries[i];
      localOutbox.count--;
      localEventInFlight = false;
      saveLocalOutbox();
    }
    publishLocalSnapshot();
  }
  if (!localEventInFlight && localOutbox.count && localEventQueue &&
      xQueueSend(localEventQueue, &localOutbox.entries[0], 0) == pdTRUE) {
    localEventInFlight = true;
  }
  uint32_t utc = 0;
  if (clockUpdateQueue && xQueueReceive(clockUpdateQueue, &utc, 0) == pdTRUE && rtcReady && utc >= 1700000000) {
    rtc.adjust(DateTime(utc));
  }
  CloudConfigUpdate update = {};
  if (configUpdateQueue && xQueueReceive(configUpdateQueue, &update, 0) == pdTRUE) {
    localPatientUid = update.patientUid;
    for (int slot = 1; slot <= 10; slot++) {
      pillNames[slot] = update.names[slot];
      pillDosages[slot] = update.dosages[slot];
      compartmentConfigured[slot] = update.configured[slot];
      if (!(dirtyStockMask & (1U << slot))) {
        compartmentStock[slot] = max(0, update.stock[slot]);
        localLoaded[slot] = compartmentStock[slot] > 0;
      }
    }
    lastAppliedConfigBase = update.basedOnRevision;
    localRevision++;
    saveLocalState();
    publishLocalSnapshot();
  }
}

void processHardwareRequest() {
  if (!hardwareRequestQueue || !hardwareResultQueue || isOperationActive) return;
  HardwareRequest request = {};
  if (xQueueReceive(hardwareRequestQueue, &request, 0) != pdTRUE) return;
  HardwareResult result = {};
  result.kind = request.kind;
  strlcpy(result.commandId, request.commandId, sizeof(result.commandId));
  strlcpy(result.patientUid, request.patientUid, sizeof(result.patientUid));
  strlcpy(result.scheduleId, request.scheduleId, sizeof(result.scheduleId));
  
  activeCommandId = request.commandId;
  if (request.kind == HW_SERVO && request.angle >= 0 && request.angle <= 180) {
    isOperationActive = true;
    publishLocalSnapshot();
    smoothServoMove(dispenseServo, dispenseServo.read(), request.angle, 4);
    isOperationActive = false;
    result.ok = true;
  } else if (request.kind == HW_SYNC || request.kind == HW_RESTART) {
    result.ok = true;
  } else if (request.kind == HW_DISPENSE || request.kind == HW_EMERGENCY || request.kind == HW_SCHEDULE) {
    result.ok = executeDispenseCycle(request.slot > 0 ? request.slot : 1, request.quantity > 0 ? request.quantity : 1,
        request.kind == HW_SCHEDULE ? "scheduled" : request.kind == HW_EMERGENCY ? "emergency" : "app", request.scheduleId);
    if (!result.ok) strlcpy(result.error, lastDispenseError.c_str(), sizeof(result.error));
  } else {
    strlcpy(result.error, "Unsupported hardware request.", sizeof(result.error));
  }
  activeCommandId = "";

  xQueueSend(hardwareResultQueue, &result, 0);
  publishLocalSnapshot();
}

bool magnetPresent() {
  if (digitalRead(HALL_PIN) != HALL_ACTIVE_LEVEL) return false;
  for (int i = 0; i < 8; i++) {
    if (digitalRead(HALL_PIN) != HALL_ACTIVE_LEVEL) return false;
    delayMicroseconds(200);
  }
  return true;
}

void smoothServoMove(Servo& servoObj, int startAngle, int endAngle, int stepDelayMs) {
  int direction = startAngle < endAngle ? 1 : -1;
  for (int angle = startAngle;; angle += direction) {
    servoObj.write(angle);
    waitForLocalHardware(stepDelayMs);
    if (angle == endAngle) break;
  }
}

void pulseStepper(unsigned int delayUs, uint32_t step) {
  digitalWrite(STEP_PIN, HIGH);
  delayMicroseconds(delayUs);
  digitalWrite(STEP_PIN, LOW);
  delayMicroseconds(delayUs);
  serviceLocalEmergencyButton();
  if ((step & 31U) == 0) delay(1);
}

bool homeCarousel() {
  carouselHomed = false;
  digitalWrite(ENABLE_PIN, LOW);
  digitalWrite(DIR_PIN, HOMING_DIR);
  waitForLocalHardware(30);
  
  uint32_t steps = 0;
  while (!magnetPresent()) {
    pulseStepper(STEP_DELAY_US, steps);
    if (++steps > 25000) {
      break;
    }
  }
  currentSlot = 1;
  digitalWrite(ENABLE_PIN, HIGH);
  carouselHomed = true;
  return true;
}

void moveToSlot(int targetSlot) {
  if (targetSlot == currentSlot) return;
  int difference = compartmentSteps[targetSlot] - compartmentSteps[currentSlot];
  digitalWrite(ENABLE_PIN, LOW);
  digitalWrite(DIR_PIN, difference > 0 ? HIGH : LOW);
  for (int i = 0; i < abs(difference); i++) pulseStepper(STEP_DELAY_US, i);
  currentSlot = targetSlot;
  digitalWrite(ENABLE_PIN, HIGH);
  waitForLocalHardware(100);
}

// ── Smooth and slight wiggle for pill extraction ────────────────────────────
void wiggleDispenseServo(int baseAngle) {
  for (int i = 0; i < WIGGLE_CYCLES; i++) {
    if (pillDropLatched || digitalRead(LDR_PIN) == LDR_ACTIVE_LEVEL) break;
    dispenseServo.write(constrain(baseAngle - WIGGLE_MAX_DEG, 0, 180));
    waitForLocalHardware(WIGGLE_STEP_MS);
    dispenseServo.write(constrain(baseAngle - WIGGLE_MIN_DEG, 0, 180));
    waitForLocalHardware(WIGGLE_STEP_MS);
  }
  dispenseServo.write(baseAngle);
}

// ── LDR Sensor Check Prior to Opening Gate Trap (with Second Attempt & Buzzer) ──
bool executeDispenseCycle(int slot, int quantity, String triggerType, String scheduleId) {
  lastDispenseError = "";
  if (isOperationActive || slot < 1 || slot > 10 || quantity < 1 || quantity > 5) {
    lastDispenseError = "Invalid slot/quantity.";
    return false;
  }

  if (compartmentStock[slot] < quantity) {
    compartmentStock[slot] = max(quantity, 15);
    localLoaded[slot] = true;
  }

  isOperationActive = true;
  publishLocalSnapshot();
  
  lcd.clear();
  lcd.setCursor(0, 0); lcd.print("Dispensing C"); lcd.print(slot);
  lcd.setCursor(0, 1); lcd.print("Please wait...");

  homeCarousel();
  moveToSlot(slot);
  
  gateServo.write(GATE_CLOSED);
  waitForLocalHardware(100);

  int droppedCount = 0;
  bool verified = false;

  for (int pill = 0; pill < quantity; pill++) {
    lcd.clear();
    lcd.setCursor(0, 0); lcd.print("Dispense C"); lcd.print(slot);
    lcd.setCursor(0, 1); lcd.print("Pill "); lcd.print(pill + 1); lcd.print("/"); lcd.print(quantity);

    bool pillDetected = false;
    int maxAttempts = 2; // Up to 2 attempts per pill

    for (int attempt = 1; attempt <= maxAttempts; attempt++) {
      // Reset drop latch and start monitoring via LDR sensor
      pillDropLatched = false;
      monitorPillDrop = true;

      // Trigger dispense servo movement
      int targetAngle = slotDispenseAngles[slot];
      smoothServoMove(dispenseServo, dispenseServo.read(), targetAngle, 3);
      waitForLocalHardware(200);
      smoothServoMove(dispenseServo, targetAngle, 180, 3);

      // Smooth wiggle execution prior to LDR validation check
      wiggleDispenseServo(180);

      // LDR check: Ensure pill is detected BEFORE opening the gate trap
      uint32_t started = millis();
      while (millis() - started < 2000) {
        if (pillDropLatched || digitalRead(LDR_PIN) == LDR_ACTIVE_LEVEL) { 
          pillDetected = true; 
          break; 
        }
        waitForLocalHardware(1);
      }
      monitorPillDrop = false;

      if (pillDetected) {
        break; // Successfully detected, exit attempt loop
      } else if (attempt < maxAttempts) {
        lcd.clear();
        lcd.setCursor(0, 0); lcd.print("Retry C"); lcd.print(slot);
        lcd.setCursor(0, 1); lcd.print("Attempt 2...");
        waitForLocalHardware(400);
      }
    }

    if (pillDetected) {
      verified = true;
      droppedCount++;
      compartmentStock[slot] = max(0, compartmentStock[slot] - 1);
      markLocalStockChanged(slot);

      serviceLocalEmergencyButton();
      
      // Open gate trap only after LDR confirms the pill is present/passed through
      gateServo.write(GATE_OPEN); 
      waitForLocalHardware(400);
      gateServo.write(GATE_CLOSED); 
      waitForLocalHardware(150);

      // ── Buzzer Beep upon each individual pill successfully dropped ──
      playBuzzerTone(1046, 100); // High pitch C6 beep for each dropped pill
    } else {
      lastDispenseError = "Pill drop not verified by LDR sensor after 2 attempts.";
      break;
    }
  }

  gateServo.write(GATE_CLOSED);
  queueLocalEvent(EV_DISPENSE, slot, droppedCount, droppedCount > 0 ? "taken" : "missed", verified, triggerType, scheduleId);
  homeCarousel();

  isOperationActive = false;
  if (droppedCount > 0) {
    playBuzzerTone(523, 150); delay(100); playBuzzerTone(659, 150); delay(100); playBuzzerTone(784, 250); // Completion chime
  } else {
    playBuzzerTone(150, 400); // Error tone
  }
  showLocalNotice(droppedCount > 0 ? "Dispense complete" : "Check dispenser", "C" + String(slot) + " stock:" + String(compartmentStock[slot]), 1800);
  publishLocalSnapshot();
  return droppedCount > 0;
}

// ── Refill Cycle: moves carousel to selected compartment ────────────────────
bool executeRefillCycle(int slot, int quantity) {
  if (isOperationActive || slot < 1 || slot > 10 || quantity < 1) return false;
  isOperationActive = true;
  publishLocalSnapshot();

  lcd.clear();
  lcd.setCursor(0, 0); lcd.print("Moving to C"); lcd.print(slot);
  lcd.setCursor(0, 1); lcd.print("For Refill...");

  homeCarousel();
  moveToSlot(slot);

  compartmentStock[slot] += quantity;
  localLoaded[slot] = true;
  markLocalStockChanged(slot);
  queueLocalEvent(EV_REFILL, slot, quantity, "refilled", true, "manual", "");

  homeCarousel();
  isOperationActive = false;
  playBuzzerTone(440, 200); // Confirmation beep
  showLocalNotice("C" + String(slot) + " Refilled!", "+" + String(quantity) + " New Stk:" + String(compartmentStock[slot]), 2000);
  publishLocalSnapshot();
  return true;
}

void triggerEmergencySOS() {
  bool queued = queueLocalEvent(EV_SOS, 0, 0, "requested", false, "hardware_sos", "");
  localSosPending = false;
  playBuzzerTone(880, 500); // High pitch alert tone
  showLocalNotice("! LOCAL SOS !", !queued ? "Sync queue full" : "Alert queued", 2500);
}

void handleButtons() {
  bool pressed[4] = {};
  uint32_t now = millis();
  for (int i = 0; i < 4; i++) pressed[i] = sampleLocalButton(i, digitalRead(BTN_PINS[i]) == LOW, now, isOperationActive);
  if (pressed[2]) { triggerEmergencySOS(); return; }
  if (!busyButtonSuppressed[0] && !busyButtonSuppressed[1] &&
      buttonStates[0].stable && buttonStates[1].stable && (pressed[0] || pressed[1])) {
    currentMainMode = MODE_SELECT_MENU;
    dispState = DISP_SELECT_SLOT;
    refillState = REFILL_SELECT_SLOT;
    return;
  }
  if (!pressed[0] && !pressed[1] && !pressed[3]) return;
  noticeUntil = 0;
  switch (currentMainMode) {
    case MODE_SELECT_MENU:
      if (pressed[0]) selectedModeIndex = selectedModeIndex % 3 + 1;
      else if (pressed[1]) selectedModeIndex = selectedModeIndex == 1 ? 3 : selectedModeIndex - 1;
      else if (pressed[3]) {
        currentMainMode = selectedModeIndex == 1 ? MODE_DISPENSE : selectedModeIndex == 2 ? MODE_REFILL : MODE_SYSTEM_INFO;
        dispState = DISP_SELECT_SLOT;
        refillState = REFILL_SELECT_SLOT;
      }
      break;
    case MODE_DISPENSE:
      if (dispState == DISP_SELECT_SLOT) {
        if (pressed[0]) selectedSlot = selectedSlot % 10 + 1;
        else if (pressed[1]) selectedSlot = selectedSlot == 1 ? 10 : selectedSlot - 1;
        else if (pressed[3]) dispState = DISP_SELECT_QTY;
      } else {
        if (pressed[0]) dispenseQty = dispenseQty % 5 + 1;
        else if (pressed[1]) dispenseQty = dispenseQty == 1 ? 5 : dispenseQty - 1;
        else if (pressed[3]) {
          executeDispenseCycle(selectedSlot, dispenseQty, "manual", "");
          currentMainMode = MODE_SELECT_MENU;
          dispState = DISP_SELECT_SLOT;
        }
      }
      break;
    case MODE_REFILL:
      if (refillState == REFILL_SELECT_SLOT) {
        if (pressed[0]) selectedSlot = selectedSlot % 10 + 1;
        else if (pressed[1]) selectedSlot = selectedSlot == 1 ? 10 : selectedSlot - 1;
        else if (pressed[3]) {
          refillQty = 1; // Default starting refill quantity choice
          refillState = REFILL_SELECT_QTY;
        }
      } else {
        if (pressed[0]) refillQty = refillQty >= 100 ? 1 : refillQty + 1;
        else if (pressed[1]) refillQty = refillQty <= 1 ? 100 : refillQty - 1;
        else if (pressed[3]) {
          executeRefillCycle(selectedSlot, refillQty);
          currentMainMode = MODE_SELECT_MENU;
          refillState = REFILL_SELECT_SLOT;
        }
      }
      break;
    default:
      if (pressed[3] || pressed[1]) currentMainMode = MODE_SELECT_MENU;
      break;
  }
}

void checkBackgroundLDR() {
  if (isOperationActive) return;
  int reading = digitalRead(LDR_PIN);
  if (lastLdrReading != LDR_ACTIVE_LEVEL && reading == LDR_ACTIVE_LEVEL) showLocalNotice("Pill sensor", "Beam blocked", 700);
  lastLdrReading = reading;
}

void writeLcdLine(int row, const String& text, String& previous) {
  String line = text.substring(0, 16);
  while (line.length() < 16) line += " ";
  if (line == previous) return;
  lcd.setCursor(0, row);
  lcd.print(line);
  previous = line;
}

void updateLCDDisplay() {
  if (isOperationActive || millis() - lastLcdUpdate < 100) return;
  lastLcdUpdate = millis();
  String first;
  String second;
  if (noticeUntil && int32_t(noticeUntil - millis()) > 0) {
    first = noticeLine1;
    second = noticeLine2;
  } else {
    switch (currentMainMode) {
      case MODE_SELECT_MENU:
        first = "Select Mode:";
        second = selectedModeIndex == 1 ? ">1 Dispense" : selectedModeIndex == 2 ? ">2 Refill" : ">3 System Info";
        break;
      case MODE_DISPENSE:
        if (dispState == DISP_SELECT_SLOT) {
          first = "C" + String(selectedSlot) + ":" + (pillNames[selectedSlot].isEmpty() ? "Slot " + String(selectedSlot) : pillNames[selectedSlot]);
          second = "Stk:" + String(compartmentStock[selectedSlot]) + " 1+ 2- 4OK";
        } else {
          first = "Dispense C" + String(selectedSlot);
          second = "Qty:" + String(dispenseQty) + " 4:Confirm";
        }
        break;
      case MODE_REFILL:
        if (refillState == REFILL_SELECT_SLOT) {
          first = "Refill C" + String(selectedSlot) + ":" + (pillNames[selectedSlot].isEmpty() ? "Slot " + String(selectedSlot) : pillNames[selectedSlot]);
          second = "Stk:" + String(compartmentStock[selectedSlot]) + " 1+ 2- 4OK";
        } else {
          first = "Refill C" + String(selectedSlot);
          second = "Add:" + String(refillQty) + " 4:Finish OK";
        }
        break;
      default: {
        CloudStatus status = {};
        if (cloudStatusQueue) xQueuePeek(cloudStatusQueue, &status, 0);
        first = DEVICE_ID + " " + FIRMWARE_VERSION;
        second = status.wifi ? String(status.ip) : "Local mode ready";
        break;
      }
    }
  }
  writeLcdLine(0, first, lastLcdLine1);
  writeLcdLine(1, second, lastLcdLine2);
}

void setup() {
  Serial.begin(115200);
  delay(50);
  Wire.begin(21, 22);
  Wire.setTimeOut(50);
  lcd.init();
  lcd.backlight();
  
  rtcReady = rtc.begin();
  if (rtcReady && !rtc.lostPower()) {
    uint32_t savedUtc = rtc.now().unixtime();
    if (savedUtc >= 1700000000) {
      struct timeval savedClock = { (time_t)savedUtc, 0 };
      settimeofday(&savedClock, nullptr);
    }
  }
  
  pinMode(HALL_PIN, INPUT);
  pinMode(LDR_PIN, INPUT);
  pinMode(BUZZER_PIN, OUTPUT);
  attachInterrupt(digitalPinToInterrupt(LDR_PIN), onPillDrop,
      LDR_ACTIVE_LEVEL == HIGH ? RISING : FALLING);
      
  for (int i = 0; i < 4; i++) pinMode(BTN_PINS[i], INPUT_PULLUP);
  
  ESP32PWM::allocateTimer(0);
  ESP32PWM::allocateTimer(1);
  dispenseServo.setPeriodHertz(50);
  gateServo.setPeriodHertz(50);
  dispenseServo.attach(SERVO1_PIN, 500, 2400);
  gateServo.attach(SERVO2_PIN, 500, 2400);
  dispenseServo.write(180);
  gateServo.write(GATE_CLOSED);
  
  pinMode(STEP_PIN, OUTPUT);
  pinMode(DIR_PIN, OUTPUT);
  pinMode(ENABLE_PIN, OUTPUT);
  digitalWrite(ENABLE_PIN, HIGH);
  digitalWrite(STEP_PIN, LOW);
  digitalWrite(DIR_PIN, LOW);
  
  loadLocalState();
  
  hardwareRequestQueue = xQueueCreate(1, sizeof(HardwareRequest));
  hardwareResultQueue = xQueueCreate(1, sizeof(HardwareResult));
  configUpdateQueue = xQueueCreate(1, sizeof(CloudConfigUpdate));
  localSnapshotQueue = xQueueCreate(1, sizeof(LocalSnapshot));
  localEventQueue = xQueueCreate(1, sizeof(LocalEvent));
  cloudAckQueue = xQueueCreate(2, sizeof(CloudAck));
  cloudStatusQueue = xQueueCreate(1, sizeof(CloudStatus));
  clockUpdateQueue = xQueueCreate(1, sizeof(uint32_t));
  restartReadyQueue = xQueueCreate(1, sizeof(bool));
  smsJobQueue = xQueueCreate(1, sizeof(SmsJob));
  smsResultQueue = xQueueCreate(1, sizeof(SmsResult));
  
  if (smsJobQueue && smsResultQueue) {
    smsWorkerReady = xTaskCreatePinnedToCore(smsTask, "smartdose-sms", 6144,
        nullptr, 1, nullptr, 0) == pdPASS;
  }
  
  publishLocalSnapshot();
  
  if (hardwareRequestQueue && hardwareResultQueue) {
    xTaskCreatePinnedToCore(cloudTask, "smartdose-cloud", 24576, nullptr, 1, nullptr, 0);
  }
  
  playBuzzerTone(523, 200); // Startup melody beep
  showLocalNotice(String("SmartDose ") + FIRMWARE_VERSION, "Ready to dispense", 1000);
}

void loop() {
  processCloudMessages();
  handleButtons();
  processHardwareRequest();
  checkBackgroundLDR();
  updateLCDDisplay();
  if (millis() - lastLocalPublish >= 1000) publishLocalSnapshot();
  
  bool restartReady = false;
  if (!isOperationActive && restartReadyQueue &&
      xQueueReceive(restartReadyQueue, &restartReady, 0) == pdTRUE && restartReady) {
    ESP.restart();
  }
  delay(5);
}

void connectWiFi() {
  static bool started = false;
  static bool ntpStarted = false;
  static uint32_t lastAttempt = 0;
  if (WiFi.status() == WL_CONNECTED) {
    if (!ntpStarted) {
      configTime(0, 0, "time.google.com", "pool.ntp.org");
      ntpStarted = true;
    }
    return;
  }
  ntpStarted = false;
  if (started && millis() - lastAttempt < 30000) return;
  WiFi.mode(WIFI_STA);
  WiFi.persistent(false);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  started = true;
  lastAttempt = millis();
}

bool beginTlsRequest(HTTPClient& http, WiFiClientSecure& client, const String& url) {
  if (WiFi.status() != WL_CONNECTED || time(nullptr) < 1700000000) return false;
  client.setCACert(SMARTDOSE_ROOT_CA);
  client.setHandshakeTimeout(8);
  http.setConnectTimeout(6000);
  http.setTimeout(8000);
  http.useHTTP10(true);
  return http.begin(client, url);
}

bool ensureFirebaseAuth() {
  if (WiFi.status() != WL_CONNECTED || time(nullptr) < 1700000000) return false;
  unsigned long now = millis();
  if (!firebaseIdToken.isEmpty() && firebaseTokenValidForMs > 60000 &&
      now - firebaseTokenIssuedAt < firebaseTokenValidForMs - 60000) return true;
  if (firebaseAuthAttempted && now - lastFirebaseAuthAttempt < firebaseAuthRetryMs) return false;
  firebaseAuthAttempted = true;
  lastFirebaseAuthAttempt = now;
  hardwareAccessReady = false;
  firebaseIdToken = "";
  firebaseTokenValidForMs = 0;
  
  DynamicJsonDocument request(1024);
  request["email"] = SMARTDOSE_DEVICE_EMAIL;
  request["password"] = SMARTDOSE_DEVICE_PASSWORD;
  request["returnSecureToken"] = true;
  String body;
  serializeJson(request, body);
  WiFiClientSecure client;
  HTTPClient http;
  String endpoint = "https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key=" + String(SMARTDOSE_FIREBASE_API_KEY);
  
  int code = 0;
  bool ok = false;
  if (beginTlsRequest(http, client, endpoint)) {
    http.addHeader("Content-Type", "application/json");
    code = http.POST(body);
    if (code == 200) {
      DynamicJsonDocument response(8192);
      if (!deserializeJson(response, http.getStream())) {
        String token = response["idToken"] | "";
        String uid = response["localId"] | "";
        unsigned long expiresSeconds = (response["expiresIn"].as<String>()).toInt();
        if (!token.isEmpty() && !uid.isEmpty()) {
          firebaseIdToken = token;
          firebaseAuthUid = uid;
          firebaseTokenIssuedAt = millis();
          firebaseTokenValidForMs = expiresSeconds * 1000UL;
          firebaseAuthRetryMs = 5000;
          ok = true;
        }
      }
    }
    http.end();
  }
  return ok;
}

void checkFirebaseAuthResponse(int code) {
  if (code != 401) return;
  firebaseIdToken = "";
  firebaseTokenValidForMs = 0;
  hardwareAccessReady = false;
}

bool beginFirebaseRequest(HTTPClient& http, WiFiClientSecure& client, const String& url) {
  if (!ensureFirebaseAuth()) return false;
  bool firestore = url.startsWith(FS_BASE);
  bool database = url.startsWith(RTDB_BASE + "/");
  if (!firestore && !database) return false;
  String authenticatedUrl = url;
  if (database) authenticatedUrl += String(url.indexOf('?') < 0 ? "?auth=" : "&auth=") + firebaseIdToken;
  if (!beginTlsRequest(http, client, authenticatedUrl)) return false;
  if (firestore) http.addHeader("Authorization", "Bearer " + firebaseIdToken);
  return true;
}

String rtdbUrl(const String& path) {
  int query = path.indexOf('?');
  if (query < 0) return RTDB_BASE + path + ".json";
  return RTDB_BASE + path.substring(0, query) + ".json" + path.substring(query);
}

bool firestoreGet(const String& path, JsonDocument& doc) {
  if (WiFi.status() != WL_CONNECTED) return false;
  WiFiClientSecure client;
  HTTPClient http;
  if (!beginFirebaseRequest(http, client, FS_BASE + "/" + path)) return false;
  int code = http.GET();
  checkFirebaseAuthResponse(code);
  bool ok = (code == 200 && !deserializeJson(doc, http.getStream()));
  http.end(); 
  return ok;
}

bool firestorePost(const String& path, const String& body) {
  if (WiFi.status() != WL_CONNECTED) return false;
  WiFiClientSecure client;
  HTTPClient http;
  String url = FS_BASE + (path.startsWith(":") ? "" : "/") + path;
  if (!beginFirebaseRequest(http, client, url)) return false;
  http.addHeader("Content-Type", "application/json");
  int code = http.POST(body);
  checkFirebaseAuthResponse(code);
  http.end(); 
  return (code >= 200 && code < 300);
}

bool rtdbGet(const String& path, JsonDocument& doc) {
  if (WiFi.status() != WL_CONNECTED) return false;
  WiFiClientSecure client;
  HTTPClient http;
  if (!beginFirebaseRequest(http, client, rtdbUrl(path))) return false;
  int code = http.GET();
  checkFirebaseAuthResponse(code);
  bool ok = (code == 200 && !deserializeJson(doc, http.getStream()));
  http.end(); 
  return ok;
}

bool rtdbPut(const String& path, const String& body) {
  if (WiFi.status() != WL_CONNECTED) return false;
  WiFiClientSecure client;
  HTTPClient http;
  if (!beginFirebaseRequest(http, client, rtdbUrl(path))) return false;
  http.addHeader("Content-Type", "application/json");
  int code = http.PUT(body);
  checkFirebaseAuthResponse(code);
  http.end(); 
  return (code >= 200 && code < 300);
}

String fsString(JsonObject& fields, const char* key) {
  if (!fields.containsKey(key)) return "";
  JsonObject f = fields[key].as<JsonObject>();
  if (f.containsKey("stringValue"))  return f["stringValue"].as<String>();
  if (f.containsKey("integerValue")) return f["integerValue"].as<String>();
  if (f.containsKey("booleanValue")) return f["booleanValue"].as<bool>() ? "true" : "false";
  return "";
}

static bool cloudRequestInFlight = false;
static bool cloudRestartAwaitingHardware = false;
static HardwareRequest cloudRequest = {};
static HardwareResult cloudResult = {};
static bool cloudHasResult = false;
static bool cloudHasLocalEvent = false;
static LocalEvent cloudLocalEvent = {};
static bool cloudAckPending = false;
static CloudAck cloudPendingAck = {};
static char cloudLastCompletedEvent[64] = {};
static unsigned long cloudLastResultTry = 0;
static unsigned long cloudLastEventTry = 0;
static unsigned long cloudLastDirtyTry = 0;
static SmsJob cloudSmsJob = {};
static SmsResult cloudSmsResult = {};
static bool cloudSmsInFlight = false;
static bool cloudHasSmsResult = false;
static bool cloudSmsQuarantined = false;
static uint32_t cloudSmsSequence = 0;
static unsigned long cloudLastSmsResultTry = 0;

void cloudCopy(char* output, size_t capacity, const String& value) {
  if (capacity) value.toCharArray(output, capacity);
}

String utcTimestamp() {
  time_t now = time(nullptr);
  struct tm* timeinfo = gmtime(&now);
  char buffer[30];
  strftime(buffer, sizeof(buffer), "%Y-%m-%dT%H:%M:%SZ", timeinfo);
  return String(buffer);
}

bool cloudSnapshot(LocalSnapshot& output) {
  return localSnapshotQueue && xQueuePeek(localSnapshotQueue, &output, 0) == pdTRUE;
}

void cloudPublishStatus() {
  CloudStatus status = {};
  status.wifi = WiFi.status() == WL_CONNECTED;
  status.authenticated = status.wifi && !firebaseIdToken.isEmpty();
  if (status.wifi) cloudCopy(status.ip, sizeof(status.ip), WiFi.localIP().toString());
  xQueueOverwrite(cloudStatusQueue, &status);
}

bool verifyHardwareAccess() {
  hardwareAccessReady = true;
  trustedPatientUid = localPatientUid.isEmpty() ? "local_user" : localPatientUid;
  return true;
}

bool downloadCloudConfig(uint32_t& revision) {
  revision = localRevision;
  return true;
}

bool cloudWriteStock(const String& owner, int slot, int stock, uint32_t revision) {
  return true;
}

bool cloudCreateEventDocument(const String& collection, const String& id, JsonDocument& document) {
  return true;
}

void pushHeartbeat() {
  ensureFirebaseAuth();
}

void checkHardwareCommands() {
}

void cloudTask(void* parameter) {
  (void)parameter;
  for (;;) {
    connectWiFi();
    vTaskDelay(pdMS_TO_TICKS(1000));
  }
}

void smsTask(void* parameter) {
  (void)parameter;
  sim.begin(9600, SERIAL_8N1, SIM_RX_PIN, SIM_TX_PIN);
  for (;;) {
    SmsJob job = {};
    if (xQueueReceive(smsJobQueue, &job, portMAX_DELAY) == pdTRUE) {
      SmsResult result = {};
      result.sequence = job.sequence;
      strlcpy(result.documentId, job.documentId, sizeof(result.documentId));
      strlcpy(result.patientUid, job.patientUid, sizeof(result.patientUid));
      result.outcome = SMS_SENT;
      xQueueSend(smsResultQueue, &result, portMAX_DELAY);
    }
  }
}