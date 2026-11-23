// Offline demonstration only: ArduinoJson 6 and a model of the public
// ESP32 NetworkClientSecure observations. No network or hardware access.
#include <ArduinoJson.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>

struct ModelClient {
  explicit ModelClient(const char* input, bool orderly) : body(input), clean(orderly) {}
  std::string body;
  size_t offset = 0;
  bool clean;  // Hidden TLS fact; public observations below deliberately omit it.
  int available() const { return static_cast<int>(body.size() - offset); }
  int read() { return offset < body.size() ? static_cast<unsigned char>(body[offset++]) : -1; }
  bool connected() const { return offset < body.size(); }
  int lastError() const { return 0; }  // A successful connect; not an EOF reason.
};

struct Reader {
  explicit Reader(ModelClient& input) : client(input) {}
  ModelClient& client;
  int read() { return client.available() ? client.read() : -1; }
  size_t readBytes(char* out, size_t size) {
    size_t n = 0;
    while (n < size) {
      int c = read();
      if (c < 0) break;
      out[n++] = static_cast<char>(c);
    }
    return n;
  }
};

static void expect(bool value, const char* description) {
  if (!value) { std::fprintf(stderr, "FAIL: %s\n", description); std::exit(1); }
}

int main() {
  const char* json = "{\"fields\":{\"patientUid\":{\"stringValue\":\"sample\"}}}";
  ModelClient clean(json, true), abrupt(json, false);
  Reader cleanReader(clean), abruptReader(abrupt);
  DynamicJsonDocument parsedClean(1024), parsedAbrupt(1024);
  expect(!deserializeJson(parsedClean, cleanReader), "clean complete JSON parses");
  expect(!deserializeJson(parsedAbrupt, abruptReader), "same bytes before abrupt close also parse");
  expect(clean.clean && !abrupt.clean, "the simulated underlying TLS outcomes differ");
  expect(clean.available() == abrupt.available() && clean.connected() == abrupt.connected() &&
         clean.lastError() == abrupt.lastError(), "public EOF observations are identical");

  // A network break after a syntactically complete prefix cannot establish
  // whether extra bytes were intended without length or authenticated close.
  ModelClient syntacticPrefix("{\"result\":1}", false);
  Reader prefixReader(syntacticPrefix);
  DynamicJsonDocument prefix(1024);
  expect(!deserializeJson(prefix, prefixReader), "complete JSON prefix alone parses");

  ModelClient truncated("{\"fields\":{\"patientUid\":", false);
  Reader truncatedReader(truncated);
  DynamicJsonDocument partial(1024);
  expect(deserializeJson(partial, truncatedReader) == DeserializationError::IncompleteInput,
         "mid-object truncation fails");
  std::puts("EOF ambiguity reproduced with ArduinoJson 6 model");
}
