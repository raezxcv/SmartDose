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
    Buttons 1-4          : GPIO 26, 27, 14, 32 (INPUT_PULLUP, active-LOW)
    Servo 1 (Dispense)   : GPIO 13
    Servo 2 (Gate Trap)  : GPIO 4
    Passive buzzer       : GPIO 12
    DRV8825 / NEMA17     : STEP=25, DIR=5, EN=23 (EN active-LOW)
    SIM800L              : RX2=GPIO16, TX2=GPIO17

  ── Firebase Firestore Collections Used ──
    devices/SD-0124          — device heartbeat, status, inventory_1..10,
                               emergencyDispense, patientUid, linkedAt
    compartments/{deviceId}_comp_X — stockCount, medicationName, patientUid
    schedules                — patientUid, compCode, scheduledTime,
                               frequency, isActive, medicationName, dosage
    dispensingLogs           — patientUid, deviceId, compartment, compCode,
                               medicationName, dosage, status, type,
                               irVerified, timestamp, createdAt
    sms_queue                — to, message, status (pending -> sent)
    emergencyRequests        — patientUid, status, initiatedBy

  ── Firebase RTDB Paths Used ──
    /hardware/{deviceId}/commands/{id} — pending -> processing -> completed/failed
    /hardware/{deviceId}/dispatched/{date}/{schedId} — persistent schedule dedup
*/

// ── Library Includes ──────────────────────────────────────────────────────────
#include <esp_heap_caps.h>
#include <Wire.h>
#include <RTClib.h>
#include <LiquidCrystal_I2C.h>
#include <ESP32Servo.h>
#include <WiFi.h>
#if defined(__has_include)
#if __has_include("SmartDoseGatewaySecrets.h")
#include "SmartDoseGatewaySecrets.h"  // Local-only provisioning; never commit.
#endif
#endif
#ifndef SMARTDOSE_PI_GATEWAY_IPV4
#define SMARTDOSE_PI_GATEWAY_IPV4 ""
#endif
#ifndef SMARTDOSE_PI_GATEWAY_TLS_NAME
#define SMARTDOSE_PI_GATEWAY_TLS_NAME ""
#endif
#ifndef SMARTDOSE_PI_GATEWAY_KEY_HEX
#define SMARTDOSE_PI_GATEWAY_KEY_HEX ""
#endif
#ifndef SMARTDOSE_PI_GATEWAY_CA_PEM
#define SMARTDOSE_PI_GATEWAY_CA_PEM ""
#endif
#ifndef SMARTDOSE_PI_GATEWAY_PORT
#define SMARTDOSE_PI_GATEWAY_PORT 8443
#endif
#include <HTTPClient.h>
#include <ArduinoJson.h>        // ArduinoJson v6 or v7 — install via Library Manager
#include <WiFiClientSecure.h>
#include <time.h>
#include <Preferences.h>
#include <mbedtls/sha256.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/task.h>
#include <sys/time.h>
#include <esp_system.h>
// Local connection settings: Wi-Fi credentials and Firebase identifiers.
#define SMARTDOSE_WIFI_SSID "Bulakti"
#define SMARTDOSE_WIFI_PASSWORD "44444444"
#define SMARTDOSE_DEVICE_ID "SD-0124"
#define SMARTDOSE_PROJECT_ID "smart-pill-dispenser-baa02"
#define SMARTDOSE_RTDB_URL "https://smart-pill-dispenser-baa02-default-rtdb.firebaseio.com"
#define SMARTDOSE_FIREBASE_API_KEY "AIzaSyDfPRQ-uUKxFcVa5M1hkkKYNWZ9e4Ef4v4"
#define SMARTDOSE_DEVICE_EMAIL "sd-0124@devices.smartdose.invalid"
#define SMARTDOSE_DEVICE_PASSWORD "FQ9vueGSUp-9eamo85yCsM3Gba8YppO8xuuadZmrMP6boF83"

// Set LOW if your sensor output goes LOW when a pill blocks the beam.
#define SMARTDOSE_DROP_ACTIVE_LEVEL HIGH

// TLS trust roots are embedded so this sketch needs no companion headers.
// Four Google Trust Services roots for the Firebase endpoints; smaller bundles
// reduce ESP32 TLS heap use. Source: https://pki.goog/repository/
static const char SMARTDOSE_ROOT_CA[] PROGMEM = R"GTSROOTS(
-----BEGIN CERTIFICATE-----
MIIFVzCCAz+gAwIBAgINAgPlk28xsBNJiGuiFzANBgkqhkiG9w0BAQwFADBHMQsw
CQYDVQQGEwJVUzEiMCAGA1UEChMZR29vZ2xlIFRydXN0IFNlcnZpY2VzIExMQzEU
MBIGA1UEAxMLR1RTIFJvb3QgUjEwHhcNMTYwNjIyMDAwMDAwWhcNMzYwNjIyMDAw
MDAwWjBHMQswCQYDVQQGEwJVUzEiMCAGA1UEChMZR29vZ2xlIFRydXN0IFNlcnZp
Y2VzIExMQzEUMBIGA1UEAxMLR1RTIFJvb3QgUjEwggIiMA0GCSqGSIb3DQEBAQUA
A4ICDwAwggIKAoICAQC2EQKLHuOhd5s73L+UPreVp0A8of2C+X0yBoJx9vaMf/vo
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
-----BEGIN CERTIFICATE-----
MIIFVzCCAz+gAwIBAgINAgPlrsWNBCUaqxElqjANBgkqhkiG9w0BAQwFADBHMQsw
CQYDVQQGEwJVUzEiMCAGA1UEChMZR29vZ2xlIFRydXN0IFNlcnZpY2VzIExMQzEU
MBIGA1UEAxMLR1RTIFJvb3QgUjIwHhcNMTYwNjIyMDAwMDAwWhcNMzYwNjIyMDAw
MDAwWjBHMQswCQYDVQQGEwJVUzEiMCAGA1UEChMZR29vZ2xlIFRydXN0IFNlcnZp
Y2VzIExMQzEUMBIGA1UEAxMLR1RTIFJvb3QgUjIwggIiMA0GCSqGSIb3DQEBAQUA
A4ICDwAwggIKAoICAQDO3v2m++zsFDQ8BwZabFn3GTXd98GdVarTzTukk3LvCvpt
nfbwhYBboUhSnznFt+4orO/LdmgUud+tAWyZH8QiHZ/+cnfgLFuv5AS/T3KgGjSY
6Dlo7JUle3ah5mm5hRm9iYz+re026nO8/4Piy33B0s5Ks40FnotJk9/BW9BuXvAu
MC6C/Pq8tBcKSOWIm8Wba96wyrQD8Nr0kLhlZPdcTK3ofmZemde4wj7I0BOdre7k
RXuJVfeKH2JShBKzwkCX44ofR5GmdFrS+LFjKBC4swm4VndAoiaYecb+3yXuPuWg
f9RhD1FLPD+M2uFwdNjCaKH5wQzpoeJ/u1U8dgbuak7MkogwTZq9TwtImoS1mKPV
+3PBV2HdKFZ1E66HjucMUQkQdYhMvI35ezzUIkgfKtzra7tEscszcTJGr61K8Yzo
dDqs5xoic4DSMPclQsciOzsSrZYuxsN2B6ogtzVJV+mSSeh2FnIxZyuWfoqjx5RW
Ir9qS34BIbIjMt/kmkRtWVtd9QCgHJvGeJeNkP+byKq0rxFROV7Z+2et1VsRnTKa
G73VululycslaVNVJ1zgyjbLiGH7HrfQy+4W+9OmTN6SpdTi3/UGVN4unUu0kzCq
gc7dGtxRcw1PcOnlthYhGXmy5okLdWTK1au8CcEYof/UVKGFPP0UJAOyh9OktwID
AQABo0IwQDAOBgNVHQ8BAf8EBAMCAYYwDwYDVR0TAQH/BAUwAwEB/zAdBgNVHQ4E
FgQUu//KjiOfT5nK2+JopqUVJxce2Q4wDQYJKoZIhvcNAQEMBQADggIBAB/Kzt3H
vqGf2SdMC9wXmBFqiN495nFWcrKeGk6c1SuYJF2ba3uwM4IJvd8lRuqYnrYb/oM8
0mJhwQTtzuDFycgTE1XnqGOtjHsB/ncw4c5omwX4Eu55MaBBRTUoCnGkJE+M3DyC
B19m3H0Q/gxhswWV7uGugQ+o+MePTagjAiZrHYNSVc61LwDKgEDg4XSsYPWHgJ2u
NmSRXbBoGOqKYcl3qJfEycel/FVL8/B/uWU9J2jQzGv6U53hkRrJXRqWbTKH7QMg
yALOWr7Z6v2yTcQvG99fevX4i8buMTolUVVnjWQye+mew4K6Ki3pHrTgSAai/Gev
HyICc/sgCq+dVEuhzf9gR7A/Xe8bVr2XIZYtCtFenTgCR2y59PYjJbigapordwj6
xLEokCZYCDzifqrXPW+6MYgKBesntaFJ7qBFVHvmJ2WZICGoo7z7GJa7Um8M7YNR
TOlZ4iBgxcJlkoKM8xAfDoqXvneCbT+PHV28SSe9zE8P4c52hgQjxcCMElv924Sg
JPFI/2R80L5cFtHvma3AH/vLrrw4IgYmZNralw4/KBVEqE8AyvCazM90arQ+POuV
7LXTWtiBmelDGDfrs7vRWGJB82bSj6p4lVQgw1oudCvV0b4YacCs1aTPObpRhANl
6WLAYv7YTVWW4tAR+kg0Eeye7QUd5MjWHYbL
-----END CERTIFICATE-----
-----BEGIN CERTIFICATE-----
MIICCTCCAY6gAwIBAgINAgPluILrIPglJ209ZjAKBggqhkjOPQQDAzBHMQswCQYD
VQQGEwJVUzEiMCAGA1UEChMZR29vZ2xlIFRydXN0IFNlcnZpY2VzIExMQzEUMBIG
A1UEAxMLR1RTIFJvb3QgUjMwHhcNMTYwNjIyMDAwMDAwWhcNMzYwNjIyMDAwMDAw
WjBHMQswCQYDVQQGEwJVUzEiMCAGA1UEChMZR29vZ2xlIFRydXN0IFNlcnZpY2Vz
IExMQzEUMBIGA1UEAxMLR1RTIFJvb3QgUjMwdjAQBgcqhkjOPQIBBgUrgQQAIgNi
AAQfTzOHMymKoYTey8chWEGJ6ladK0uFxh1MJ7x/JlFyb+Kf1qPKzEUURout736G
jOyxfi//qXGdGIRFBEFVbivqJn+7kAHjSxm65FSWRQmx1WyRRK2EE46ajA2ADDL2
4CejQjBAMA4GA1UdDwEB/wQEAwIBhjAPBgNVHRMBAf8EBTADAQH/MB0GA1UdDgQW
BBTB8Sa6oC2uhYHP0/EqEr24Cmf9vDAKBggqhkjOPQQDAwNpADBmAjEA9uEglRR7
VKOQFhG/hMjqb2sXnh5GmCCbn9MN2azTL818+FsuVbu/3ZL3pAzcMeGiAjEA/Jdm
ZuVDFhOD3cffL74UOO0BzrEXGhF16b0DjyZ+hOXJYKaV11RZt+cRLInUue4X
-----END CERTIFICATE-----
-----BEGIN CERTIFICATE-----
MIICCTCCAY6gAwIBAgINAgPlwGjvYxqccpBQUjAKBggqhkjOPQQDAzBHMQswCQYD
VQQGEwJVUzEiMCAGA1UEChMZR29vZ2xlIFRydXN0IFNlcnZpY2VzIExMQzEUMBIG
A1UEAxMLR1RTIFJvb3QgUjQwHhcNMTYwNjIyMDAwMDAwWhcNMzYwNjIyMDAwMDAw
WjBHMQswCQYDVQQGEwJVUzEiMCAGA1UEChMZR29vZ2xlIFRydXN0IFNlcnZpY2Vz
IExMQzEUMBIGA1UEAxMLR1RTIFJvb3QgUjQwdjAQBgcqhkjOPQIBBgUrgQQAIgNi
AATzdHOnaItgrkO4NcWBMHtLSZ37wWHO5t5GvWvVYRg1rkDdc/eJkTBa6zzuhXyi
QHY7qca4R9gq55KRanPpsXI5nymfopjTX15YhmUPoYRlBtHci8nHc8iMai/lxKvR
HYqjQjBAMA4GA1UdDwEB/wQEAwIBhjAPBgNVHRMBAf8EBTADAQH/MB0GA1UdDgQW
BBSATNbrdP9JNqPV2Py1PsVq8JQdjDAKBggqhkjOPQQDAwNpADBmAjEA6ED/g94D
9J+uHXqnLrmvT/aDHQ4thQEd0dlq7A/Cr8deVl5c1RxYIigL9zC2L7F8AjEA8GE8
p/SgguMh1YQdc4acLa/KNJvxn7kjNuK8YAOdgLOaVsjh4rsUecrNIdSUtUlD
-----END CERTIFICATE-----
)GTSROOTS";

// ── Wi-Fi & Firebase Project ──────────────────────────────────────────────────
const char* WIFI_SSID      = SMARTDOSE_WIFI_SSID;
const char* WIFI_PASSWORD  = SMARTDOSE_WIFI_PASSWORD;
const String PROJECT_ID   = SMARTDOSE_PROJECT_ID;
const String DEVICE_ID    = SMARTDOSE_DEVICE_ID;
const String RTDB_BASE    = SMARTDOSE_RTDB_URL;
const String FS_BASE      = "https://firestore.googleapis.com/v1/projects/" + PROJECT_ID + "/databases/(default)/documents";
const long LOCAL_OFFSET_SECONDS = 8 * 3600;  // Philippine schedule/display time
// Unique version for this 1.6-based build; keep numeric for app compatibility.
const char* FIRMWARE_VERSION = "v3.4.37"; // Isolated route diagnostic, based on v3.4.36.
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

// ── RTC ───────────────────────────────────────────────────────────────────────
RTC_DS3231 rtc;

// ── LCD ───────────────────────────────────────────────────────────────────────
static uint8_t activeLcdAddr = 0x27;
#define LCD_ADDR activeLcdAddr
static LiquidCrystal_I2C lcd27(0x27, 16, 2);
static LiquidCrystal_I2C lcd3F(0x3F, 16, 2);
static LiquidCrystal_I2C* pLcd = &lcd27;
static LiquidCrystal_I2C* customLcd = nullptr;
#define lcd (*pLcd)

// ── Sensor Pins ───────────────────────────────────────────────────────────────
const int HALL_PIN          = 35;
const int LDR_PIN           = 34;
const int BUZZER_PIN        = 12;
const int HALL_ACTIVE_LEVEL = HIGH;
#ifndef SMARTDOSE_DROP_ACTIVE_LEVEL
#define SMARTDOSE_DROP_ACTIVE_LEVEL HIGH
#endif
const int LDR_ACTIVE_LEVEL = SMARTDOSE_DROP_ACTIVE_LEVEL;
volatile bool monitorPillDrop = false;
volatile bool pillDropLatched = false;

// Integration contract only. Definitions will be embedded in SmartDose.ino.
struct StoredOutbox; // Arduino-generated function prototypes may precede its definition.
enum HardwareRequestKind : uint8_t { HW_DISPENSE, HW_EMERGENCY, HW_SYNC, HW_RESTART, HW_SCHEDULE, HW_RESUME_SCHEDULES };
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
  bool automaticPaused;
  bool offlineScheduleReady;
  uint8_t offlineScheduleCount;
  uint32_t offlineScheduleSyncedUtc;
  char offlineSmsOutcome[17];
  bool smsContactsReady;
  bool smsAlertsEnabled;
  uint8_t smsContactCount;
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
// A frozen server schedule version, used only by the cloud worker. A schedule
// may not silently follow a compartment when its medication is replaced.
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
const uint8_t OFFLINE_SCHEDULE_LIMIT = 50;
struct CachedSchedule {
  uint32_t startUtc;
  uint32_t dispatchedDay;
  uint32_t medicationHash;
  uint8_t slot;
  uint8_t frequency; // 1=daily, 2=weekly, 3=once; no as-needed auto dosing.
  char id[129];
};
struct ScheduleCacheUpdate {
  uint32_t syncedUtc;
  uint8_t count;
  bool complete;
  char patientUid[129];
  char deviceId[33];
  CachedSchedule rows[OFFLINE_SCHEDULE_LIMIT];
};
struct ScheduleJournalEntry {
  uint64_t key;
  uint32_t localDay;
};
struct ScheduleJournal {
  uint32_t magic;
  char deviceId[33];
  ScheduleJournalEntry entries[OFFLINE_SCHEDULE_LIMIT];
};
struct PairingCodeSnapshot {
  uint32_t generatedAt;
  char pin[7];
  char salt[17];
};
const uint8_t OFFLINE_CONTACT_LIMIT = 4;
struct ContactCacheUpdate {
  uint32_t syncedUtc;
  uint8_t count;
  bool enabled;
  char deviceId[33];
  char patientUid[129];
  char phones[OFFLINE_CONTACT_LIMIT][32];
};
struct OfflineSmsAlert {
  char patientUid[129];
  char eventId[64];
  char message[241];
  char phones[OFFLINE_CONTACT_LIMIT][32];
  uint8_t count;
  uint8_t submittedMask;
  uint8_t doneMask;
  uint8_t attempts[OFFLINE_CONTACT_LIMIT];
};
struct OfflineSmsState {
  uint32_t magic;
  uint32_t sequence;
  char deviceId[33];
  char lastOutcome[17];
  OfflineSmsAlert alerts[3];
};
struct HardwareRequest {
  HardwareRequestKind kind;
  int slot;
  int quantity;
  uint32_t queuedAt;
  uint32_t configRevision;
  uint32_t scheduledDay;
  uint32_t scheduledMinute;
  bool scheduleGatewayConfirmed;
  uint32_t scheduleGatewayConfirmedAt;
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
  uint32_t lastCloudSuccess;
  bool remotePending;
  char ip[16];
  uint8_t configProbeStage;
  uint8_t configProbeAccess;
  uint8_t configProbeParse;
  bool configProbeGatewayFailed;
  int32_t configProbeHttp;
  int32_t configProbeGatewayTls;
  uint32_t configProbeHeap;
  uint32_t configProbeLargest;
  uint8_t configProbeAttempt;
  char configProbeRoute;
  bool configProbeGatewayChecked;
  bool configProbeGatewayConfigured;
  bool configProbeClientTlsValid;
  int32_t configProbeClientTls;
  uint32_t configProbePreHeap;
  uint32_t configProbePreLargest;
  uint32_t configProbePostHeap;
  uint32_t configProbePostLargest;
  uint8_t configProbePoolKiB;
  char lastGatewayFailureKind;
  int32_t lastGatewayFailureDetail;
};
struct SmsJob {
  bool local;
  uint32_t sequence;
  uint32_t queuedAt;
  char documentId[129];
  char patientUid[129];
  char phone[32];
  char message[481];
};
// Copy the selected message out of the query before opening another TLS
// connection; this keeps the query JSON out of the caregiver lookup's heap.
struct PendingCloudSms {
  String documentId;
  String updateTime;
  bool validPayload;
  SmsJob job;
};
bool cloudFindPendingSms(const String& owner, PendingCloudSms& candidate);
enum SmsOutcome : uint8_t { SMS_FAILED = 0, SMS_SENT = 1, SMS_UNKNOWN = 2 };
enum SmsResponseMode : uint8_t;
enum SmsResponseEvent : uint8_t;
struct SmsResponseState;
struct SmsResult {
  bool local;
  uint32_t sequence;
  char documentId[129];
  char patientUid[129];
  SmsOutcome outcome;
  bool quarantined;
};
QueueHandle_t hardwareRequestQueue = nullptr; // worker -> hardware, length1
QueueHandle_t hardwareResultQueue = nullptr;  // hardware -> worker, length1
QueueHandle_t configUpdateQueue = nullptr;    // worker -> hardware, overwrite length1
QueueHandle_t localSnapshotQueue = nullptr;   // hardware -> worker, overwrite length1
QueueHandle_t localEventQueue = nullptr;      // hardware -> worker, length1, FIFO persistent outbox head only
QueueHandle_t cloudAckQueue = nullptr;        // worker -> hardware, length2
QueueHandle_t cloudStatusQueue = nullptr;     // worker -> hardware, overwrite length1
QueueHandle_t clockUpdateQueue = nullptr;     // worker -> hardware, epoch uint32_t length1
QueueHandle_t restartReadyQueue = nullptr;    // worker -> hardware, bool length1 after remote completion ack
QueueHandle_t smsJobQueue = nullptr;          // cloud -> UART task, one captured message
QueueHandle_t smsResultQueue = nullptr;       // UART -> cloud, one actual modem outcome
QueueHandle_t scheduleCacheQueue = nullptr;  // cloud -> main; persisted only by main
QueueHandle_t pairingCodeQueue = nullptr;    // main -> cloud; plaintext never uploaded
QueueHandle_t contactCacheQueue = nullptr;   // cloud -> main; immutable emergency numbers
QueueHandle_t localSmsJobQueue = nullptr;    // main -> UART; no internet dependency
QueueHandle_t localSmsResultQueue = nullptr; // UART -> main; no automatic unknown replay
struct DoseReminderRef {
  char eventId[64];
};
QueueHandle_t doseReminderTrackQueue = nullptr; // main -> cloud, overwrite length 1
QueueHandle_t doseReminderAckQueue = nullptr;   // cloud -> main, overwrite length 1
bool smsWorkerReady = false;
void cloudTask(void* parameter);
void smsTask(void* parameter);
// Only hardware task may call motion/LCD/RTC/Preferences or mutate local arrays.
// Only cloudTask may call WiFi/HTTP/Firebase or mutate firebase auth/owner Strings.
// Only smsTask may initialize/use the SIM UART. Its POD jobs freeze the patient,
// document ID and message; a modem wait never blocks cloud command handling.
// Worker reads LocalSnapshot with xQueuePeek. It publishes CloudConfigUpdate using
// the revision captured BEFORE fetching remote data; main rejects stale snapshots.
// Main preserves dirty local stock across same-owner config downloads.
// Main owns and persists an outbox. Worker ACKs one frozen LocalEvent only after
// actual writes succeed or after verified ownership mismatch (discardedOwner=true).
// Ownerless events must never be attached to a later patient. ACK them discarded.
// Event IDs are deterministic document IDs on retry; never replay physical actions.
// Only one remote request in flight. Worker claims/validates, enqueues; main owns
// motion and returns HardwareResult. Worker retries ONLY result upload, not action.

void ARDUINO_ISR_ATTR onPillDrop() {
  if (monitorPillDrop) pillDropLatched = true;
}

// ── Button Pins ───────────────────────────────────────────────────────────────
const int BTN_PINS[4]    = {26, 27, 14, 32};
const char* BTN_NAMES[4] = {"B1","B2","B3","B4"};

// ── Servo Pins & Angles ───────────────────────────────────────────────────────
const int SERVO1_PIN = 13;
const int SERVO2_PIN = 4;
Servo dispenseServo;
Servo gateServo;
const int GATE_CLOSED = 180;
const int GATE_OPEN   = 90;

// Calibrated extraction wiggle, after the main stroke and before gate release.
const int WIGGLE_MIN_DEG = 0;
const int WIGGLE_MAX_DEG = 15;
const int WIGGLE_CYCLES = 7;
const int WIGGLE_STEP_MS = 80;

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
  1330,  // C5
  1585,  // C6
  1822,  // C7
  2090,  // C8
  2373,  // C9
  2806   // C10
};

// ── Slot-Specific Dispense Servo Angles ──────────────────────────────────────
const int slotDispenseAngles[11] = {
  90,   // dummy [0]
  145,  // C1 - preserve the current working sketch's calibration
  80,   // C2
  130,  // C3
  70,   // C4
  128,  // C5
  130,  // C6
  120,  // C7
  90,   // C8
  128,  // C9
  80    // C10
};

int currentSlot = 1;

// ── Pill Names & Dosages (synced from Firestore compartments) ─────────────────
String pillNames[11];
String pillDosages[11];
int compartmentStock[11] = {};

// ── Patient UID (fetched from Firestore devices/SD-0124 on boot) ──────────────
String patientUid = "";

// ── Menu / State Machine ──────────────────────────────────────────────────────
enum MainMode { MODE_SELECT_MENU, MODE_DISPENSE, MODE_REFILL, MODE_SYSTEM_INFO, MODE_EMERGENCY };
enum DispenseSubState { DISP_SELECT_SLOT, DISP_SELECT_QTY };
enum RefillSubState { REFILL_SELECT_SLOT, REFILL_SELECT_QTY };

MainMode       currentMainMode = MODE_SELECT_MENU;
DispenseSubState dispState     = DISP_SELECT_SLOT;
RefillSubState refillState     = REFILL_SELECT_SLOT;

int  selectedModeIndex = 1;
int  selectedSlot      = 1;
int  dispenseQty       = 1;
int  refillQty         = 1;
bool isOperationActive = false;
uint32_t lastServoDiagnosticMillis = 0;
bool servoDiagnosticReported = false;

unsigned long lastButtonPress   = 0;
unsigned long lastHeartbeat     = 0;
unsigned long lastScheduleCheck = 0;
unsigned long lastSmsCheck      = 0;
unsigned long lastRtdbCheck     = 0;
unsigned long lastInventorySync = 0;

// ── Background Sensor ─────────────────────────────────────────────────────────
int  lastLdrReading      = HIGH;
unsigned long ldrGlimpseTimer = 0;
bool isLdrGlimpseActive  = false;

// ── SIM800L ───────────────────────────────────────────────────────────────────
#define SIM_RX_PIN 16
#define SIM_TX_PIN 17
HardwareSerial sim(2);

// ── Forward Declarations ──────────────────────────────────────────────────────

// Hardware functions are called only by setup()/loop(), never by the network task.
bool homeCarousel();
void smoothServoMove(Servo& servoObj, int startAngle, int endAngle, int stepDelayMs);
bool wiggleDispenseServo(int baseAngle, int slot);
void playDispenseCompletionChime();
void logIdleServoState();
void logServoMotion(const char* operation, int slot, int value);
const char* resetReasonLabel(esp_reset_reason_t reason);
bool executeDispenseCycle(int slot, int quantity, String triggerType, String scheduleId,
    bool scheduleGatewayConfirmed = false, uint32_t scheduleGatewayConfirmedAt = 0);
