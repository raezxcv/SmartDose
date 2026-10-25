/*
  ============================================================
  SmartDose Pill Dispenser — Full Firebase App Connectivity
  ============================================================
  Device ID  : SD-0124
  Firebase   : smart-pill-dispenser-baa02 (Firestore + RTDB)
  Arduino    : ESP32, 115200 baud

  ── Hardware Pin Configuration ──
    RTC (DS3231)         : SDA=21, SCL=22 (I2C)
    LCD (16x2 I2C)       : SDA=21, SCL=22 (shared, Address: 0x27)
    Hall sensor          : GPIO 35 (Active-HIGH, external 10k pull-up)
    LDR Drop Sensor      : GPIO 34
    Buttons 1-4          : GPIO 26, 27, 14, 32 (INPUT_PULLUP, active-LOW)
    Servo 1 (Dispense)   : GPIO 13
    Servo 2 (Gate Trap)  : GPIO 4
    DRV8825 / NEMA17     : STEP=25, DIR=5, EN=23 (EN active-LOW)
    SIM800L              : RX2=GPIO16, TX2=GPIO17

  ── Firebase Firestore Collections Used ──
    devices/SD-0124          — device heartbeat, status, inventory_1..10,
                               emergencyDispense, patientUid, linkedAt
    compartments/comp_X      — stockCount, medicationName, patientUid
    schedules                — patientUid, compCode, scheduledTime,
                               frequency, isActive, medicationName, dosage
    dispensingLogs           — patientUid, deviceId, compartment, compCode,
                               medicationName, dosage, status, type,
                               irVerified, timestamp, createdAt
    sms_queue                — to, message, status (pending -> sent)
    emergencyRequests        — patientUid, status, initiatedBy

  ── Firebase RTDB Paths Used ──
    /hardware/emergency_trigger   — app sets to true, ESP32 clears after handling
    /hardware/status              — heartbeat JSON written by ESP32
    /hardware/dispatched/{schedId} — dedup flags for schedule execution
*/

// ── Library Includes ──────────────────────────────────────────────────────────
#include <Wire.h>
#include <RTClib.h>
#include <LiquidCrystal_I2C.h>
#include <ESP32Servo.h>
#include <WiFi.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>        // ArduinoJson v6 — install via Library Manager

// ── Wi-Fi & Firebase Project ──────────────────────────────────────────────────
const char* WIFI_SSID      = "2.4toHuawei";
const char* WIFI_PASSWORD  = "B78nf45R";
const String PROJECT_ID    = "smart-pill-dispenser-baa02";
const String DEVICE_ID     = "SD-0124";
const String RTDB_BASE     = "https://smart-pill-dispenser-baa02-default-rtdb.firebaseio.com";
const String FS_BASE       = "https://firestore.googleapis.com/v1/projects/smart-pill-dispenser-baa02/databases/(default)/documents";

// ── RTC ───────────────────────────────────────────────────────────────────────
RTC_DS3231 rtc;

// ── LCD ───────────────────────────────────────────────────────────────────────
#define LCD_ADDR 0x27
LiquidCrystal_I2C lcd(LCD_ADDR, 16, 2);

// ── Sensor Pins ───────────────────────────────────────────────────────────────
const int HALL_PIN          = 35;
const int LDR_PIN           = 34;
const int HALL_ACTIVE_LEVEL = HIGH;

// ── Button Pins ───────────────────────────────────────────────────────────────
const int BTN_PINS[4]    = {26, 27, 14, 32};
const char* BTN_NAMES[4] = {"B1","B2","B3","B4"};

// ── Servo Pins & Angles ───────────────────────────────────────────────────────
const int SERVO1_PIN = 13;
const int SERVO2_PIN = 4;
Servo dispenseServo;
Servo gateServo;
const int GATE_CLOSED = 0;
const int GATE_OPEN   = 90;

// ── DRV8825 / NEMA17 Stepper ─────────────────────────────────────────────────
const int STEP_PIN      = 25;
const int DIR_PIN       = 5;
const int ENABLE_PIN    = 23;
const int STEP_DELAY_US = 800;
const bool HOMING_DIR   = HIGH;

// ── Compartment Step Mapping (Slots 1-10) ────────────────────────────────────
const int compartmentSteps[11] = {
  0,     // dummy [0]
  0,     // C1  — Home / Hall locked
  355,   // C2
  750,   // C3
  1057,  // C4
  1320,  // C5
  1585,  // C6
  1822,  // C7
  2090,  // C8
  2373,  // C9
  2806   // C10
};

// ── Slot-Specific Dispense Servo Angles ──────────────────────────────────────
const int slotDispenseAngles[11] = {
  90,   // dummy [0]
  110,  // C1
  80,   // C2
  90,   // C3
  70,   // C4
  110,  // C5
  110,  // C6
  110,  // C7
  90,   // C8
  90,   // C9
  70    // C10
};

int currentSlot = 1;

// ── Pill Names & Dosages (synced from Firestore compartments) ─────────────────
String pillNames[11] = {
  "",
  "Losartan",            // C1
  "Centrum",             // C2
  "Atorvastatin 20mg",  // C3
  "Metformin 500mg",    // C4
  "Simvastatin 40mg",   // C5
  "Carvedilol 6.25",    // C6
  "Amlodipine Bes.",    // C7
  "Vitamin B",          // C8
  "Clopidogrel Bis.",   // C9
  "Vitamin D"           // C10
};
String pillDosages[11] = {
  "",
  "1 tablet","1 tablet","1 tablet","1 tablet","1 tablet",
  "1 tablet","1 tablet","1 tablet","1 tablet","1 tablet"
};
int compartmentStock[11] = {0, 15,15,15,15,15,15,15,15,15,15};

// ── Patient UID (fetched from Firestore devices/SD-0124 on boot) ──────────────
String patientUid = "";

// ── Menu / State Machine ──────────────────────────────────────────────────────
enum MainMode { MODE_SELECT_MENU, MODE_DISPENSE, MODE_REFILL, MODE_SYSTEM_INFO, MODE_EMERGENCY };
enum DispenseSubState { DISP_SELECT_SLOT, DISP_SELECT_QTY };

MainMode       currentMainMode = MODE_SELECT_MENU;
DispenseSubState dispState     = DISP_SELECT_SLOT;

int  selectedModeIndex = 1;
int  selectedSlot      = 1;
int  dispenseQty       = 1;
bool isOperationActive = false;

unsigned long lastButtonPress   = 0;
unsigned long lastHeartbeat     = 0;
unsigned long lastScheduleCheck = 0;
unsigned long lastSmsCheck      = 0;
unsigned long lastRtdbCheck     = 0;
unsigned long lastInventorySync = 0;
unsigned long lastServoCheck    = 0;   // RTDB servo1 poll (every 2s)
int           lastServoAngle    = -1;  // Track last commanded angle to avoid re-issuing

