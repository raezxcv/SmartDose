#include "reader.h"
#include <ArduinoJson.h>
#include <cassert>
#include <cstdint>
#include <cstring>
#include <iostream>
#include <string>
#include <vector>

struct Fake {
  std::string data;
  size_t pos = 0;
  uint32_t ms = 0, gapStart = 0, gapEnd = 0, closeAt = UINT32_MAX, availableDelay=0, readDelay=0;
  bool failReadOnce = false;
  int available() {
    ms += availableDelay;
    if (ms >= gapStart && ms < gapEnd) return 0;
    return pos < data.size() && pos < closeAt ? 1 : 0;
  }
  int read(uint8_t* b, size_t n) {
    ms += readDelay;
    if (failReadOnce) { failReadOnce = false; return -1; }
    if (!n || !available()) return -1;
    *b = static_cast<uint8_t>(data[pos++]);
    return 1;
  }
  bool connected() { return pos < closeAt; }
};
struct Clock { Fake* f; uint32_t operator()() const { return f->ms; } };
struct Yield { Fake* f; void operator()() const { ++f->ms; } };
struct HeaderFake {
  std::vector<std::pair<std::string,std::string> > h;
  int length=0;
  int headers() { return static_cast<int>(h.size()); }
  std::string headerName(int i) { return h[static_cast<size_t>(i)].first; }
  std::string header(int i) { return h[static_cast<size_t>(i)].second; }
  int getSize() { return length; }
};

bool parse(Fake& client, size_t declared, uint32_t idle=20, uint32_t total=100, bool array=true) {
  DynamicJsonDocument doc(2048);
  stream_retry_v3::Reader<Fake,Clock,Yield> source(client,declared,client.ms,idle,total,Clock{&client},Yield{&client});
  auto error=deserializeJson(doc,source);
  return !error && !doc.overflowed() && (!array || doc.is<JsonArray>()) && source.finish();
}
int main() {
  HeaderFake headers; headers.h.push_back({"Content-Length","42"}); headers.length=42;
  assert(stream_retry_v3::validHeaders(headers,false)==42);
  headers.h.push_back({"content-length","42"}); assert(!stream_retry_v3::validHeaders(headers,false)); headers.h.pop_back();
  headers.h[0].second="+42"; assert(!stream_retry_v3::validHeaders(headers,false));
  headers.h[0].second="42x"; assert(!stream_retry_v3::validHeaders(headers,false));
  headers.h[0].second="0"; assert(!stream_retry_v3::validHeaders(headers,false));
  headers.h[0].second="65537"; assert(!stream_retry_v3::validHeaders(headers,false));
  headers.h[0].second="42"; headers.length=41; assert(!stream_retry_v3::validHeaders(headers,false)); headers.length=42;
  headers.h.push_back({"Transfer-Encoding","chunked"}); assert(!stream_retry_v3::validHeaders(headers,false)); headers.h.pop_back();
  headers.h.push_back({"Content-Encoding","gzip"}); assert(!stream_retry_v3::validHeaders(headers,false));
  headers.h.back().second="IdEnTiTy"; assert(stream_retry_v3::validHeaders(headers,false)==42);
  headers.h.push_back({"content-encoding","identity"}); assert(!stream_retry_v3::validHeaders(headers,false)); headers.h.pop_back();
  assert(!stream_retry_v3::validHeaders(headers,true));
  headers.h.push_back({"ETag","abc"}); assert(stream_retry_v3::validHeaders(headers,true)==42);
  headers.h.push_back({"etag","abc"}); assert(!stream_retry_v3::validHeaders(headers,true));
  Fake good; good.data="[{\"n\":1}] \r\n"; good.gapStart=0; good.gapEnd=8; good.failReadOnce=true;
  assert(parse(good,good.data.size())); assert(good.ms>=8);
  Fake early; early.data="[{\"n\":1}]"; early.closeAt=4; assert(!parse(early,early.data.size()));
  Fake stalled; stalled.data="[{\"n\":1}]"; stalled.gapEnd=999; assert(!parse(stalled,stalled.data.size())); assert(stalled.ms==20);
  Fake trailing; trailing.data="[{\"n\":1}] X"; assert(!parse(trailing,trailing.data.size()));
  for (const std::string& valid : {std::string("{}"), std::string("[]"), std::string("true"),
                                  std::string("null"), std::string("12"), std::string("\"abc\"")}) {
    Fake suffix; suffix.data=valid+"X"; assert(!parse(suffix,suffix.data.size(),20,100,false));
    Fake suffix2; suffix2.data=valid+"{}"; assert(!parse(suffix2,suffix2.data.size(),20,100,false));
  }
  Fake missing; missing.data="[{\"n\":1}"; assert(!parse(missing,missing.data.size()));
  Fake announced; announced.data="[{\"n\":1}]"; announced.closeAt=announced.data.size(); assert(!parse(announced,announced.data.size()+1));
  Fake slow; slow.data="[{\"n\":1}]"; slow.gapEnd=10; assert(!parse(slow,slow.data.size(),30,7)); assert(slow.ms==7);
  Fake blocked; blocked.data="[]"; blocked.readDelay=80; assert(!parse(blocked,blocked.data.size(),90,70));
  Fake blockedAvailable; blockedAvailable.data="[]"; blockedAvailable.availableDelay=80; assert(!parse(blockedAvailable,blockedAvailable.data.size(),90,70));
  Fake wrap; wrap.data="[]"; wrap.ms=UINT32_MAX-1; wrap.failReadOnce=true;
  assert(parse(wrap,wrap.data.size(),20,100));
  Fake large; large.data="[\""+std::string(600,'a')+"\"]";
  assert(parse(large,large.data.size(),20,100)); assert(large.ms>=2);
  Fake empty; assert(!parse(empty,0));
  Fake tooLarge; tooLarge.data="[]"; assert(!parse(tooLarge,65537));
  Fake extra; extra.data="[1,2]"; assert(!parse(extra,extra.data.size()-1));
  std::cout << "bounded stream reader passed\n";
}