bool executeRefillCycle(int slot, int quantity);
void loadLocalState();
void publishLocalSnapshot();
void processCloudMessages();
void processHardwareRequest();
void handleButtons();
void triggerEmergencySOS();
void serviceLocalEmergencyButton();
void armDosePickupReminder(const char* eventId, int slot);
void stopDosePickupReminder(const char* line1, const char* line2);
void serviceDosePickupReminder();
void waitForLocalHardware(uint32_t duration);
void checkBackgroundLDR();
void updateLCDDisplay();
bool lcdConnectionReady();
void requestLcdRecovery();
void prepareLcdOperation(const String& first, const String& second);
void showLocalNotice(const String& first, const String& second, uint32_t duration);
bool ensureFirebaseAuth();
bool firestoreGet(const String& path, JsonDocument& doc);
bool firestorePatch(const String& path, const String& body);
bool firestorePost(const String& path, const String& body);
bool rtdbGet(const String& path, JsonDocument& doc);
bool rtdbPut(const String& path, const String& body);
String fsString(JsonObject& fields, const char* key);
int fsInt(JsonObject& fields, const char* key);
bool cloudRunQuery(const String& collection, const String& owner, DynamicJsonDocument& response,
                   const char* status, bool activeOnly, size_t deferredCapacity = 0);

// Hardware task owns this entire section. It never waits for an internet request.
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
// Only the main task accesses Wire, the RTC, and this display state. Recovery
// sends at most one checked LCD nibble per loop while the mechanism is idle.
bool lcdRecoveryPending = false;
bool lcdProbeStarted = false;
uint32_t lastLcdProbe = 0;
uint8_t lcdRecoveryStage = 0;
uint8_t lcdRecoveryNibble = 0;
uint32_t lcdRecoveryWaitStarted = 0;
uint32_t lcdRecoveryWaitMs = 0;
// Same 4-bit initialization and commands as the installed LiquidCrystal_I2C:
// 3,3,3,2 then FUNCTIONSET 0x28, DISPLAY 0x0c, CLEAR, ENTRY 0x06, HOME.
const uint8_t lcdRecoveryNibbles[] = {
  0x30, 0x30, 0x30, 0x20, 0x20, 0x80, 0x00, 0xc0,
  0x00, 0x10, 0x00, 0x60, 0x00, 0x20
};
const uint8_t lcdRecoveryDelaysMs[] = {
  5, 5, 1, 1, 1, 1, 1, 1, 1, 2, 1, 1, 1, 2
};
bool localSosPending = false;
uint32_t localSosCapturedMillis = 0;
int64_t localSosCapturedEpoch = 0;
static ScheduleCacheUpdate localScheduleCache = {};
static ScheduleCacheUpdate incomingScheduleCache = {};
static ScheduleJournal scheduleJournal = {};
// A corrupt or unavailable journal may conceal an earlier dose claim.
static bool localScheduleJournalHealthy = false;
static bool localScheduleCacheReady = false;
static bool localAutomaticPaused = false;
static uint32_t lastOfflineScheduleTick = 0;
static uint32_t lastCloudSuccess = 0; // cloud-task-owned reachability, not Wi-Fi alone
static bool cloudRemoteHold = false;
// Observer state is owned by cloudTask and copied through cloudStatusQueue.
// It never starts a request, changes a decision or contains user information.
static CloudStatus configProbeWork = {};
static bool configProbeActive = false;
static bool configProbeMemoryCaptured = false;
static bool configProbeBatchActive = false;
static uint8_t configProbeSequence = 0;

void configProbeCaptureMemory() {
  if (configProbeMemoryCaptured) return;
  configProbeWork.configProbeHeap = ESP.getFreeHeap();
  configProbeWork.configProbeLargest = ESP.getMaxAllocHeap();
  configProbeMemoryCaptured = true;
}

void configProbeRecord(uint8_t stage) {
  configProbeWork.configProbeStage = stage;
  configProbeCaptureMemory();
}

struct ConfigProbeScope {
  ConfigProbeScope() {
    configProbeWork = {};
    configProbeSequence = configProbeSequence % 99 + 1;
    configProbeWork.configProbeAttempt = configProbeSequence;
    configProbeWork.configProbeRoute = 'U';
    configProbeMemoryCaptured = false;
    configProbeActive = true;
  }
  ~ConfigProbeScope() { configProbeActive = false; }
};
static PairingCodeSnapshot localPairingCode = {};
static ContactCacheUpdate localContacts = {};
static OfflineSmsState offlineSmsState = {};
static bool localSmsInFlight = false, localSmsQuarantined = false, offlineOutageNotified = false;
static int localSmsAlertIndex = -1, localSmsRecipient = -1;
static uint32_t localSmsRetryAt[3][OFFLINE_CONTACT_LIMIT] = {};
static char localSmsOutcome[17] = "none";

static const uint32_t DOSE_REMINDER_INTERVAL_MS = 180000UL;
static const uint32_t DOSE_REMINDER_WINDOW_MS   = 1800000UL;
static const int BUZZER_LOUD_HZ_A = 2700;
static const int BUZZER_LOUD_HZ_B = 3300;
static const int BUZZER_LOUD_HZ_C = 3900;
static bool doseReminderActive = false;
static uint8_t doseReminderSlot = 0;
static uint32_t doseReminderStartedMs = 0;
static uint32_t doseReminderLastBuzzMs = 0;
static uint8_t doseReminderBeepStep = 0;
static uint32_t doseReminderBeepNextMs = 0;
static char doseReminderEventId[64] = "";
static uint32_t doseReminderOkHoldStartMs = 0;

void armDosePickupReminder(const char* eventId, int slot) {
  const uint32_t now = millis();
  doseReminderActive = true;
  doseReminderSlot = uint8_t(slot);
  doseReminderStartedMs = now;
  doseReminderLastBuzzMs = now;
  doseReminderBeepStep = 0;
  doseReminderOkHoldStartMs = 0;
  if (eventId && eventId[0]) strlcpy(doseReminderEventId, eventId, sizeof(doseReminderEventId));
  else doseReminderEventId[0] = '\0';
  if (doseReminderTrackQueue) {
    DoseReminderRef ref = {};
    strlcpy(ref.eventId, doseReminderEventId, sizeof(ref.eventId));
    xQueueOverwrite(doseReminderTrackQueue, &ref);
  }
}

void stopDosePickupReminder(const char* line1, const char* line2) {
  doseReminderActive = false;
  doseReminderBeepStep = 0;
  doseReminderOkHoldStartMs = 0;
  doseReminderEventId[0] = '\0';
  noTone(BUZZER_PIN);
  digitalWrite(BUZZER_PIN, LOW);
  if (doseReminderTrackQueue) {
    DoseReminderRef cleared = {};
    xQueueOverwrite(doseReminderTrackQueue, &cleared);
  }
  if (line1 && line1[0]) showLocalNotice(line1, line2 ? line2 : "", 2000);
}

void serviceDosePickupReminder() {
  if (!doseReminderActive) return;
  if (isOperationActive) {
    if (doseReminderBeepStep) {
      doseReminderBeepStep = 0;
      noTone(BUZZER_PIN);
      digitalWrite(BUZZER_PIN, LOW);
    }
    doseReminderOkHoldStartMs = 0;
    return;
  }
  const uint32_t now = millis();
  // Holding Button 4 (OK) for 600 ms silences the panel reminder if the patient
  // took the medication without opening the mobile app first.
  if (digitalRead(BTN_PINS[3]) == LOW) {
    if (!doseReminderOkHoldStartMs) doseReminderOkHoldStartMs = now;
    else if (uint32_t(now - doseReminderOkHoldStartMs) >= 600UL) {
      currentMainMode = MODE_SELECT_MENU;
      dispState = DISP_SELECT_SLOT;
      refillState = REFILL_SELECT_SLOT;
      stopDosePickupReminder("Dose retrieved", "Reminder stopped");
      tone(BUZZER_PIN, 2637, 120);
      return;
    }
  } else {
    doseReminderOkHoldStartMs = 0;
  }

  // Two-round, 8-pulse sweep across the passive piezo's resonant peaks
  // (2.7 / 3.3 / 3.9 kHz) for higher volume without blocking loop().
  if (doseReminderBeepStep > 0 && int32_t(now - doseReminderBeepNextMs) >= 0) {
    if (doseReminderBeepStep == 8) {
      noTone(BUZZER_PIN);
      digitalWrite(BUZZER_PIN, LOW);
      doseReminderBeepNextMs = now + 220UL;
      doseReminderBeepStep++;
    } else if (doseReminderBeepStep <= 15) {
      const uint8_t roundStep = ((doseReminderBeepStep - 1) % 8) + 1;
      if (roundStep % 2 == 1) {
        const int freq = (roundStep == 1) ? BUZZER_LOUD_HZ_A
            : (roundStep == 5) ? BUZZER_LOUD_HZ_C : BUZZER_LOUD_HZ_B;
        const int dur = (roundStep == 7) ? 420 : 260;
        tone(BUZZER_PIN, freq, dur);
        doseReminderBeepNextMs = now + uint32_t(dur) + 25UL;
        doseReminderBeepStep++;
      } else {
        noTone(BUZZER_PIN);
        digitalWrite(BUZZER_PIN, LOW);
        doseReminderBeepNextMs = now + 35UL;
        doseReminderBeepStep++;
      }
    } else {
      noTone(BUZZER_PIN);
      digitalWrite(BUZZER_PIN, LOW);
      doseReminderBeepStep = 0;
    }
  }

  if (uint32_t(now - doseReminderLastBuzzMs) >= DOSE_REMINDER_INTERVAL_MS) {
    if (uint32_t(now - doseReminderStartedMs) > DOSE_REMINDER_WINDOW_MS) {
      stopDosePickupReminder(nullptr, nullptr);
      return;
    }
    doseReminderLastBuzzMs = now;
    doseReminderBeepStep = 1;
    doseReminderBeepNextMs = now;
    showLocalNotice("Take medication!", "C" + String(doseReminderSlot) + " Hold OK/App", 6000);
  }
}

bool validOfflinePhone(const char* phone) {
  if (!phone || !boundedLocalEventString(phone, 32)) return false;
  const size_t size = strlen(phone);
  if (size < 8 || size > 16) return false;
  for (size_t i = 0; i < size; i++) {
    if (!((phone[i] >= '0' && phone[i] <= '9') || (i == 0 && phone[i] == '+'))) return false;
  }
  return true;
}

// Only the linked caregiver profile may supply a cellular recipient.
bool caregiverPhoneAllowed(const ContactCacheUpdate& contacts, const char* phone) {
  if (!contacts.enabled || !phone || !validOfflinePhone(phone) ||
      contacts.count > OFFLINE_CONTACT_LIMIT) return false;
  for (int i = 0; i < contacts.count; i++) {
    if (!strcmp(contacts.phones[i], phone)) return true;
  }
  return false;
}

bool localCloudAvailable() {
  CloudStatus status = {};
  return cloudStatusQueue && xQueuePeek(cloudStatusQueue, &status, 0) == pdTRUE && status.authenticated;
}

bool saveOfflineSmsState() {
  offlineSmsState.magic = 0x53445334;
  strlcpy(offlineSmsState.deviceId, DEVICE_ID.c_str(), sizeof(offlineSmsState.deviceId));
  strlcpy(offlineSmsState.lastOutcome, localSmsOutcome, sizeof(offlineSmsState.lastOutcome));
  return preferencesReady && localPreferences.putBytes("offlineSms", &offlineSmsState,
      sizeof(offlineSmsState)) == sizeof(offlineSmsState);
}

void loadOfflineSmsState() {
  if (!preferencesReady) return;
  if (localPreferences.getBytesLength("cgContacts") == sizeof(localContacts)) {
    localPreferences.getBytes("cgContacts", &localContacts, sizeof(localContacts));
    bool valid = boundedLocalEventString(localContacts.deviceId, sizeof(localContacts.deviceId)) &&
        boundedLocalEventString(localContacts.patientUid, sizeof(localContacts.patientUid)) &&
        !strcmp(localContacts.deviceId, DEVICE_ID.c_str()) &&
        !strcmp(localContacts.patientUid, localPatientUid.c_str()) && localContacts.count <= OFFLINE_CONTACT_LIMIT;
    for (int i = 0; i < localContacts.count && valid; i++) valid = validOfflinePhone(localContacts.phones[i]);
    if (!valid) localContacts = {};
  }
  if (localPreferences.getBytesLength("offlineSms") != sizeof(offlineSmsState)) return;
  localPreferences.getBytes("offlineSms", &offlineSmsState, sizeof(offlineSmsState));
  if (offlineSmsState.magic != 0x53445334 ||
      !boundedLocalEventString(offlineSmsState.deviceId, sizeof(offlineSmsState.deviceId)) ||
      strcmp(offlineSmsState.deviceId, DEVICE_ID.c_str())) { offlineSmsState = {}; return; }
  if (boundedLocalEventString(offlineSmsState.lastOutcome, sizeof(offlineSmsState.lastOutcome)))
    strlcpy(localSmsOutcome, offlineSmsState.lastOutcome, sizeof(localSmsOutcome));
  for (int i = 0; i < 3; i++) {
    OfflineSmsAlert& alert = offlineSmsState.alerts[i];
    bool valid = boundedLocalEventString(alert.patientUid, sizeof(alert.patientUid)) &&
        boundedLocalEventString(alert.eventId, sizeof(alert.eventId)) &&
        boundedLocalEventString(alert.message, sizeof(alert.message)) && alert.count <= OFFLINE_CONTACT_LIMIT;
    for (int r = 0; r < alert.count && valid; r++) valid = validOfflinePhone(alert.phones[r]);
    if (!valid || strcmp(alert.patientUid, localPatientUid.c_str())) { alert = {}; continue; }
    // A reset after recording submission cannot prove the modem did not send.
    if (alert.submittedMask & ~alert.doneMask) strlcpy(localSmsOutcome, "unknown", sizeof(localSmsOutcome));
    alert.doneMask |= alert.submittedMask;
  }
  saveOfflineSmsState();
}

bool queueOfflineSmsAlert(int index, const char* eventId, const char* message) {
  const uint32_t utc = uint32_t(time(nullptr));
  if (index < 0 || index > 2 || !smsWorkerReady || localPatientUid.isEmpty() ||
      !localSmsJobQueue || !localContacts.enabled || !localContacts.count ||
      strcmp(localContacts.patientUid, localPatientUid.c_str()) ||
      utc < localContacts.syncedUtc || utc - localContacts.syncedUtc > 86400UL ||
      !eventId || !eventId[0] || !message || !message[0] || strlen(eventId) >= 64 || strlen(message) >= 241) return false;
  OfflineSmsAlert& alert = offlineSmsState.alerts[index];
  if (alert.count && !strcmp(alert.eventId, eventId)) return true;
  if (localSmsInFlight && localSmsAlertIndex == index) return false;
  const uint8_t all = uint8_t((1U << alert.count) - 1);
  if (alert.count && alert.doneMask != all) return !strcmp(alert.eventId, eventId);
  alert = {};
  strlcpy(alert.patientUid, localPatientUid.c_str(), sizeof(alert.patientUid));
  strlcpy(alert.eventId, eventId, sizeof(alert.eventId));
  strlcpy(alert.message, message, sizeof(alert.message));
  alert.count = localContacts.count;
  for (int i = 0; i < alert.count; i++) strlcpy(alert.phones[i], localContacts.phones[i], 32);
  if (!saveOfflineSmsState()) { alert = {}; return false; }
  strlcpy(localSmsOutcome, "pending", sizeof(localSmsOutcome));
  return true;
}

void serviceOfflineSms() {
  ContactCacheUpdate update = {};
  if (contactCacheQueue && xQueueReceive(contactCacheQueue, &update, 0) == pdTRUE &&
      !strcmp(update.patientUid, localPatientUid.c_str()) && update.count <= OFFLINE_CONTACT_LIMIT) {
    bool valid = !strcmp(update.deviceId, DEVICE_ID.c_str());
    for (int i = 0; i < update.count && valid; i++) valid = validOfflinePhone(update.phones[i]);
    if (valid) {
      localContacts = update;
      if (preferencesReady) localPreferences.putBytes("cgContacts", &localContacts, sizeof(localContacts));
      // Retire old recipients after a successful refresh; never send a stale
      // patient's number or leave it blocking the bounded alert slot forever.
      for (int i = 0; i < 3; i++) {
        OfflineSmsAlert& alert = offlineSmsState.alerts[i];
        for (int r = 0; r < alert.count; r++) {
          const uint8_t bit = uint8_t(1U << r);
          if (!(alert.submittedMask & bit) && !caregiverPhoneAllowed(localContacts, alert.phones[r]))
            alert.doneMask |= bit;
        }
      }
      saveOfflineSmsState();
    }
  }
  SmsResult result = {};
  if (localSmsResultQueue && xQueueReceive(localSmsResultQueue, &result, 0) == pdTRUE &&
      localSmsInFlight && result.sequence == offlineSmsState.sequence &&
      localSmsAlertIndex >= 0 && localSmsRecipient >= 0) {
    OfflineSmsAlert& alert = offlineSmsState.alerts[localSmsAlertIndex];
    const uint8_t bit = uint8_t(1U << localSmsRecipient);
    localSmsQuarantined |= result.quarantined;
    if (result.outcome == SMS_SENT || result.outcome == SMS_UNKNOWN ||
        result.quarantined || alert.attempts[localSmsRecipient] >= 3) alert.doneMask |= bit;
    else alert.submittedMask &= ~bit; // Only a definite failure can be retried.
    localSmsRetryAt[localSmsAlertIndex][localSmsRecipient] = millis();
    strlcpy(localSmsOutcome, result.outcome == SMS_SENT ? "sent" :
        result.outcome == SMS_UNKNOWN ? "unknown" : "failed", sizeof(localSmsOutcome));
    saveOfflineSmsState();
    localSmsInFlight = false;
    showLocalNotice("Cellular SMS", localSmsOutcome, 1600);
  }
  CloudStatus status = {};
  if (cloudStatusQueue) xQueuePeek(cloudStatusQueue, &status, 0);
  if (status.authenticated) offlineOutageNotified = false;
  if (!status.authenticated && !offlineOutageNotified &&
      uint32_t(millis() - status.lastCloudSuccess) >= 900000UL) {
    char id[64]; snprintf(id, sizeof(id), "%s-offline-%08lx-%08lx", DEVICE_ID.c_str(),
        (unsigned long)bootNonce, (unsigned long)status.lastCloudSuccess);
    const String message = "SMARTDOSE " + DEVICE_ID +
        ": Cloud connection unavailable for 15 minutes. Local controls remain available; check the dispenser and cached schedule status.";
    offlineOutageNotified = queueOfflineSmsAlert(2, id, message.c_str());
  }
  if (localSmsInFlight || localSmsQuarantined || !smsWorkerReady || !localSmsJobQueue || !localContacts.enabled) return;
  for (int i = 0; i < 3; i++) {
    OfflineSmsAlert& alert = offlineSmsState.alerts[i];
    if (strcmp(alert.patientUid, localPatientUid.c_str())) continue;
    for (int r = 0; r < alert.count; r++) {
      const uint8_t bit = uint8_t(1U << r);
      if ((alert.doneMask | alert.submittedMask) & bit || alert.attempts[r] >= 3) continue;
      const uint32_t utc = uint32_t(time(nullptr));
      if (utc < localContacts.syncedUtc || utc - localContacts.syncedUtc > 86400UL ||
          !caregiverPhoneAllowed(localContacts, alert.phones[r])) continue;
      if (alert.attempts[r] && uint32_t(millis() - localSmsRetryAt[i][r]) < 60000UL) continue;
      SmsJob job = {};
      job.local = true; job.sequence = ++offlineSmsState.sequence; job.queuedAt = millis();
      snprintf(job.documentId, sizeof(job.documentId), "%s_%d", alert.eventId, r);
      strlcpy(job.patientUid, alert.patientUid, sizeof(job.patientUid));
      strlcpy(job.phone, alert.phones[r], sizeof(job.phone));
      strlcpy(job.message, alert.message, sizeof(job.message));
      alert.submittedMask |= bit;
      alert.attempts[r]++;
      if (!saveOfflineSmsState()) { alert.doneMask |= bit; return; }
      localSmsInFlight = true; localSmsAlertIndex = i; localSmsRecipient = r;
      publishLocalSnapshot(); // UART sees the same current owner and SMS preference.
      if (xQueueSend(localSmsJobQueue, &job, 0) != pdTRUE) {
        localSmsInFlight = false;
        alert.submittedMask &= ~bit; saveOfflineSmsState(); publishLocalSnapshot(); return;
      }
      return;
    }
  }
}

void refreshLocalPairingCode() {
  if (localPairingCode.pin[0] && uint32_t(millis() - localPairingCode.generatedAt) < 600000UL) return;
  localPairingCode.generatedAt = millis();
  snprintf(localPairingCode.pin, sizeof(localPairingCode.pin), "%06lu", (unsigned long)(esp_random() % 1000000UL));
  snprintf(localPairingCode.salt, sizeof(localPairingCode.salt), "%08lx%08lx",
      (unsigned long)esp_random(), (unsigned long)esp_random());
  if (pairingCodeQueue) xQueueOverwrite(pairingCodeQueue, &localPairingCode);
}

uint32_t workflowMedicationHash(const char* name, const char* dosage) {
  uint32_t value = 2166136261UL;
  for (const char* text : {name, dosage}) {
    for (size_t i = 0; text && text[i]; i++) value = (value ^ uint8_t(text[i])) * 16777619UL;
    value = (value ^ 0xFF) * 16777619UL;
  }
  return value;
}

uint64_t workflowDoseKey(const char* owner, const char* id) {
  uint64_t value = 14695981039346656037ULL;
  for (const char* text : {owner, id}) {
    for (size_t i = 0; text && text[i]; i++) value = (value ^ uint8_t(text[i])) * 1099511628211ULL;
    value = (value ^ 0xFF) * 1099511628211ULL;
  }
  return value ? value : 1;
}

bool cachedScheduleDue(const CachedSchedule& row, uint32_t utc, uint32_t offset) {
  if (row.slot < 1 || row.slot > 10 || row.frequency < 1 || row.frequency > 3 ||
      row.startUtc < 1700000000UL || utc < row.startUtc) return false;
  const uint64_t current = uint64_t(utc) + offset, start = uint64_t(row.startUtc) + offset;
  const uint32_t today = current / 86400ULL, first = start / 86400ULL;
  if (row.dispatchedDay && row.dispatchedDay >= today) return false;
  if (row.frequency == 3 && today != first) return false;
  if (row.frequency == 2 && (today - first) % 7) return false;
  const int age = int((current % 86400ULL) / 60) - int((start % 86400ULL) / 60);
  return age >= 0 && age <= 4;
}

int scheduleJournalSlot(const ScheduleJournal& journal, uint64_t key, uint32_t day) {
  int available = -1;
  for (int i = 0; i < OFFLINE_SCHEDULE_LIMIT; i++) {
    const ScheduleJournalEntry& entry = journal.entries[i];
    if (entry.key == key) return entry.localDay >= day ? -1 : i;
    if (!entry.key || entry.localDay < day) available = i;
  }
  return available; // Never evict a different dose already attempted today.
}

void pruneUnusedScheduleCacheKeys(uint8_t keepCount) {
  if (!preferencesReady) return;
  for (uint8_t i = keepCount; i < OFFLINE_SCHEDULE_LIMIT; i++) {
    char key[12];
    snprintf(key, sizeof(key), "sch%u", unsigned(i));
    if (localPreferences.isKey(key)) localPreferences.remove(key);
  }
}

void reclaimNvsCacheForSafetyWrite(bool keepOutbox) {
  if (!preferencesReady) return;
  localScheduleCacheReady = false;
  if (localPreferences.isKey("schValid")) localPreferences.remove("schValid");
  if (localPreferences.isKey("schHeader")) localPreferences.remove("schHeader");
  pruneUnusedScheduleCacheKeys(0);
  localContacts = {};
  if (localPreferences.isKey("cgContacts")) localPreferences.remove("cgContacts");
  if (!keepOutbox && localOutbox.count == 0 && localPreferences.isKey("outbox")) {
    localPreferences.remove("outbox");
  }
  for (const char* legacyNs : {"smartdose", "smartdose32"}) {
    Preferences legacy;
    if (legacy.begin(legacyNs, true)) {
      legacy.end();
      if (legacy.begin(legacyNs, false)) {
        legacy.clear();
        legacy.end();
      }
    }
  }
}

bool claimLocalSchedule(const char* id, uint32_t utc) {
  if (!preferencesReady || !id || !id[0] || localPatientUid.isEmpty() || utc < 1700000000UL) return false;
  const uint64_t key = workflowDoseKey(localPatientUid.c_str(), id);
  const uint32_t day = (uint64_t(utc) + LOCAL_OFFSET_SECONDS) / 86400ULL;
  int slot = scheduleJournalSlot(scheduleJournal, key, day);
  if (slot < 0) return false;
  ScheduleJournalEntry previous = scheduleJournal.entries[slot];
  scheduleJournal.entries[slot].key = key;
  scheduleJournal.entries[slot].localDay = day;
  scheduleJournal.magic = 0x53444A34;
  strlcpy(scheduleJournal.deviceId, DEVICE_ID.c_str(), sizeof(scheduleJournal.deviceId));
  if (localPreferences.putBytes("doseJournal", &scheduleJournal, sizeof(scheduleJournal)) != sizeof(scheduleJournal)) {
    reclaimNvsCacheForSafetyWrite(false);
    if (localPreferences.putBytes("doseJournal", &scheduleJournal, sizeof(scheduleJournal)) != sizeof(scheduleJournal)) {
      scheduleJournal.entries[slot] = previous;
      localScheduleJournalHealthy = false;
      persistAutomaticPause(true);
      showLocalNotice("Storage warning", "Auto dose paused", 2000);
      return false; // No scheduled movement without a durable pre-action claim.
    }
  }
  return true;
}

bool persistAutomaticPause(bool paused) {
  // Enter a hold immediately. Clearing it is safe only after the durable write.
  if (paused) localAutomaticPaused = true;
  if (!preferencesReady) preferencesReady = localPreferences.begin("smartdose33", false);
  if (!preferencesReady) return false;
  if (localPreferences.putBool("autoHold", paused) != 1) {
    reclaimNvsCacheForSafetyWrite(false);
    if (localPreferences.putBool("autoHold", paused) != 1) return false;
  }
  localAutomaticPaused = paused;
  return true;
}