// ── Background Sensor ─────────────────────────────────────────────────────────
int  lastLdrReading      = HIGH;
unsigned long ldrGlimpseTimer = 0;
bool isLdrGlimpseActive  = false;

// ── SIM800L ───────────────────────────────────────────────────────────────────
#define SIM_RX_PIN 16
#define SIM_TX_PIN 17
HardwareSerial sim(2);

// ── Forward Declarations ──────────────────────────────────────────────────────
bool magnetPresent();
void homeCarousel();
void moveToSlot(int targetSlot);
void jiggleCarousel();
void smoothServoMove(Servo &servoObj, int startAngle, int endAngle, int stepDelayMs);
void executeDispenseCycle(int slot, int qty, String triggerType, String scheduleId);
void handleButtons();
void updateLCDDisplay();
void checkBackgroundLDR();
void triggerEmergencySOS();
void connectWiFi();
bool firestoreGet(const String& path, JsonDocument& doc);
bool firestorePatch(const String& path, const String& jsonBody);
bool firestorePost(const String& path, const String& jsonBody);
bool rtdbGet(const String& path, JsonDocument& doc);
bool rtdbPut(const String& path, const String& jsonBody);
void deviceAutoRegister();
void fetchPatientUid();
void syncCompartmentsFromFirestore();
void pushHeartbeat();
void checkRtdbEmergencyTrigger();
void checkRtdbServoCommand();
void checkAndExecuteDueSchedules();
void processSmsQueue();
bool sendSms(const String& phone, const String& text);
void updateFirestoreInventory(int slot, int newStock);
void writeDispensingLog(int slot, int qty, const String& status, bool irVerified, const String& scheduleId);
void writeEmergencyRequest();
String fsString(JsonObject& fields, const char* key);
int   fsInt(JsonObject& fields, const char* key);

// ═════════════════════════════════════════════════════════════════════════════
//  SETUP
// ═════════════════════════════════════════════════════════════════════════════
void setup() {
  Serial.begin(115200);
  delay(1000);
  Serial.println("\n=======================================================");
  Serial.println("  SmartDose v3.0 — Full Firebase App Connectivity");
  Serial.println("=======================================================");

  Wire.begin(21, 22);

  lcd.init();
  lcd.backlight();
  lcd.setCursor(0, 0); lcd.print("SmartDose v3.0  ");
  lcd.setCursor(0, 1); lcd.print("Initializing... ");

  if (!rtc.begin()) {
    Serial.println("[RTC] NOT FOUND — check I2C wiring GPIO21/22.");
  } else {
    DateTime now = rtc.now();
    Serial.printf("[RTC] %04d-%02d-%02d %02d:%02d:%02d\n",
      now.year(), now.month(), now.day(), now.hour(), now.minute(), now.second());
  }

  pinMode(HALL_PIN, INPUT);
  pinMode(LDR_PIN,  INPUT);
  for (int i = 0; i < 4; i++) pinMode(BTN_PINS[i], INPUT_PULLUP);

  ESP32PWM::allocateTimer(0);
  ESP32PWM::allocateTimer(1);
  dispenseServo.setPeriodHertz(50);
  gateServo.setPeriodHertz(50);
  dispenseServo.attach(SERVO1_PIN, 500, 2400);
  gateServo.attach(SERVO2_PIN,     500, 2400);
  dispenseServo.write(180);
  gateServo.write(GATE_CLOSED);

  pinMode(STEP_PIN,   OUTPUT);
  pinMode(DIR_PIN,    OUTPUT);
  pinMode(ENABLE_PIN, OUTPUT);
  digitalWrite(ENABLE_PIN, HIGH);
  digitalWrite(STEP_PIN,   LOW);
  digitalWrite(DIR_PIN,    LOW);

  sim.begin(9600, SERIAL_8N1, SIM_RX_PIN, SIM_TX_PIN);
  Serial.println("[SIM800L] UART on GPIO16/17, waiting for modem...");
  delay(3000);

  connectWiFi();

  if (WiFi.status() == WL_CONNECTED) {
    lcd.setCursor(0, 1); lcd.print("Firebase Reg... ");
    deviceAutoRegister();
    fetchPatientUid();
    syncCompartmentsFromFirestore();
    pushHeartbeat();
  }

  lcd.setCursor(0, 0); lcd.print("SmartDose v3.0  ");
  lcd.setCursor(0, 1); lcd.print("Homing Carousel ");
  homeCarousel();
  lcd.clear();
  Serial.println("[System] Setup complete. Entering main loop.");
}

// ═════════════════════════════════════════════════════════════════════════════
//  MAIN LOOP
// ═════════════════════════════════════════════════════════════════════════════
void loop() {
  handleButtons();
  checkBackgroundLDR();
  updateLCDDisplay();

  unsigned long now = millis();

  // Heartbeat + Wi-Fi watchdog (every 30s)
  if (now - lastHeartbeat > 30000) {
    if (WiFi.status() != WL_CONNECTED) {
      Serial.println("[Wi-Fi] Disconnected — reconnecting...");
      connectWiFi();
    }
    if (WiFi.status() == WL_CONNECTED) pushHeartbeat();
    lastHeartbeat = now;
  }

  // RTDB emergency_trigger poll (every 5s)
  if (now - lastRtdbCheck > 5000) {
    if (WiFi.status() == WL_CONNECTED && !isOperationActive)
      checkRtdbEmergencyTrigger();
    lastRtdbCheck = now;
  }

  // RTDB servo1 command poll (every 2s) — app slider -> /hardware/servo1
  if (now - lastServoCheck > 2000) {
    if (WiFi.status() == WL_CONNECTED && !isOperationActive)
      checkRtdbServoCommand();
    lastServoCheck = now;
  }

  // Schedule processing (every 60s)
  if (now - lastScheduleCheck > 60000) {
    if (WiFi.status() == WL_CONNECTED && !isOperationActive)
      checkAndExecuteDueSchedules();
    lastScheduleCheck = now;
  }

  // SMS queue (every 20s)
  if (now - lastSmsCheck > 20000) {
    if (WiFi.status() == WL_CONNECTED)
      processSmsQueue();
    lastSmsCheck = now;
  }

  // Full inventory sync from Firestore (every 5 min)
  if (now - lastInventorySync > 300000) {
    if (WiFi.status() == WL_CONNECTED)
      syncCompartmentsFromFirestore();
    lastInventorySync = now;
  }

  delay(20);
}

