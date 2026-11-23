"""Compare the diagnostic stream against the original ArduinoJson stream offline."""
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'SmartDose_Pi_ByteCountProbe/SmartDose_Pi_ByteCountProbe.ino'
BUILD = ROOT / '.tools/build-bytecount-native'
ZIG = ROOT / '.tools/ziglang/ziglang/zig.exe'
JSON = ROOT / '.tools/arduino-user/libraries/ArduinoJson/src'


class StreamTests(unittest.TestCase):
    def test_original_and_counted_stream_have_identical_parser_results(self):
        text = SOURCE.read_text(encoding='utf8')
        start = text.index('class BatchCountingStream : public Stream {')
        end = text.index('\n};', start) + len('\n};')
        wrapper = text[start:end]
        BUILD.mkdir(parents=True, exist_ok=True)
        (BUILD / 'Arduino.h').write_text('''#pragma once
#include <cstddef>
#include <cstdint>
class Print { public: virtual ~Print() {} virtual size_t write(uint8_t)=0; virtual size_t write(const uint8_t* p,size_t n) {size_t i=0; for(;i<n;i++) if(!write(p[i])) break; return i;} };
class Printable { public: virtual ~Printable() {} virtual size_t printTo(Print&) const=0; };
class Stream : public Print { public: virtual ~Stream() {} virtual int available()=0;
virtual int read()=0; virtual int peek()=0; virtual size_t write(uint8_t)=0;
virtual size_t readBytes(char*,size_t)=0;
virtual size_t readBytes(uint8_t* p,size_t n) {return readBytes((char*)p,n);} };
''')
        harness = r'''#include <Arduino.h>
#define ARDUINOJSON_ENABLE_ARDUINO_STREAM 1
#include <ArduinoJson.h>
#include <string>
#include <vector>
#include <cstdio>
#include <cstdlib>
''' + wrapper + r'''
struct Fake : Stream {
 std::string data; size_t pos=0, limit; std::vector<size_t> calls;
 Fake(std::string s,size_t l):data(s),limit(l){}
 int available() override {return int(data.size()-pos);}
 int read() override {return pos<data.size()? (unsigned char)data[pos++] : -1;}
 int peek() override {return pos<data.size()? (unsigned char)data[pos] : -1;}
 size_t write(uint8_t) override {return 0;}
 size_t readBytes(char *p,size_t n) override {
   calls.push_back(n); size_t k=0;
   while (k<n && pos<data.size() && pos<limit) p[k++]=data[pos++];
   return k;
 }
};
// Emulates the core's temporary TLS no-data -> -1 -> readBytes returns zero.
// Virtual ticks model elapsed time deterministically without real network access.
struct Delayed : Stream {
 std::string data; size_t pos=0, split, start, now=0; bool never;
 Delayed(std::string s,size_t p,size_t t,bool n=false):data(s),split(p),start(t),never(n){}
 int available() override { return pos<data.size() && (pos<split || (!never && now>=start)); }
 int read() override { return available() ? (unsigned char)data[pos++] : -1; }
 int peek() override { return available() ? (unsigned char)data[pos] : -1; }
 size_t write(uint8_t) override { return 0; }
 size_t readBytes(char *p,size_t n) override { size_t i=0; while(i<n) {int c=read();if(c<0)break;p[i++]=char(c);}return i; }
};
// Host-only hypothesis test: never retransmits a request; one bounded read.
struct PollingTrial : Stream {
 Delayed &source; size_t deadline;
 PollingTrial(Delayed &s,size_t d):source(s),deadline(d){}
 int available() override {return source.available();}
 int read() override {return source.read();}
 int peek() override {return source.peek();}
 size_t write(uint8_t c) override {return source.write(c);}
 size_t readBytes(char *p,size_t n) override {
   size_t i=0; while(i<n && source.now<deadline) {
     if(source.available()) {int c=source.read();if(c>=0)p[i++]=char(c);}
     else ++source.now;
   } return i;
 }
};
void check(const std::string &s, size_t limit, size_t capacity) {
 Fake raw(s,limit), wrapped(s,limit); DynamicJsonDocument a(capacity), b(capacity);
 auto x=deserializeJson(a,static_cast<Stream&>(raw)); BatchCountingStream count(wrapped);
 auto y=deserializeJson(b,count);
 if(x.code()!=y.code() || a.overflowed()!=b.overflowed() || raw.pos!=wrapped.pos || raw.calls!=wrapped.calls || count.bytes()!=wrapped.pos) {
   std::fprintf(stderr,"stream comparison failed\n");std::exit(1);
 }
}
int main() {
 std::string valid="[{\"found\":{\"slot\":1}},{\"found\":{\"slot\":2}}]";
 check(valid,valid.size(),4096); check("",0,4096);
 for(size_t i=0;i<valid.size();i++) check(valid,i,4096);
 check(std::string("{\"v\":\"")+std::string(1000,'x')+"\"}",2000,64);
 Fake f("abc",3); BatchCountingStream c(f); char b[4]={};
 if(c.readBytes(b,2)!=2 || c.bytes()!=2 || c.read()!='c' || c.bytes()!=3 || c.peek()!=-1) return 2;
 Delayed interrupted(valid,15,3); DynamicJsonDocument interruptedDoc(4096);
 if(deserializeJson(interruptedDoc,static_cast<Stream&>(interrupted)).code()!=DeserializationError::IncompleteInput) return 3;
 Delayed delayed(valid,15,3); PollingTrial trial(delayed,10); DynamicJsonDocument recovered(4096);
 if(deserializeJson(recovered,trial) || delayed.now!=3 || delayed.pos!=valid.size()) return 4;
 Delayed stopped(valid,15,3,true); PollingTrial bounded(stopped,10); DynamicJsonDocument partial(4096);
 if(deserializeJson(partial,bounded).code()!=DeserializationError::IncompleteInput || stopped.now!=10) return 5;
 std::puts("ArduinoJson 6 stream comparisons passed");
}
'''
        src, exe = BUILD / 'test.cpp', BUILD / 'test.exe'
        src.write_text(harness, encoding='utf8')
        build = subprocess.run([str(ZIG), 'c++', '-std=c++17', '-O0', '-I', str(BUILD), '-I', str(JSON), str(src), '-o', str(exe)], capture_output=True, text=True, timeout=180)
        self.assertEqual(build.returncode, 0, build.stderr)
        run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn('comparisons passed', run.stdout)

if __name__ == '__main__': unittest.main()