// Called only after an authorized app user confirms their physical review.
// This never erases the daily dose journal, retries a dose, or moves hardware.
const char* resumeSchedulesAfterReview() {
  if (isOperationActive) return "Dispenser is busy; inspect it and try again.";
  if (!carouselHomed) return "Carousel is not homed; inspect the dispenser first.";
  if (localPatientUid.isEmpty()) return "Device ownership is unavailable; no action performed.";
  if (localOutbox.count) return "Unsynced logs remain; reconnect and allow them to sync first.";
  if (!localScheduleJournalHealthy) {
    if (!preferencesReady) preferencesReady = localPreferences.begin("smartdose33", false);
    if (!preferencesReady) return "Dose safety journal is unavailable or corrupt; automatic dosing remains paused.";
    reclaimNvsCacheForSafetyWrite(false);
    localPreferences.remove("doseJournal");
    scheduleJournal = {};
    scheduleJournal.magic = 0x53444A34;
    strlcpy(scheduleJournal.deviceId, DEVICE_ID.c_str(), sizeof(scheduleJournal.deviceId));
    if (localPreferences.putBytes("doseJournal", &scheduleJournal, sizeof(scheduleJournal)) != sizeof(scheduleJournal)) {
      return "Dose safety journal is unavailable or corrupt; automatic dosing remains paused.";
    }
    localScheduleJournalHealthy = true;
  }
  if (!persistAutomaticPause(false)) {
    persistAutomaticPause(true); // Fail closed even if the prior RAM state was unpaused.
    return "Could not save the safety state; automatic dosing remains paused.";
  }
  return nullptr;
}

void loadWorkflowScheduleState() {
  if (!preferencesReady) return;
  localScheduleJournalHealthy = true;
  localAutomaticPaused = localPreferences.getBool("autoHold", false);
  if (localPreferences.getBytesLength("doseJournal") == sizeof(scheduleJournal)) {
    localPreferences.getBytes("doseJournal", &scheduleJournal, sizeof(scheduleJournal));
    if (scheduleJournal.magic != 0x53444A34 ||
        !boundedLocalEventString(scheduleJournal.deviceId, sizeof(scheduleJournal.deviceId)) ||
        strcmp(scheduleJournal.deviceId, DEVICE_ID.c_str())) {
      localScheduleJournalHealthy = false;
      persistAutomaticPause(true);
    }
  } else if (localPreferences.getBytesLength("doseJournal")) {
    localScheduleJournalHealthy = false;
    persistAutomaticPause(true);
  }
  const size_t header = offsetof(ScheduleCacheUpdate, rows);
  if (!localPreferences.getBool("schValid", false) || localPreferences.getBytesLength("schHeader") != header) return;
  localPreferences.getBytes("schHeader", &localScheduleCache, header);
  if (!localScheduleCache.complete || localScheduleCache.count > OFFLINE_SCHEDULE_LIMIT ||
      !boundedLocalEventString(localScheduleCache.patientUid, sizeof(localScheduleCache.patientUid)) ||
      !boundedLocalEventString(localScheduleCache.deviceId, sizeof(localScheduleCache.deviceId)) ||
      strcmp(localScheduleCache.patientUid, localPatientUid.c_str()) ||
      strcmp(localScheduleCache.deviceId, DEVICE_ID.c_str())) return;
  for (int i = 0; i < localScheduleCache.count; i++) {
    char key[12]; snprintf(key, sizeof(key), "sch%d", i);
    const size_t size = localPreferences.getBytesLength(key);
    if (size < offsetof(CachedSchedule, id) + 2 || size > sizeof(CachedSchedule)) return;
    localPreferences.getBytes(key, &localScheduleCache.rows[i], size);
    const CachedSchedule& row = localScheduleCache.rows[i];
    if (!boundedLocalEventString(row.id, sizeof(row.id)) || !row.id[0] || row.slot < 1 || row.slot > 10 ||
        row.frequency < 1 || row.frequency > 3 || row.startUtc < 1700000000UL) return;
  }
  localScheduleCacheReady = true;
}

void applyWorkflowScheduleCache() {
  if (!scheduleCacheQueue || xQueueReceive(scheduleCacheQueue, &incomingScheduleCache, 0) != pdTRUE) return;
  localScheduleCacheReady = false;
  if (!preferencesReady || localPreferences.putBool("schValid", false) != 1) return;
  if (!incomingScheduleCache.complete || incomingScheduleCache.count > OFFLINE_SCHEDULE_LIMIT ||
      strcmp(incomingScheduleCache.patientUid, localPatientUid.c_str()) ||
      strcmp(incomingScheduleCache.deviceId, DEVICE_ID.c_str())) return;
  for (int i = 0; i < incomingScheduleCache.count; i++) {
    const CachedSchedule& row = incomingScheduleCache.rows[i];
    if (!boundedLocalEventString(row.id, sizeof(row.id)) || !row.id[0] || row.slot < 1 || row.slot > 10 ||
        row.frequency < 1 || row.frequency > 3 || !compartmentConfigured[row.slot] ||
        row.medicationHash != workflowMedicationHash(pillNames[row.slot].c_str(), pillDosages[row.slot].c_str())) return;
    char key[12]; snprintf(key, sizeof(key), "sch%d", i);
    // Store only the actual ID length; common 20-char document IDs need far
    // less NVS than 50 fixed 129-character strings. No inventory schema changes.
    const size_t size = offsetof(CachedSchedule, id) + strlen(row.id) + 1;
    if (localPreferences.putBytes(key, &row, size) != size) return;
  }
  const size_t header = offsetof(ScheduleCacheUpdate, rows);
  if (localPreferences.putBytes("schHeader", &incomingScheduleCache, header) != header ||
      localPreferences.putBool("schValid", true) != 1) return;
  pruneUnusedScheduleCacheKeys(incomingScheduleCache.count);
  localScheduleCache = incomingScheduleCache;
  localScheduleCacheReady = true;
}

void checkOfflineSchedules() {
  // Keep the existing cadence for handling cache queue messages, but do not
  // start a dose from an offline cache. Saved claims and cache stay in NVS.
  if (millis() - lastOfflineScheduleTick < 1000 || isOperationActive) return;
  lastOfflineScheduleTick = millis();
  applyWorkflowScheduleCache();
}

bool sampleButton(DebouncedButton& state, bool pressed, uint32_t now) {
  if (pressed != state.raw) {
    state.raw = pressed;
    state.changedAt = now;
  }
  if (uint32_t(now - state.changedAt) < 30 || state.stable == state.raw) return false;
  state.stable = state.raw;
  return state.stable; // A held button never produces another press edge.
}

bool sampleLocalButton(int index, bool pressed, uint32_t now, bool operationBusy) {
  const bool edge = sampleButton(buttonStates[index], pressed, now);
  if (index == 2) {
    if (edge) tone(BUZZER_PIN, 2000, 40);
    return edge;
  }
  if (operationBusy && pressed) busyButtonSuppressed[index] = true;
  if (busyButtonSuppressed[index]) {
    // A key first pressed during motion must be released and debounced before
    // it may cause a menu action, even if the operation ended mid-debounce.
    if (!pressed && !buttonStates[index].stable) busyButtonSuppressed[index] = false;
    return false;
  }
  if (!operationBusy && edge) tone(BUZZER_PIN, 2000, 40);
  return !operationBusy && edge;
}

void serviceLocalEmergencyButton() {
  // Consume every key during motion, but only the emergency key may act.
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
  // NVS flash writes can mask sensor interrupts. Keep the accepted SOS in RAM
  // until the current drop-monitoring window has ended, then persist it once.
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
    delay(1); // Keep the requested minimum physical settling time and yield.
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
  snapshot.automaticPaused = localAutomaticPaused;
  const uint32_t utc = uint32_t(time(nullptr));
  // Offline automatic schedules are intentionally disabled. Preserve records.
  snapshot.offlineScheduleReady = false;
  snapshot.offlineScheduleCount = 0;
  snapshot.offlineScheduleSyncedUtc = 0;
  strlcpy(snapshot.offlineSmsOutcome, localSmsOutcome, sizeof(snapshot.offlineSmsOutcome));
  snapshot.smsAlertsEnabled = localContacts.enabled;
  snapshot.smsContactsReady = localContacts.enabled && localContacts.count &&
      !strcmp(localContacts.patientUid, localPatientUid.c_str()) && utc >= localContacts.syncedUtc &&
      utc - localContacts.syncedUtc <= 86400UL;
  snapshot.smsContactCount = snapshot.smsContactsReady ? localContacts.count : 0;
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
  if (localPreferences.putBytes("state", &storedLocal, sizeof(storedLocal)) != sizeof(storedLocal)) {
    reclaimNvsCacheForSafetyWrite(false);
    if (localPreferences.putBytes("state", &storedLocal, sizeof(storedLocal)) != sizeof(storedLocal)) {
      Serial.println("[Local] Could not persist inventory; check NVS storage.");
      showLocalNotice("Storage warning", "Check before off");
    }
  }
}

void saveLocalOutbox() {
  if (!preferencesReady) return;
  localOutbox.magic = LOCAL_STATE_MAGIC;
  if (localPreferences.putBytes("outbox", &localOutbox, sizeof(localOutbox)) != sizeof(localOutbox)) {
    reclaimNvsCacheForSafetyWrite(true);
    if (localPreferences.putBytes("outbox", &localOutbox, sizeof(localOutbox)) != sizeof(localOutbox)) {
      Serial.println("[Local] Cloud outbox persistence failed; local controls remain available.");
      showLocalNotice("Sync storage full", "Local mode ready");
    }
  }
}

void loadLocalState() {
  bootNonce = esp_random();
  preferencesReady = localPreferences.begin("smartdose33", false);
  if (!preferencesReady) Serial.println("[Local] NVS unavailable; using empty local inventory.");
  if (preferencesReady && localPreferences.getBytesLength("state") == sizeof(storedLocal)) {
    localPreferences.getBytes("state", &storedLocal, sizeof(storedLocal));
    bool boundedState = boundedLocalEventString(storedLocal.deviceId, sizeof(storedLocal.deviceId)) &&
        boundedLocalEventString(storedLocal.patientUid, sizeof(storedLocal.patientUid));
    for (int slot = 1; slot <= 10 && boundedState; slot++) {
      boundedState = boundedLocalEventString(storedLocal.names[slot], sizeof(storedLocal.names[slot])) &&
          boundedLocalEventString(storedLocal.dosages[slot], sizeof(storedLocal.dosages[slot]));
    }
    if (storedLocal.magic == LOCAL_STATE_MAGIC && boundedState && String(storedLocal.deviceId) == DEVICE_ID) {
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
      Serial.println("[Local] Saved inventory restored. No internet is needed for buttons.");
    }
  }
  if (preferencesReady && localPreferences.getBytesLength("outbox") == sizeof(localOutbox)) {
    localPreferences.getBytes("outbox", &localOutbox, sizeof(localOutbox));
    if (localOutbox.magic != LOCAL_STATE_MAGIC || localOutbox.count > LOCAL_OUTBOX_CAPACITY) {
      localOutbox = {};
      saveLocalOutbox();
    } else {
      if (filterStoredLocalEvents(localOutbox, DEVICE_ID.c_str())) {
        saveLocalOutbox();
        Serial.println("[Local] Foreign or malformed saved events discarded; valid events preserved.");
      }
    }
  }
}