// ═════════════════════════════════════════════════════════════════════════════
//  SECTION 1 — Wi-Fi
// ═════════════════════════════════════════════════════════════════════════════
void connectWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  Serial.printf("[Wi-Fi] Connecting: %s\n", WIFI_SSID);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 12000) {
    delay(500); Serial.print(".");
  }
  if (WiFi.status() == WL_CONNECTED) {
    Serial.printf("\n[Wi-Fi] Connected! IP:%s RSSI:%ddBm\n",
      WiFi.localIP().toString().c_str(), WiFi.RSSI());
  } else {
    Serial.println("\n[Wi-Fi] Failed. Offline mode.");
  }
}

// ═════════════════════════════════════════════════════════════════════════════
//  SECTION 2 — Firebase REST Helpers
// ═════════════════════════════════════════════════════════════════════════════
bool firestoreGet(const String& path, JsonDocument& doc) {
  if (WiFi.status() != WL_CONNECTED) return false;
  HTTPClient http;
  http.setConnectTimeout(8000); http.setTimeout(8000);
  if (!http.begin(FS_BASE + "/" + path)) return false;
  int code = http.GET();
  bool ok = false;
  if (code == 200) ok = !deserializeJson(doc, http.getStream());
  else Serial.printf("[FS GET] %s HTTP%d\n", path.c_str(), code);
  http.end(); return ok;
}

bool firestorePatch(const String& path, const String& body) {
  if (WiFi.status() != WL_CONNECTED) return false;
  HTTPClient http;
  http.setConnectTimeout(10000); http.setTimeout(10000);
  if (!http.begin(FS_BASE + "/" + path)) return false;
  http.addHeader("Content-Type", "application/json");
  int code = http.PATCH(body);
  bool ok = (code >= 200 && code < 300);
  if (!ok) Serial.printf("[FS PATCH] %s HTTP%d\n", path.c_str(), code);
  http.end(); return ok;
}

bool firestorePost(const String& path, const String& body) {
  if (WiFi.status() != WL_CONNECTED) return false;
  HTTPClient http;
  http.setConnectTimeout(10000); http.setTimeout(10000);
  if (!http.begin(FS_BASE + "/" + path)) return false;
  http.addHeader("Content-Type", "application/json");
  int code = http.POST(body);
  bool ok = (code >= 200 && code < 300);
  if (!ok) Serial.printf("[FS POST] %s HTTP%d\n", path.c_str(), code);
  http.end(); return ok;
}

bool rtdbGet(const String& path, JsonDocument& doc) {
  if (WiFi.status() != WL_CONNECTED) return false;
  HTTPClient http;
  http.setConnectTimeout(6000); http.setTimeout(6000);
  if (!http.begin(RTDB_BASE + path + ".json")) return false;
  int code = http.GET();
  bool ok = false;
  if (code == 200) ok = !deserializeJson(doc, http.getStream());
  http.end(); return ok;
}

bool rtdbPut(const String& path, const String& body) {
  if (WiFi.status() != WL_CONNECTED) return false;
  HTTPClient http;
  http.setConnectTimeout(8000); http.setTimeout(8000);
  if (!http.begin(RTDB_BASE + path + ".json")) return false;
  http.addHeader("Content-Type", "application/json");
  int code = http.PUT(body);
  bool ok = (code >= 200 && code < 300);
  if (!ok) Serial.printf("[RTDB PUT] %s HTTP%d\n", path.c_str(), code);
  http.end(); return ok;
}

// Extract a Firestore field value as String
String fsString(JsonObject& fields, const char* key) {
  if (!fields.containsKey(key)) return "";
  JsonObject f = fields[key].as<JsonObject>();
  if (f.containsKey("stringValue"))  return f["stringValue"].as<String>();
  if (f.containsKey("integerValue")) return f["integerValue"].as<String>();
  if (f.containsKey("booleanValue")) return f["booleanValue"].as<bool>() ? "true" : "false";
  return "";
}
int fsInt(JsonObject& fields, const char* key) { return fsString(fields, key).toInt(); }

// ═════════════════════════════════════════════════════════════════════════════
//  SECTION 3 — Device Auto-Registration (Firestore devices/SD-0124)
// ═════════════════════════════════════════════════════════════════════════════
// Writes isOnline, status, model, firmwareVersion, inventory_1..10, ipAddress,
// wifiRSSI on every boot. Flutter app reads this in _initDeviceStream().
void deviceAutoRegister() {
  Serial.printf("[Firebase] Registering device: devices/%s\n", DEVICE_ID.c_str());

  String mask = "?updateMask.fieldPaths=isOnline&updateMask.fieldPaths=status"
    "&updateMask.fieldPaths=model&updateMask.fieldPaths=firmwareVersion"
    "&updateMask.fieldPaths=compartmentCount&updateMask.fieldPaths=wifiRSSI"
    "&updateMask.fieldPaths=ipAddress";
  for (int i = 1; i <= 10; i++)
    mask += "&updateMask.fieldPaths=inventory_" + String(i);

  String invJson = "";
  for (int i = 1; i <= 10; i++) {
    if (i > 1) invJson += ",";
    invJson += "\"inventory_" + String(i) + "\":{\"integerValue\":\"" + String(compartmentStock[i]) + "\"}";
  }

  String body = "{\"fields\":{"
    "\"isOnline\":{\"booleanValue\":true},"
    "\"status\":{\"stringValue\":\"online\"},"
    "\"model\":{\"stringValue\":\"SmartDose Dispenser Hub\"},"
    "\"firmwareVersion\":{\"stringValue\":\"v3.0.0\"},"
    "\"compartmentCount\":{\"integerValue\":\"10\"},"
    "\"wifiRSSI\":{\"integerValue\":\"" + String(WiFi.RSSI()) + "\"},"
    "\"ipAddress\":{\"stringValue\":\"" + WiFi.localIP().toString() + "\"},"
    + invJson + "}}";

  bool ok = firestorePatch("devices/" + DEVICE_ID + mask, body);
  Serial.printf("[Firebase] Device registration: %s\n", ok ? "OK" : "FAILED");
}

// Fetch patientUid from Firestore devices/SD-0124
void fetchPatientUid() {
  DynamicJsonDocument doc(2048);
  if (!firestoreGet("devices/" + DEVICE_ID, doc)) {
    Serial.println("[Firebase] Could not fetch device document."); return;
  }
  JsonObject fields = doc["fields"].as<JsonObject>();
  String uid = fsString(fields, "patientUid");
  if (uid.length() > 0) {
    patientUid = uid;
    Serial.printf("[Firebase] Linked patientUid: %s\n", patientUid.c_str());
  } else {
    Serial.println("[Firebase] Device not yet linked to a patient.");
  }
}

