// Offline synthetic data only. Compile with ArduinoJson 6 on 32-bit host.
#include <ArduinoJson.h>
#include <cstdio>
#include <cstdlib>
#include <string>

struct Reader {
  const std::string& data;
  size_t pos = 0;
  int read() { return pos < data.size() ? static_cast<unsigned char>(data[pos++]) : -1; }
  size_t readBytes(char* out, size_t count) {
    size_t n = 0;
    while (n < count && pos < data.size()) out[n++] = data[pos++];
    return n;
  }
};
static void require(bool value, const char* description) {
  if (!value) { std::fprintf(stderr, "FAIL: %s\n", description); std::exit(1); }
}
int main() {
  std::string uid(128, 'u');
  std::string name = "projects/" + std::string(30, 'p') +
      "/databases/(default)/documents/devices/" + std::string(32, 'd');
  std::string payload = "{\"name\":\"" + name + "\",\"fields\":{\"patientUid\":{\"stringValue\":\"" + uid +
      "\"}},\"createTime\":\"2026-11-19T01:00:00.123456Z\",\"updateTime\":\"2026-11-19T01:00:00.123456Z\"}";
  DynamicJsonDocument doc(2048);
  require(doc.capacity() >= 2048, "pool allocated");
  Reader reader{payload};
  require(!deserializeJson(doc, reader) && !doc.overflowed(), "max owner and metadata parse");
  require(doc["fields"]["patientUid"]["stringValue"].as<std::string>() == uid, "owner preserved");
  std::printf("Synthetic projected owner: %lu bytes; pool %lu bytes; pointer size %lu bytes.\n",
              (unsigned long)payload.size(), (unsigned long)doc.memoryUsage(), (unsigned long)sizeof(void*));
}
