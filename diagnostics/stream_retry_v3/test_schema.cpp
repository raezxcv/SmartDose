#include "schema.h"
#include <cassert>
#include <iostream>
#include <string>
static std::string record(int i) { return "{\"document\":{\"name\":\"s" + std::to_string(i) + "\",\"fields\":{\"ok\":true}},\"readTime\":\"2026-01-01T00:00:00Z\"}"; }
static bool schema(const std::string& s) {
  DynamicJsonDocument doc(65536); auto error=deserializeJson(doc,s);
  if (error) return false;
  return stream_retry_v3::validScheduleQuery(doc, [](JsonObject obj){return obj["fields"]["ok"].is<bool>() && obj["fields"]["ok"].as<bool>();});
}
static bool day(const std::string& s) { DynamicJsonDocument d(1024); assert(!deserializeJson(d,s)); return stream_retry_v3::validDispatchedDay(d); }
static bool marker(const std::string& s) { DynamicJsonDocument d(1024); assert(!deserializeJson(d,s)); return stream_retry_v3::validDispatchMarker(d); }
int main() {
  assert(schema("[{\"readTime\":\"2026-01-01T00:00:00Z\"}]"));
  assert(schema("["+record(1)+"]"));
  assert(!schema("{}")); assert(!schema("[]")); assert(!schema("[{}]"));
  assert(!schema("[{\"error\":{}}]")); assert(!schema("["+record(1)+",{\"error\":{}}]"));
  assert(!schema("["+record(1)+","+record(1)+"]"));
  assert(!schema("[{\"document\":{\"name\":\"s1\",\"fields\":{\"ok\":false}}}]"));
  assert(!schema("[{\"document\":{\"fields\":{\"ok\":true}}}]"));
  std::string rows="["; for (int i=0;i<50;++i) { if (i) rows+=","; rows+=record(i); }
  assert(schema(rows+"]")); assert(!schema(rows+","+record(50)+"]"));
  assert(day("null")); assert(day("{}")); assert(day("{\"a\":true,\"b\":false}"));
  assert(!day("true")); assert(!day("[]")); assert(!day("{\"a\":\"true\"}")); assert(!day("{\"a\":null}"));
  assert(marker("null")); assert(marker("true")); assert(marker("false"));
  assert(!marker("{}")); assert(!marker("[]")); assert(!marker("\"true\"")); assert(!marker("0"));
  std::cout << "schedule and dispatch schemas passed\n";
}