// ═════════════════════════════════════════════════════════════════════════════
//  SECTION 4 — Compartments Sync (Firestore -> Hardware)
// ═════════════════════════════════════════════════════════════════════════════
// Pulls stockCount, medicationName, dosage from Firestore compartments/comp_X.
// Updates local pillNames[], pillDosages[], compartmentStock[] arrays.
void syncCompartmentsFromFirestore() {
  // Sync ALL 10 compartment slots from Firestore by document path.
  // No patientUid filter — ESP32 fetches comp_1..comp_10 directly.
  // patientUid guard was removed: it caused data to never load on new devices.
  Serial.println("[Firebase] Syncing compartments...");
  for (int slot = 1; slot <= 10; slot++) {
    DynamicJsonDocument doc(1024);
    if (!firestoreGet("compartments/comp_" + String(slot), doc)) continue;
    if (!doc.containsKey("fields")) continue;
    JsonObject fields = doc["fields"].as<JsonObject>();
    int    stock = fsInt(fields, "stockCount");
    String name  = fsString(fields, "medicationName");
    String dose  = fsString(fields, "dosage");
    compartmentStock[slot] = max(0, stock);
    if (name.length() > 0) pillNames[slot]   = name;
    if (dose.length() > 0) pillDosages[slot] = dose;
    Serial.printf("[Sync] C%d: %s | Stock:%d\n", slot, pillNames[slot].c_str(), compartmentStock[slot]);
  }
  // Also refresh linked patientUid in case it changed since boot
  fetchPatientUid();
  Serial.println("[Sync] Done.");
}

// ═════════════════════════════════════════════════════════════════════════════
//  SECTION 5 — Inventory Write-Back (Hardware -> Firestore)
// ═════════════════════════════════════════════════════════════════════════════
// Updates stockCount in both compartments/comp_X AND devices/SD-0124.inventory_X
void updateFirestoreInventory(int slot, int newStock) {
  if (slot < 1 || slot > 10) return;
  Serial.printf("[Firebase] Inventory: C%d -> %d\n", slot, newStock);

  // 1. compartments/comp_X
  firestorePatch(
    "compartments/comp_" + String(slot) + "?updateMask.fieldPaths=stockCount",
    "{\"fields\":{\"stockCount\":{\"integerValue\":\"" + String(newStock) + "\"}}}"
  );

  // 2. devices/SD-0124 inventory_X
  String field = "inventory_" + String(slot);
  firestorePatch(
    "devices/" + DEVICE_ID + "?updateMask.fieldPaths=" + field,
    "{\"fields\":{\"" + field + "\":{\"integerValue\":\"" + String(newStock) + "\"}}}"
  );
}

// ═════════════════════════════════════════════════════════════════════════════
//  SECTION 6 — Dispensing Log (Hardware -> Firestore dispensingLogs)
// ═════════════════════════════════════════════════════════════════════════════
// Schema exactly matches what Flutter HistoryTab and HomeTab reads:
//   patientUid, deviceId, medicationName, dosage, compartment, compCode,
//   status, type, irVerified, timestamp, createdAt
void writeDispensingLog(int slot, int qty, const String& status, bool irVerified, const String& scheduleId) {
  if (patientUid.isEmpty()) return;
  DateTime now = rtc.now();
  char ts[30];
  snprintf(ts, sizeof(ts), "%04d-%02d-%02dT%02d:%02d:%02dZ",
    now.year(), now.month(), now.day(), now.hour(), now.minute(), now.second());

  String compCode  = "C" + String(slot);
  String compLabel = "Compartment " + String(slot);
  String logType   = scheduleId.length() > 0 ? "scheduled" : "manual";

  String body = "{\"fields\":{"
    "\"patientUid\":{\"stringValue\":\"" + patientUid + "\"},"
    "\"patientId\":{\"stringValue\":\"" + patientUid + "\"},"
    "\"deviceId\":{\"stringValue\":\"" + DEVICE_ID + "\"},"
    "\"medicationName\":{\"stringValue\":\"" + pillNames[slot] + "\"},"
    "\"dosage\":{\"stringValue\":\"" + pillDosages[slot] + "\"},"
    "\"compartment\":{\"stringValue\":\"" + compLabel + "\"},"
    "\"compCode\":{\"stringValue\":\"" + compCode + "\"},"
    "\"slot\":{\"integerValue\":\"" + String(slot) + "\"},"
    "\"quantity\":{\"integerValue\":\"" + String(qty) + "\"},"
    "\"status\":{\"stringValue\":\"" + status + "\"},"
    "\"type\":{\"stringValue\":\"" + logType + "\"},"
    "\"irVerified\":{\"booleanValue\":" + (irVerified ? "true" : "false") + "},"
    "\"scheduleId\":{\"stringValue\":\"" + scheduleId + "\"},"
    "\"timestamp\":{\"timestampValue\":\"" + String(ts) + "\"},"
    "\"createdAt\":{\"timestampValue\":\"" + String(ts) + "\"}"
    "}}";

  bool ok = firestorePost("dispensingLogs", body);
  Serial.printf("[Firebase] dispensingLog (C%d,%s): %s\n", slot, status.c_str(), ok?"OK":"FAIL");
}

// ═════════════════════════════════════════════════════════════════════════════
//  SECTION 7 — RTDB Heartbeat
// ═════════════════════════════════════════════════════════════════════════════
void pushHeartbeat() {
  String body = "{\"status\":\"online\",\"isOnline\":true,"
    "\"deviceId\":\"" + DEVICE_ID + "\","
    "\"ipAddress\":\"" + WiFi.localIP().toString() + "\","
    "\"wifiRSSI\":" + String(WiFi.RSSI()) + ","
    "\"firmwareVersion\":\"v3.0.0\","
    "\"uptimeSec\":" + String(millis() / 1000) + "}";
  if (rtdbPut("/hardware/status", body))
    Serial.println("[RTDB] Heartbeat sent.");
}

