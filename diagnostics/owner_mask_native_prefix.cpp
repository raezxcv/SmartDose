// Synthetic read-only harness for actual owner-verification functions.
#include <string>
#include <ArduinoJson.h>
#include <cstdio>
#include <cstdlib>
using String = std::string;
static const String DEVICE_ID = "SD-TEST";
static String patientUid, trustedPatientUid;
static bool hardwareAccessReady = false, configProbeActive = false;
static unsigned long lastHardwareAccessCheck = 0;
static struct { int configProbeAccess = 0; } configProbeWork;
static bool authOk = true, rtdbOk = true, firestoreOk = true;
static String accessResponse, documentResponse, requestedPath;
unsigned long millis() { return 1; }
void configProbeCaptureMemory() {}
bool ensureFirebaseAuth() { return authOk; }
bool rtdbGet(const String&, JsonDocument& doc) {
  return rtdbOk && !deserializeJson(doc, accessResponse);
}
bool firestoreGet(const String& path, JsonDocument& doc) {
  requestedPath = path;
  return firestoreOk && !deserializeJson(doc, documentResponse);
}
