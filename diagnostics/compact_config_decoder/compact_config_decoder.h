#pragma once

// Standalone configuration-decoder prototype. This has no network access,
// authentication, persistent state, scheduling, GPIO, or firmware integration.
#include <ArduinoJson.h>
#include <climits>
#include <cstddef>
#include <cstdint>
#include <cstring>

struct CompactConfigSlot {
  int32_t stock;
  char name[81];
  char dosage[81];
};
struct CompactConfig {
  char patientUid[129];
  CompactConfigSlot slots[11];
};

class CompactConfigReader {
 public:
  CompactConfigReader(const char* data, size_t length) : data_(data), length_(length), offset_(0) {}
  int read() { return offset_ < length_ ? static_cast<unsigned char>(data_[offset_++]) : -1; }
  size_t readBytes(char* buffer, size_t length) {
    size_t remaining = length_ - offset_;
    size_t n = length < remaining ? length : remaining;
    memcpy(buffer, data_ + offset_, n);
    offset_ += n;
    return n;
  }
  bool remainderIsWhitespace() const {
    for (size_t i = offset_; i < length_; ++i) {
      char c = data_[i];
      if (c != ' ' && c != '\t' && c != '\r' && c != '\n') return false;
    }
    return true;
  }
 private:
  const char* data_;
  size_t length_;
  size_t offset_;
};

inline bool compactText(JsonVariantConst value, size_t max, const char*& text, bool nonempty=false) {
  if (!value.is<const char*>()) return false;
  JsonString string = value.as<JsonString>();
  text = string.c_str();
  if (!text || string.size() > max || (nonempty && string.size() == 0)) return false;
  return memchr(text, '\0', string.size()) == nullptr;
}

inline bool decodeCompactConfig(const char* data, size_t length, const char* expectedDevice,
                                const char* expectedOwner, CompactConfig& destination) {
  if (!data || !expectedDevice || !expectedOwner || !expectedDevice[0] || !expectedOwner[0] ||
      length == 0 || length > 8192 || strlen(expectedOwner) > 128 || strlen(expectedDevice) > 32) return false;
#if ARDUINOJSON_VERSION_MAJOR < 7
  DynamicJsonDocument parsed(8192);
  if (parsed.capacity() < 8192) return false;
#else
  JsonDocument parsed;
#endif
  CompactConfigReader reader(data, length);
  if (deserializeJson(parsed, reader) || parsed.overflowed() || !reader.remainderIsWhitespace() ||
      !parsed.is<JsonObjectConst>()) return false;
  JsonObjectConst root = parsed.as<JsonObjectConst>();
  if (root.size() != 4 || !root["version"].is<int>() || root["version"].as<int>() != 1 ||
      !root["slots"].is<JsonArrayConst>()) return false;
  const char *owner = nullptr, *device = nullptr;
  if (!compactText(root["patientUid"], 128, owner, true) ||
      !compactText(root["deviceId"], 32, device, true) ||
      strcmp(owner, expectedOwner) || strcmp(device, expectedDevice)) return false;
  JsonArrayConst slots = root["slots"].as<JsonArrayConst>();
  if (slots.size() != 10) return false;
  CompactConfig candidate{};
  memcpy(candidate.patientUid, owner, strlen(owner) + 1);
  uint16_t seen = 0;
  for (JsonVariantConst value : slots) {
    if (!value.is<JsonObjectConst>()) return false;
    JsonObjectConst slot = value.as<JsonObjectConst>();
    if (slot.size() != 4 || !slot["slot"].is<int>() || !slot["stock"].is<int32_t>()) return false;
    int number = slot["slot"].as<int>();
    int32_t stock = slot["stock"].as<int32_t>();
    if (number < 1 || number > 10 || stock < 0 || (seen & (1U << number))) return false;
    const char *name = nullptr, *dosage = nullptr;
    if (!compactText(slot["name"], 80, name) || !compactText(slot["dosage"], 80, dosage)) return false;
    candidate.slots[number].stock = stock;
    memcpy(candidate.slots[number].name, name, strlen(name) + 1);
    memcpy(candidate.slots[number].dosage, dosage, strlen(dosage) + 1);
    seen |= uint16_t(1U << number);
  }
  if (seen != 0x07FE) return false;
  destination = candidate;
  return true;
}