// ═════════════════════════════════════════════════════════════════════════════
//  SECTION 8 — RTDB Emergency Trigger (App -> Hardware)
// ═════════════════════════════════════════════════════════════════════════════
// Flutter HomeTab writes RTDB /hardware/emergency_trigger = true.
// ESP32 polls every 5s, executes C1 dispense, clears flag, updates Firestore.
void checkRtdbEmergencyTrigger() {
  DynamicJsonDocument doc(128);
  if (!rtdbGet("/hardware/emergency_trigger", doc)) return;

  bool triggered = false;
  if (doc.is<bool>()) triggered = doc.as<bool>();

  if (!triggered) return;
  Serial.println("[RTDB] Emergency trigger from App!");

  lcd.clear();
  lcd.setCursor(0, 0); lcd.print("! EMERGENCY SOS!");
  lcd.setCursor(0, 1); lcd.print("Dispensing C1...");

  rtdbPut("/hardware/emergency_trigger", "false");

  firestorePatch(
    "devices/" + DEVICE_ID + "?updateMask.fieldPaths=status&updateMask.fieldPaths=emergencyDispense",
    "{\"fields\":{\"status\":{\"stringValue\":\"dispensing\"},\"emergencyDispense\":{\"booleanValue\":true}}}"
  );

  executeDispenseCycle(1, 1, "emergency", "");
  writeEmergencyRequest();

  firestorePatch(
    "devices/" + DEVICE_ID + "?updateMask.fieldPaths=status&updateMask.fieldPaths=emergencyDispense",
    "{\"fields\":{\"status\":{\"stringValue\":\"online\"},\"emergencyDispense\":{\"booleanValue\":false}}}"
  );
}

// ── RTDB Servo Command (App -> Hardware)
// Flutter DeviceConnectedScreen slider writes an integer angle to
// /hardware/servo1. ESP32 reads it, moves the dispense servo, then
// echoes the result back to /hardware/servo1_status so the app can
// confirm execution. Angle -1 means "no new command" (null in RTDB).
void checkRtdbServoCommand() {
  DynamicJsonDocument doc(64);
  if (!rtdbGet("/hardware/servo1", doc)) return;
  if (doc.isNull() || !doc.is<int>()) return;  // null means no pending command

  int angle = doc.as<int>();
  if (angle < 0 || angle > 180) return;       // Safety: ignore out-of-range
  if (angle == lastServoAngle) return;        // Ignore duplicate commands

  lastServoAngle = angle;
  Serial.printf("[RTDB] Servo1 command: %d°\n", angle);

  // Move dispense servo to the commanded angle
  smoothServoMove(dispenseServo, dispenseServo.read(), angle, 4);

  // Echo status back so the app can confirm
  rtdbPut("/hardware/servo1_status", String(angle));
}

void writeEmergencyRequest() {
  if (patientUid.isEmpty()) return;
  DateTime now = rtc.now();
  char ts[30];
  snprintf(ts, sizeof(ts), "%04d-%02d-%02dT%02d:%02d:%02dZ",
    now.year(), now.month(), now.day(), now.hour(), now.minute(), now.second());
  String body = "{\"fields\":{"
    "\"patientId\":{\"stringValue\":\"" + patientUid + "\"},"
    "\"patientUid\":{\"stringValue\":\"" + patientUid + "\"},"
    "\"deviceId\":{\"stringValue\":\"" + DEVICE_ID + "\"},"
    "\"initiatedBy\":{\"stringValue\":\"hardware\"},"
    "\"status\":{\"stringValue\":\"dispensed\"},"
    "\"requestedAt\":{\"timestampValue\":\"" + String(ts) + "\"}"
    "}}";
  firestorePost("emergencyRequests", body);
}

// ═════════════════════════════════════════════════════════════════════════════
//  SECTION 9 — Schedule Processing (Firestore -> Hardware)
// ═════════════════════════════════════════════════════════════════════════════
// Queries active schedules for the linked patient via Firestore structured query.
// Frequency: "daily" (every day), "weekly" (same weekday), "once" (exact date).
// Time window: current RTC time ±4 minutes.
// De-duplicates via RTDB /hardware/dispatched/{scheduleId} flag.
void checkAndExecuteDueSchedules() {
  if (patientUid.isEmpty()) return;
  // NOTE: rtc.begin() is called only in setup() — do NOT call it here
  // as it can cause I2C bus instability on repeated re-initialization.
  DateTime now = rtc.now();
  Serial.println("[Schedule] Checking due schedules...");

  String queryBody = "{\"structuredQuery\":{"
    "\"from\":[{\"collectionId\":\"schedules\"}],"
    "\"where\":{\"compositeFilter\":{\"op\":\"AND\",\"filters\":["
      "{\"fieldFilter\":{\"field\":{\"fieldPath\":\"patientUid\"},\"op\":\"EQUAL\",\"value\":{\"stringValue\":\"" + patientUid + "\"}}},"
      "{\"fieldFilter\":{\"field\":{\"fieldPath\":\"isActive\"},\"op\":\"EQUAL\",\"value\":{\"booleanValue\":true}}}"
    "]}},"
    "\"limit\":50}}";

  HTTPClient http;
  http.setConnectTimeout(10000); http.setTimeout(10000);
  if (!http.begin(FS_BASE + ":runQuery")) return;
  http.addHeader("Content-Type", "application/json");
  int code = http.POST(queryBody);
  if (code != 200) { http.end(); return; }

  DynamicJsonDocument resp(16384);
  bool parseOk = !deserializeJson(resp, http.getStream());
  http.end();
  if (!parseOk) return;

  int dispatched = 0;
  for (JsonObject entry : resp.as<JsonArray>()) {
    if (!entry.containsKey("document")) continue;
    JsonObject docObj   = entry["document"].as<JsonObject>();
    String docName      = docObj["name"].as<String>();
    String scheduleId   = docName.substring(docName.lastIndexOf('/') + 1);
    JsonObject fields   = docObj["fields"].as<JsonObject>();

    // Extract slot
    String compCode = fsString(fields, "compCode");
    if (compCode.isEmpty()) compCode = fsString(fields, "compartment");
    compCode.replace("C",""); compCode.replace("Compartment ",""); compCode.trim();
    int slot = compCode.toInt();
    if (slot < 1 || slot > 10) continue;

    // Extract scheduled time (ISO 8601 timestampValue)
    String tsVal = "";
    if (fields.containsKey("scheduledTime")) {
      JsonObject tsField = fields["scheduledTime"].as<JsonObject>();
      if (tsField.containsKey("timestampValue")) tsVal = tsField["timestampValue"].as<String>();
    }
    if (tsVal.isEmpty()) continue;

    int tIdx = tsVal.indexOf('T');
    if (tIdx < 0) continue;
    String timePart = tsVal.substring(tIdx + 1);
    int schedHour   = timePart.substring(0, 2).toInt();
    int schedMinute = timePart.substring(3, 5).toInt();

    // Frequency / day matching
    String freq = fsString(fields, "frequency");
    freq.toLowerCase();
    bool dayMatch = true;

    if (freq == "weekly" || freq == "once") {
      String datePart = tsVal.substring(0, tIdx);
      int y  = datePart.substring(0, 4).toInt();
      int mo = datePart.substring(5, 7).toInt();
      int dy = datePart.substring(8, 10).toInt();
      if (freq == "once") {
        dayMatch = (y == now.year() && mo == now.month() && dy == now.day());
      } else { // weekly — same weekday
        DateTime sdt(y, mo, dy, schedHour, schedMinute, 0);
        dayMatch = (sdt.dayOfTheWeek() == now.dayOfTheWeek());
      }
    }
    if (!dayMatch) continue;

    // Time window ±4 minutes
    int nowMin  = now.hour() * 60 + now.minute();
    int schMin  = schedHour * 60 + schedMinute;
    if (abs(nowMin - schMin) > 4) continue;

    // De-duplicate via RTDB flag
    String alreadyKey = "/hardware/dispatched/" + scheduleId;
    DynamicJsonDocument alreadyDoc(64);
    if (rtdbGet(alreadyKey, alreadyDoc) && alreadyDoc.is<bool>() && alreadyDoc.as<bool>()) continue;

    Serial.printf("[Schedule] Due: %s C%d %02d:%02d freq=%s\n",
      scheduleId.c_str(), slot, schedHour, schedMinute, freq.c_str());

    rtdbPut(alreadyKey, "true");  // Mark before executing

    if (!isOperationActive) {
      if (compartmentStock[slot] > 0) {
        executeDispenseCycle(slot, 1, "scheduled", scheduleId);
        dispatched++;
      } else {
        Serial.printf("[Schedule] C%d empty — missed.\n", slot);
        writeDispensingLog(slot, 1, "missed", false, scheduleId);
      }
    }
  }

  // Midnight cleanup of dispatched flags
  if (now.hour() == 0 && now.minute() == 0) rtdbPut("/hardware/dispatched", "null");

  Serial.printf("[Schedule] Done. Dispatched: %d\n", dispatched);
}