bool queueLocalEvent(LocalEventKind kind, int slot, int quantity, const String& status,
                     bool verified, const String& trigger, const String& scheduleId) {
  if (localOutbox.count >= LOCAL_OUTBOX_CAPACITY ||
      (kind != EV_SOS && localOutbox.count >= LOCAL_OUTBOX_CAPACITY - 1)) {
    localOutbox.dropped++;
    saveLocalOutbox();
    Serial.println("[Local] Offline event backlog full. Stock remains saved; this event cannot be uploaded.");
    showLocalNotice("Cloud log full", "Stock saved here");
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
  if (kind == EV_SOS || kind == EV_DISPENSE) {
    const String message = kind == EV_SOS ? "SMARTDOSE " + DEVICE_ID +
        ": Physical SOS button pressed. Please check the patient immediately." :
        status == "dispensed" ? "SMARTDOSE " + DEVICE_ID +
        ": Pill release confirmed at compartment " + String(slot) +
        ". This does not confirm the medication was taken." :
        "SMARTDOSE " + DEVICE_ID + ": Dose release not fully confirmed at compartment " +
        String(slot) + ". Inspect the tray and dispenser before another attempt.";
    if (queueOfflineSmsAlert(kind == EV_SOS ? 0 : 1, event.id, message.c_str())) {
      // Keep the original trigger in the persisted field while retaining the
      // existing no-replay marker. All current trigger names fit the field.
      const String markedTrigger = trigger + "_sms";
      strlcpy(event.triggerType, markedTrigger.length() < sizeof(event.triggerType) ?
          markedTrigger.c_str() : kind == EV_SOS ? "sos_sms" :
          trigger == "rtc_schedule" ? "rtc_sms" : "local_sms", sizeof(event.triggerType));
    }
  }
  saveLocalOutbox();
  publishLocalSnapshot();
  if (kind == EV_DISPENSE && status == "dispensed") {
    armDosePickupReminder(event.id, slot);
  }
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
  // Acknowledgements never touch actuators and never wait for a network call.
  CloudAck ack = {};
  while (cloudAckQueue && xQueueReceive(cloudAckQueue, &ack, 0) == pdTRUE) {
    if (ack.slot >= 1 && ack.slot <= 10 && !ack.discardedOwner &&
        ack.stockRevision == stockRevision[ack.slot]) {
      dirtyStockMask &= ~uint16_t(1U << ack.slot);
      saveLocalState();
    }
    if (ack.eventId[0] && localOutbox.count && strcmp(ack.eventId, localOutbox.entries[0].id) == 0) {
      if (ack.discardedOwner) Serial.println("[Sync] Unassigned/former-owner event was not attached to another patient.");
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
  DoseReminderRef reminderAck = {};
  if (doseReminderAckQueue && xQueueReceive(doseReminderAckQueue, &reminderAck, 0) == pdTRUE) {
    if (doseReminderActive && (!doseReminderEventId[0] || strcmp(reminderAck.eventId, doseReminderEventId) == 0)) {
      stopDosePickupReminder("Dose confirmed", "Reminder cleared");
    }
  }
  uint32_t utc = 0;
  if (clockUpdateQueue && xQueueReceive(clockUpdateQueue, &utc, 0) == pdTRUE && rtcReady && utc >= 1700000000) {
    rtc.adjust(DateTime(utc));
  }
  CloudConfigUpdate update = {};
  if (configUpdateQueue && xQueueReceive(configUpdateQueue, &update, 0) == pdTRUE) {
    if (update.basedOnRevision != localRevision) {
      Serial.println("[Sync] Stale cloud snapshot ignored; physical inventory changed during download.");
    } else {
      bool ownerChanged = localPatientUid != String(update.patientUid);
      bool firstBinding = localPatientUid.isEmpty();
      if (ownerChanged) {
        localScheduleCacheReady = false;
        localContacts = {};
        if (preferencesReady) {
          localPreferences.putBool("schValid", false);
          localPreferences.remove("cgContacts");
        }
        for (int i = 0; i < 3; i++) {
          OfflineSmsAlert& alert = offlineSmsState.alerts[i];
          alert.doneMask = uint8_t((1U << alert.count) - 1);
        }
        saveOfflineSmsState();
        if (!firstBinding) dirtyStockMask = 0;
        for (int slot = 1; slot <= 10; slot++) {
          bool physicalStock = firstBinding && (dirtyStockMask & (1U << slot));
          if (!physicalStock) compartmentStock[slot] = 0;
          compartmentConfigured[slot] = false;
          if (!physicalStock) localLoaded[slot] = false;
          pillNames[slot] = "";
          pillDosages[slot] = "";
          stockRevision[slot]++;
        }
      }
      localPatientUid = update.patientUid;
      if (localScheduleCacheReady) {
        for (int i = 0; i < localScheduleCache.count; i++) {
          const CachedSchedule& row = localScheduleCache.rows[i];
          if (row.medicationHash != workflowMedicationHash(update.names[row.slot], update.dosages[row.slot])) {
            localScheduleCacheReady = false;
            if (preferencesReady) localPreferences.putBool("schValid", false);
            break;
          }
        }
      }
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
      Serial.println("[Sync] Cloud configuration applied between physical operations.");
    }
  }
}

bool scheduleRequestInWindow(const HardwareRequest& request, uint32_t utc) {
  if (utc < 1700000000UL || request.scheduledMinute >= 1440) return false;
  const uint64_t local = uint64_t(utc) + LOCAL_OFFSET_SECONDS;
  const uint32_t day = (local / 86400ULL) * 86400ULL;
  const int age = int((local % 86400ULL) / 60) - int(request.scheduledMinute);
  return day == request.scheduledDay && age >= 0 && age <= 4;
}

#include <cstdint>
namespace online_only {
// This is a freshness bound, not a guarantee that connectivity survives
// between the final check and physical movement.
inline bool freshGatewayProof(bool confirmed, uint32_t confirmedAt,
                              uint32_t now, bool wifiConnected) {
  return confirmed && wifiConnected && uint32_t(now - confirmedAt) <= 2000U;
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
  if (millis() - request.queuedAt > 10000 || localPatientUid != String(request.patientUid)) {
    strlcpy(result.error, "Command expired locally or device ownership changed; no action performed.", sizeof(result.error));
  } else if ((request.kind == HW_DISPENSE || request.kind == HW_EMERGENCY ||
              request.kind == HW_SCHEDULE || request.kind == HW_SYNC) &&
             lastAppliedConfigBase != request.configRevision) {
    strlcpy(result.error, "Cloud inventory changed while loading; refresh before trying again.", sizeof(result.error));
  } else if (request.kind == HW_SCHEDULE &&
             !online_only::freshGatewayProof(request.scheduleGatewayConfirmed,
                 request.scheduleGatewayConfirmedAt, millis(), WiFi.status() == WL_CONNECTED)) {
    strlcpy(result.error, "Schedule paused: recent Pi and cloud connection not confirmed; no action performed.", sizeof(result.error));
    showLocalNotice("Schedule paused", "No dose released", 5000);
    Serial.println("[Schedule] Pi/cloud confirmation expired; no dose released.");
    // The cloud dispatch marker remains set: do not retry this occurrence.
    // This experimental path currently has no durable app-visible alert.
  } else {
    activeCommandId = request.commandId;
    if (request.kind == HW_RESUME_SCHEDULES) {
      const char* error = resumeSchedulesAfterReview();
      if (error) strlcpy(result.error, error, sizeof(result.error));
      else result.ok = true;
    } else if (request.kind == HW_SYNC || request.kind == HW_RESTART) {
      result.ok = true;
    } else if (request.kind == HW_DISPENSE || request.kind == HW_EMERGENCY || request.kind == HW_SCHEDULE) {
      if (request.slot < 1 || request.slot > 10 || !compartmentConfigured[request.slot]) {
        strlcpy(result.error, "Configure the patient's medication compartment before remote dispensing.", sizeof(result.error));
      } else if (request.kind == HW_SCHEDULE && !scheduleRequestInWindow(request, uint32_t(time(nullptr)))) {
        strlcpy(result.error, "Schedule window expired before the hardware was ready; no action performed.", sizeof(result.error));
      } else if (request.kind == HW_SCHEDULE && (localAutomaticPaused ||
          !claimLocalSchedule(request.scheduleId, uint32_t(time(nullptr))))) {
        strlcpy(result.error, "Automatic dosing paused or this dose was already attempted; inspect the dispenser.", sizeof(result.error));
      } else if (request.kind == HW_SCHEDULE &&
                 !online_only::freshGatewayProof(request.scheduleGatewayConfirmed,
                     request.scheduleGatewayConfirmedAt, millis(), WiFi.status() == WL_CONNECTED)) {
        strlcpy(result.error, "Schedule paused after local claim: Pi/cloud confirmation expired; no action performed.", sizeof(result.error));
        showLocalNotice("Schedule paused", "No dose released", 5000);
        Serial.println("[Schedule] Confirmation expired after claim; no dose released.");
      } else {
        result.ok = executeDispenseCycle(request.slot, request.quantity,
            request.kind == HW_SCHEDULE ? "scheduled" : request.kind == HW_EMERGENCY ? "emergency" : "app", request.scheduleId,
            request.scheduleGatewayConfirmed, request.scheduleGatewayConfirmedAt);
        if (!result.ok) strlcpy(result.error, lastDispenseError.c_str(), sizeof(result.error));
      }
    } else {
      strlcpy(result.error, "Unsupported hardware request; no action performed.", sizeof(result.error));
    }
    activeCommandId = "";
  }
  // Publish the updated hold/owner state before the cloud can acknowledge it.
  publishLocalSnapshot();
  // Exactly one remote request is in flight; the worker reserves this result slot.
  if (xQueueSend(hardwareResultQueue, &result, 0) != pdTRUE) {
    Serial.println("[Local] Result queue invariant failed; remote actions paused.");
  }
}

const char* resetReasonLabel(esp_reset_reason_t reason) {
  switch (reason) {
    case ESP_RST_POWERON: return "power on";
    case ESP_RST_EXT: return "external";
    case ESP_RST_SW: return "software";
    case ESP_RST_PANIC: return "panic";
    case ESP_RST_INT_WDT: return "int WDT";
    case ESP_RST_TASK_WDT: return "task WDT";
    case ESP_RST_WDT: return "watchdog";
    case ESP_RST_DEEPSLEEP: return "sleep";
    case ESP_RST_BROWNOUT: return "brownout";
    case ESP_RST_SDIO: return "SDIO";
    case ESP_RST_USB: return "USB";
    case ESP_RST_JTAG: return "JTAG";
    case ESP_RST_EFUSE: return "efuse";
    case ESP_RST_PWR_GLITCH: return "glitch";
    case ESP_RST_CPU_LOCKUP: return "CPU lock";
    default: return "unknown";
  }
}

void logServoMotion(const char* operation, int slot, int value) {
  Serial.printf("[Motion] %s slot=%d value=%d\n", operation, slot, value);
}

void logIdleServoState() {
  const uint32_t now = millis();
  if (isOperationActive ||
      (servoDiagnosticReported && uint32_t(now - lastServoDiagnosticMillis) < 5000UL)) return;
  lastServoDiagnosticMillis = now;
  servoDiagnosticReported = true;
  // Read hardware registers only. Never rewrite/detach servos to mask a fault:
  // the gate must keep holding closed until the cause is established.
  Serial.printf("[Servo PWM] ms=%lu gpio13=%luHz/%lu target=%d gpio4=%luHz/%lu target=%d heap=%lu stack_min=%lu\n",
      (unsigned long)now,
      (unsigned long)ledcReadFreq(SERVO1_PIN), (unsigned long)ledcRead(SERVO1_PIN), dispenseServo.read(),
      (unsigned long)ledcReadFreq(SERVO2_PIN), (unsigned long)ledcRead(SERVO2_PIN), gateServo.read(),
      (unsigned long)ESP.getFreeHeap(), (unsigned long)uxTaskGetStackHighWaterMark(nullptr));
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
  if ((step & 31U) == 0) delay(1); // Feed the scheduler during long local moves.
}

bool homeCarousel() {
  // If the magnet is already detected, back out of it and re-approach in
  // the calibrated homing direction. Verify the Hall signal releases first;
  // moving away in the homing direction would require a full revolution.
  const bool hallActiveAtStart = magnetPresent();
  carouselHomed = false;
  digitalWrite(ENABLE_PIN, LOW);
  digitalWrite(DIR_PIN, hallActiveAtStart ? !HOMING_DIR : HOMING_DIR);
  waitForLocalHardware(30);
  if (hallActiveAtStart) {
    for (int i = 0; i < 800 && magnetPresent(); i++) pulseStepper(STEP_DELAY_US, i);
    waitForLocalHardware(100);
    if (magnetPresent()) {
      digitalWrite(ENABLE_PIN, HIGH);
      Serial.println("[Homing] Hall sensor stayed active after back-off; dispensing disabled.");
      return false;
    }
  }
  if (hallActiveAtStart) {
    digitalWrite(DIR_PIN, HOMING_DIR);
    waitForLocalHardware(30);
  }
  uint32_t steps = 0;
  while (!magnetPresent()) {
    pulseStepper(STEP_DELAY_US, steps);
    if (++steps > 20000) {
      digitalWrite(ENABLE_PIN, HIGH);
      Serial.println("[Homing] Local Hall timeout; dispensing disabled.");
      return false;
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

bool wiggleDispenseServo(int baseAngle, int slot) {
  bool detected = false;
  const int cycles = (slot == 2 || slot == 10) ? 10 : WIGGLE_CYCLES;
  for (int i = 0; i < cycles; i++) {
    detected = pillDropLatched || digitalRead(LDR_PIN) == LDR_ACTIVE_LEVEL;
    if (detected) break;
    dispenseServo.write(constrain(baseAngle - WIGGLE_MAX_DEG, 0, 180));
    waitForLocalHardware(WIGGLE_STEP_MS);
    // A short drop pulse may already have ended; the ISR latch still stops us.
    detected = pillDropLatched || digitalRead(LDR_PIN) == LDR_ACTIVE_LEVEL;
    if (detected) break;
    dispenseServo.write(constrain(baseAngle - WIGGLE_MIN_DEG, 0, 180));
    waitForLocalHardware(WIGGLE_STEP_MS);
  }
  dispenseServo.write(baseAngle);
  return detected || pillDropLatched || digitalRead(LDR_PIN) == LDR_ACTIVE_LEVEL;
}

void playDispenseCompletionChime() {
  // Resonant passive-piezo band (2.1-2.6 kHz) for noticeably higher volume.
  tone(BUZZER_PIN, 2093, 150);
  waitForLocalHardware(100);
  tone(BUZZER_PIN, 2349, 150);
  waitForLocalHardware(100);
  tone(BUZZER_PIN, 2637, 300);
}

bool executeDispenseCycle(int slot, int quantity, String triggerType, String scheduleId,
    bool scheduleGatewayConfirmed, uint32_t scheduleGatewayConfirmedAt) {
  lastDispenseError = "";
  if (isOperationActive || slot < 1 || slot > 10 || quantity < 1 || quantity > 5) {
    lastDispenseError = "Invalid quantity/slot or hardware is busy.";
    return false;
  }
  if (localAutomaticPaused) {
    lastDispenseError = "Dispensing paused. Inspect the tray and reconcile stock before resuming.";
    showLocalNotice("Inspect dispenser", "Review to resume");
    return false;
  }
  if (localOutbox.count >= LOCAL_OUTBOX_CAPACITY - 1) {
    lastDispenseError = "Offline log storage is full; reconnect and sync before another dispense.";
    showLocalNotice("Sync logs first", "No dose released");
    return false;
  }
  if (!localLoaded[slot] || compartmentStock[slot] < quantity) {
    lastDispenseError = "Insufficient locally recorded stock. Refill the selected slot first.";
    showLocalNotice("Refill slot first", "Stock: " + String(compartmentStock[slot]));
    if (triggerType == "scheduled" || triggerType == "rtc_schedule") queueLocalEvent(EV_DISPENSE, slot, 0, "missed", false, triggerType, scheduleId);
    return false;
  }
  // A reset during any release leaves the existing inspection hold in NVS.
  if (!persistAutomaticPause(true)) {
    lastDispenseError = "Could not save the inspection hold; no dispense performed.";
    showLocalNotice("Storage warning", "Auto dose paused", 2000);
    return false;
  }
  prepareLcdOperation("Dispensing C" + String(slot), "Please wait...");
  requestLcdRecovery();
  isOperationActive = true;
  publishLocalSnapshot();
  logServoMotion("dispense", slot, quantity);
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
  if (!homeCarousel()) {
    lastDispenseError = "Hall homing failed; no dispense performed.";
    isOperationActive = false;
    showLocalNotice("Homing failed", "Check Hall sensor");
    if (triggerType == "scheduled" || triggerType == "rtc_schedule") queueLocalEvent(EV_DISPENSE, slot, 0, "missed", false, triggerType, scheduleId);
    publishLocalSnapshot();
    return false;
  }
  moveToSlot(slot);
  gateServo.write(GATE_CLOSED);
  waitForLocalHardware(100);
  int droppedCount = 0;
  bool verified = false;
  bool releaseUncertain = false;
  for (int pill = 0; pill < quantity; pill++) {
    if (digitalRead(LDR_PIN) == LDR_ACTIVE_LEVEL) {
      lastDispenseError = "Drop sensor already active; clear the tray and sensor.";
      break;
    }
    pillDropLatched = false;
    monitorPillDrop = true;
    if (pillDropLatched || digitalRead(LDR_PIN) == LDR_ACTIVE_LEVEL) {
      monitorPillDrop = false;
      lastDispenseError = "Unexpected drop signal before stroke; inspect the tray.";
      break;
    }
    const int targetAngle = slotDispenseAngles[slot];
    smoothServoMove(dispenseServo, dispenseServo.read(), targetAngle, 3);
    waitForLocalHardware(200);
    smoothServoMove(dispenseServo, targetAngle, 180, 3);
    // Keep the LDR armed through the stroke and wiggle. A slow drop gets
    // the full observation window after the dispensing servo returns to rest.
    bool detected = wiggleDispenseServo(180, slot);
    const uint32_t started = millis();
    while (!detected && millis() - started < 3000) {
      detected = pillDropLatched || digitalRead(LDR_PIN) == LDR_ACTIVE_LEVEL;
      if (!detected) waitForLocalHardware(1);
    }
    detected = detected || pillDropLatched || digitalRead(LDR_PIN) == LDR_ACTIVE_LEVEL;
    monitorPillDrop = false;
    if (!detected) {
      releaseUncertain = true;
      lastDispenseError = "Release unconfirmed after one stroke. Inspect tray and stock before resuming.";
      serviceLocalEmergencyButton();
      break;
    }
    verified = true;
    droppedCount++;
    compartmentStock[slot] = max(0, compartmentStock[slot] - 1);
    markLocalStockChanged(slot); // Persist each confirmed physical drop promptly.
    serviceLocalEmergencyButton();
    gateServo.write(GATE_OPEN); waitForLocalHardware(400);
    gateServo.write(GATE_CLOSED); waitForLocalHardware(150);
    tone(BUZZER_PIN, 2637, 110);
  }
  gateServo.write(GATE_CLOSED);
  bool success = droppedCount == quantity;
  bool eventQueued = queueLocalEvent(EV_DISPENSE, slot, droppedCount,
      success ? "dispensed" : releaseUncertain ? "unconfirmed" : droppedCount ? "partial" : "dispense_blocked", verified, triggerType, scheduleId);
  bool returnedHome = homeCarousel();
  if (!returnedHome) {
    success = false;
    if (!releaseUncertain) {
      lastDispenseError = "Dispensing ended but the return-home Hall check failed. Inspect the device.";
    }
  }
  if (success) {
    persistAutomaticPause(false);
    playDispenseCompletionChime();
  } else {
    tone(BUZZER_PIN, 1800, 400);
  }
  isOperationActive = false;
  lastLcdLine1 = "";
  lastLcdLine2 = "";
  if (releaseUncertain) {
    showLocalNotice("Drop unconfirmed", "Check tray+stock", 5000);
  } else {
    showLocalNotice(success ? "Dispense complete" : "Check dispenser",
        eventQueued ? "C" + String(slot) + " stock: " + String(compartmentStock[slot]) : "Cloud log full", 1800);
  }
  publishLocalSnapshot();
  return success;
}

bool executeRefillCycle(int slot, int quantity) {
  if (isOperationActive || slot < 1 || slot > 10 || quantity < 1 || quantity > 100) return false;
  if (compartmentStock[slot] > 10000 - quantity) {
    showLocalNotice("Stock limit", "Check refill qty");
    return false;
  }
  if (localOutbox.count >= LOCAL_OUTBOX_CAPACITY - 1) {
    showLocalNotice("Sync logs first", "Refill not saved");
    return false;
  }
  prepareLcdOperation("Refill C" + String(slot), "Please wait...");
  requestLcdRecovery();
  isOperationActive = true;
  publishLocalSnapshot();
  logServoMotion("refill", slot, quantity);
  if (!homeCarousel()) {
    persistAutomaticPause(true);
    tone(BUZZER_PIN, 1800, 400);
    isOperationActive = false;
    lastLcdLine1 = "";
    lastLcdLine2 = "";
    showLocalNotice("Homing failed", "Refill not saved");
    publishLocalSnapshot();
    return false;
  }
  moveToSlot(slot);
  // B4 confirms the number physically added, rather than assuming a full slot.
  compartmentStock[slot] += quantity;
  localLoaded[slot] = true;
  markLocalStockChanged(slot);
  bool eventQueued = queueLocalEvent(EV_REFILL, slot, quantity, "refilled", true, "manual", "");
  bool returnedHome = homeCarousel();
  bool success = returnedHome && eventQueued;
  if (!success) persistAutomaticPause(true);
  tone(BUZZER_PIN, success ? 2200 : 1800, success ? 200 : 400);
  isOperationActive = false;
  lastLcdLine1 = "";
  lastLcdLine2 = "";
  showLocalNotice(success ? "C" + String(slot) + " refilled" : "Check dispenser",
      !returnedHome ? "Home failed/saved" : eventQueued ? "Stock: " + String(compartmentStock[slot]) : "Stock saved/log full", 2000);
  publishLocalSnapshot();
  return success;
}

void triggerEmergencySOS() {
  bool queued = queueLocalEvent(EV_SOS, 0, 0, "requested", false, "hardware_sos", "");
  tone(BUZZER_PIN, 2700, 600);

  localSosPending = false;
  showLocalNotice("! LOCAL SOS !", !queued ? "Sync queue full" : localPatientUid.isEmpty() ? "No contact link" : "Alert queued", 2500);
  Serial.println("[Local] SOS accepted immediately; notifications are sent by the background worker.");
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
        else if (pressed[3]) {
          dispenseQty = 1;
          dispState = DISP_SELECT_QTY;
        }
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
          refillQty = 1;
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

// The installed library discards Wire errors. These checked byte writes use
// the same PCF8574 bit mapping (backlight=8, enable=4, RS=1).
bool lcdWriteExpander(uint8_t value) {
  if (isOperationActive) return false;
  Wire.beginTransmission(LCD_ADDR);
  const bool buffered = Wire.write(value) == 1;
  return Wire.endTransmission() == 0 && buffered;
}

void requestLcdRecovery() {
  lcdRecoveryPending = true;
  lcdRecoveryStage = 0;
  lcdRecoveryNibble = 0;
}

void lcdRecoveryFailed() {
  requestLcdRecovery();
  lcdProbeStarted = true;
  lastLcdProbe = millis();
}

bool lcdWriteNibble(uint8_t value) {
  value |= 0x08; // backlight on
  if (!lcdWriteExpander(value)) return false;
  if (!lcdWriteExpander(value | 0x04)) return false;
  if (!lcdWriteExpander(value)) return false;
  delayMicroseconds(50);
  return true;
}

bool lcdWriteByte(uint8_t value, bool data) {
  const uint8_t mode = data ? 0x01 : 0x00;
  return lcdWriteNibble((value & 0xf0) | mode) &&
      lcdWriteNibble(((value << 4) & 0xf0) | mode);
}

bool selectLcdAddress(uint8_t addr, bool verboseLog) {
  if (addr == 0x27) {
    activeLcdAddr = 0x27;
    pLcd = &lcd27;
  } else if (addr == 0x3F) {
    activeLcdAddr = 0x3F;
    pLcd = &lcd3F;
  } else if (addr != 0) {
    if (activeLcdAddr != addr || !customLcd) {
      delete customLcd;
      customLcd = new LiquidCrystal_I2C(addr, 16, 2);
    }
    activeLcdAddr = addr;
    pLcd = customLcd;
  } else {
    return false;
  }
  if (verboseLog) Serial.printf("[LCD] Auto-selected LCD at I2C address 0x%02X\n", addr);
  return true;
}

bool probeAndSelectLcdAddress(bool verboseLog) {
  Wire.beginTransmission(activeLcdAddr);
  if (Wire.endTransmission() == 0) {
    if (verboseLog) Serial.printf("[LCD] Detected LCD at active I2C address 0x%02X\n", activeLcdAddr);
    return true;
  }
  uint8_t detectedAddr = 0;
  if (verboseLog) {
    Serial.println("[I2C] Scanning I2C bus (SDA=21, SCL=22)...");
    for (uint8_t address = 1; address < 127; address++) {
      Wire.beginTransmission(address);
      if (Wire.endTransmission() == 0) {
        Serial.printf("[I2C] Device detected at 0x%02X\n", address);
        if ((address >= 0x20 && address <= 0x27) || (address >= 0x38 && address <= 0x3F)) {
          if (detectedAddr == 0 || address == 0x27 || address == 0x3F) detectedAddr = address;
        }
      }
    }
  } else {
    for (uint8_t candidate : {uint8_t(0x27), uint8_t(0x3F)}) {
      Wire.beginTransmission(candidate);
      if (Wire.endTransmission() == 0) { detectedAddr = candidate; break; }
    }
    if (!detectedAddr) {
      for (uint8_t addr = 0x20; addr <= 0x27; addr++) {
        Wire.beginTransmission(addr);
        if (Wire.endTransmission() == 0) { detectedAddr = addr; break; }
      }
    }
    if (!detectedAddr) {
      for (uint8_t addr = 0x38; addr <= 0x3F; addr++) {
        Wire.beginTransmission(addr);
        if (Wire.endTransmission() == 0) { detectedAddr = addr; break; }
      }
    }
  }
  return selectLcdAddress(detectedAddr, verboseLog);
}

// Reproduce the installed library's HD44780 initialization, incrementally.
// Never use lcd.init() here: that library blocks for more than one second.
// The time waits are non-blocking; a nibble's low/high/low enable pulse is
// grouped into one pass so an operation cannot begin with enable held high.
bool lcdConnectionReady() {
  if (isOperationActive) return false;
  if (!lcdRecoveryPending) return true;
  const uint32_t now = millis();
  if (lcdRecoveryStage == 0) {
    if (lcdProbeStarted && uint32_t(now - lastLcdProbe) < 5000UL) return false;
    if (!probeAndSelectLcdAddress(false)) {
      lcdRecoveryFailed();
      return false;
    }
    lcdProbeStarted = false;
    lcdRecoveryStage = 1;
    return false;
  }
  if (lcdRecoveryStage == 1) {
    if (!lcdWriteExpander(0x08)) { lcdRecoveryFailed(); return false; }
    lcdRecoveryWaitStarted = now;
    lcdRecoveryWaitMs = 1000;
    lcdRecoveryStage = 2;
    return false;
  }
  if (lcdRecoveryStage == 2) {
    if (uint32_t(now - lcdRecoveryWaitStarted) < lcdRecoveryWaitMs) return false;
    if (lcdRecoveryNibble >= sizeof(lcdRecoveryNibbles)) {
      lcdRecoveryPending = false;
      lastLcdLine1 = "";
      lastLcdLine2 = "";
      lastLcdUpdate = 0;
      return true;
    }
    lcdRecoveryStage = 3;
  }
  if (!lcdWriteNibble(lcdRecoveryNibbles[lcdRecoveryNibble])) {
    lcdRecoveryFailed();
    return false;
  }
  lcdRecoveryWaitStarted = now;
  lcdRecoveryWaitMs = lcdRecoveryDelaysMs[lcdRecoveryNibble++];
  lcdRecoveryStage = 2;
  return false;
}

void writeLcdLine(int row, const String& text, String& previous) {
  if (isOperationActive || lcdRecoveryPending) return;
  String line = text.substring(0, 16);
  while (line.length() < 16) line += " ";
  if (line == previous) return;
  if (!lcdWriteByte(0x80 | (row ? 0x40 : 0x00), false)) {
    lcdRecoveryFailed();
    return;
  }
  for (int i = 0; i < 16; i++) {
    if (!lcdWriteByte(uint8_t(line[i]), true)) {
      lcdRecoveryFailed();
      return;
    }
  }
  previous = line;
}

void prepareLcdOperation(const String& first, const String& second) {
  if (isOperationActive || lcdRecoveryPending) return;
  writeLcdLine(0, first, lastLcdLine1);
  writeLcdLine(1, second, lastLcdLine2);
}

void updateLCDDisplay() {
  if (isOperationActive || !lcdConnectionReady() || millis() - lastLcdUpdate < 100) return;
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
          first = "C" + String(selectedSlot) + ":" + (pillNames[selectedSlot].isEmpty() ? "Local slot" : pillNames[selectedSlot]);
          second = "Stk:" + String(compartmentStock[selectedSlot]) + " 1+ 2- 4OK";
        } else {
          first = "Dispense C" + String(selectedSlot);
          second = "Qty:" + String(dispenseQty) + " 4:Confirm";
        }
        break;
      case MODE_REFILL:
        if (refillState == REFILL_SELECT_SLOT) {
          first = "Refill C" + String(selectedSlot) + ":" + (pillNames[selectedSlot].isEmpty() ? "Local slot" : pillNames[selectedSlot]);
          second = "Stk:" + String(compartmentStock[selectedSlot]) + " 1+ 2- 4OK";
        } else {
          first = "Refill C" + String(selectedSlot);
          second = "Add:" + String(refillQty) + " 4:Finish OK";
        }
        break;
      default: {
        CloudStatus status = {};
        if (cloudStatusQueue) xQueuePeek(cloudStatusQueue, &status, 0);
        const uint32_t pageTick = millis() / 4000;
        const uint32_t cycle = pageTick / 6;
        const uint8_t page = pageTick % 6;
        // One main-task-only snapshot per rotation keeps pages from mixing
        // results when the background worker completes another retry.
        static CloudStatus latchedProbeStatus = {};
        static uint32_t latchedProbeCycle = UINT32_MAX;
        if (latchedProbeCycle != cycle) {
          latchedProbeStatus = status;
          latchedProbeCycle = cycle;
        }
        if (page >= 2) status = latchedProbeStatus;
        const String attempt = " #" + String(status.configProbeAttempt);
        if (page < 2) {
          first = DEVICE_ID + " " + FIRMWARE_VERSION;
          second = page == 1 && localPairingCode.pin[0] ?
              "PAIR PIN: " + String(localPairingCode.pin) : status.wifi ? String(status.ip) : "Local mode ready";
        } else if (page == 2) {
          first = "CFG:" + String(status.configProbeStage) + " A:" + String(status.configProbeAccess) + attempt;
          second = "HTTP:" + String(status.configProbeHttp) + " P:" + String(status.configProbeParse);
        } else if (page == 3) {
          first = (status.configProbeGatewayFailed ? "GTLS:" + String(status.configProbeGatewayTls) : "GTLS:--") + attempt;
          second = status.configProbeStage == 3 && status.configProbeAccess == 4 ?
              "WHY:" + String(status.configProbePoolKiB) : "POOL:" + String(status.configProbePoolKiB) + "K";
        } else if (page == 4) {
          first = "R:" + String(status.configProbeRoute) + " " +
              (status.configProbeGatewayChecked ? "C:" + String(status.configProbeGatewayConfigured ? 1 : 0) : "C:?") + attempt;
          second = "LAST:" + String(status.lastGatewayFailureKind) + " " + String(status.lastGatewayFailureDetail);
        } else {
          first = "CAL RELEASE V5" + attempt;
          second = String(status.configProbePreHeap / 1024) + "/" + String(status.configProbePreLargest / 1024) + ">" +
              String(status.configProbePostHeap / 1024) + "/" + String(status.configProbePostLargest / 1024);
        }
        break;
      }
    }
  }
  writeLcdLine(0, first, lastLcdLine1);
  writeLcdLine(1, second, lastLcdLine2);
}


// The local menu starts without Wi-Fi, authentication, NTP, SMS, or cloud homing.
void setup() {
  Serial.begin(115200);
  delay(50);
  Serial.println(String("SmartDose ") + FIRMWARE_VERSION + " - local hardware, background cloud");
  Serial.printf("[Boot] reset_reason=%d cpu=%luMHz sdk=%s\n", int(esp_reset_reason()),
      (unsigned long)getCpuFrequencyMhz(), ESP.getSdkVersion());
  Wire.begin(21, 22);
  Wire.setTimeOut(50);
  Wire.setClock(100000);
  delay(150);
  if (probeAndSelectLcdAddress(true)) {
    // Startup retains the library initialization; all later recoveries are
    // incremental and do not call this blocking initializer.
    lcd.init();
    lcd.backlight();
    lcd.clear();
    Wire.begin(21, 22);
    Wire.setTimeOut(50);
    Wire.setClock(100000); // lcd.init() calls Wire.begin().
  } else {
    lcdRecoveryFailed();
    Serial.println("[LCD] Not responding at startup (checked 0x27/0x3F); retrying while idle.");
  }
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
  logServoMotion("startup hold", 0, 180);
  pinMode(STEP_PIN, OUTPUT);
  pinMode(DIR_PIN, OUTPUT);
  pinMode(ENABLE_PIN, OUTPUT);
  digitalWrite(ENABLE_PIN, HIGH);
  digitalWrite(STEP_PIN, LOW);
  digitalWrite(DIR_PIN, LOW);
  loadLocalState();
  loadWorkflowScheduleState();
  loadOfflineSmsState();
  hardwareRequestQueue = xQueueCreate(1, sizeof(HardwareRequest));
  hardwareResultQueue = xQueueCreate(1, sizeof(HardwareResult));
  configUpdateQueue = xQueueCreate(1, sizeof(CloudConfigUpdate));
  scheduleCacheQueue = xQueueCreate(1, sizeof(ScheduleCacheUpdate));
  pairingCodeQueue = xQueueCreate(1, sizeof(PairingCodeSnapshot));
  contactCacheQueue = xQueueCreate(1, sizeof(ContactCacheUpdate));
  localSmsJobQueue = xQueueCreate(1, sizeof(SmsJob));
  localSmsResultQueue = xQueueCreate(1, sizeof(SmsResult));
  if (!localSmsJobQueue || !localSmsResultQueue) {
    localSmsJobQueue = nullptr;
    Serial.println("[SMS] Local cellular queues unavailable; cloud SMS and physical controls remain independent.");
  }
  refreshLocalPairingCode();
  if (localPatientUid.isEmpty()) currentMainMode = MODE_SYSTEM_INFO;
  localSnapshotQueue = xQueueCreate(1, sizeof(LocalSnapshot));
  localEventQueue = xQueueCreate(1, sizeof(LocalEvent));
  cloudAckQueue = xQueueCreate(2, sizeof(CloudAck));
  cloudStatusQueue = xQueueCreate(1, sizeof(CloudStatus));
  clockUpdateQueue = xQueueCreate(1, sizeof(uint32_t));
  restartReadyQueue = xQueueCreate(1, sizeof(bool));
  doseReminderTrackQueue = xQueueCreate(1, sizeof(DoseReminderRef));
  doseReminderAckQueue = xQueueCreate(1, sizeof(DoseReminderRef));
  smsJobQueue = xQueueCreate(1, sizeof(SmsJob));
  smsResultQueue = xQueueCreate(1, sizeof(SmsResult));
  // Home with the gate closed before accepting remote commands or schedules.
  prepareLcdOperation("Homing locally", "Please wait...");
  requestLcdRecovery();
  isOperationActive = true;
  publishLocalSnapshot();
  const bool startupHomed = homeCarousel();
  isOperationActive = false;
  publishLocalSnapshot();
  if (smsJobQueue && smsResultQueue) {
    smsWorkerReady = xTaskCreatePinnedToCore(smsTask, "smartdose-sms", 6144,
        nullptr, 1, nullptr, 0) == pdPASS;
  }
  if (!smsWorkerReady) Serial.println("[SMS] UART worker unavailable; cloud commands and local controls remain enabled.");
  publishLocalSnapshot();
  bool queuesReady = hardwareRequestQueue && hardwareResultQueue && configUpdateQueue &&
      localSnapshotQueue && localEventQueue && cloudAckQueue && cloudStatusQueue &&
      clockUpdateQueue && restartReadyQueue;
  if (queuesReady) {
    if (xTaskCreatePinnedToCore(cloudTask, "smartdose-cloud", 24576, nullptr, 1, nullptr, 0) != pdPASS)
      Serial.println("[Cloud] Task allocation failed; local controls are still ready.");
  } else {
    Serial.println("[Cloud] Queue allocation failed; local controls are still ready.");
  }
  tone(BUZZER_PIN, 2200, 200);
  // Visible during standalone tests, when the enclosure blocks USB/button access.
  // This is a timed notice, not a delay: controls and SOS remain responsive.
  showLocalNotice(startupHomed ? String("SmartDose ") + FIRMWARE_VERSION : "Homing failed",
      startupHomed ? String("Reset: ") + resetReasonLabel(esp_reset_reason()) : "Check Hall sensor", 12000);
}

void loop() {
  // Never put Wi-Fi/Firebase/SMS calls in this loop or its physical call paths.
  processCloudMessages();
  handleButtons();
  serviceDosePickupReminder();
  serviceOfflineSms();
  processHardwareRequest();
  checkOfflineSchedules();
  refreshLocalPairingCode();
  checkBackgroundLDR();
  updateLCDDisplay();
  logIdleServoState();
  if (millis() - lastLocalPublish >= 1000) publishLocalSnapshot();
  bool restartReady = false;
  if (!isOperationActive && !localSmsInFlight && restartReadyQueue &&
      xQueueReceive(restartReadyQueue, &restartReady, 0) == pdTRUE && restartReady) {
    ESP.restart(); // Worker has already acknowledged the caller's restart request.
  }
  delay(5);
}

// Worker-owned, nonblocking Wi-Fi start. NTP is polled by cloudTask later.
void connectWiFi() {
  static bool started = false;
  static bool ntpStarted = false;
  static uint32_t lastAttempt = 0;
  static uint32_t retryMs = 5000;
  if (WiFi.status() == WL_CONNECTED) {
    retryMs = 5000;
    if (!ntpStarted) {
      configTime(0, 0, "time.google.com", "pool.ntp.org");
      ntpStarted = true;
    }
    return;
  }
  ntpStarted = false;
  if (started && uint32_t(millis() - lastAttempt) < retryMs) return;
  if (started) retryMs = retryMs < 30000UL ? retryMs * 2 : 60000UL;
  else {
    WiFi.mode(WIFI_STA);
    WiFi.persistent(false);
    WiFi.setAutoReconnect(true);
  }
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  started = true;
  lastAttempt = millis();
}

// A gateway is optional and remains disabled unless all local-only settings
// are present. The ESP remains the only claimant/executor of commands.
bool piGatewayConfigured() {
  const char* ipText = SMARTDOSE_PI_GATEWAY_IPV4;
  const char* tlsName = SMARTDOSE_PI_GATEWAY_TLS_NAME;
  const char* key = SMARTDOSE_PI_GATEWAY_KEY_HEX;
  const char* certificate = SMARTDOSE_PI_GATEWAY_CA_PEM;
  if (!ipText || !tlsName || !key || !certificate || SMARTDOSE_PI_GATEWAY_PORT < 1 ||
      SMARTDOSE_PI_GATEWAY_PORT > 65535 || strlen(key) != 64 ||
      strlen(tlsName) < 1 || strlen(tlsName) > 253 || strlen(certificate) < 60 ||
      strlen(certificate) > 8192 || !strstr(certificate, "-----BEGIN CERTIFICATE-----") ||
      !strstr(certificate, "-----END CERTIFICATE-----")) return false;
  IPAddress ip;
  if (!ip.fromString(ipText)) return false;
  if (!(ip[0] == 10 || (ip[0] == 192 && ip[1] == 168) ||
      (ip[0] == 172 && ip[1] >= 16 && ip[1] <= 31))) return false;
  bool varied = false;
  for (size_t i = 0; i < 64; i++) {
    const char c = key[i];
    if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') ||
          (c >= 'A' && c <= 'F'))) return false;
    if (c != key[0]) varied = true;
  }
  if (!varied || tlsName[0] == '.' || tlsName[strlen(tlsName) - 1] == '.') return false;
  for (size_t i = 0; tlsName[i]; i++) {
    const char c = tlsName[i];
    if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
          (c >= '0' && c <= '9') || c == '-' || c == '.')) return false;
    if (c == '.' && tlsName[i + 1] == '.') return false;
  }
  return true;
}

bool piGatewayTarget(const String& url) {
  const int firestoreLength = FS_BASE.length();
  if (url.length() > firestoreLength && url.startsWith(FS_BASE) &&
      (url[firestoreLength] == '/' || url[firestoreLength] == ':')) return true;
  const int rtdbLength = RTDB_BASE.length();
  return url.length() > rtdbLength && url.startsWith(RTDB_BASE) && url[rtdbLength] == '/';
}

// Only cloudTask performs HTTP work, so these fields are worker-owned.
// A dispatched operation is NEVER retried here. After a gateway failure,
// Firestore and RTDB remain blocked until a later Pi reconnect attempt.
static bool piGatewayCooldown = false;
static uint32_t piGatewayFailedAt = 0;
static bool piGatewayRequestInFlight = false;
static bool piGatewayResponseWasGateway = false;
// Worker-owned last failure, deliberately retained across retries.
static char lastGatewayFailureKind = '-';
static int32_t lastGatewayFailureDetail = 0;

void piGatewayRecordResponse(int code) {
  piGatewayResponseWasGateway = piGatewayRequestInFlight;
  if (piGatewayRequestInFlight && (code < 0 || code == 403 || code >= 500)) {
    lastGatewayFailureKind = 'H';
    lastGatewayFailureDetail = code;
    piGatewayCooldown = true;
    piGatewayFailedAt = millis();
  }
  piGatewayRequestInFlight = false;
}

// A truncated or invalid 200 response can only affect a future independent
// request. It never retries the current operation, which may have taken effect.
void piGatewayRecordParseFailure() {
  if (piGatewayResponseWasGateway) {
    lastGatewayFailureKind = 'P';
    lastGatewayFailureDetail = 0;
    piGatewayCooldown = true;
    piGatewayFailedAt = millis();
  }
  piGatewayResponseWasGateway = false;
}

// Identity sign-in stays direct; the Pi only transports already-authenticated
// Firestore/RTDB calls over pinned TLS. Never retry a dispatched request here.
bool beginTlsRequest(HTTPClient& http, WiFiClientSecure& client, const String& url) {
  piGatewayRequestInFlight = false;
  piGatewayResponseWasGateway = false;
  if (WiFi.status() != WL_CONNECTED || time(nullptr) < 1700000000) return false;
  http.setConnectTimeout(6000);
  http.setTimeout(8000);
  http.useHTTP10(true);
  // Compute the same gateway decision once; record it only for the batch URL.
  const bool probeOwner = configProbeActive && configProbeWork.configProbeAccess == 4 &&
      url.startsWith(FS_BASE);
  const bool probeBatch = configProbeActive && ((configProbeBatchActive &&
      url.startsWith(FS_BASE) && url.endsWith(":batchGet")) || probeOwner);
  const bool gatewayConfigured = piGatewayConfigured();
  if (probeBatch) {
    configProbeWork.configProbeGatewayChecked = true;
    configProbeWork.configProbeGatewayConfigured = gatewayConfigured;
    configProbeWork.configProbeRoute = 'D'; // Direct: gateway unconfigured or URL ineligible.
  }
  const bool gatewayTarget = piGatewayTarget(url);
  if (gatewayTarget && !gatewayConfigured) return false;
  if (gatewayTarget) {
    if (probeBatch) configProbeWork.configProbeRoute = 'U'; // Decision not made yet.
    if (url.length() > 4096) return false;
    // The URL can contain a Firebase ID token. Reject header injection and
    // never place it in the Pi request path or in diagnostic output.
    for (int i = 0; i < url.length(); i++) {
      const unsigned char c = static_cast<unsigned char>(url[i]);
      if (c < 0x21 || c > 0x7e) return false;
    }
    const uint32_t now = millis();
    if (probeBatch) configProbeWork.configProbeRoute = 'C'; // Gateway cooldown: no request is sent.
    if (!piGatewayCooldown || uint32_t(now - piGatewayFailedAt) >= 30000UL) {
      IPAddress address;
      address.fromString(SMARTDOSE_PI_GATEWAY_IPV4); // Validated above.
      client.setCACert(SMARTDOSE_PI_GATEWAY_CA_PEM);
      client.setHandshakeTimeout(3);
      client.setConnectionTimeout(2500);
      // Set the HTTP host BEFORE preconnecting: begin(url) on an already
      // connected client can otherwise disconnect it when changing host.
      const bool configured = http.begin(client, String(SMARTDOSE_PI_GATEWAY_TLS_NAME),
          uint16_t(SMARTDOSE_PI_GATEWAY_PORT), String("/proxy"), true);
      if (probeBatch) {
        configProbeWork.configProbePreHeap = heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
        configProbeWork.configProbePreLargest = heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
      }
      const bool gatewayConnected = configured && client.connect(address, uint16_t(SMARTDOSE_PI_GATEWAY_PORT),
          SMARTDOSE_PI_GATEWAY_TLS_NAME, SMARTDOSE_PI_GATEWAY_CA_PEM, nullptr, nullptr);
      if (!gatewayConnected) {
        char ignored[1] = {};
        lastGatewayFailureKind = configured ? 'T' : 'B';
        lastGatewayFailureDetail = configured ? client.lastError(ignored, sizeof(ignored)) : 0;
        if (configProbeActive && configured) {
          configProbeWork.configProbeGatewayFailed = true;
          configProbeWork.configProbeGatewayTls = lastGatewayFailureDetail;
        }
      }
      if (gatewayConnected) {
        // ESP32 core 3.3.12 HTTPClient::connect() discards a fresh socket
        // when reuse is disabled by useHTTP10(true). Preserve this one
        // preconnected, certificate-verified Pi socket for the first request.
        // Pi replies HTTP/1.0 with Connection: close; HTTPClient and the
        // local client lifetime close it after this request, without replay.
        http.setReuse(true);
        http.setFollowRedirects(HTTPC_DISABLE_FOLLOW_REDIRECTS);
        if (probeBatch) configProbeWork.configProbeRoute = 'G'; // Gateway socket preconnected.
        piGatewayCooldown = false;
        piGatewayRequestInFlight = true;
        // HTTPClient normally applies its read timeout after connecting, but
        // skips that step when given an already connected client.
        client.setTimeout(8000);
        http.addHeader("X-SmartDose-Upstream", url);
        http.addHeader("X-SmartDose-Gateway-Key", String(SMARTDOSE_PI_GATEWAY_KEY_HEX));
        return true;
      }
      // No HTTP request was dispatched. Wait for a later Pi reconnect.
      if (probeBatch) configProbeWork.configProbeRoute = 'F'; // Gateway preconnect failed.
      client.stop();
      piGatewayCooldown = true;
      piGatewayFailedAt = millis();
    }
    // All Firestore and RTDB requests fail closed while Pi is unavailable.
    // Never replay a dispatched request, and never fall back to direct Firebase.
    return false;
  }
  client.setCACert(SMARTDOSE_ROOT_CA);
  client.setHandshakeTimeout(8);
  return http.begin(client, url);
}

#include <cstddef>
#include <cstdint>
namespace stream_retry_v3 {
inline bool equalAsciiCase(const char* a, const char* b) {
  if (!a || !b) return false;
  for (; *a && *b; ++a, ++b) {
    char x = *a, y = *b;
    if (x >= 'A' && x <= 'Z') x = char(x - 'A' + 'a');
    if (y >= 'A' && y <= 'Z') y = char(y - 'A' + 'a');
    if (x != y) return false;
  }
  return !*a && !*b;
}
template<class Http> size_t validHeaders(Http& http, bool requireEtag) {
  size_t length = 0; unsigned lengths = 0, encodings = 0, etags = 0;
  for (int i=0; i<http.headers(); ++i) {
    const auto name = http.headerName(i); const auto value = http.header(i);
    if (equalAsciiCase(name.c_str(), "Transfer-Encoding")) return 0;
    if (equalAsciiCase(name.c_str(), "Content-Encoding")) {
      if (++encodings != 1 || !equalAsciiCase(value.c_str(), "identity")) return 0;
    }
    if (equalAsciiCase(name.c_str(), "ETag")) {
      if (++etags != 1 || value.length() == 0) return 0;
    }
    if (!equalAsciiCase(name.c_str(), "Content-Length")) continue;
    if (++lengths != 1 || value.length() == 0 || value.length() > 5) return 0;
    for (size_t j=0; j<value.length(); ++j) {
      const char c=value.c_str()[j]; if (c < '0' || c > '9') return 0;
      length=length*10+size_t(c-'0');
      if (length > 65536) return 0;
    }
  }
  if (lengths != 1 || !length || (requireEtag && etags != 1) ||
      http.getSize() < 0 || size_t(http.getSize()) != length) return 0;
  return length;
}
// Diagnostic only: report header category, never values or credentials.
template<class Http> uint8_t headerFailureReason(Http& http) {
  unsigned lengths = 0, encodings = 0, etags = 0;
  for (int i=0; i<http.headers(); ++i) {
    const auto name = http.headerName(i); const auto value = http.header(i);
    if (equalAsciiCase(name.c_str(), "Transfer-Encoding")) return 2;
    if (equalAsciiCase(name.c_str(), "Content-Encoding") &&
        (++encodings != 1 || !equalAsciiCase(value.c_str(), "identity"))) return 3;
    if (equalAsciiCase(name.c_str(), "ETag") && (++etags != 1 || value.length() == 0)) return 5;
    if (equalAsciiCase(name.c_str(), "Content-Length")) {
      if (++lengths != 1 || value.length() == 0 || value.length() > 5) return 4;
      size_t parsed = 0;
      for (size_t j=0; j<value.length(); ++j) {
        char c = value.c_str()[j];
        if (c < '0' || c > '9') return 4;
        parsed = parsed*10 + size_t(c-'0');
        if (parsed > 65536) return 4;
      }
      if (!parsed) return 4;
      if (http.getSize() < 0 || size_t(http.getSize()) != parsed) return 6;
    }
  }
  return lengths == 0 ? 1 : 7;
}
template<class C, class Clock, class Yield> class Reader {
 public:
  // Only fixed-length identity-encoded responses are supported; callers must
  // verify HTTP status and framing headers before constructing this reader.
  Reader(C& client, size_t length, uint32_t start, uint32_t idleMs, uint32_t totalMs, Clock clock, Yield yield)
      : client_(client), remaining_(length), start_(start), lastByte_(start), idleMs_(idleMs),
        totalMs_(totalMs), clock_(clock), yield_(yield), sinceYield_(0), failed_(length == 0 || length > 65536 ||
        idleMs == 0 || totalMs == 0) {}
  int read() {
    if (failed_ || !remaining_) return -1;
    while (true) {
      const uint32_t now = clock_();
      if (uint32_t(now - start_) >= totalMs_ || uint32_t(now - lastByte_) >= idleMs_) {
        failed_ = true; return -1;
      }
      const int available = client_.available();
      const uint32_t afterAvailable = clock_();
      if (uint32_t(afterAvailable - start_) >= totalMs_ || uint32_t(afterAvailable - lastByte_) >= idleMs_) {
        failed_ = true; return -1;
      }
      if (available < 0) { failed_ = true; return -1; }
      if (available > 0) {
        uint8_t b = 0;
        const int got = client_.read(&b, 1);
        const uint32_t afterRead = clock_();
        if (uint32_t(afterRead - start_) >= totalMs_ || uint32_t(afterRead - lastByte_) >= idleMs_) {
          failed_ = true; return -1;
        }
        if (got == 1) {
          --remaining_; lastByte_ = afterRead;
          if (++sinceYield_ >= 256) {
            sinceYield_ = 0; yield_();
            const uint32_t afterYield = clock_();
            if (uint32_t(afterYield - start_) >= totalMs_ || uint32_t(afterYield - lastByte_) >= idleMs_) {
              failed_ = true; return -1;
            }
          }
          return b;
        }
        if (got > 1) { failed_ = true; return -1; }
      }
      if (!client_.connected()) { failed_ = true; return -1; }
      yield_();
    }
  }
  size_t readBytes(char* buffer, size_t length) {
    if (!buffer && length) { failed_ = true; return 0; }
    size_t readCount = 0;
    while (readCount < length) {
      const int c = read();
      if (c < 0) break;
      buffer[readCount++] = static_cast<char>(c);
    }
    return readCount;
  }
  bool finish() {
    while (!failed_ && remaining_) {
      const int c = read();
      if (c < 0 || (c != ' ' && c != '\t' && c != '\n' && c != '\r')) {
        failed_ = true; break;
      }
    }
    const uint32_t now = clock_();
    return !failed_ && remaining_ == 0 && uint32_t(now - start_) < totalMs_ &&
        uint32_t(now - lastByte_) < idleMs_;
  }
 private:
  C& client_; size_t remaining_; uint32_t start_, lastByte_, idleMs_, totalMs_;
  Clock clock_; Yield yield_; uint16_t sinceYield_; bool failed_;
};
}

#include <ArduinoJson.h>
#include <cstring>
namespace stream_retry_v3 {
template<class Validator> bool validScheduleQuery(JsonDocument& document, Validator validate) {
  if (document.overflowed() || !document.is<JsonArray>()) return false;
  JsonArray entries = document.as<JsonArray>();
  if (!entries.size() || entries.size() > 51) return false;
  unsigned found = 0, metadataOnly = 0;
  for (JsonVariant entryValue : entries) {
    if (!entryValue.is<JsonObject>()) return false;
    JsonObject entry = entryValue.as<JsonObject>();
    if (entry.containsKey("error") || entry.size() == 0 || entry.size() > 2) return false;
    for (JsonPair item : entry) {
      const char* key = item.key().c_str();
      if (!key || (strcmp(key,"document") && strcmp(key,"readTime"))) return false;
    }
    if (entry.containsKey("readTime") && (!entry["readTime"].is<const char*>() ||
        !entry["readTime"].as<const char*>()[0])) return false;
    if (!entry.containsKey("document")) {
      if (entry.size()!=1 || !entry.containsKey("readTime") || ++metadataOnly>1) return false;
      continue;
    }
    if (!entry["document"].is<JsonObject>() || ++found > 50) return false;
    JsonObject row = entry["document"].as<JsonObject>();
    if (!row["name"].is<const char*>() || !row["name"].as<const char*>()[0] || !validate(row)) return false;
    const char* name = row["name"].as<const char*>();
    unsigned previous = 0;
    for (JsonVariant previousValue : entries) {
      if (previous++ >= found + metadataOnly - 1) break;
      JsonObject previousEntry = previousValue.as<JsonObject>();
      if (!previousEntry.containsKey("document")) continue;
      const char* previousName = previousEntry["document"]["name"] | "";
      if (!strcmp(name,previousName)) return false;
    }
  }
  return true;
}
inline bool validDispatchedDay(JsonDocument& document) {
  if (document.overflowed()) return false;
  if (document.isNull()) return true;
  if (!document.is<JsonObject>()) return false;
  for (JsonPair item : document.as<JsonObject>()) if (!item.value().is<bool>()) return false;
  return true;
}
inline bool validDispatchMarker(JsonDocument& document) {
  return !document.overflowed() && (document.isNull() || document.is<bool>());
}
}


// Fixed-length JSON response experiment. No write or dose is retried here.
struct JsonReadClock { uint32_t operator()() const { return millis(); } };
struct JsonReadYield { void operator()() const { vTaskDelay(1); } };
bool readFixedJson(HTTPClient& http, WiFiClientSecure& client, JsonDocument& doc,
                   uint8_t* parseCode = nullptr, bool requireEtag = false, uint8_t* why = nullptr) {
  if (why) *why = 0;
  const size_t length = stream_retry_v3::validHeaders(http, requireEtag);
  if (!length) { if (parseCode) *parseCode = uint8_t(DeserializationError::IncompleteInput);
    if (why) *why = stream_retry_v3::headerFailureReason(http); return false; }
  // Bound socket operations too; transport may still block beyond a software
  // deadline on some ESP core versions, so verify on the actual device.
  client.setConnectionTimeout(2500);
  stream_retry_v3::Reader<WiFiClientSecure, JsonReadClock, JsonReadYield> reader(
      client, length, millis(), 5000, 15000, JsonReadClock{}, JsonReadYield{});
  DeserializationError error = deserializeJson(doc, reader);
  if (parseCode) *parseCode = uint8_t(error.code());
  const bool ok = !error && !doc.overflowed() && reader.finish();
  if (why && !ok) *why = error ? uint8_t(20 + error.code()) : doc.overflowed() ? 24 : 30;
  if (!ok) {
    if (parseCode && !error) *parseCode = uint8_t(DeserializationError::IncompleteInput);
    doc.clear();
  }
  return ok;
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
  if (strlen(SMARTDOSE_FIREBASE_API_KEY) == 0 || strlen(SMARTDOSE_DEVICE_EMAIL) == 0 ||
      strlen(SMARTDOSE_DEVICE_PASSWORD) == 0) {
    Serial.println("[Auth] Dedicated device credentials are not configured.");
    firebaseAuthRetryMs = 60000;
    return false;
  }

  DynamicJsonDocument request(1024);
  request["email"] = SMARTDOSE_DEVICE_EMAIL;
  request["password"] = SMARTDOSE_DEVICE_PASSWORD;
  request["returnSecureToken"] = true;
  String body;
  serializeJson(request, body);
  WiFiClientSecure client;
  HTTPClient http;
  String endpoint = "https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key=";
  endpoint += SMARTDOSE_FIREBASE_API_KEY;
  int code = 0;
  bool ok = false;
  if (beginTlsRequest(http, client, endpoint)) {
    http.addHeader("Content-Type", "application/json");
    code = http.POST(body);
    if (code < 0) {
      // Mbed TLS errors are static descriptions; never log URLs, tokens or passwords.
      char tlsError[160] = {};
      int tlsCode = client.lastError(tlsError, sizeof(tlsError));
      Serial.printf("[Auth] TLS error %d: %s; RSSI %d dBm; free heap %u bytes; largest block %u bytes.\n",
                    tlsCode, tlsError, WiFi.RSSI(), ESP.getFreeHeap(), ESP.getMaxAllocHeap());
    }
    if (code == 200) {
      DynamicJsonDocument response(8192);
      if (!deserializeJson(response, http.getStream())) {
        String token = response["idToken"] | "";
        String uid = response["localId"] | "";
        unsigned long expiresSeconds = (response["expiresIn"].as<String>()).toInt();
        if (!token.isEmpty() && !uid.isEmpty() && expiresSeconds >= 120 && expiresSeconds <= 86400) {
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
  // Credentials, response bodies, token-bearing URLs and tokens are never logged.
  if (ok) Serial.println("[Auth] Dedicated device signed in.");
  else {
    firebaseAuthRetryMs = min(firebaseAuthRetryMs * 2, 60000UL);
    Serial.printf("[Auth] Sign-in failed HTTP%d; retry in %lus.\n", code, firebaseAuthRetryMs / 1000);
  }
  return ok;
}

void checkFirebaseAuthResponse(int code) {
  piGatewayRecordResponse(code);
  if (code >= 200 && code < 300) lastCloudSuccess = millis();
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
  if (configProbeActive) configProbeWork.configProbeHttp = 0;
  if (WiFi.status() != WL_CONNECTED) {
    if (configProbeActive) configProbeCaptureMemory();
    return false;
  }
  WiFiClientSecure client;
  HTTPClient http;
  if (!beginFirebaseRequest(http, client, FS_BASE + "/" + path)) {
    if (configProbeActive) configProbeCaptureMemory();
    return false;
  }
  http.collectAllHeaders(true);
  int code = http.GET();
  if (configProbeActive) configProbeWork.configProbeHttp = code;
  checkFirebaseAuthResponse(code);
  bool ok = false;
  if (code == 200) {
    uint8_t parseCode = 0;
    uint8_t* why = configProbeActive && configProbeWork.configProbeAccess == 4 ?
        &configProbeWork.configProbePoolKiB : nullptr;
    ok = readFixedJson(http, client, doc, &parseCode, false, why);
    if (configProbeActive) configProbeWork.configProbeParse = parseCode;
    if (!ok) piGatewayRecordParseFailure();
  }
  else Serial.printf("[FS GET] %s HTTP%d\n", path.c_str(), code);
  if (!ok && configProbeActive) configProbeCaptureMemory();
  http.end(); return ok;
}

bool firestorePatch(const String& path, const String& body) {
  if (WiFi.status() != WL_CONNECTED) return false;
  WiFiClientSecure client;
  HTTPClient http;
  if (!beginFirebaseRequest(http, client, FS_BASE + "/" + path)) return false;
  http.addHeader("Content-Type", "application/json");
  int code = http.PATCH(body);
  checkFirebaseAuthResponse(code);
  bool ok = (code >= 200 && code < 300);
  if (!ok) Serial.printf("[FS PATCH] %s HTTP%d\n", path.c_str(), code);
  http.end(); return ok;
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
  bool ok = (code >= 200 && code < 300);
  if (!ok) Serial.printf("[FS POST] %s HTTP%d\n", path.c_str(), code);
  http.end(); return ok;
}

bool rtdbGet(const String& path, JsonDocument& doc) {
  if (configProbeActive) configProbeWork.configProbeHttp = 0;
  if (WiFi.status() != WL_CONNECTED) {
    if (configProbeActive) configProbeCaptureMemory();
    return false;
  }
  WiFiClientSecure client;
  HTTPClient http;
  if (!beginFirebaseRequest(http, client, rtdbUrl(path))) {
    if (configProbeActive) configProbeCaptureMemory();
    return false;
  }
  http.collectAllHeaders(true);
  int code = http.GET();
  if (configProbeActive) configProbeWork.configProbeHttp = code;
  checkFirebaseAuthResponse(code);
  bool ok = false;
  if (code == 200) {
    uint8_t parseCode = 0;
    ok = readFixedJson(http, client, doc, &parseCode);
    if (configProbeActive) configProbeWork.configProbeParse = parseCode;
    if (!ok) piGatewayRecordParseFailure();
  }
  if (!ok && configProbeActive) configProbeCaptureMemory();
  http.end(); return ok;
}

bool rtdbPut(const String& path, const String& body) {
  if (WiFi.status() != WL_CONNECTED) return false;
  WiFiClientSecure client;
  HTTPClient http;
  if (!beginFirebaseRequest(http, client, rtdbUrl(path))) return false;
  http.addHeader("Content-Type", "application/json");
  int code = http.PUT(body);
  checkFirebaseAuthResponse(code);
  bool ok = (code >= 200 && code < 300);
  if (!ok) Serial.printf("[RTDB PUT] %s HTTP%d\n", path.c_str(), code);
  http.end(); return ok;
}

// Scheduled markers must never fall back to direct Firebase: a successful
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
// Firebase work is confined to the cloud task; the UART-only SMS task handles
// modem waits. Hardware state crosses tasks only as fixed-size queue records.
// Neither worker drives a motor, LCD, RTC or local persistence.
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
static uint32_t cloudLastSmsResultTry = 0;

void cloudCopy(char* output, size_t capacity, const String& value) {
  if (capacity) value.toCharArray(output, capacity);
}

String cloudEncode(const String& value) {
  static const char digits[] = "0123456789ABCDEF";
  String result;
  for (size_t i = 0; i < value.length(); i++) {
    unsigned char c = (unsigned char)value[i];
    if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
        (c >= '0' && c <= '9') || c == '-' || c == '_' || c == '.') result += char(c);
    else { result += '%'; result += digits[c >> 4]; result += digits[c & 15]; }
  }
  return result;
}

String cloudTimestamp(int64_t epoch) {
  if (epoch < 1700000000LL || epoch > 4294967295LL) return "";
  DateTime date((uint32_t)epoch);
  char formatted[25];
  snprintf(formatted, sizeof(formatted), "%04d-%02d-%02dT%02d:%02d:%02dZ",
    date.year(), date.month(), date.day(), date.hour(), date.minute(), date.second());
  return String(formatted);
}

String utcTimestamp() { return cloudTimestamp((int64_t)time(nullptr)); }

bool cloudSnapshot(LocalSnapshot& output) {
  return localSnapshotQueue && xQueuePeek(localSnapshotQueue, &output, 0) == pdTRUE;
}

void cloudPublishStatus() {
  CloudStatus status = {};
  status.wifi = WiFi.status() == WL_CONNECTED;
  status.lastCloudSuccess = lastCloudSuccess;
  status.remotePending = cloudRemoteHold;
  status.authenticated = status.wifi && !firebaseIdToken.isEmpty() && hardwareAccessReady &&
      lastCloudSuccess && uint32_t(millis() - lastCloudSuccess) < 90000UL;
  status.configProbeStage = configProbeWork.configProbeStage;
  status.configProbeAccess = configProbeWork.configProbeAccess;
  status.configProbeParse = configProbeWork.configProbeParse;
  status.configProbeGatewayFailed = configProbeWork.configProbeGatewayFailed;
  status.configProbeHttp = configProbeWork.configProbeHttp;
  status.configProbeGatewayTls = configProbeWork.configProbeGatewayTls;
  status.configProbeHeap = configProbeWork.configProbeHeap;
  status.configProbeLargest = configProbeWork.configProbeLargest;
  status.configProbeAttempt = configProbeWork.configProbeAttempt;
  status.configProbeRoute = configProbeWork.configProbeRoute;
  status.configProbeGatewayChecked = configProbeWork.configProbeGatewayChecked;
  status.configProbeGatewayConfigured = configProbeWork.configProbeGatewayConfigured;
  status.configProbeClientTlsValid = configProbeWork.configProbeClientTlsValid;
  status.configProbeClientTls = configProbeWork.configProbeClientTls;
  status.configProbePreHeap = configProbeWork.configProbePreHeap;
  status.configProbePreLargest = configProbeWork.configProbePreLargest;
  status.configProbePostHeap = configProbeWork.configProbePostHeap;
  status.configProbePostLargest = configProbeWork.configProbePostLargest;
  status.configProbePoolKiB = configProbeWork.configProbePoolKiB;
  status.lastGatewayFailureKind = lastGatewayFailureKind;
  status.lastGatewayFailureDetail = lastGatewayFailureDetail;
  if (status.wifi) cloudCopy(status.ip, sizeof(status.ip), WiFi.localIP().toString());
  xQueueOverwrite(cloudStatusQueue, &status);
}

bool setDeviceServerTime(const String& field) {
  DynamicJsonDocument document(1024);
  JsonObject transform = document["writes"].createNestedObject()["transform"].to<JsonObject>();
  transform["document"] = "projects/" + PROJECT_ID + "/databases/(default)/documents/devices/" + DEVICE_ID;
  JsonObject timestamp = transform["fieldTransforms"].createNestedObject();
  timestamp["fieldPath"] = field;
  timestamp["setToServerValue"] = "REQUEST_TIME";
  String body; serializeJson(document, body);
  return firestorePost(":commit", body);
}

void deviceAutoRegister() {
  DynamicJsonDocument document(2048);
  JsonObject fields = document.createNestedObject("fields");
  fields["deviceId"]["stringValue"] = DEVICE_ID;
  fields["model"]["stringValue"] = "SmartDose ESP32 Dispenser";
  fields["firmwareVersion"]["stringValue"] = FIRMWARE_VERSION;
  fields["compartmentCount"]["integerValue"] = "10";
  String body; serializeJson(document, body);
  firestorePatch("devices/" + DEVICE_ID +
    "?updateMask.fieldPaths=deviceId&updateMask.fieldPaths=model"
    "&updateMask.fieldPaths=firmwareVersion&updateMask.fieldPaths=compartmentCount", body);
}

void cloudPublishPairingChallenge() {
  static uint32_t publishedGeneration = 0;
  static bool published = false;
  PairingCodeSnapshot code = {};
  if (!pairingCodeQueue || xQueuePeek(pairingCodeQueue, &code, 0) != pdTRUE ||
      !code.pin[0] || (published && code.generatedAt == publishedGeneration)) return;
  const String input = DEVICE_ID + ":" + String(code.salt) + ":" + String(code.pin);
  unsigned char digest[32];
  if (mbedtls_sha256((const unsigned char*)input.c_str(), input.length(), digest, 0) != 0) return;
  char hash[65];
  for (int i = 0; i < 32; i++) snprintf(hash + i * 2, 3, "%02x", digest[i]);
  DynamicJsonDocument request(2048);
  JsonObject write = request["writes"].createNestedObject();
  write["update"]["name"] = "projects/" + PROJECT_ID +
      "/databases/(default)/documents/hardwarePairingChallenges/" + DEVICE_ID;
  write["update"]["fields"]["pinHash"]["stringValue"] = hash;
  write["update"]["fields"]["salt"]["stringValue"] = code.salt;
  write["updateMask"]["fieldPaths"].add("pinHash");
  write["updateMask"]["fieldPaths"].add("salt");
  JsonObject created = write["updateTransforms"].createNestedObject();
  created["fieldPath"] = "createdAt"; created["setToServerValue"] = "REQUEST_TIME";
  String body; serializeJson(request, body);
  if (firestorePost(":commit", body)) {
    publishedGeneration = code.generatedAt; published = true;
  }
}

bool fetchPatientUid() {
  // Only patientUid is needed for authorization; the full device document
  // nearly fills the previous pool. Continue to verify RTDB ownership too.
  DynamicJsonDocument document(2048);
#if ARDUINOJSON_VERSION_MAJOR < 7
  if (document.capacity() < 2048) { hardwareAccessReady = false; return false; }
#endif
  if (!firestoreGet("devices/" + DEVICE_ID + "?mask.fieldPaths=patientUid", document)) { hardwareAccessReady = false; return false; }
  JsonObject fields = document["fields"].as<JsonObject>();
  patientUid = fsString(fields, "patientUid");
  return true;
}

bool verifyHardwareAccess() {
  hardwareAccessReady = false;
  trustedPatientUid = "";
  lastHardwareAccessCheck = millis();
  if (configProbeActive) configProbeWork.configProbeAccess = 1;
  if (!ensureFirebaseAuth()) return false;
  String owner;
  {
    DynamicJsonDocument access(4096);
    if (configProbeActive) configProbeWork.configProbeAccess = 2;
    if (!rtdbGet("/hardware/" + DEVICE_ID + "/access", access) ||
        !access["patientUid"].is<const char*>()) {
      if (configProbeActive) configProbeCaptureMemory();
      return false;
    }
    owner = access["patientUid"].as<String>();
  } // Release RTDB JSON before device-document TLS handshake.
  if (configProbeActive) configProbeWork.configProbeAccess = 3;
  if (owner.isEmpty()) {
    if (configProbeActive) configProbeCaptureMemory();
    return false;
  }
  if (configProbeActive) configProbeWork.configProbeAccess = 4;
  if (!fetchPatientUid()) {
    if (configProbeActive) configProbeCaptureMemory();
    return false;
  }
  if (configProbeActive) configProbeWork.configProbeAccess = 5;
  if (patientUid != owner) {
    if (configProbeActive) configProbeCaptureMemory();
    return false;
  }
  trustedPatientUid = owner;
  hardwareAccessReady = true;
  return true;
}

bool acceptCloudCompartment(CloudConfigUpdate& update, uint16_t& seen, int slot,
    const char* documentId, const char* canonicalId, const char* owner,
    const char* device, const char* expectedDevice, const char* name,
    const char* dosage, int stock) {
  if (slot < 1 || slot > 10 || stock < 0 || !documentId || !canonicalId ||
      !owner || !device || !expectedDevice || !name || !dosage ||
      strcmp(documentId, canonicalId) || strcmp(owner, update.patientUid) ||
      strcmp(device, expectedDevice) || strlen(name) >= sizeof(update.names[slot]) ||
      strlen(dosage) >= sizeof(update.dosages[slot])) return false;
  const uint16_t bit = uint16_t(1U << slot);
  if (seen & bit) return false;
  strlcpy(update.names[slot], name, sizeof(update.names[slot]));
  strlcpy(update.dosages[slot], dosage, sizeof(update.dosages[slot]));
  update.stock[slot] = stock;
  update.configured[slot] = name[0] != '\0';
  seen |= bit;
  return true;
}

bool completeCloudCompartmentSet(uint16_t seen) { return seen == 0x07FE; }

bool cloudReadCompartmentBatch(DynamicJsonDocument& response) {
  String body;
  {
    DynamicJsonDocument request(3072);
#if ARDUINOJSON_VERSION_MAJOR < 7
    if (request.capacity() < 3072) { configProbeRecord(4); return false; }
#endif
    JsonArray documents = request["documents"].to<JsonArray>();
    const String prefix = "projects/" + PROJECT_ID + "/databases/(default)/documents/compartments/";
    for (int slot = 1; slot <= 10; slot++) documents.add(prefix + DEVICE_ID + "_comp_" + String(slot));
    JsonArray mask = request["mask"]["fieldPaths"].to<JsonArray>();
    for (const char* field : {"patientUid", "deviceId", "compartmentNumber", "stockCount", "medicationName", "dosage"}) mask.add(field);
    const size_t expected = measureJson(request);
    const size_t serialized = serializeJson(request, body);
    // Never send a partial list or truncated body if memory allocation fails.
    if (request.overflowed() || documents.size() != 10 || mask.size() != 6 ||
        expected == 0 || serialized != expected || body.length() != expected) {
      configProbeRecord(4); return false;
    }
  } // Release the request pool before opening the TLS connection.
  WiFiClientSecure client; HTTPClient http;
  configProbeWork.configProbeHttp = 0;
  configProbeWork.configProbePreHeap = heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  configProbeWork.configProbePreLargest = heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  configProbeBatchActive = true;
  const bool requestReady = beginFirebaseRequest(http, client, FS_BASE + ":batchGet");
  configProbeBatchActive = false;
  if (!requestReady) {
    configProbeWork.configProbePostHeap = heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    configProbeWork.configProbePostLargest = heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    configProbeRecord(4); return false;
  }
  http.addHeader("Content-Type", "application/json");
  if (configProbeWork.configProbeRoute != 'G') {
    // For direct routes the HTTP client connects inside POST.
    configProbeWork.configProbePreHeap = heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    configProbeWork.configProbePreLargest = heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  }
  http.collectAllHeaders(true);
  int code = http.POST(body);
  if (code < 0) {
    char ignored[1] = {};
    configProbeWork.configProbeClientTls = client.lastError(ignored, sizeof(ignored));
    configProbeWork.configProbeClientTlsValid = true;
  }
  configProbeWork.configProbePostHeap = heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  configProbeWork.configProbePostLargest = heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  checkFirebaseAuthResponse(code);
  configProbeWork.configProbeHttp = code;
  bool ok = false;
  if (code == 200) {
    // Allocate only after HTTP headers; a smaller pool can fail closed if a
    // valid response is unusually large. Never retry the consumed response.
    response = DynamicJsonDocument(16384);
    bool allocated = true;
#if ARDUINOJSON_VERSION_MAJOR < 7
    if (response.capacity() < 16384) response = DynamicJsonDocument(12288);
    allocated = response.capacity() >= 12288;
    configProbeWork.configProbePoolKiB = response.capacity() / 1024;
#else
    // ArduinoJson 7 allocates dynamically; it has no fixed actual pool size.
    configProbeWork.configProbePoolKiB = 0;
#endif
    if (!allocated) {
      configProbeWork.configProbeParse = uint8_t(DeserializationError::NoMemory);
    } else {
      ok = readFixedJson(http, client, response, &configProbeWork.configProbeParse);
    }
  }
  if (!ok) configProbeRecord(code == 200 ? 6 : 5);
  if (code == 200 && !ok) piGatewayRecordParseFailure();
  http.end();
  return ok;
}

bool downloadCloudConfigChecked(uint32_t& revision, CloudConfigUpdate* downloaded) {
  ConfigProbeScope probeScope;
  LocalSnapshot before = {};
  if (!cloudSnapshot(before)) { configProbeRecord(1); return false; }
  if (before.busy) { configProbeRecord(2); return false; }
  if (!verifyHardwareAccess()) { configProbeRecord(3); return false; }
  const String owner = trustedPatientUid;
  CloudConfigUpdate update = {};
  update.basedOnRevision = before.revision;
  cloudCopy(update.patientUid, sizeof(update.patientUid), owner);
  {
  DynamicJsonDocument documents(0);
  if (!cloudReadCompartmentBatch(documents)) return false;
  if (!documents.is<JsonArray>()) { configProbeRecord(7); return false; }
  uint16_t seen = 0;
  const String prefix = "projects/" + PROJECT_ID + "/databases/(default)/documents/compartments/";
  for (JsonObject entry : documents.as<JsonArray>()) {
    if (entry.containsKey("missing")) { configProbeRecord(7); return false; }
    if (!entry.containsKey("found")) continue;
    JsonObject document = entry["found"].as<JsonObject>();
    JsonObject fields = document["fields"].as<JsonObject>();
    String documentName = document["name"] | "";
    if (!documentName.startsWith(prefix)) { configProbeRecord(7); return false; }
    String documentId = documentName.substring(prefix.length());
    const char* numberText = fields["compartmentNumber"]["integerValue"] | "";
    const char* stockText = fields["stockCount"]["integerValue"] | "";
    char *numberEnd = nullptr, *stockEnd = nullptr;
    long number = strtol(numberText, &numberEnd, 10);
    long long stock = strtoll(stockText, &stockEnd, 10);
    if (!numberText[0] || !stockText[0] || !numberEnd || *numberEnd ||
        !stockEnd || *stockEnd || number < 1 || number > 10 || stock < 0 || stock > 2147483647LL) { configProbeRecord(7); return false; }
    String canonicalId = DEVICE_ID + "_comp_" + String(number);
    String recordOwner = fsString(fields, "patientUid");
    String recordDevice = fsString(fields, "deviceId");
    String name = fsString(fields, "medicationName");
    String dosage = fsString(fields, "dosage");
    if (!acceptCloudCompartment(update, seen, int(number), documentId.c_str(),
        canonicalId.c_str(), recordOwner.c_str(), recordDevice.c_str(), DEVICE_ID.c_str(),
        name.c_str(), dosage.c_str(), int(stock))) { configProbeRecord(7); return false; }
    vTaskDelay(1);
  }
  if (!completeCloudCompartmentSet(seen)) { configProbeRecord(7); return false; }
  } // The verified values were copied into update; free JSON before owner recheck.
  if (!verifyHardwareAccess() || trustedPatientUid != owner) { configProbeRecord(8); return false; }
  revision = update.basedOnRevision;
  inventoryPatientUid = owner;
  if (downloaded) *downloaded = update;
  xQueueOverwrite(configUpdateQueue, &update);
  configProbeRecord(9);
  return true;
}

bool downloadCloudConfig(uint32_t& revision) {
  return downloadCloudConfigChecked(revision, nullptr);
}

bool syncCompartmentsFromFirestore() {
  uint32_t revision = 0;
  return downloadCloudConfig(revision);
}

// The patient and updateTime preconditions prevent an offline event from
// changing a slot after ownership or an app's newer configuration has changed.
bool cloudWriteStock(const String& owner, int slot, int stock, uint32_t revision) {
  if (slot < 1 || slot > 10 || stock < 0 || owner.isEmpty()) return false;
  DynamicJsonDocument compartment(4096), device(6144), commit(4096);
  String compartmentPath = "compartments/" + DEVICE_ID + "_comp_" + String(slot);
  if (!firestoreGet(compartmentPath, compartment) || !firestoreGet("devices/" + DEVICE_ID, device)) return false;
  JsonObject fields = compartment["fields"].as<JsonObject>();
  JsonObject deviceFields = device["fields"].as<JsonObject>();
  if (fsString(fields, "patientUid") != owner || fsString(fields, "deviceId") != DEVICE_ID ||
      fsString(deviceFields, "patientUid") != owner) return false;
  String compartmentTime = compartment["updateTime"] | "";
  String deviceTime = device["updateTime"] | "";
  if (compartmentTime.isEmpty() || deviceTime.isEmpty()) return false;
  LocalSnapshot latest = {};
  if (!cloudSnapshot(latest) || latest.busy || String(latest.patientUid) != owner) return false;
  if (latest.stockRevision[slot] != revision) return true; // A newer local count wins; the old ACK cannot clear it.
  String prefix = "projects/" + PROJECT_ID + "/databases/(default)/documents/";
  JsonObject slotWrite = commit["writes"].createNestedObject();
  slotWrite["update"]["name"] = prefix + compartmentPath;
  slotWrite["update"]["fields"]["stockCount"]["integerValue"] = String(stock);
  slotWrite["updateMask"]["fieldPaths"].add("stockCount");
  slotWrite["currentDocument"]["updateTime"] = compartmentTime;
  JsonObject stamp = slotWrite["updateTransforms"].createNestedObject();
  stamp["fieldPath"] = "updatedAt"; stamp["setToServerValue"] = "REQUEST_TIME";
  JsonObject deviceWrite = commit["writes"].createNestedObject();
  String inventoryField = "inventory_" + String(slot);
  deviceWrite["update"]["name"] = prefix + "devices/" + DEVICE_ID;
  deviceWrite["update"]["fields"][inventoryField]["integerValue"] = String(stock);
  deviceWrite["updateMask"]["fieldPaths"].add(inventoryField);
  deviceWrite["currentDocument"]["updateTime"] = deviceTime;
  String body; serializeJson(commit, body);
  return firestorePost(":commit", body);
}

// Stable event IDs make retrying an upload safe. A conflict is accepted only
// when the existing document belongs to this same captured event and patient.
bool cloudCreateEventDocument(const String& collection, const String& id, JsonDocument& document) {
  if (id.isEmpty()) return false;
  document["fields"]["sourceEventId"]["stringValue"] = id;
  document["fields"].remove("createdAt");
#if ARDUINOJSON_VERSION_MAJOR >= 7
  JsonDocument commit;  // ArduinoJson 7 grows the document automatically.
#else
  DynamicJsonDocument commit(document.capacity() + 2048);
#endif
  JsonObject write = commit["writes"].createNestedObject();
  write["update"]["name"] = "projects/" + PROJECT_ID + "/databases/(default)/documents/" + collection + "/" + id;
  write["update"]["fields"].set(document["fields"]);
  write["currentDocument"]["exists"] = false;
  JsonObject created = write["updateTransforms"].createNestedObject();
  created["fieldPath"] = "createdAt"; created["setToServerValue"] = "REQUEST_TIME";
  JsonObject received = write["updateTransforms"].createNestedObject();
  received["fieldPath"] = "receivedAt"; received["setToServerValue"] = "REQUEST_TIME";
  String body; serializeJson(commit, body);
  WiFiClientSecure client; HTTPClient http;
  if (!beginFirebaseRequest(http, client, FS_BASE + ":commit")) return false;
  http.addHeader("Content-Type", "application/json");
  int code = http.POST(body); checkFirebaseAuthResponse(code); http.end();
  if (code >= 200 && code < 300) return true;
  if (code == 401 || code == 403 || code < 0) return false;
  DynamicJsonDocument existing(6144);
  if (!firestoreGet(collection + "/" + cloudEncode(id), existing)) return false;
  JsonObject saved = existing["fields"].as<JsonObject>();
  JsonObject expected = document["fields"].as<JsonObject>();
  return fsString(saved, "sourceEventId") == id &&
    fsString(saved, "patientUid") == fsString(expected, "patientUid") &&
    fsString(saved, "deviceId") == DEVICE_ID;
}

bool cloudWriteDispensingEvent(const LocalEvent& event) {
  DynamicJsonDocument document(6144);
  JsonObject fields = document.createNestedObject("fields");
  fields["patientUid"]["stringValue"] = event.patientUid;
  fields["patientId"]["stringValue"] = event.patientUid;
  fields["deviceId"]["stringValue"] = DEVICE_ID;
  fields["medicationName"]["stringValue"] = event.medicationName;
  fields["dosage"]["stringValue"] = event.dosage;
  fields["compartment"]["stringValue"] = "Compartment " + String(event.slot);
  fields["compCode"]["stringValue"] = "C" + String(event.slot);
  fields["slot"]["integerValue"] = String(event.slot);
  fields["quantity"]["integerValue"] = String(event.quantity);
  // Each monitored stroke can contribute at most one sensor confirmation.
  // The beam cannot count pieces that pass together.
  fields["sensorConfirmedCount"]["integerValue"] = String(event.quantity);
  if (strcmp(event.status, "unconfirmed") == 0) {
    fields["reason"]["stringValue"] = "Release unconfirmed. Check the tray and stock before resuming.";
  }
  fields["status"]["stringValue"] = event.status;
  String sourceType = event.triggerType;
  if (sourceType.endsWith("_sms")) sourceType.remove(sourceType.length() - 4);
  fields["type"]["stringValue"] = sourceType;
  fields["irVerified"]["booleanValue"] = event.irVerified;
  fields["executionMode"]["stringValue"] = !strncmp(event.triggerType, "rtc_", 4) ? "offline_rtc" : "online_or_local";
  fields["offlineSmsHandled"]["booleanValue"] = strstr(event.triggerType, "_sms") != nullptr;
  fields["localSmsHandled"]["booleanValue"] = strstr(event.triggerType, "_sms") != nullptr;
  fields["scheduleId"]["stringValue"] = event.scheduleId;
  fields["commandId"]["stringValue"] = event.commandId;
  const String captured = cloudTimestamp(event.capturedEpoch);
  fields["eventTimeKnown"]["booleanValue"] = !captured.isEmpty();
  fields["timestampUnavailable"]["booleanValue"] = captured.isEmpty();
  if (!captured.isEmpty()) fields["timestamp"]["timestampValue"] = captured;
  fields["createdAt"]["timestampValue"] = utcTimestamp();
  return cloudCreateEventDocument("dispensingLogs", event.id, document);
}

static bool scheduleQueryMalformed = false;
bool cloudRunQueryLegacy(const String& collection, const String& owner, DynamicJsonDocument& response,
                   const char* status, bool activeOnly, size_t deferredCapacity) {
  DynamicJsonDocument request(2048);
  JsonObject query = request.createNestedObject("structuredQuery");
  query["from"].createNestedObject()["collectionId"] = collection;
  JsonArray filters = query["where"]["compositeFilter"]["filters"].to<JsonArray>();
  query["where"]["compositeFilter"]["op"] = "AND";
  JsonObject ownerFilter = filters.createNestedObject()["fieldFilter"].to<JsonObject>();
  ownerFilter["field"]["fieldPath"] = "patientUid";
  ownerFilter["op"] = "EQUAL"; ownerFilter["value"]["stringValue"] = owner;
  if (status) {
    JsonObject filter = filters.createNestedObject()["fieldFilter"].to<JsonObject>();
    filter["field"]["fieldPath"] = "status"; filter["op"] = "EQUAL";
    filter["value"]["stringValue"] = status;
  }
  if (activeOnly) {
    JsonObject filter = filters.createNestedObject()["fieldFilter"].to<JsonObject>();
    filter["field"]["fieldPath"] = "isActive"; filter["op"] = "EQUAL";
    filter["value"]["booleanValue"] = true;
  }
  if (collection == "schedules") {
    JsonObject filter = filters.createNestedObject()["fieldFilter"].to<JsonObject>();
    filter["field"]["fieldPath"] = "deviceId"; filter["op"] = "EQUAL";
    filter["value"]["stringValue"] = DEVICE_ID;
  }
  if (collection == "schedules") {
    // Keep the bounded schedule response small. Document name/updateTime are
    // response metadata and remain available for the version guard.
    JsonArray selected = query["select"]["fields"].to<JsonArray>();
    for (const char* field : {"patientUid", "deviceId", "compCode", "compartment",
        "medicationName", "dosage", "frequency", "isActive", "scheduledTime"}) {
      selected.createNestedObject()["fieldPath"] = field;
    }
  }
  query["limit"] = collection == "schedules" ? 51 : 20;
  String body; serializeJson(request, body);
  WiFiClientSecure client; HTTPClient http;
  if (!beginFirebaseRequest(http, client, FS_BASE + ":runQuery")) return false;
  http.addHeader("Content-Type", "application/json");
  int code = http.POST(body); checkFirebaseAuthResponse(code);
  // The schedule caller defers its original full-sized pool until the TLS
  // handshake and HTTP response have completed. SMS keeps its old allocation.
  if (code == 200 && deferredCapacity) {
    response = DynamicJsonDocument(deferredCapacity);
#if ARDUINOJSON_VERSION_MAJOR < 7
    // Version 6 preallocates; version 7 allocates dynamically while parsing.
    if (response.capacity() < deferredCapacity) {
      piGatewayRecordParseFailure();
      http.end();
      return false;
    }
#endif
  }
  bool ok = code == 200 && !deserializeJson(response, http.getStream()) && !response.overflowed();
  if (code == 200 && !ok) piGatewayRecordParseFailure();
  http.end(); return ok;
}

bool cloudRunQuery(const String& collection, const String& owner, DynamicJsonDocument& response,
                   const char* status, bool activeOnly, size_t deferredCapacity) {
  if (collection != "schedules") return cloudRunQueryLegacy(collection, owner, response, status, activeOnly, deferredCapacity);
  scheduleQueryMalformed = false;
  String body;
  {
  DynamicJsonDocument request(2048);
  JsonObject query = request.createNestedObject("structuredQuery");
  query["from"].createNestedObject()["collectionId"] = collection;
  JsonArray filters = query["where"]["compositeFilter"]["filters"].to<JsonArray>();
  query["where"]["compositeFilter"]["op"] = "AND";
  JsonObject ownerFilter = filters.createNestedObject()["fieldFilter"].to<JsonObject>();
  ownerFilter["field"]["fieldPath"] = "patientUid";
  ownerFilter["op"] = "EQUAL"; ownerFilter["value"]["stringValue"] = owner;
  if (status) {
    JsonObject filter = filters.createNestedObject()["fieldFilter"].to<JsonObject>();
    filter["field"]["fieldPath"] = "status"; filter["op"] = "EQUAL";
    filter["value"]["stringValue"] = status;
  }
  if (activeOnly) {
    JsonObject filter = filters.createNestedObject()["fieldFilter"].to<JsonObject>();
    filter["field"]["fieldPath"] = "isActive"; filter["op"] = "EQUAL";
    filter["value"]["booleanValue"] = true;
  }
  if (collection == "schedules") {
    JsonObject filter = filters.createNestedObject()["fieldFilter"].to<JsonObject>();
    filter["field"]["fieldPath"] = "deviceId"; filter["op"] = "EQUAL";
    filter["value"]["stringValue"] = DEVICE_ID;
  }
  if (collection == "schedules") {
    // Keep the bounded schedule response small. Document name/updateTime are
    // response metadata and remain available for the version guard.
    JsonArray selected = query["select"]["fields"].to<JsonArray>();
    for (const char* field : {"patientUid", "deviceId", "compCode", "compartment",
        "medicationName", "dosage", "frequency", "isActive", "scheduledTime"}) {
      selected.createNestedObject()["fieldPath"] = field;
    }
  }
  query["limit"] = collection == "schedules" ? 51 : 20;
  const size_t wanted = measureJson(request);
  const size_t written = serializeJson(request, body);
  if (request.overflowed() || filters.size() != 3 || !wanted || written != wanted || body.length() != wanted) return false;
  } // Release the request pool before the TLS handshake.
  WiFiClientSecure client; HTTPClient http;
  if (!beginFirebaseRequest(http, client, FS_BASE + ":runQuery")) return false;
  http.addHeader("Content-Type", "application/json");
  http.collectAllHeaders(true);
  int code = http.POST(body); checkFirebaseAuthResponse(code);
  // The schedule caller defers its original full-sized pool until the TLS
  // handshake and HTTP response have completed. SMS keeps its old allocation.
  if (code == 200 && deferredCapacity) {
    response = DynamicJsonDocument(16384);
#if ARDUINOJSON_VERSION_MAJOR < 7
    if (response.capacity() < 16384) response = DynamicJsonDocument(12288);
#endif
#if ARDUINOJSON_VERSION_MAJOR < 7
    // Version 6 preallocates; version 7 allocates dynamically while parsing.
    if (response.capacity() < 12288) {
      scheduleQueryMalformed = true;
      piGatewayRecordParseFailure();
      http.end();
      return false;
    }
#endif
  }
  bool ok = code == 200 && readFixedJson(http, client, response);
  if (code == 200 && !ok) { scheduleQueryMalformed = true; piGatewayRecordParseFailure(); }
  http.end(); return ok;
}

bool cloudReadCaregiverContacts(const String& owner, ContactCacheUpdate& update) {
  if (owner.isEmpty() || !verifyHardwareAccess() || trustedPatientUid != owner) return false;
  update = {};
  cloudCopy(update.patientUid, sizeof(update.patientUid), owner);
  cloudCopy(update.deviceId, sizeof(update.deviceId), DEVICE_ID);
  update.syncedUtc = uint32_t(time(nullptr));
  update.enabled = true;
  DynamicJsonDocument patient(8192), access(4096);
  if (!firestoreGet("users/" + owner, patient) ||
      !firestoreGet("patientHardwareAccess/" + owner, access)) return false;
  JsonObject accessFields = access["fields"].as<JsonObject>();
  if (fsString(accessFields, "deviceId") != DEVICE_ID) return false;
  JsonVariant enabled = patient["fields"]["preferences"]["mapValue"]["fields"]["smsToCaregiver"]["booleanValue"];
  if (enabled.is<bool>()) update.enabled = enabled.as<bool>();
  JsonArray caregivers = accessFields["caregiverUids"]["arrayValue"]["values"].as<JsonArray>();
  for (JsonObject entry : caregivers) {
    const String uid = entry["stringValue"] | "";
    if (uid.isEmpty() || uid == owner || uid.indexOf('/') >= 0 || update.count >= OFFLINE_CONTACT_LIMIT) continue;
    DynamicJsonDocument caregiver(8192);
    if (!firestoreGet("users/" + uid, caregiver)) return false;
    JsonObject fields = caregiver["fields"].as<JsonObject>();
    if (fsString(fields, "role") != "caregiver") continue;
    String phone = fsString(fields, "phone");
    if (phone.isEmpty()) phone = fsString(fields, "phoneNumber");
    if (!validOfflinePhone(phone.c_str())) continue;
    bool duplicate = false;
    for (int i = 0; i < update.count; i++) duplicate |= phone == update.phones[i];
    if (!duplicate) cloudCopy(update.phones[update.count++], 32, phone);
  }
  return verifyHardwareAccess() && trustedPatientUid == owner;
}

bool cloudWriteSosEvent(const LocalEvent& event) {
  DynamicJsonDocument request(2048);
  JsonObject fields = request.createNestedObject("fields");
  fields["patientUid"]["stringValue"] = event.patientUid;
  fields["patientId"]["stringValue"] = event.patientUid;
  fields["deviceId"]["stringValue"] = DEVICE_ID;
  fields["initiatedBy"]["stringValue"] = "hardware";
  fields["status"]["stringValue"] = "requested";
  const bool handledOffline = strstr(event.triggerType, "_sms") != nullptr;
  fields["offlineSmsHandled"]["booleanValue"] = handledOffline;
  fields["localSmsHandled"]["booleanValue"] = handledOffline;
  String captured = cloudTimestamp(event.capturedEpoch);
  fields["eventTimeKnown"]["booleanValue"] = !captured.isEmpty();
  fields["timestampUnavailable"]["booleanValue"] = captured.isEmpty();
  if (!captured.isEmpty()) fields["requestedAt"]["timestampValue"] = captured;
  fields["createdAt"]["timestampValue"] = utcTimestamp();
  if (!cloudCreateEventDocument("emergencyRequests", "sos_" + String(event.id), request)) return false;
  if (handledOffline) return true; // Cellular submission is durable; never replay it through Firebase.
  ContactCacheUpdate contacts = {};
  if (!cloudReadCaregiverContacts(String(event.patientUid), contacts)) return false;
  if (!contacts.enabled) return true;
  for (int i = 0; i < contacts.count; i++) {
    DynamicJsonDocument sms(3072);
    JsonObject message = sms.createNestedObject("fields");
    message["patientUid"]["stringValue"] = event.patientUid;
    message["deviceId"]["stringValue"] = DEVICE_ID;
    message["to"]["stringValue"] = contacts.phones[i];
    message["message"]["stringValue"] = "EMERGENCY SOS: Patient pressed SOS on SmartDose " + DEVICE_ID +
        " at " + (captured.isEmpty() ? String("unknown event time") : captured) + ". Please check the patient.";
    message["status"]["stringValue"] = "pending";
    message["triggeredBy"]["stringValue"] = "hardware_sos";
    message["createdAt"]["timestampValue"] = utcTimestamp();
    if (!cloudCreateEventDocument("sms_queue", "sos_" + String(event.id) + "_" + String(i), sms)) return false;
    vTaskDelay(1);
  }
  return true;
}

void cloudDeliverAck() {
  if (!cloudAckPending || xQueueSend(cloudAckQueue, &cloudPendingAck, 0) != pdTRUE) return;
  if (cloudPendingAck.eventId[0]) {
    strlcpy(cloudLastCompletedEvent, cloudPendingAck.eventId, sizeof(cloudLastCompletedEvent));
    cloudHasLocalEvent = false;
  }
  cloudAckPending = false;
}

void cloudProcessLocalEvent() {
  cloudDeliverAck();
  if (cloudAckPending) return;
  if (!cloudHasLocalEvent) {
    LocalEvent head = {};
    if (xQueueReceive(localEventQueue, &head, 0) != pdTRUE || !head.id[0] ||
        strcmp(head.id, cloudLastCompletedEvent) == 0) return;
    cloudLocalEvent = head;
    cloudHasLocalEvent = true;
    cloudLastEventTry = 0;
  }
  if (cloudLastEventTry && millis() - cloudLastEventTry < 3000) return;
  cloudLastEventTry = millis();
  if (!verifyHardwareAccess()) return;
  bool discarded = !cloudLocalEvent.patientUid[0] || trustedPatientUid != cloudLocalEvent.patientUid;
  bool uploaded = discarded;
  if (!discarded) {
    if (cloudLocalEvent.kind == EV_SOS) uploaded = cloudWriteSosEvent(cloudLocalEvent);
    else {
      if (cloudLocalEvent.slot < 1 || cloudLocalEvent.slot > 10) return;
      LocalSnapshot latest = {};
      if (!cloudSnapshot(latest)) return;
      bool newerStock = latest.stockRevision[cloudLocalEvent.slot] != cloudLocalEvent.stockRevision;
      uploaded = newerStock || cloudWriteStock(cloudLocalEvent.patientUid, cloudLocalEvent.slot,
          cloudLocalEvent.stock, cloudLocalEvent.stockRevision);
      if (uploaded && cloudLocalEvent.kind == EV_DISPENSE) uploaded = cloudWriteDispensingEvent(cloudLocalEvent);
      if (uploaded && cloudLocalEvent.scheduleId[0] && cloudLocalEvent.capturedEpoch >= 1700000000LL) {
        DateTime local((uint32_t)(cloudLocalEvent.capturedEpoch + LOCAL_OFFSET_SECONDS));
        const String day = String(local.year()) + "-" + String(local.month()) + "-" + String(local.day());
        uploaded = rtdbPut("/hardware/" + DEVICE_ID + "/dispatched/" + day + "/" +
            cloudEncode(String(cloudLocalEvent.scheduleId)), "true");
      }
    }
  }
  if (!uploaded) return;
  cloudPendingAck = {};
  strlcpy(cloudPendingAck.eventId, cloudLocalEvent.id, sizeof(cloudPendingAck.eventId));
  cloudPendingAck.slot = cloudLocalEvent.slot;
  cloudPendingAck.stockRevision = cloudLocalEvent.stockRevision;
  cloudPendingAck.discardedOwner = discarded;
  cloudAckPending = true;
  cloudDeliverAck();
}

void cloudFlushDirtyStock() {
  if (cloudHasLocalEvent || cloudAckPending || millis() - cloudLastDirtyTry < 3000) return;
  LocalSnapshot snapshot = {};
  if (!cloudSnapshot(snapshot) || snapshot.busy || snapshot.pendingEvents || !snapshot.patientUid[0] || !snapshot.dirtyMask) return;
  cloudLastDirtyTry = millis();
  if (!verifyHardwareAccess() || trustedPatientUid != snapshot.patientUid) return;
  for (int slot = 1; slot <= 10; slot++) {
    if (!(snapshot.dirtyMask & (1U << slot))) continue;
    if (!cloudWriteStock(snapshot.patientUid, slot, snapshot.stock[slot], snapshot.stockRevision[slot])) return;
    cloudPendingAck = {};
    cloudPendingAck.slot = slot;
    cloudPendingAck.stockRevision = snapshot.stockRevision[slot];
    cloudAckPending = true;
    cloudDeliverAck();
    return;
  }
}

bool pushHeartbeat() {
  if (!ensureFirebaseAuth()) return false;
  LocalSnapshot snapshot = {};
  if (!cloudSnapshot(snapshot)) return false;
  DynamicJsonDocument document(4096);
  JsonObject write = document["writes"].createNestedObject();
  write["update"]["name"] = "projects/" + PROJECT_ID + "/databases/(default)/documents/devices/" + DEVICE_ID;
  JsonObject fields = write["update"]["fields"].to<JsonObject>();
  fields["isOnline"]["booleanValue"] = true;
  fields["status"]["stringValue"] = snapshot.busy ? "dispensing" : "online";
  fields["ipAddress"]["stringValue"] = WiFi.localIP().toString();
  fields["wifiSSID"]["stringValue"] = WiFi.SSID();
  fields["wifiRSSI"]["integerValue"] = String(WiFi.RSSI());
  fields["uptimeSec"]["integerValue"] = String(millis() / 1000);
  fields["firmwareVersion"]["stringValue"] = FIRMWARE_VERSION;
  fields["carouselHomed"]["booleanValue"] = snapshot.homed;
  fields["autoDispensePaused"]["booleanValue"] = snapshot.automaticPaused;
  fields["offlineScheduleReady"]["booleanValue"] = snapshot.offlineScheduleReady;
  fields["offlineScheduleCount"]["integerValue"] = String(snapshot.offlineScheduleCount);
  fields["offlineScheduleSyncedUtc"]["integerValue"] = String(snapshot.offlineScheduleSyncedUtc);
  fields["offlineSmsOutcome"]["stringValue"] = snapshot.offlineSmsOutcome;
  fields["smsContactsReady"]["booleanValue"] = snapshot.smsContactsReady;
  fields["smsContactCount"]["integerValue"] = String(snapshot.smsContactCount);
  fields["smsAlertsEnabled"]["booleanValue"] = snapshot.smsAlertsEnabled;
  JsonArray mask = write["updateMask"]["fieldPaths"].to<JsonArray>();
  for (JsonPair item : fields) mask.add(item.key().c_str());
  JsonObject timestamp = write["updateTransforms"].createNestedObject();
  timestamp["fieldPath"] = "lastHeartbeat"; timestamp["setToServerValue"] = "REQUEST_TIME";
  String body; serializeJson(document, body);
  return firestorePost(":commit", body);
}

bool claimHardwareCommand(const String& path, JsonDocument& command) {
  if (!verifyHardwareAccess()) return false;
  WiFiClientSecure client; HTTPClient http;
  if (!beginFirebaseRequest(http, client, rtdbUrl(path))) return false;
  http.collectAllHeaders(true); http.addHeader("X-Firebase-ETag", "true");
  int code = http.GET(); checkFirebaseAuthResponse(code);
  String etag = http.header("ETag");
  bool parsed = code == 200 && readFixedJson(http, client, command, nullptr, true);
  if (code == 200 && !parsed) piGatewayRecordParseFailure();
  http.end();
  if (!parsed || etag.isEmpty() || command["status"] != "pending") return false;
  command["status"] = "processing"; command["receivedAt"][".sv"] = "timestamp";
  String body; serializeJson(command, body);
  if (!beginFirebaseRequest(http, client, rtdbUrl(path))) return false;
  http.addHeader("Content-Type", "application/json"); http.addHeader("if-match", etag);
  code = http.PUT(body); checkFirebaseAuthResponse(code); http.end();
  if (code == 200) {
    cloudRemoteHold = true;
    cloudPublishStatus();
  }
  return code == 200;
}

bool finishHardwareCommand(const String& path, const String& status, const String& error) {
  DynamicJsonDocument document(768);
  document["status"] = status;
  if (!error.isEmpty()) document["error"] = error;
  document["completedAt"][".sv"] = "timestamp";
  String body; serializeJson(document, body);
  WiFiClientSecure client; HTTPClient http;
  if (!beginFirebaseRequest(http, client, rtdbUrl(path))) return false;
  http.addHeader("Content-Type", "application/json");
  int code = http.PATCH(body); checkFirebaseAuthResponse(code); http.end();
  return code >= 200 && code < 300;
}

void cloudSetFailedResult(const HardwareRequest& request, const String& error) {
  cloudRequest = request; cloudRequestInFlight = true;
  cloudResult = {};
  cloudResult.kind = request.kind;
  strlcpy(cloudResult.commandId, request.commandId, sizeof(cloudResult.commandId));
  strlcpy(cloudResult.patientUid, request.patientUid, sizeof(cloudResult.patientUid));
  cloudCopy(cloudResult.error, sizeof(cloudResult.error), error);
  cloudHasResult = true; cloudLastResultTry = 0;
}

void cloudProcessResult(unsigned long& lastHeartbeatMs) {
  static bool cloudResumeHeartbeatSynced = false;
  static uint8_t cloudResumeHeartbeatTries = 0;
  if (!cloudRequestInFlight) return;
  if (!cloudHasResult && xQueueReceive(hardwareResultQueue, &cloudResult, 0) == pdTRUE) {
    if (strcmp(cloudResult.commandId, cloudRequest.commandId) || cloudResult.kind != cloudRequest.kind ||
        strcmp(cloudResult.patientUid, cloudRequest.patientUid) ||
        strcmp(cloudResult.scheduleId, cloudRequest.scheduleId)) {
      Serial.println("[Cloud] Ignoring unmatched hardware result.");
      return;
    }
    cloudHasResult = true;
    cloudLastResultTry = 0;
    cloudResumeHeartbeatSynced = false;
    cloudResumeHeartbeatTries = 0;
  }
  if (!cloudHasResult || (cloudLastResultTry && millis() - cloudLastResultTry < 2500)) return;
  cloudLastResultTry = millis();
  if (cloudRequest.kind == HW_RESUME_SCHEDULES && cloudResult.ok && !cloudResumeHeartbeatSynced) {
    cloudResumeHeartbeatTries++;
    cloudResumeHeartbeatSynced = pushHeartbeat();
    lastHeartbeatMs = cloudResumeHeartbeatSynced ? millis() : 0;
    if (!cloudResumeHeartbeatSynced && cloudResumeHeartbeatTries < 2) return;
  }
  bool acknowledged = !cloudRequest.commandId[0] || finishHardwareCommand(
    "/hardware/" + DEVICE_ID + "/commands/" + cloudRequest.commandId,
    cloudResult.ok ? "completed" : "failed", cloudResult.error);
  if (!acknowledged) return; // Retry the result only, never repeat an action.
  if (cloudRequest.kind == HW_RESTART && cloudResult.ok) {
    // The main task may be finishing a local move before it can reset. Keep
    // cloud/SMS work stopped after ACK so no new job enters that window.
    cloudRestartAwaitingHardware = true;
    bool ready = true;
    xQueueOverwrite(restartReadyQueue, &ready);
  }
  cloudHasResult = false;
  cloudRequestInFlight = false;
  cloudRemoteHold = false;
  cloudRequest = {};
  cloudResumeHeartbeatSynced = false;
  cloudResumeHeartbeatTries = 0;
}

bool cloudQueueHasUnfinishedCommand() {
  DynamicJsonDocument processing(4096);
  if (!rtdbGet("/hardware/" + DEVICE_ID + "/commands?orderBy=%22status%22&equalTo=%22processing%22&limitToFirst=1", processing)) {
    return true; // Keep the last known physical hold; network loss alone is not an unfinished action.
  }
  cloudRemoteHold = !processing.isNull() && (!processing.is<JsonObject>() || processing.size() != 0);
  return cloudRemoteHold;
}

// Read pending IDs only. Allocate the parse pool after the TLS handshake and
// discard the document before the owner check, claim, or configuration read.
bool readPendingCommandIds(const String& base, String (&ids)[10], size_t& count) {
  count = 0;
  if (WiFi.status() != WL_CONNECTED) return false;
  WiFiClientSecure client; HTTPClient http;
  if (!beginFirebaseRequest(http, client, rtdbUrl(base + "?orderBy=%22status%22&equalTo=%22pending%22&limitToFirst=10"))) return false;
  http.collectAllHeaders(true);
  int code = http.GET();
  checkFirebaseAuthResponse(code);
  bool ok = false;
  if (code == 200) {
    DynamicJsonDocument pending(8192);
#if ARDUINOJSON_VERSION_MAJOR < 7
    if (pending.capacity() < 8192) { http.end(); return false; }
#endif
    ok = readFixedJson(http, client, pending);
    if (!ok) piGatewayRecordParseFailure();
    if (ok && !pending.isNull()) {
      if (!pending.is<JsonObject>() || pending.size() > 10) ok = false;
      else for (JsonPair item : pending.as<JsonObject>()) {
        String id = item.key().c_str();
        if (!id.length() || id.length() >= sizeof(cloudRequest.commandId)) continue;
        ids[count++] = id;
      }
    }
  }
  http.end();
  return ok;
}

void checkHardwareCommands() {
  LocalSnapshot snapshot = {};
  if (cloudRequestInFlight || !cloudSnapshot(snapshot) || snapshot.busy) return;
  String base = "/hardware/" + DEVICE_ID + "/commands";
  String ids[10]; size_t count = 0;
  if (!readPendingCommandIds(base, ids, count) || !count || !verifyHardwareAccess()) return;
  if (cloudQueueHasUnfinishedCommand()) return; // Never start another action after an unknown prior outcome.
  const String owner = trustedPatientUid;
  for (size_t i = 0; i < count; ++i) {
    String id = ids[i];
    HardwareRequest request = {};
    String error;
    double requested = 0;
    {
    DynamicJsonDocument command(2048);
    // A failed CAS may have committed despite a lost response. Stop this scan.
    if (!claimHardwareCommand(base + "/" + id, command)) return;
    cloudCopy(request.commandId, sizeof(request.commandId), id);
    cloudCopy(request.patientUid, sizeof(request.patientUid), command["patientUid"].as<String>());
    String type = command["type"] | "";
    requested = command["requestedAt"] | 0.0;
    double age = double(time(nullptr)) * 1000.0 - requested;
    if (command["id"].as<String>() != id || requested <= 0 || age > 120000 || age < -10000)
      error = "Invalid or expired command; no action performed.";
    else if (owner != request.patientUid) error = "Device ownership changed; no action performed.";
    if (type == "dispense" || type == "emergency") {
      // Selected emergency requests use the deployed dispense schema and a
      // namespaced command ID, retaining emergency audit semantics.
      const bool selectedEmergency = type == "dispense" && id.startsWith("emergency_");
      request.kind = (type == "emergency" || selectedEmergency) ? HW_EMERGENCY : HW_DISPENSE;
      request.slot = command["slot"].as<int>();
      request.quantity = command["quantity"].as<int>();
      if (request.slot < 1 || request.slot > 10 || request.quantity < 1 || request.quantity > 5 ||
          !command["slot"].is<int>() || !command["quantity"].is<int>() ||
          (request.kind == HW_EMERGENCY && request.quantity != 1)) error = "Invalid slot or quantity.";
    } else if (type == "sync") request.kind = HW_SYNC;
    else if (type == "resume_schedules") request.kind = HW_RESUME_SCHEDULES;
    else if (type == "restart") {
      request.kind = HW_RESTART;
      if (cloudSmsInFlight) error = "An SMS is still being finalized; retry restart after its status is confirmed.";
    }
    else error = "Unsupported command type.";
    } // Release claimed JSON before fetching configuration.
    if (error.isEmpty() && request.kind != HW_RESUME_SCHEDULES && !downloadCloudConfig(request.configRevision)) error = "Could not load current device configuration; no action performed.";
    if (error.isEmpty() && (!verifyHardwareAccess() || trustedPatientUid != owner)) error = "Device ownership changed; no action performed.";
    if (error.isEmpty() && double(time(nullptr)) * 1000.0 - requested > 120000.0)
      error = "The command expired while loading configuration; no action performed.";
    if (!error.isEmpty()) { cloudSetFailedResult(request, error); return; }
    request.queuedAt = millis();
    if (xQueueSend(hardwareRequestQueue, &request, 0) != pdTRUE) {
      cloudSetFailedResult(request, "The dispenser is busy; no action performed."); return;
    }
    cloudRequest = request;
    cloudRequestInFlight = true;
    cloudHasResult = false;
    return;
  }
}

int parseScheduleSlot(const char* value) {
  if (!value) return 0;
  if (strncmp(value, "Compartment ", 12) == 0) value += 12;
  else if (value[0] == 'C') value++;
  if (!value[0]) return 0;
  unsigned int slot = 0;
  for (size_t i = 0; value[i]; i++) {
    if (value[i] < '0' || value[i] > '9') return 0;
    slot = slot * 10U + unsigned(value[i] - '0');
    if (slot > 10U) return 0;
  }
  return slot >= 1U && slot <= 10U ? int(slot) : 0;
}

bool captureScheduleSnapshot(ScheduleSnapshot& output, bool exists, bool active,
    int slot, const char* id, const char* owner, const char* device,
    const char* medication, const char* dosage, const char* frequency,
    const char* scheduledTime, const char* updateTime) {
  output = {};
  if (!exists || slot < 1 || slot > 10 || !id || !owner || !device ||
      !medication || !dosage || !frequency || !scheduledTime || !updateTime ||
      !id[0] || !owner[0] || !device[0] || !medication[0] || !dosage[0] ||
      !frequency[0] || strlen(scheduledTime) < 19 || strlen(updateTime) < 19 ||
      strlen(id) >= sizeof(output.id) || strlen(owner) >= sizeof(output.patientUid) ||
      strlen(device) >= sizeof(output.deviceId) ||
      strlen(medication) >= sizeof(output.medicationName) || strlen(dosage) >= sizeof(output.dosage) ||
      strlen(frequency) >= sizeof(output.frequency) ||
      strlen(scheduledTime) >= sizeof(output.scheduledTime) || strlen(updateTime) >= sizeof(output.updateTime)) return false;
  for (size_t i = 0; id[i]; i++) if (id[i] == '/') return false;
  output.exists = true;
  output.active = active;
  output.slot = slot;
  strlcpy(output.id, id, sizeof(output.id));
  strlcpy(output.patientUid, owner, sizeof(output.patientUid));
  strlcpy(output.deviceId, device, sizeof(output.deviceId));
  strlcpy(output.medicationName, medication, sizeof(output.medicationName));
  strlcpy(output.dosage, dosage, sizeof(output.dosage));
  strlcpy(output.frequency, frequency, sizeof(output.frequency));
  strlcpy(output.scheduledTime, scheduledTime, sizeof(output.scheduledTime));
  strlcpy(output.updateTime, updateTime, sizeof(output.updateTime));
  return true;
}

bool readCloudSchedule(JsonObject document, ScheduleSnapshot& output) {
  output = {};
  const String prefix = "projects/" + PROJECT_ID + "/databases/(default)/documents/schedules/";
  String name = document["name"] | "";
  if (!name.startsWith(prefix)) return false;
  String id = name.substring(prefix.length());
  JsonObject fields = document["fields"].as<JsonObject>();
  const char* compartment = fields["compCode"]["stringValue"] | "";
  if (!compartment[0]) compartment = fields["compartment"]["stringValue"] | "";
  bool active = fields["isActive"]["booleanValue"].is<bool>() &&
    fields["isActive"]["booleanValue"].as<bool>();
  return captureScheduleSnapshot(output, true, active, parseScheduleSlot(compartment),
    id.c_str(), fields["patientUid"]["stringValue"] | "", fields["deviceId"]["stringValue"] | "",
    fields["medicationName"]["stringValue"] | "", fields["dosage"]["stringValue"] | "",
    fields["frequency"]["stringValue"] | "", fields["scheduledTime"]["timestampValue"] | "",
    document["updateTime"] | "");
}

bool scheduleMatchesConfiguration(const ScheduleSnapshot& schedule,
    const char* owner, const char* device, const CloudConfigUpdate& config) {
  if (!schedule.exists || !schedule.active || schedule.slot < 1 || schedule.slot > 10 ||
      !owner || !owner[0] || !device || !device[0] ||
      strcmp(schedule.patientUid, owner) || strcmp(schedule.deviceId, device) ||
      strcmp(config.patientUid, owner) || !config.configured[schedule.slot]) return false;
  return schedule.medicationName[0] && schedule.dosage[0] &&
    strcmp(schedule.medicationName, config.names[schedule.slot]) == 0 &&
    strcmp(schedule.dosage, config.dosages[schedule.slot]) == 0;
}

bool sameScheduleVersion(const ScheduleSnapshot& original, const ScheduleSnapshot& current) {
  return original.exists && original.active && current.exists && current.active &&
    original.updateTime[0] && strcmp(original.updateTime, current.updateTime) == 0 &&
    original.slot == current.slot && strcmp(original.id, current.id) == 0 &&
    strcmp(original.patientUid, current.patientUid) == 0 && strcmp(original.deviceId, current.deviceId) == 0 &&
    strcmp(original.medicationName, current.medicationName) == 0 && strcmp(original.dosage, current.dosage) == 0 &&
    strcmp(original.frequency, current.frequency) == 0 && strcmp(original.scheduledTime, current.scheduledTime) == 0;
}

bool scheduleWindowOpen(uint32_t dueDay, uint32_t currentDay, int dueMinute, int currentMinute) {
  if (dueDay != currentDay || dueMinute < 0 || dueMinute >= 1440 ||
      currentMinute < 0 || currentMinute >= 1440) return false;
  int age = currentMinute - dueMinute;
  return age >= 0 && age <= 4;
}

// Worker owns this reusable transfer; NVS remains owned by the main task.
static ScheduleCacheUpdate scheduleCacheTransfer = {};
void invalidateOfflineScheduleCache() {
  // The online-only candidate never executes a cached schedule. Do not clear
  // saved cache or claims merely because a remote query was malformed.
}
void queueOfflineScheduleCache(JsonDocument& documents, const String& owner) {
  ScheduleCacheUpdate& update = scheduleCacheTransfer;
  update = {};
  update.complete = true;
  update.syncedUtc = uint32_t(time(nullptr));
  cloudCopy(update.patientUid, sizeof(update.patientUid), owner);
  cloudCopy(update.deviceId, sizeof(update.deviceId), DEVICE_ID);
  DateTime now(update.syncedUtc + LOCAL_OFFSET_SECONDS);
  const String day = String(now.year()) + "-" + String(now.month()) + "-" + String(now.day());
  const uint32_t localDay = (uint64_t(update.syncedUtc) + LOCAL_OFFSET_SECONDS) / 86400ULL;
  DynamicJsonDocument dispatched(12288);
  if (!rtdbGet("/hardware/" + DEVICE_ID + "/dispatched/" + day, dispatched) || !stream_retry_v3::validDispatchedDay(dispatched)) {
    update.complete = false;
    if (scheduleCacheQueue) xQueueOverwrite(scheduleCacheQueue, &update);
    return;
  }
  int found = 0;
  for (JsonObject entry : documents.as<JsonArray>()) {
    if (!entry.containsKey("document")) continue;
    if (++found > OFFLINE_SCHEDULE_LIMIT) { update.complete = false; break; }
    ScheduleSnapshot schedule = {};
    if (!readCloudSchedule(entry["document"].as<JsonObject>(), schedule) || !schedule.active ||
        strcmp(schedule.patientUid, owner.c_str()) || strcmp(schedule.deviceId, DEVICE_ID.c_str())) {
      update.complete = false; break;
    }
    String frequency = schedule.frequency; frequency.toLowerCase();
    const uint8_t kind = frequency == "daily" ? 1 : frequency == "weekly" ? 2 : frequency == "once" ? 3 : 0;
    if (!kind) continue;
    DateTime start(schedule.scheduledTime);
    if (!start.isValid() || start.unixtime() < 1700000000UL) { update.complete = false; break; }
    CachedSchedule& row = update.rows[update.count++];
    row.slot = schedule.slot; row.frequency = kind; row.startUtc = start.unixtime();
    row.dispatchedDay = dispatched[schedule.id].is<bool>() && dispatched[schedule.id].as<bool>() ? localDay : 0;
    row.medicationHash = workflowMedicationHash(schedule.medicationName, schedule.dosage);
    strlcpy(row.id, schedule.id, sizeof(row.id));
  }
  if (scheduleCacheQueue) xQueueOverwrite(scheduleCacheQueue, &update);
}

void checkAndExecuteDueSchedules() {
  LocalSnapshot snapshot = {};
  if (cloudRequestInFlight || !cloudSnapshot(snapshot) || snapshot.busy || snapshot.pendingEvents ||
      snapshot.automaticPaused || time(nullptr) < 1700000000 || !verifyHardwareAccess()) return;
  if (cloudQueueHasUnfinishedCommand()) return;
  const String owner = trustedPatientUid;
  DynamicJsonDocument schedules(0);
  if (!cloudRunQuery("schedules", owner, schedules, nullptr, true, 49152)) return;
  if (!stream_retry_v3::validScheduleQuery(schedules, [&](JsonObject document) {
        ScheduleSnapshot candidate = {};
        return readCloudSchedule(document, candidate) && candidate.active &&
            !strcmp(candidate.patientUid, owner.c_str()) && !strcmp(candidate.deviceId, DEVICE_ID.c_str());
      })) return;
  // No JsonArray/JsonObject references exist yet. Return unused capacity before
  // offline-cache networking and before the later configuration connections.
  schedules.shrinkToFit();
  // No RTC cache is used for automatic doses in online-only mode.
  DateTime now((uint32_t)(time(nullptr) + LOCAL_OFFSET_SECONDS));
  uint32_t today = DateTime(now.year(), now.month(), now.day()).unixtime();
  for (JsonObject entry : schedules.as<JsonArray>()) {
    if (!entry.containsKey("document")) continue;
    ScheduleSnapshot scheduled = {};
    if (!readCloudSchedule(entry["document"].as<JsonObject>(), scheduled) || !scheduled.active ||
        strcmp(scheduled.patientUid, owner.c_str()) || strcmp(scheduled.deviceId, DEVICE_ID.c_str())) continue;
    DateTime utc(scheduled.scheduledTime);
    if (!utc.isValid()) continue;
    DateTime start(utc.unixtime() + LOCAL_OFFSET_SECONDS);
    uint32_t startDay = DateTime(start.year(), start.month(), start.day()).unixtime();
    if (today < startDay) continue;
    String frequency = scheduled.frequency; frequency.toLowerCase();
    if (frequency != "daily" && frequency != "weekly" && frequency != "once") continue;
    if (frequency == "weekly" && now.dayOfTheWeek() != start.dayOfTheWeek()) continue;
    if (frequency == "once" && today != startDay) continue;
    const int dueMinute = int(start.hour()) * 60 + start.minute();
    if (!scheduleWindowOpen(today, today, dueMinute, int(now.hour()) * 60 + now.minute())) continue;
    String id = scheduled.id;
    String day = String(now.year()) + "-" + String(now.month()) + "-" + String(now.day());
    String dedupPath = "/hardware/" + DEVICE_ID + "/dispatched/" + day + "/" + cloudEncode(id);
    // Co-due follow-up scans revisit earlier rows. Skip completed rows before
    // downloading their configuration again; the final check below remains.
    DynamicJsonDocument alreadyDispatched(128);
    if (!rtdbGet(dedupPath, alreadyDispatched) || !stream_retry_v3::validDispatchMarker(alreadyDispatched)) return;
    if (alreadyDispatched.is<bool>() && alreadyDispatched.as<bool>()) continue;
    HardwareRequest request = {};
    request.kind = HW_SCHEDULE; request.slot = scheduled.slot; request.quantity = 1;
    request.scheduledDay = today; request.scheduledMinute = dueMinute;
    cloudCopy(request.patientUid, sizeof(request.patientUid), owner);
    cloudCopy(request.scheduleId, sizeof(request.scheduleId), id);
    CloudConfigUpdate config = {};
    if (!downloadCloudConfigChecked(request.configRevision, &config)) return;
    if (!scheduleMatchesConfiguration(scheduled, owner.c_str(), DEVICE_ID.c_str(), config)) continue;
    // Re-read after the potentially slow configuration fetch. A cancelled or
    // edited schedule must not run from the earlier query snapshot.
    DynamicJsonDocument currentDocument(6144);
    ScheduleSnapshot current = {};
    if (!firestoreGet("schedules/" + cloudEncode(id), currentDocument) ||
        !readCloudSchedule(currentDocument.as<JsonObject>(), current) ||
        !sameScheduleVersion(scheduled, current) ||
        !scheduleMatchesConfiguration(current, owner.c_str(), DEVICE_ID.c_str(), config)) continue;
    if (!verifyHardwareAccess() || trustedPatientUid != owner) return;
    DateTime readyTime((uint32_t)(time(nullptr) + LOCAL_OFFSET_SECONDS));
    uint32_t readyDay = DateTime(readyTime.year(), readyTime.month(), readyTime.day()).unixtime();
    if (!scheduleWindowOpen(today, readyDay, dueMinute, int(readyTime.hour()) * 60 + readyTime.minute())) return;
    DynamicJsonDocument prior(128);
    if (!rtdbGet(dedupPath, prior) || !stream_retry_v3::validDispatchMarker(prior)) return;
    if (prior.is<bool>() && prior.as<bool>()) continue;
    if (!rtdbPutScheduleMarker(dedupPath, request.scheduleGatewayConfirmedAt)) return;
    request.scheduleGatewayConfirmed = true;
    DateTime queueTime((uint32_t)(time(nullptr) + LOCAL_OFFSET_SECONDS));
    uint32_t queueDay = DateTime(queueTime.year(), queueTime.month(), queueTime.day()).unixtime();
    if (!scheduleWindowOpen(today, queueDay, dueMinute, int(queueTime.hour()) * 60 + queueTime.minute())) return;
    request.queuedAt = millis();
    if (xQueueSend(hardwareRequestQueue, &request, 0) != pdTRUE) return;
    cloudRequest = request;
    cloudRequestInFlight = true;
    cloudHasResult = false;
    return;
  }
}

enum SmsResponseMode : uint8_t { SMS_RESPONSE_OK, SMS_RESPONSE_PROMPT, SMS_RESPONSE_SUBMIT };
enum SmsResponseEvent : uint8_t { SMS_RESPONSE_WAIT, SMS_RESPONSE_ACCEPTED, SMS_RESPONSE_REJECTED };
struct SmsResponseState {
  char line[96];
  uint8_t used;
  bool overflow;
  bool referenceSeen;
};

bool smsMessageReference(const char* line) {
  const char* prefix = "+CMGS:";
  for (size_t i = 0; prefix[i]; i++) if (line[i] != prefix[i]) return false;
  const char* value = line + 6;
  while (*value == ' ' || *value == '\t') value++;
  bool digits = false;
  unsigned int reference = 0;
  while (*value >= '0' && *value <= '9') {
    digits = true;
    reference = reference * 10U + unsigned(*value++ - '0');
    if (reference > 255U) return false;
  }
  while (*value == ' ' || *value == '\t') value++;
  // A service-centre timestamp may follow the reference when +CSMS=1.
  return digits && (!*value || *value == ',');
}

SmsResponseEvent parseSmsResponse(SmsResponseState& state, unsigned char byte,
                                  SmsResponseMode mode) {
  if (mode == SMS_RESPONSE_PROMPT && byte == '>' && !state.overflow) {
    bool whitespace = true;
    for (uint8_t i = 0; i < state.used; i++)
      if (state.line[i] != ' ' && state.line[i] != '\t') whitespace = false;
    if (whitespace) return SMS_RESPONSE_ACCEPTED;
  }
  if (byte != '\r' && byte != '\n') {
    if (byte >= 32 || byte == '\t') {
      if (state.used + 1 < sizeof(state.line)) state.line[state.used++] = char(byte);
      else state.overflow = true;
    }
    return SMS_RESPONSE_WAIT;
  }
  state.line[state.used] = '\0';
  SmsResponseEvent result = SMS_RESPONSE_WAIT;
  if (!state.overflow) {
    char* line = state.line;
    while (*line == ' ' || *line == '\t') line++;
    size_t length = strlen(line);
    while (length && (line[length - 1] == ' ' || line[length - 1] == '\t')) line[--length] = '\0';
    if (!strcmp(line, "ERROR") || !strncmp(line, "+CMS ERROR:", 11) ||
        !strncmp(line, "+CME ERROR:", 11)) result = SMS_RESPONSE_REJECTED;
    else if (mode == SMS_RESPONSE_OK && !strcmp(line, "OK")) result = SMS_RESPONSE_ACCEPTED;
    else if (mode == SMS_RESPONSE_SUBMIT) {
      if (smsMessageReference(line)) state.referenceSeen = true;
      else if (state.referenceSeen && !strcmp(line, "OK")) result = SMS_RESPONSE_ACCEPTED;
    }
  }
  state.used = 0;
  state.overflow = false;
  return result;
}

bool drainSmsInput() {
  const uint32_t started = millis();
  uint32_t lastByte = started;
  while (uint32_t(millis() - started) < 250) {
    for (int count = 0; count < 256 && sim.available(); count++) {
      sim.read();
      lastByte = millis();
    }
    if (uint32_t(millis() - lastByte) >= 30) return true;
    vTaskDelay(1);
  }
  return false;
}

SmsResponseEvent waitSmsResponse(SmsResponseMode mode, uint32_t timeoutMs) {
  SmsResponseState state = {};
  const uint32_t started = millis();
  while (uint32_t(millis() - started) < timeoutMs) {
    for (int count = 0; count < 256 && sim.available(); count++) {
      const SmsResponseEvent event = parseSmsResponse(state, (unsigned char)sim.read(), mode);
      if (event != SMS_RESPONSE_WAIT) return event;
    }
    vTaskDelay(1);
  }
  return SMS_RESPONSE_WAIT;
}

SmsOutcome sendSms(const String& phone, const String& text, bool& quarantined) {
  if (quarantined) return SMS_FAILED;
  // An ESP reset before Ctrl-Z can leave the modem waiting for text. ESC only
  // cancels that unsent entry; it never submits or repeats a message.
  sim.write(27);
  if (!drainSmsInput()) { quarantined = true; return SMS_FAILED; }
  sim.println("ATE0");
  SmsResponseEvent response = waitSmsResponse(SMS_RESPONSE_OK, 5000);
  if (response != SMS_RESPONSE_ACCEPTED) {
    quarantined = response == SMS_RESPONSE_WAIT;
    return SMS_FAILED;
  }
  if (!drainSmsInput()) { quarantined = true; return SMS_FAILED; }
  sim.println("AT+CMGF=1");
  response = waitSmsResponse(SMS_RESPONSE_OK, 5000);
  if (response != SMS_RESPONSE_ACCEPTED) {
    quarantined = response == SMS_RESPONSE_WAIT;
    return SMS_FAILED;
  }
  if (!drainSmsInput()) { quarantined = true; return SMS_FAILED; }
  sim.print("AT+CMGS=\""); sim.print(phone); sim.println("\"");
  response = waitSmsResponse(SMS_RESPONSE_PROMPT, 10000);
  if (response != SMS_RESPONSE_ACCEPTED) {
    sim.write(27); // Abort text entry without submitting a message.
    quarantined = response == SMS_RESPONSE_WAIT;
    return SMS_FAILED;
  }
  if (!drainSmsInput()) { sim.write(27); quarantined = true; return SMS_FAILED; }
  if (sim.print(text) != text.length()) { sim.write(27); quarantined = true; return SMS_FAILED; }
  sim.write(26);
  // SIMCom specifies up to 60 seconds for +CMGS. Missing acknowledgement after
  // Ctrl-Z is UNKNOWN, not proof of failure. Never resubmit it automatically.
  response = waitSmsResponse(SMS_RESPONSE_SUBMIT, 60000);
  if (response == SMS_RESPONSE_ACCEPTED) return SMS_SENT;
  if (response == SMS_RESPONSE_REJECTED) return SMS_FAILED;
  quarantined = true;
  return SMS_UNKNOWN;
}

void smsTask(void* parameter) {
  (void)parameter;
  sim.begin(9600, SERIAL_8N1, SIM_RX_PIN, SIM_TX_PIN);
  bool quarantined = false;
  for (;;) {
    SmsJob job = {};
    bool received = localSmsJobQueue && xQueueReceive(localSmsJobQueue, &job, 0) == pdTRUE;
    if (!received && xQueueReceive(smsJobQueue, &job, pdMS_TO_TICKS(100)) != pdTRUE) continue;
    SmsResult result = {};
    result.sequence = job.sequence;
    result.local = job.local;
    strlcpy(result.documentId, job.documentId, sizeof(result.documentId));
    strlcpy(result.patientUid, job.patientUid, sizeof(result.patientUid));
    // A delayed/stale UART job is never sent to a later owner's contacts.
    LocalSnapshot current = {};
    if (uint32_t(millis() - job.queuedAt) <= (job.local ? 300000UL : 30000UL) && job.phone[0] && job.message[0] &&
        localSnapshotQueue && xQueuePeek(localSnapshotQueue, &current, 0) == pdTRUE &&
        (!job.local || current.smsAlertsEnabled) &&
        !strcmp(current.patientUid, job.patientUid)) {
      result.outcome = sendSms(String(job.phone), String(job.message), quarantined);
    }
    result.quarantined = quarantined;
    // Keep the actual result until the cloud task has room. Never send again
    // because an upload is delayed or fails.
    xQueueSend(job.local ? localSmsResultQueue : smsResultQueue, &result, portMAX_DELAY);
  }
}

bool copySmsPayload(SmsJob& job, const char* documentId, const char* owner,
                    const char* phone, const char* message) {
  if (!documentId || !owner || !phone || !message || !documentId[0] || !owner[0] ||
      !phone[0] || !message[0] || strlen(documentId) >= sizeof(job.documentId) ||
      strlen(owner) >= sizeof(job.patientUid) || strlen(phone) >= sizeof(job.phone) ||
      strlen(message) >= sizeof(job.message)) return false;
  // SIM commands must not receive quotes/newlines or control sequences as a number.
  for (size_t i = 0; phone[i]; i++) {
    if (!((phone[i] >= '0' && phone[i] <= '9') || (i == 0 && phone[i] == '+'))) return false;
  }
  if (phone[0] == '+' && !phone[1]) return false;
  // Ctrl-Z submits and ESC aborts SIM text mode. Other control bytes must not
  // turn user-supplied text into modem commands; ordinary newlines are valid.
  for (size_t i = 0; message[i]; i++) {
    const unsigned char byte = (unsigned char)message[i];
    if ((byte < 32 && byte != '\r' && byte != '\n' && byte != '\t') || byte == 127) return false;
  }
  strlcpy(job.documentId, documentId, sizeof(job.documentId));
  strlcpy(job.patientUid, owner, sizeof(job.patientUid));
  strlcpy(job.phone, phone, sizeof(job.phone));
  strlcpy(job.message, message, sizeof(job.message));
  return true;
}

bool cloudCommitSmsState(const String& documentId, const String& status,
                         const String& expectedUpdateTime, bool includeReset,
                         bool resetRequired) {
  if (documentId.isEmpty() || documentId.length() >= sizeof(cloudSmsJob.documentId) ||
      documentId.indexOf('/') >= 0) return false;
  if (status != "processing" && status != "sent" && status != "failed" && status != "unknown") return false;
  if (status == "processing" && expectedUpdateTime.isEmpty()) return false;
  DynamicJsonDocument commit(1536);
  JsonObject write = commit["writes"].createNestedObject();
  write["update"]["name"] = "projects/" + PROJECT_ID +
      "/databases/(default)/documents/sms_queue/" + documentId;
  write["update"]["fields"]["status"]["stringValue"] = status;
  write["updateMask"]["fieldPaths"].add("status");
  if (includeReset) {
    write["update"]["fields"]["modemResetRequired"]["booleanValue"] = resetRequired;
    write["updateMask"]["fieldPaths"].add("modemResetRequired");
  }
  if (!expectedUpdateTime.isEmpty()) write["currentDocument"]["updateTime"] = expectedUpdateTime;
  else write["currentDocument"]["exists"] = true;
  String body; serializeJson(commit, body);
  return firestorePost(":commit", body);
}

void cloudProcessSmsResult() {
  if (!cloudSmsInFlight) return;
  if (!cloudHasSmsResult && xQueueReceive(smsResultQueue, &cloudSmsResult, 0) == pdTRUE) {
    if (cloudSmsResult.sequence != cloudSmsJob.sequence ||
        strcmp(cloudSmsResult.documentId, cloudSmsJob.documentId) ||
        strcmp(cloudSmsResult.patientUid, cloudSmsJob.patientUid)) {
      Serial.println("[SMS] Ignoring an unmatched modem result.");
      return;
    }
    cloudHasSmsResult = true;
    cloudLastSmsResultTry = 0;
    if (cloudSmsResult.quarantined) {
      cloudSmsQuarantined = true;
      Serial.println("[SMS] Modem session requires recovery; automatic SMS sending paused.");
    }
  }
  if (!cloudHasSmsResult || (cloudLastSmsResultTry && millis() - cloudLastSmsResultTry < 2500)) return;
  cloudLastSmsResultTry = millis();
  if (!verifyHardwareAccess()) return;
  if (trustedPatientUid != cloudSmsJob.patientUid) {
    // Do not relabel the captured SMS or modify a former patient's record.
    cloudHasSmsResult = false;
    cloudSmsInFlight = false;
    return;
  }
  const char* status = cloudSmsResult.outcome == SMS_SENT ? "sent" :
      (cloudSmsResult.outcome == SMS_UNKNOWN ? "unknown" : "failed");
  if (!cloudCommitSmsState(String(cloudSmsJob.documentId), String(status), "", true,
                          cloudSmsResult.quarantined)) return;
  cloudHasSmsResult = false;
  cloudSmsInFlight = false;
  cloudSmsJob = {};
  cloudSmsResult = {};
}

bool cloudFindPendingSms(const String& owner, PendingCloudSms& candidate) {
  DynamicJsonDocument response(16384);
  if (!cloudRunQuery("sms_queue", owner, response, "pending", false)) return false;
  for (JsonObject entry : response.as<JsonArray>()) {
    if (!entry.containsKey("document")) continue;
    JsonObject fields = entry["document"]["fields"].as<JsonObject>();
    if (fsString(fields, "patientUid") != owner) continue;
    if (fsString(fields, "status") != "pending") continue;
    String assigned = fsString(fields, "deviceId");
    if (!assigned.isEmpty() && assigned != DEVICE_ID) continue;
    String to = fsString(fields, "to"), message = fsString(fields, "message");
    String name = entry["document"]["name"] | "";
    String id = name.substring(name.lastIndexOf('/') + 1);
    String updateTime = entry["document"]["updateTime"] | "";
    candidate.job = {};
    bool valid = to.length() == strlen(to.c_str()) && message.length() == strlen(message.c_str()) &&
        copySmsPayload(candidate.job, id.c_str(), owner.c_str(), to.c_str(), message.c_str());
    if (!valid && (id.isEmpty() || id.length() >= sizeof(candidate.job.documentId))) {
      Serial.println("[SMS] Invalid message document ID; no modem action.");
      continue;
    }
    if (updateTime.isEmpty()) continue;
    candidate.documentId = id;
    candidate.updateTime = updateTime;
    candidate.validPayload = valid;
    return true; // response and its allocation are destroyed before caller lookup.
  }
  return false;
}

void processSmsQueue() {
  if (!smsWorkerReady || cloudSmsInFlight || cloudSmsQuarantined) return;
  if (!verifyHardwareAccess()) return;
  const String owner = trustedPatientUid;
  PendingCloudSms candidate = {};
  if (!cloudFindPendingSms(owner, candidate)) return;
  ContactCacheUpdate recipients = {};
  // Recheck the current caregiver only after an eligible message exists.
  // This still rejects old patient numbers and revoked caregivers before send.
  if (!cloudReadCaregiverContacts(owner, recipients)) return;
  SmsJob& job = candidate.job;
  const bool valid = candidate.validPayload && caregiverPhoneAllowed(recipients, job.phone);
  const String id = candidate.documentId;
  // Claim the exact queried version before any UART action. A lost response
  // remains processing for review; a reboot never selects it again.
  if (!cloudCommitSmsState(id, "processing", candidate.updateTime, false, false)) return;
  job.sequence = ++cloudSmsSequence;
  job.queuedAt = millis();
  // An invalid/overlong payload is failed without truncating or sending it.
  if (!valid) {
    cloudCopy(job.documentId, sizeof(job.documentId), id);
    cloudCopy(job.patientUid, sizeof(job.patientUid), owner);
  }
  cloudSmsJob = job;
  cloudSmsInFlight = true;
  if (!valid) {
    cloudSmsResult = {};
    cloudSmsResult.sequence = job.sequence;
    strlcpy(cloudSmsResult.documentId, job.documentId, sizeof(cloudSmsResult.documentId));
    strlcpy(cloudSmsResult.patientUid, job.patientUid, sizeof(cloudSmsResult.patientUid));
    cloudHasSmsResult = true;
    cloudLastSmsResultTry = 0;
  } else if (xQueueSend(smsJobQueue, &job, 0) != pdTRUE) {
    // The claim already succeeded, so record a definitive no-send failure.
    cloudSmsResult = {};
    cloudSmsResult.sequence = job.sequence;
    strlcpy(cloudSmsResult.documentId, job.documentId, sizeof(cloudSmsResult.documentId));
    strlcpy(cloudSmsResult.patientUid, job.patientUid, sizeof(cloudSmsResult.patientUid));
    cloudHasSmsResult = true;
    cloudLastSmsResultTry = 0;
    Serial.println("[SMS] UART queue unavailable; recording failure without a modem action.");
  }
}

void cloudDownloadEmergencyContacts() {
  if (!verifyHardwareAccess()) return;
  const String owner = trustedPatientUid;
  ContactCacheUpdate update = {};
  if (!cloudReadCaregiverContacts(owner, update)) return;
  if (contactCacheQueue) xQueueOverwrite(contactCacheQueue, &update);
}

void cloudTask(void* parameter) {
  (void)parameter;
  unsigned long lastWifi = 0, lastCloudHeartbeat = 0, lastCommands = 0;
  unsigned long lastConfig = 0, lastSchedules = 0, lastSms = 0, lastClock = 0;
  unsigned long lastContacts = 0, lastReminderStatusCheck = 0;
  char cloudReminderEventId[64] = "";
  uint8_t backgroundSlot = 0;
  bool registered = false, hadWifi = false;
  for (;;) {
    if (cloudRestartAwaitingHardware) {
      cloudPublishStatus();
      vTaskDelay(pdMS_TO_TICKS(25));
      continue;
    }
    unsigned long now = millis();
    if (now - lastWifi >= 5000 || !lastWifi) { connectWiFi(); lastWifi = now; }
    bool connected = WiFi.status() == WL_CONNECTED;
    if (connected != hadWifi) { registered = false; hadWifi = connected; }
    if (!connected || time(nullptr) < 1700000000 || !ensureFirebaseAuth()) {
      cloudPublishStatus(); vTaskDelay(pdMS_TO_TICKS(100)); continue;
    }
    if (!lastClock || now - lastClock >= 3600000) {
      uint32_t epoch = (uint32_t)time(nullptr);
      xQueueOverwrite(clockUpdateQueue, &epoch); lastClock = now;
    }
    cloudProcessResult(lastCloudHeartbeat);
    cloudPublishStatus();
    DoseReminderRef tracked = {};
    if (doseReminderTrackQueue && xQueueReceive(doseReminderTrackQueue, &tracked, 0) == pdTRUE) {
      strlcpy(cloudReminderEventId, tracked.eventId, sizeof(cloudReminderEventId));
      lastReminderStatusCheck = millis();
    }
    if (cloudRequestInFlight || cloudRestartAwaitingHardware) {
      // Hardware/result acknowledgement wins over every optional HTTP job.
      vTaskDelay(pdMS_TO_TICKS(25));
      continue;
    }
    LocalSnapshot snapshot = {};
    bool idle = cloudSnapshot(snapshot) && !snapshot.busy;
    if (idle && (!lastCommands || millis() - lastCommands >= 500)) {
      checkHardwareCommands(); lastCommands = millis();
      if (cloudRequestInFlight) {
        vTaskDelay(pdMS_TO_TICKS(25));
        continue;
      }
    }
    if (!registered) {
      deviceAutoRegister(); registered = true;
      vTaskDelay(pdMS_TO_TICKS(25));
      continue;
    }
    // One background job per pass, in a round-robin order: backlog/config/SMS
    // cannot monopolize the worker, and new commands are checked between jobs.
    const uint8_t job = backgroundSlot;
    backgroundSlot = (backgroundSlot + 1) % 9;
    switch (job) {
      case 0:
        if (!lastCloudHeartbeat || millis() - lastCloudHeartbeat >= 30000) {
          lastCloudHeartbeat = pushHeartbeat() ? millis() : millis() - 25000UL;
        }
        break;
      case 1: cloudProcessLocalEvent(); break;
      case 2: cloudFlushDirtyStock(); break;
      case 3: cloudProcessSmsResult(); break;
      case 4:
        if (!lastSms || millis() - lastSms >= 20000) {
          processSmsQueue(); lastSms = millis();
        }
        break;
      case 5:
        if (idle && (!lastConfig || millis() - lastConfig >= 300000)) {
          uint32_t revision = 0;
          if (downloadCloudConfig(revision)) {
            lastConfig = millis(); setDeviceServerTime("lastSyncAt");
          } else lastConfig = millis() - 285000; // Retry configuration in15s.
        }
        break;
      case 6:
        if (idle && (!lastSchedules || millis() - lastSchedules >= 60000)) {
          checkAndExecuteDueSchedules();
          // A scan queues at most one dose. When it found work, probe again
          // after its confirmed result instead of waiting another full minute.
          // The in-flight guard still serializes hardware; the round-robin
          // keeps heartbeat/background work and remote controls responsive.
          lastSchedules = millis() - (cloudRequestInFlight ? 59500UL : 0UL);
        }
        break;
      case 7: cloudPublishPairingChallenge(); break;
      case 8:
        if (!lastContacts || uint32_t(millis() - lastContacts) >= 300000UL) {
          cloudDownloadEmergencyContacts(); lastContacts = millis();
        } else if (idle && cloudReminderEventId[0] &&
            uint32_t(millis() - lastReminderStatusCheck) >= 15000UL) {
          lastReminderStatusCheck = millis();
          if (verifyHardwareAccess()) {
            DynamicJsonDocument logDoc(2048);
            if (firestoreGet("dispensingLogs/" + cloudEncode(String(cloudReminderEventId)) + "?mask.fieldPaths=status", logDoc)) {
              JsonObject fields = logDoc["fields"].as<JsonObject>();
              String status = fsString(fields, "status");
              if (status == "taken" || status == "late" || status == "missed") {
                if (doseReminderAckQueue) {
                  DoseReminderRef ack = {};
                  strlcpy(ack.eventId, cloudReminderEventId, sizeof(ack.eventId));
                  xQueueOverwrite(doseReminderAckQueue, &ack);
                }
                cloudReminderEventId[0] = '\0';
              }
            }
          }
        }
        break;
    }
    cloudPublishStatus();
    vTaskDelay(pdMS_TO_TICKS(25));
  }
}
