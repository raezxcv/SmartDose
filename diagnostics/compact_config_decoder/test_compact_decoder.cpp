#include <ArduinoJson.h>
#include <cassert>
#include <climits>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <iterator>
#include <string>
#include "compact_config_decoder.h"

static std::string slot(int n, int stock=2, const std::string& name="pill", const std::string& dosage="1") {
  return "{\"slot\":"+std::to_string(n)+",\"stock\":"+std::to_string(stock)+",\"name\":\""+name+"\",\"dosage\":\""+dosage+"\"}";
}
static std::string doc(const std::string& records, const char* owner="patient", const char* device="SD-0124", int version=1) {
  return "{\"version\":"+std::to_string(version)+",\"deviceId\":\""+device+"\",\"patientUid\":\""+owner+"\",\"slots\":["+records+"]}";
}
static std::string records(int count=10, bool duplicate=false) {
  std::string v;
  for(int i=1;i<=count;++i){if(i>1)v+=",";v+=slot(duplicate && i==10 ? 1 : i);}
  return v;
}
static std::string rest() {
  std::string r;
  for (int i=2;i<=10;++i) r+=","+slot(i);
  return r;
}
static bool decode(const std::string& input, CompactConfig& out, const char* owner="patient", const char* device="SD-0124") {
  return decodeCompactConfig(input.data(),input.size(),device,owner,out);
}
int main(int argc, char** argv) {
  CompactConfig value{};
  assert(decode(doc(records()),value));
  assert(value.slots[10].stock==2 && !strcmp(value.slots[10].name,"pill"));
  CompactConfig old=value;
  auto reject=[&](const std::string& s){assert(!decode(s,value));assert(!memcmp(&old,&value,sizeof(value)));};
  reject(doc(records(9))); reject(doc(records(10,true))); reject(doc(records(),"wrong"));
  reject(doc(records(),"patient","wrong")); reject(doc(records(),"patient","SD-0124",2));
  reject(doc(slot(1,-1)+rest())); reject(doc(slot(1,2,std::string(81,'x'))+rest()));
  reject(doc(records())+"garbage"); reject(doc(records()).substr(0,30)); reject("[]");
  reject(doc(slot(1,2,"abc\\u0000evil")+rest()));
  reject(doc(slot(1)+","+records(10))); // eleven entries
  std::string wrongType=doc(records()); auto p=wrongType.find("\"stock\":2"); wrongType.replace(p,9,"\"stock\":true"); reject(wrongType);
  wrongType=doc(records()); p=wrongType.find("\"stock\":2"); wrongType.replace(p,9,"\"stock\":2.5"); reject(wrongType);
  wrongType=doc(records()); p=wrongType.find("\"stock\":2"); wrongType.replace(p,9,"\"stock\":2147483648"); reject(wrongType);
  assert(decode(doc(slot(1,INT_MAX,std::string(80,'x'),std::string(80,'y'))+rest()),value));
  assert(value.slots[1].stock==INT_MAX && strlen(value.slots[1].name)==80);
  assert(decode(doc(records())+" \r\n",value));
  if (argc == 2) {
    std::ifstream input(argv[1],std::ios::binary);
    assert(input.good());
    std::string contents((std::istreambuf_iterator<char>(input)),{});
    const std::string owner(128,'P');
    assert(decode(contents,value,owner.c_str()));
    for (int i=1;i<=10;++i) {
      assert(value.slots[i].stock == INT_MAX);
      assert(strlen(value.slots[i].name) == 80);
      assert(strlen(value.slots[i].dosage) == 80);
    }
#if ARDUINOJSON_VERSION_MAJOR < 7
    DynamicJsonDocument measurement(8192);
#else
    JsonDocument measurement;
#endif
    assert(!deserializeJson(measurement,contents));
#if ARDUINOJSON_VERSION_MAJOR < 7
    std::printf("actual Pi encoder fixture: %zu input bytes, %zu JSON pool bytes, %zu-bit host\n",contents.size(),measurement.memoryUsage(),8*sizeof(void*));
#else
    std::printf("actual Pi encoder fixture: %zu input bytes, JSON pool use unavailable, %zu-bit host\n",contents.size(),8*sizeof(void*));
#endif
  }
  std::printf("compact config decoder: passed\n");
}