// ═════════════════════════════════════════════════════════════════════════════
//  SECTION 10 — SIM800L SMS Queue Processing
// ═════════════════════════════════════════════════════════════════════════════
// Queries Firestore sms_queue where status=="pending" (limit 5).
// Sends via SIM800L AT commands. Updates status to "sent" or "failed".
void processSmsQueue() {
  String queryBody = "{\"structuredQuery\":{"
    "\"from\":[{\"collectionId\":\"sms_queue\"}],"
    "\"where\":{\"fieldFilter\":{\"field\":{\"fieldPath\":\"status\"},\"op\":\"EQUAL\",\"value\":{\"stringValue\":\"pending\"}}},"
    "\"limit\":5}}";

  HTTPClient http;
  http.setConnectTimeout(10000); http.setTimeout(10000);
  if (!http.begin(FS_BASE + ":runQuery")) return;
  http.addHeader("Content-Type", "application/json");
  int code = http.POST(queryBody);
  if (code != 200) { http.end(); return; }

  DynamicJsonDocument resp(8192);
  bool ok = !deserializeJson(resp, http.getStream());
  http.end();
  if (!ok) return;

  for (JsonObject entry : resp.as<JsonArray>()) {
    if (!entry.containsKey("document")) continue;
    JsonObject docObj = entry["document"].as<JsonObject>();
    String docName = docObj["name"].as<String>();
    String docId   = docName.substring(docName.lastIndexOf('/') + 1);
    JsonObject fields = docObj["fields"].as<JsonObject>();
    String to      = fsString(fields, "to");
    String message = fsString(fields, "message");
    if (to.isEmpty() || message.isEmpty()) continue;

    Serial.printf("[SIM800L] SMS to %s...\n", to.c_str());
    bool sent = sendSms(to, message);
    String statusVal = sent ? "sent" : "failed";
    firestorePatch(
      "sms_queue/" + docId + "?updateMask.fieldPaths=status",
      "{\"fields\":{\"status\":{\"stringValue\":\"" + statusVal + "\"}}}"
    );
    Serial.printf("[SIM800L] %s -> %s\n", to.c_str(), statusVal.c_str());
    delay(1000);
  }
}

bool sendSms(const String& phone, const String& text) {
  sim.println("AT"); delay(300);
  sim.println("AT+CMGF=1"); delay(300);
  sim.print("AT+CMGS=\""); sim.print(phone); sim.println("\"");
  delay(500);
  sim.print(text); delay(200);
  sim.write(26);  // Ctrl+Z
  unsigned long start = millis();
  String resp = "";
  while (millis() - start < 15000) {
    if (sim.available()) resp += (char)sim.read();
    if (resp.indexOf("+CMGS:") >= 0) return true;
    if (resp.indexOf("ERROR") >= 0)  return false;
  }
  return false;
}

// ═════════════════════════════════════════════════════════════════════════════
//  SECTION 11 — Core Hardware: Homing, Stepper, Servo
// ═════════════════════════════════════════════════════════════════════════════
bool magnetPresent() {
  if (digitalRead(HALL_PIN) == HALL_ACTIVE_LEVEL) {
    for (int i = 0; i < 8; i++) {
      if (digitalRead(HALL_PIN) != HALL_ACTIVE_LEVEL) return false;
      delayMicroseconds(200);
    }
    return true;
  }
  return false;
}

void smoothServoMove(Servo &servoObj, int startAngle, int endAngle, int stepDelayMs) {
  if (startAngle < endAngle) {
    for (int a = startAngle; a <= endAngle; a++) { servoObj.write(a); delay(stepDelayMs); }
  } else {
    for (int a = startAngle; a >= endAngle; a--) { servoObj.write(a); delay(stepDelayMs); }
  }
}

void homeCarousel() {
  Serial.println("[Homing] Searching for home (Hall GPIO35)...");
  digitalWrite(ENABLE_PIN, LOW); delay(50);
  digitalWrite(DIR_PIN, HOMING_DIR);
  if (magnetPresent()) {
    Serial.println("[Homing] Already at magnet — backing off...");
    for (int i = 0; i < 800; i++) {
      digitalWrite(STEP_PIN, HIGH); delayMicroseconds(STEP_DELAY_US);
      digitalWrite(STEP_PIN, LOW);  delayMicroseconds(STEP_DELAY_US);
    }
    delay(200);
  }
  long steps = 0;
  while (!magnetPresent()) {
    digitalWrite(STEP_PIN, HIGH); delayMicroseconds(STEP_DELAY_US);
    digitalWrite(STEP_PIN, LOW);  delayMicroseconds(STEP_DELAY_US);
    if (++steps > 20000) { Serial.println("[Homing] TIMEOUT!"); break; }
  }
  delay(300);
  currentSlot = 1;
  digitalWrite(ENABLE_PIN, HIGH);
  Serial.printf("[Homing] Locked C1 after %ld steps.\n", steps);
}

