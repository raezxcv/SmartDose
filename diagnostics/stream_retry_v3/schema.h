#pragma once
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
