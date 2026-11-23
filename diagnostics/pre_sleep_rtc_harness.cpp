// Host-only synthetic test state for the extracted pre-sleep RTC function.
// There are no network, filesystem, GPIO, or real actuator calls in this stub.
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>

using std::uint32_t;
constexpr int pdTRUE = 1;
constexpr int LOCAL_OUTBOX_CAPACITY = 8;
constexpr uint32_t LOCAL_OFFSET_SECONDS = 8 * 3600;
struct HardwareRequest {};
struct CloudStatus { bool authenticated = false; bool remotePending = false; };
struct CachedSchedule { int slot = 1; uint32_t medicationHash = 7; char id[12] = "test-dose"; };
struct Cache { char patientUid[12] = "patient"; uint32_t syncedUtc = 100;
               int count = 1; CachedSchedule rows[1]; };
struct Outbox { int count = 0; };
struct Stamp { uint32_t unixtime() const { return 1000; } };
struct Clock { Stamp now() const { return {}; } } rtc;

uint32_t tick = 2000, lastOfflineScheduleTick = 0;
bool isOperationActive = false, localAutomaticPaused = false, rtcReady = true;
bool localScheduleCacheReady = true, due = true, journalClaimed = false;
bool hardwarePending = false;
int attempts = 0, claims = 0;
std::string localPatientUid = "patient", activeCommandId;
std::string pillNames[11], pillDosages[11];
bool compartmentConfigured[11] = {};
Cache localScheduleCache;
Outbox localOutbox;
CloudStatus simulatedStatus;
void *cloudStatusQueue = reinterpret_cast<void*>(1);
void *hardwareRequestQueue = reinterpret_cast<void*>(2);

uint32_t millis() { return tick; }
void applyWorkflowScheduleCache() {}
int xQueuePeek(void*, CloudStatus* target, int) { *target = simulatedStatus; return pdTRUE; }
int xQueuePeek(void*, HardwareRequest*, int) { return hardwarePending ? pdTRUE : 0; }
bool cachedScheduleDue(const CachedSchedule&, uint32_t, uint32_t) { return due; }
uint32_t workflowMedicationHash(const char*, const char*) { return 7; }
bool claimLocalSchedule(const char*, uint32_t) {
    if (journalClaimed) return false;
    journalClaimed = true;
    ++claims;
    return true;
}
void executeDispenseCycle(int, int, const char*, const char*) { ++attempts; }

// ACTUAL_FIRMWARE_FUNCTION

void check(bool condition, const char* label) {
    if (!condition) { std::fprintf(stderr, "FAIL: %s\n", label); std::exit(1); }
}
void reset() {
    tick = 2000; lastOfflineScheduleTick = 0; isOperationActive = false;
    localAutomaticPaused = false; rtcReady = true; localScheduleCacheReady = true;
    due = true; journalClaimed = false; hardwarePending = false;
    attempts = 0; claims = 0; simulatedStatus = {};
    localScheduleCache = {}; localOutbox = {}; localPatientUid = "patient";
    compartmentConfigured[1] = true;
}

int main() {
    reset();
    checkOfflineSchedules();
    check(attempts == 1 && claims == 1, "offline verified cache makes one claim");
    tick += 1000; checkOfflineSchedules();
    check(attempts == 1 && claims == 1, "local journal rejects second attempt");

    reset(); simulatedStatus.authenticated = true;
    checkOfflineSchedules();
    check(attempts == 0 && claims == 0,
          "authenticated flag bypasses RTC even if new Pi mode has no cloud scanner");

    reset(); simulatedStatus.remotePending = true;
    checkOfflineSchedules(); check(attempts == 0, "remote processing suppresses RTC");
    reset(); localAutomaticPaused = true;
    checkOfflineSchedules(); check(attempts == 0, "pause suppresses RTC");
    reset(); rtcReady = false;
    checkOfflineSchedules(); check(attempts == 0, "missing RTC suppresses RTC");
    reset(); localScheduleCacheReady = false;
    checkOfflineSchedules(); check(attempts == 0, "missing cache suppresses RTC");
    reset(); localPatientUid = "other";
    checkOfflineSchedules(); check(attempts == 0, "wrong owner suppresses RTC");
    reset(); localOutbox.count = LOCAL_OUTBOX_CAPACITY - 1;
    checkOfflineSchedules(); check(attempts == 0, "full outbox suppresses RTC");
    reset(); hardwarePending = true;
    checkOfflineSchedules(); check(attempts == 0, "pending hardware request suppresses RTC");
    reset(); localScheduleCache.syncedUtc = 1001;
    checkOfflineSchedules(); check(attempts == 0, "future cache suppresses RTC");
    reset(); localScheduleCache.rows[0].medicationHash = 99;
    checkOfflineSchedules(); check(attempts == 0, "mismatched medicine suppresses RTC");
    reset(); compartmentConfigured[1] = false;
    checkOfflineSchedules(); check(attempts == 0, "unconfigured compartment suppresses RTC");
    reset(); isOperationActive = true;
    checkOfflineSchedules(); check(attempts == 0, "active motion suppresses RTC");
    reset(); due = false;
    checkOfflineSchedules(); check(attempts == 0, "not-due schedule suppresses RTC");
    std::puts("RTC scheduler branch tests passed");
}