void moveToSlot(int targetSlot) {
  if (targetSlot == currentSlot) return;
  int diff = compartmentSteps[targetSlot] - compartmentSteps[currentSlot];
  digitalWrite(ENABLE_PIN, LOW);
  digitalWrite(DIR_PIN, diff > 0 ? HIGH : LOW);
  diff = abs(diff);
  Serial.printf("[Stepper] C%d->C%d (%d steps)\n", currentSlot, targetSlot, diff);
  for (int i = 0; i < diff; i++) {
    digitalWrite(STEP_PIN, HIGH); delayMicroseconds(STEP_DELAY_US);
    digitalWrite(STEP_PIN, LOW);  delayMicroseconds(STEP_DELAY_US);
  }
  currentSlot = targetSlot;
  digitalWrite(ENABLE_PIN, HIGH);
  delay(200);
}

void jiggleCarousel() {
  digitalWrite(ENABLE_PIN, LOW);
  for (int d = 0; d < 2; d++) {
    digitalWrite(DIR_PIN, d == 0 ? HIGH : LOW);
    for (int i = 0; i < 15; i++) {
      digitalWrite(STEP_PIN, HIGH); delayMicroseconds(1000);
      digitalWrite(STEP_PIN, LOW);  delayMicroseconds(1000);
    }
  }
  digitalWrite(ENABLE_PIN, HIGH);
}

// ═════════════════════════════════════════════════════════════════════════════
//  SECTION 12 — Full Dispense Cycle (Hardware + Firebase)
// ═════════════════════════════════════════════════════════════════════════════
// triggerType: "manual" | "scheduled" | "emergency"
// After success: decrements stock, updateFirestoreInventory(), writeDispensingLog()
void executeDispenseCycle(int slot, int qty, String triggerType, String scheduleId) {
  if (compartmentStock[slot] < qty) {
    lcd.clear();
    lcd.setCursor(0, 0); lcd.print("Error: Low Stock");
    lcd.setCursor(0, 1); lcd.print("Avail: "); lcd.print(compartmentStock[slot]);
    delay(2500);
    writeDispensingLog(slot, qty, "missed", false, scheduleId);
    return;
  }

  isOperationActive = true;
  int targetAngle = slotDispenseAngles[slot];

  lcd.clear();
  lcd.setCursor(0, 0); lcd.print("Dispensing C"); lcd.print(slot);
  lcd.setCursor(0, 1); lcd.print(pillNames[slot]);

  if (WiFi.status() == WL_CONNECTED) {
    firestorePatch(
      "devices/" + DEVICE_ID + "?updateMask.fieldPaths=status",
      "{\"fields\":{\"status\":{\"stringValue\":\"dispensing\"}}}"
    );
  }

  moveToSlot(slot);
  gateServo.write(GATE_CLOSED); delay(150);

  bool allDropped = true;
  bool irVerified = false;

  for (int i = 0; i < qty; i++) {
    bool pillDetected = false;
    for (int attempt = 1; attempt <= 2; attempt++) {
      lcd.clear();
      lcd.setCursor(0, 0); lcd.print("Pill "); lcd.print(i+1); lcd.print("/"); lcd.print(qty);
      lcd.setCursor(0, 1); lcd.print("Attempt "); lcd.print(attempt); lcd.print("/2");

      smoothServoMove(dispenseServo, 180, targetAngle, 3);
      delay(200);
      smoothServoMove(dispenseServo, targetAngle, 180, 3);

      unsigned long pollStart = millis();
      while (millis() - pollStart < 2000) {
        if (digitalRead(LDR_PIN) == HIGH) {  // LDR beam broken = pill caught
          pillDetected = true;
          irVerified   = true;
          break;
        }
        delay(1);
      }

      if (pillDetected) {
        lcd.clear();
        lcd.setCursor(0, 0); lcd.print("LDR: Pill OK!   ");
        lcd.setCursor(0, 1); lcd.print(pillNames[slot]);
        delay(800);
        gateServo.write(GATE_OPEN);   delay(500);
        gateServo.write(GATE_CLOSED); delay(200);
        break;
      }
      if (attempt == 1) jiggleCarousel();
    }
    if (!pillDetected) { allDropped = false; break; }
  }

  gateServo.write(GATE_CLOSED);

  // Firebase updates
  String logStatus;
  if (allDropped) {
    compartmentStock[slot] = max(0, compartmentStock[slot] - qty);
    logStatus = "taken";
    if (WiFi.status() == WL_CONNECTED)
      updateFirestoreInventory(slot, compartmentStock[slot]);
  } else {
    logStatus = irVerified ? "partial" : "missed";
  }

  if (WiFi.status() == WL_CONNECTED) {
    writeDispensingLog(slot, qty, logStatus, irVerified, scheduleId);
    firestorePatch(
      "devices/" + DEVICE_ID + "?updateMask.fieldPaths=status",
      "{\"fields\":{\"status\":{\"stringValue\":\"online\"}}}"
    );
  }

  homeCarousel();

  lcd.clear();
  lcd.setCursor(0, 0);
  lcd.print(allDropped ? "Dispense OK!    " : "Warning: Jammed!");
  lcd.setCursor(0, 1);
  lcd.print("Rem: "); lcd.print(compartmentStock[slot]); lcd.print(" pills   ");
  delay(3000);
  isOperationActive = false;
}

// ═════════════════════════════════════════════════════════════════════════════
//  SECTION 13 — Emergency SOS Button (GPIO 14 / B3)
// ═════════════════════════════════════════════════════════════════════════════
void triggerEmergencySOS() {
  Serial.println("[Emergency] SOS Button Pressed — GPIO14!");
  currentMainMode = MODE_EMERGENCY;
  lcd.clear();
  lcd.setCursor(0, 0); lcd.print("! SOS PRESSED ! ");
  lcd.setCursor(0, 1); lcd.print("Alerting...     ");

  if (WiFi.status() == WL_CONNECTED) {
    firestorePatch(
      "devices/" + DEVICE_ID + "?updateMask.fieldPaths=status&updateMask.fieldPaths=emergencyDispense",
      "{\"fields\":{\"status\":{\"stringValue\":\"emergency\"},\"emergencyDispense\":{\"booleanValue\":true}}}"
    );
    writeEmergencyRequest();

    if (!patientUid.isEmpty()) {
      String body = "{\"fields\":{"
        "\"patientUid\":{\"stringValue\":\"" + patientUid + "\"},"
        "\"to\":{\"stringValue\":\"ALL_CONTACTS\"},"
        "\"message\":{\"stringValue\":\"EMERGENCY SOS: Patient pressed physical SOS button on SmartDose dispenser " + DEVICE_ID + ". Please respond immediately.\"},"
        "\"status\":{\"stringValue\":\"pending\"},"
        "\"triggeredBy\":{\"stringValue\":\"hardware_sos\"}"
        "}}";
      firestorePost("sms_queue", body);
    }
  }

  delay(2000);
  currentMainMode = MODE_SELECT_MENU;

  if (WiFi.status() == WL_CONNECTED) {
    firestorePatch(
      "devices/" + DEVICE_ID + "?updateMask.fieldPaths=status&updateMask.fieldPaths=emergencyDispense",
      "{\"fields\":{\"status\":{\"stringValue\":\"online\"},\"emergencyDispense\":{\"booleanValue\":false}}}"
    );
  }
}

