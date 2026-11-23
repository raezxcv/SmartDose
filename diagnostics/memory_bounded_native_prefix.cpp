#include <algorithm>
#include <string>
#include <map>
#include <vector>
#include <cstdlib>
#include <cstdio>
#include <cstring>
#include <cstdint>
#include <ArduinoJson.h>
using namespace ArduinoJson;

static std::map<void*, size_t> allocations;
static std::vector<std::string> events;
static bool failResponseAllocation = false;
static size_t maxResponseAllocation = SIZE_MAX;
static std::vector<size_t> responseSizes;
static bool truncateRequest = false;
static bool failRequestAllocation = false;
static bool failBegin = false;
static int accessChecks = 0;
static bool failFinalAccess = false;
static bool wrongFinalOwner = false;
static bool queued = false;
static int httpCode = 200;
static std::string mockResponse;
static std::string sentBody;

struct TrackingAllocator {
  void* allocate(size_t n) {
    if (n == 3072 && failRequestAllocation) return nullptr;
    if (n == 16384 || n == 12288) {
      events.push_back("response_alloc"); responseSizes.push_back(n);
      if (failResponseAllocation || n > maxResponseAllocation) return nullptr;
    }
    void* p = std::malloc(n);
    if (p) allocations[p] = n;
    return p;
  }
  void deallocate(void* p) {
    if (p && allocations.count(p)) {
      if (allocations[p] == 16384 || allocations[p] == 12288) events.push_back("response_free");
      allocations.erase(p);
    }
    std::free(p);
  }
  void* reallocate(void* p, size_t n) {
    allocations.erase(p);
    void* q = std::realloc(p, n);
    if (q) allocations[q] = n;
    return q;
  }
};
using TrackedDocument = BasicJsonDocument<TrackingAllocator>;
#define DynamicJsonDocument TrackedDocument

class String : public std::string {
 public:
  using std::string::string;
  String(const std::string& value) : std::string(value) {}
  String(int value) : std::string(std::to_string(value)) {}
  bool startsWith(const String& prefix) const { return rfind(prefix, 0) == 0; }
  String substring(size_t index) const { return substr(index); }
};
template <class T> size_t serializeJson(const T& doc, String& output) {
  std::string encoded;
  size_t length = ArduinoJson::serializeJson(doc, encoded);
  if (truncateRequest && !encoded.empty()) { encoded.pop_back(); --length; }
  output = String(encoded);
  return length;
}

struct FakeESP { uint32_t getFreeHeap() const { return 100000; } uint32_t getMaxAllocHeap() const { return 50000; } } ESP;
struct WiFiClientSecure { int lastError(char*, size_t) { return 0; } };
struct HTTPClient {
  void addHeader(const char*, const char*) {}
  int POST(const String& body) {
    events.push_back("post");
    sentBody = body;
    return httpCode;
  }
  const char* getStream() { return mockResponse.c_str(); }
  void end() { events.push_back("http_end"); }
};
struct ProbeWork { int configProbeHttp=0, configProbePreHeap=0, configProbePreLargest=0;
  char configProbeRoute='C'; int configProbePostHeap=0, configProbePostLargest=0;
  int configProbeClientTls=0; bool configProbeClientTlsValid=false; int configProbeParse=0; int configProbePoolKiB=0; } configProbeWork;
static bool configProbeBatchActive = false;
void configProbeRecord(int) {}
void piGatewayRecordParseFailure() { events.push_back("parse_failure"); }
bool beginFirebaseRequest(HTTPClient&, WiFiClientSecure&, const String&) {
  events.push_back("begin");
  if (failBegin) return false;
  for (const auto& item : allocations) if (item.second == 3072 || (item.second == 16384 || item.second == 12288)) return false;
  return true;
}
void checkFirebaseAuthResponse(int) {}

struct ConfigProbeScope {};
struct LocalSnapshot { bool busy=false; uint32_t revision=42; };
struct CloudConfigUpdate { uint32_t basedOnRevision=0; char patientUid[129]={};
  char names[11][81]={}; char dosages[11][81]={}; int stock[11]={}; bool configured[11]={}; };
const String PROJECT_ID = "prototype";
const String DEVICE_ID = "SD-0124";
const String FS_BASE = "https://unused";
String trustedPatientUid;
String inventoryPatientUid;
static std::string expectedOwner(128,'P');
void cloudCopy(char* target, size_t capacity, const String& value) {
  if (capacity) { std::strncpy(target,value.c_str(),capacity-1); target[capacity-1]=0; }
}
size_t strlcpy(char* target, const char* src, size_t capacity) {
  const size_t n=std::strlen(src);
  if (capacity) { std::strncpy(target,src,capacity-1); target[capacity-1]=0; }
  return n;
}
bool cloudSnapshot(LocalSnapshot& out) { out=LocalSnapshot{}; return true; }
bool verifyHardwareAccess() {
  ++accessChecks;
  if (accessChecks > 1) {
    events.push_back("final_access");
    for (const auto& item : allocations) if ((item.second == 16384 || item.second == 12288)) return false;
    if (failFinalAccess) return false;
    trustedPatientUid = wrongFinalOwner ? "wrong-owner" : String(expectedOwner);
  } else trustedPatientUid = String(expectedOwner);
  return true;
}
String fsString(JsonObject& fields, const char* key) { return String(fields[key]["stringValue"] | ""); }
void vTaskDelay(int) {}
static CloudConfigUpdate queuedUpdate;
void xQueueOverwrite(int, const CloudConfigUpdate* update) { queued=true; queuedUpdate=*update; }
const int configUpdateQueue=1;

constexpr int MALLOC_CAP_INTERNAL = 1, MALLOC_CAP_8BIT = 2;
uint32_t heap_caps_get_free_size(int) { return 80000; }
uint32_t heap_caps_get_largest_free_block(int) { return 30000; }
