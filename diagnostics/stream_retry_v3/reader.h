#pragma once
#include <cstddef>
#include <cstdint>
namespace stream_retry_v3 {
inline bool equalAsciiCase(const char* a, const char* b) {
  if (!a || !b) return false;
  for (; *a && *b; ++a, ++b) {
    char x = *a, y = *b;
    if (x >= 'A' && x <= 'Z') x = char(x - 'A' + 'a');
    if (y >= 'A' && y <= 'Z') y = char(y - 'A' + 'a');
    if (x != y) return false;
  }
  return !*a && !*b;
}
template<class Http> size_t validHeaders(Http& http, bool requireEtag) {
  size_t length = 0; unsigned lengths = 0, encodings = 0, etags = 0;
  for (int i=0; i<http.headers(); ++i) {
    const auto name = http.headerName(i); const auto value = http.header(i);
    if (equalAsciiCase(name.c_str(), "Transfer-Encoding")) return 0;
    if (equalAsciiCase(name.c_str(), "Content-Encoding")) {
      if (++encodings != 1 || !equalAsciiCase(value.c_str(), "identity")) return 0;
    }
    if (equalAsciiCase(name.c_str(), "ETag")) {
      if (++etags != 1 || value.length() == 0) return 0;
    }
    if (!equalAsciiCase(name.c_str(), "Content-Length")) continue;
    if (++lengths != 1 || value.length() == 0 || value.length() > 5) return 0;
    for (size_t j=0; j<value.length(); ++j) {
      const char c=value.c_str()[j]; if (c < '0' || c > '9') return 0;
      length=length*10+size_t(c-'0');
      if (length > 65536) return 0;
    }
  }
  if (lengths != 1 || !length || (requireEtag && etags != 1) ||
      http.getSize() < 0 || size_t(http.getSize()) != length) return 0;
  return length;
}
template<class C, class Clock, class Yield> class Reader {
 public:
  // Only fixed-length identity-encoded responses are supported; callers must
  // verify HTTP status and framing headers before constructing this reader.
  Reader(C& client, size_t length, uint32_t start, uint32_t idleMs, uint32_t totalMs, Clock clock, Yield yield)
      : client_(client), remaining_(length), start_(start), lastByte_(start), idleMs_(idleMs),
        totalMs_(totalMs), clock_(clock), yield_(yield), sinceYield_(0), failed_(length == 0 || length > 65536 ||
        idleMs == 0 || totalMs == 0) {}
  int read() {
    if (failed_ || !remaining_) return -1;
    while (true) {
      const uint32_t now = clock_();
      if (uint32_t(now - start_) >= totalMs_ || uint32_t(now - lastByte_) >= idleMs_) {
        failed_ = true; return -1;
      }
      const int available = client_.available();
      const uint32_t afterAvailable = clock_();
      if (uint32_t(afterAvailable - start_) >= totalMs_ || uint32_t(afterAvailable - lastByte_) >= idleMs_) {
        failed_ = true; return -1;
      }
      if (available < 0) { failed_ = true; return -1; }
      if (available > 0) {
        uint8_t b = 0;
        const int got = client_.read(&b, 1);
        const uint32_t afterRead = clock_();
        if (uint32_t(afterRead - start_) >= totalMs_ || uint32_t(afterRead - lastByte_) >= idleMs_) {
          failed_ = true; return -1;
        }
        if (got == 1) {
          --remaining_; lastByte_ = afterRead;
          if (++sinceYield_ >= 256) {
            sinceYield_ = 0; yield_();
            const uint32_t afterYield = clock_();
            if (uint32_t(afterYield - start_) >= totalMs_ || uint32_t(afterYield - lastByte_) >= idleMs_) {
              failed_ = true; return -1;
            }
          }
          return b;
        }
        if (got > 1) { failed_ = true; return -1; }
      }
      if (!client_.connected()) { failed_ = true; return -1; }
      yield_();
    }
  }
  size_t readBytes(char* buffer, size_t length) {
    if (!buffer && length) { failed_ = true; return 0; }
    size_t readCount = 0;
    while (readCount < length) {
      const int c = read();
      if (c < 0) break;
      buffer[readCount++] = static_cast<char>(c);
    }
    return readCount;
  }
  bool finish() {
    while (!failed_ && remaining_) {
      const int c = read();
      if (c < 0 || (c != ' ' && c != '\t' && c != '\n' && c != '\r')) {
        failed_ = true; break;
      }
    }
    const uint32_t now = clock_();
    return !failed_ && remaining_ == 0 && uint32_t(now - start_) < totalMs_ &&
        uint32_t(now - lastByte_) < idleMs_;
  }
 private:
  C& client_; size_t remaining_; uint32_t start_, lastByte_, idleMs_, totalMs_;
  Clock clock_; Yield yield_; uint16_t sinceYield_; bool failed_;
};
}