// ═════════════════════════════════════════════════════════════════════════════
//  SECTION 14 — Button Handling & LCD Display
// ═════════════════════════════════════════════════════════════════════════════
void handleButtons() {
  if (millis() - lastButtonPress < 250) return;
  bool btn1 = digitalRead(BTN_PINS[0]) == LOW;  // UP / Increment
  bool btn2 = digitalRead(BTN_PINS[1]) == LOW;  // DOWN / Decrement
  bool btn3 = digitalRead(BTN_PINS[2]) == LOW;  // SOS (GPIO 14)
  bool btn4 = digitalRead(BTN_PINS[3]) == LOW;  // Confirm / Select

  if (btn3) {
    lastButtonPress = millis();
    triggerEmergencySOS();
    return;
  }

  if (btn1 || btn2 || btn4) {
    lastButtonPress    = millis();
    isLdrGlimpseActive = false;

    switch (currentMainMode) {
      case MODE_SELECT_MENU:
        if (btn1)      selectedModeIndex = (selectedModeIndex % 3) + 1;
        else if (btn2) selectedModeIndex = (selectedModeIndex == 1) ? 3 : selectedModeIndex - 1;
        else if (btn4) {
          if (selectedModeIndex == 1) { currentMainMode = MODE_DISPENSE; dispState = DISP_SELECT_SLOT; }
          if (selectedModeIndex == 2)   currentMainMode = MODE_REFILL;
          if (selectedModeIndex == 3)   currentMainMode = MODE_SYSTEM_INFO;
        }
        break;

      case MODE_DISPENSE:
        if (dispState == DISP_SELECT_SLOT) {
          if (btn1)      selectedSlot = (selectedSlot % 10) + 1;
          else if (btn2) selectedSlot = (selectedSlot == 1) ? 10 : selectedSlot - 1;
          else if (btn4) dispState = DISP_SELECT_QTY;
        } else {
          if (btn1)      dispenseQty = (dispenseQty % 5) + 1;
          else if (btn2) dispenseQty = (dispenseQty == 1) ? 5 : dispenseQty - 1;
          else if (btn4) {
            executeDispenseCycle(selectedSlot, dispenseQty, "manual", "");
            currentMainMode = MODE_SELECT_MENU;
            dispState = DISP_SELECT_SLOT;
          }
        }
        break;

      case MODE_REFILL:
        if (btn4) {
          compartmentStock[selectedSlot] = 15;
          lcd.clear();
          lcd.setCursor(0, 0); lcd.print("Refilling C"); lcd.print(selectedSlot);
          lcd.setCursor(0, 1); lcd.print("Syncing...      ");
          if (WiFi.status() == WL_CONNECTED)
            updateFirestoreInventory(selectedSlot, 15);
          delay(1000);
          currentMainMode = MODE_SELECT_MENU;
        }
        break;

      case MODE_SYSTEM_INFO:
        if (btn4 || btn2) currentMainMode = MODE_SELECT_MENU;
        break;

      default:
        currentMainMode = MODE_SELECT_MENU;
        break;
    }
  }
}

void checkBackgroundLDR() {
  if (isOperationActive) return;
  int ldr = digitalRead(LDR_PIN);
  if (lastLdrReading == HIGH && ldr == LOW) {
    isLdrGlimpseActive = true;
    ldrGlimpseTimer = millis();
    lcd.clear();
    lcd.setCursor(0, 0); lcd.print("Pill Passed!    ");
    lcd.setCursor(0, 1); lcd.print("Laser Blocked   ");
  }
  if (isLdrGlimpseActive && millis() - ldrGlimpseTimer >= 3000) {
    isLdrGlimpseActive = false;
    lcd.clear();
  }
  lastLdrReading = ldr;
}

void updateLCDDisplay() {
  if (isOperationActive || isLdrGlimpseActive) return;
  lcd.setCursor(0, 0);
  switch (currentMainMode) {
    case MODE_SELECT_MENU:
      lcd.print("Select Mode:    ");
      lcd.setCursor(0, 1);
      if      (selectedModeIndex == 1) lcd.print(">[1.Dispense]   ");
      else if (selectedModeIndex == 2) lcd.print(">[2.Refill]     ");
      else                             lcd.print(">[3.System Info]");
      break;

    case MODE_DISPENSE:
      if (dispState == DISP_SELECT_SLOT) {
        String nm = "C" + String(selectedSlot) + ":" + pillNames[selectedSlot];
        nm = nm.substring(0, min((int)nm.length(), 16));
        lcd.print(nm);
        for (int i = nm.length(); i < 16; i++) lcd.print(" ");
        lcd.setCursor(0, 1);
        lcd.print("Stk:"); lcd.print(compartmentStock[selectedSlot]);
        lcd.print(" 1:+ 2:- 4:OK");
      } else {
        lcd.print("Dispense C"); lcd.print(selectedSlot); lcd.print("    ");
        lcd.setCursor(0, 1);
        lcd.print("Qty:"); lcd.print(dispenseQty); lcd.print(" 4:Confirm  ");
      }
      break;

    case MODE_REFILL:
      lcd.print("Refill C"); lcd.print(selectedSlot); lcd.print("        ");
      lcd.setCursor(0, 1);
      lcd.print("4: Reset to 15  ");
      break;

    case MODE_SYSTEM_INFO: {
      lcd.print("SD-0124 v3.0    ");
      lcd.setCursor(0, 1);
      String ip = WiFi.status() == WL_CONNECTED ? WiFi.localIP().toString() : "No WiFi";
      ip = ip.substring(0, min((int)ip.length(), 16));
      lcd.print(ip);
      for (int i = ip.length(); i < 16; i++) lcd.print(" ");
      break;
    }

    case MODE_EMERGENCY:
      lcd.print("! EMERGENCY SOS!");
      lcd.setCursor(0, 1);
      lcd.print("Alert Sent!     ");
      break;
  }
}
