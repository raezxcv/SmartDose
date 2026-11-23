"""Offline schedule-query memory tests; never contacts hardware or Firebase."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'SmartDose_Pi_ConfigProbeV2' / 'SmartDose_Pi_ConfigProbeV2.ino'
CANDIDATE = Path(os.environ.get('SMARTDOSE_SCHEDULE_CANDIDATE', str(ROOT / 'SmartDose_Pi_ScheduleMemoryCandidate' / 'SmartDose_Pi_ScheduleMemoryCandidate.ino')))


def function(source, name):
    import re
    matches = list(re.finditer(r'(?m)^\s*(?:bool|void|int|uint64_t)\s+(' + re.escape(name) + r'\s*\([^;{}]*\)\s*\{)', source))
    if len(matches) != 1:
        raise ValueError(f'{name} definition not found uniquely')
    start = matches[0].start(1)
    at = source.index('{', start)
    depth = 0
    for i in range(at, len(source)):
        if source[i] == '{': depth += 1
        elif source[i] == '}':
            depth -= 1
            if depth == 0:
                return source[start:i+1]
    raise ValueError('function body unterminated')


class ScheduleDeferredTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = (CANDIDATE if CANDIDATE.exists() else BASE).read_text(encoding='utf-8')

    def test_schedule_does_not_hold_full_response_pool_during_request(self):
        scan = function(self.source, 'checkAndExecuteDueSchedules')
        query = function(self.source, 'cloudRunQuery')
        self.assertIn('DynamicJsonDocument schedules(0)', scan)
        self.assertRegex(query, r'http\.POST\(body\)[\s\S]*?response\s*=\s*DynamicJsonDocument\(deferredCapacity\)')

    def test_actual_schedule_guards_and_worker_cadence(self):
        # Reuse the repository's actual-C++ guard harness against this isolated
        # candidate; the original harness still points to a retired sketch.
        test_file = ROOT / 'tools/test-firmware-schedules.py'
        source = test_file.read_text(encoding='utf8')
        before = 'workspace / "SmartDose.ino"'
        after = 'workspace / "' + CANDIDATE.relative_to(ROOT).as_posix() + '"'
        self.assertEqual(source.count(before), 1)
        wrapper = ('from pathlib import Path\n'
                   'p=Path(' + repr(str(test_file)) + ')\n'
                   's=p.read_text(encoding="utf8").replace(' + repr(before) + ',' + repr(after) + ')\n'
                   'exec(compile(s,str(p),"exec"),{"__file__":str(p),"__name__":"__main__"})\n')
        result = subprocess.run([sys.executable, '-c', wrapper], cwd=ROOT,
                                capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('29 guard cases', result.stdout)
        self.assertIn('4 cloud-loop cadence cases', result.stdout)

    def test_actual_local_journal_rejects_duplicate_and_failed_write(self):
        import re
        compiler = next((ROOT / '.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'))
        node = shutil.which('node')
        if not node:
            self.skipTest('node is unavailable')
        def struct(name):
            match = re.search(r'\bstruct\s+' + name + r'\s*\{[^{}]*\};', self.source)
            if not match:
                raise AssertionError(name + ' missing')
            return match.group(0)
        cpp = r'''
using uint8_t=unsigned char; using uint32_t=unsigned int; using uint64_t=unsigned long long; using size_t=unsigned long;
namespace std {template<class T> class initializer_list { const T* p; size_t n; public:
 constexpr initializer_list():p(nullptr),n(0){} constexpr const T* begin()const{return p;}
 constexpr const T* end()const{return p+n;} constexpr size_t size()const{return n;} };}
size_t strlen(const char* s){size_t n=0;while(s[n])n++;return n;}
size_t strlcpy(char* d,const char* s,size_t cap){size_t n=strlen(s);if(cap){size_t i=0;for(;i<n&&i+1<cap;i++)d[i]=s[i];d[i]=0;}return n;}
const uint8_t OFFLINE_SCHEDULE_LIMIT=50; const long LOCAL_OFFSET_SECONDS=28800;
''' + struct('ScheduleJournalEntry') + '\n' + struct('ScheduleJournal') + r'''
struct String {const char* s; String(const char* x):s(x){} const char* c_str()const{return s;} bool isEmpty()const{return !s||!s[0];}};
String localPatientUid("patient-a"),DEVICE_ID("SD-0124");
ScheduleJournal scheduleJournal={},stored={};
bool preferencesReady=true,localScheduleJournalHealthy=true,localAutomaticPaused=false;
struct FakePreferences { bool writable=true; int writes=0;
 size_t putBytes(const char*,const void* src,size_t count){writes++;if(!writable)return 0;stored=*static_cast<const ScheduleJournal*>(src);return count;}
 size_t putBool(const char*,bool){return writable?1:0;}
} localPreferences;
void showLocalNotice(const char*,const char*,uint32_t){}
bool persistAutomaticPause(bool);
''' + 'uint64_t ' + function(self.source, 'workflowDoseKey') + '\n' + \
    'int ' + function(self.source, 'scheduleJournalSlot') + '\n' + \
    'bool ' + function(self.source, 'claimLocalSchedule') + '\n' + \
    'bool ' + function(self.source, 'persistAutomaticPause') + r'''
extern "C" int run_journal() {
 const uint32_t utc=1800000000U;
 if(!claimLocalSchedule("dose-a",utc))return 1;
 if(claimLocalSchedule("dose-a",utc))return 2;
 scheduleJournal={}; scheduleJournal=stored; // simulated reboot: durable journal survives
 if(claimLocalSchedule("dose-a",utc))return 3;
 if(!claimLocalSchedule("dose-a",utc+86400U))return 4;
 localPatientUid=String("patient-b");
 if(!claimLocalSchedule("dose-a",utc+86400U))return 5;
 scheduleJournal={};stored={};localPreferences.writable=false;localAutomaticPaused=false;localScheduleJournalHealthy=true;
 if(claimLocalSchedule("dose-b",utc))return 6;
 if(!localAutomaticPaused||localScheduleJournalHealthy)return 7;
 for(int i=0;i<50;i++)if(scheduleJournal.entries[i].key)return 8;
 localPreferences.writable=true;localAutomaticPaused=false;localScheduleJournalHealthy=true;
 const uint32_t day=(uint64_t(utc)+LOCAL_OFFSET_SECONDS)/86400ULL;
 for(int i=0;i<50;i++){scheduleJournal.entries[i].key=i+1;scheduleJournal.entries[i].localDay=day;}
 int writes=localPreferences.writes;
 if(claimLocalSchedule("new-dose",utc))return 9;
 if(localPreferences.writes!=writes)return 10;
 if(!claimLocalSchedule("new-dose",utc+86400U))return 11;
 return 0;
}
'''
        js = r'''const fs=require('fs');let mem;const env={memcpy:(d,s,n)=>{new Uint8Array(mem.buffer).copyWithin(d,s,s+n);return d},memset:(d,c,n)=>{new Uint8Array(mem.buffer).fill(c,d,d+n);return d}};WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{env}).then(({instance})=>{mem=instance.exports.memory;const r=instance.exports.run_journal();if(r)throw Error('journal case '+r);console.log('Actual local journal: duplicate, reboot, owner, storage-failure and full-journal checks passed');}).catch(e=>{console.error(e.message);process.exit(1)});'''
        with tempfile.TemporaryDirectory() as tmp:
            source, binary = (Path(tmp) / n for n in ('journal.cpp', 'journal.wasm'))
            source.write_text(cpp, encoding='utf8')
            build = subprocess.run([str(compiler),'--target=wasm32-unknown-unknown','-nostdlib',
                '-fno-exceptions','-fno-rtti','-fno-stack-protector','-std=c++11',
                '-Wl,--no-entry','-Wl,--export=run_journal','-Wl,--export-memory',
                '-Wl,--allow-undefined',str(source),'-o',str(binary)],capture_output=True,text=True,timeout=90)
            self.assertEqual(build.returncode,0,build.stderr)
            result=subprocess.run([node,'-e',js,str(binary)],capture_output=True,text=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertIn('checks passed',result.stdout)

    def test_actual_query_against_arduinojson_six_and_fake_network(self):
        compiler = next((ROOT / '.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'))
        pico = ROOT / '.tools/arduino-data/packages/esp32/tools/esp-x32/2507/picolibc/include'
        headers = ROOT / '.tools/arduino-user/libraries/ArduinoJson/src'
        node = shutil.which('node')
        if not node:
            self.skipTest('node is unavailable')
        # This is the actual query body, compiled with the real ArduinoJson6;
        # only transport, heap and Arduino String are replaced by deterministic
        # fakes. No dose or Firebase request is made.
        query = 'bool ' + function(self.source, 'cloudRunQuery') + '\n'
        cpp = r'''
#define ARDUINOJSON_ENABLE_STD_STREAM 0
#define ARDUINOJSON_ENABLE_STD_STRING 0
#include <ArduinoJson.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
namespace std {
template<class T> class initializer_list {
  const T* data_; size_t size_;
 public:
  constexpr initializer_list() : data_(nullptr), size_(0) {}
  constexpr const T* begin() const { return data_; }
  constexpr const T* end() const { return data_+size_; }
  constexpr size_t size() const { return size_; }
};
}
static char input[100000], sent[8192];
alignas(16) static unsigned char arena[600000];
static unsigned arena_used, sizes[128], active[128], ptrs[128], alloc_count;
static int scenario_http, scenario_connected, scenario_fail49, post_seen_49, alloc49, ends, parse_failures, calls;
extern "C" void* malloc(size_t n) {
 if (!n) return nullptr;
 if (n == 49152) { alloc49++; if (scenario_fail49) return nullptr; }
 unsigned aligned=(unsigned(n)+15U)&~15U;
 if (arena_used+aligned>sizeof(arena) || alloc_count>=128) return nullptr;
 unsigned i=alloc_count++; sizes[i]=unsigned(n); active[i]=1;
 ptrs[i]=arena_used; void* p=arena+arena_used; arena_used+=aligned; return p;
}
extern "C" void free(void* p) {
 for (unsigned i=0;i<alloc_count;i++) if (p==arena+ptrs[i]) { active[i]=0; return; }
}
extern "C" void* realloc(void* p, size_t n) {
 if (!p) return malloc(n);
 unsigned old=0; for (unsigned i=0;i<alloc_count;i++) if (p==arena+ptrs[i] && active[i]) { old=sizes[i]; break; }
 void* result=malloc(n); if (!result) return nullptr;
 memcpy(result,p,old<n?old:n); free(p); return result;
}
struct String {
 char data_[8192]; size_t size_;
 String():data_{},size_(0) {}
 String(const char* s):data_{},size_(0) { assign(s); }
 void assign(const char* s) { size_=strlen(s); if(size_>=sizeof(data_))size_=sizeof(data_)-1; memcpy(data_,s,size_);data_[size_]=0; }
 const char* c_str() const { return data_; }
 size_t length() const { return size_; }
 bool operator==(const char* rhs) const { return strcmp(data_,rhs)==0; }
};
String operator+(const String& lhs,const char* rhs) { String s; s.assign(lhs.c_str()); size_t n=strlen(rhs); if(s.size_+n<sizeof(s.data_)){memcpy(s.data_+s.size_,rhs,n+1);s.size_+=n;} return s; }
size_t serializeJson(const ArduinoJson::JsonDocument& doc,String& out) {
 size_t n=ArduinoJson::serializeJson(doc,out.data_,sizeof(out.data_));out.size_=strlen(out.data_);return n;
}
static const String FS_BASE("https://firestore.invalid/documents");
static const String DEVICE_ID("SD-0124");
struct WiFiClientSecure {};
struct HTTPClient {
 void addHeader(const char*,const char*) {}
 int POST(const String& value) {
  calls++; for(unsigned i=0;i<alloc_count;i++) if(active[i] && sizes[i]>=49152) post_seen_49=1;
  strncpy(sent,value.c_str(),sizeof(sent)-1); sent[sizeof(sent)-1]=0; return scenario_http;
 }
 const char* getStream() { return input; }
 void end() { ends++; }
};
bool beginFirebaseRequest(HTTPClient&,WiFiClientSecure&,const String&) { return scenario_connected; }
void checkFirebaseAuthResponse(int) {}
void piGatewayRecordParseFailure() { parse_failures++; }
bool cloudRunQuery(const String&,const String&,DynamicJsonDocument&,const char*,bool,size_t=0);
''' + query + r'''
extern "C" char* input_buffer() { return input; }
extern "C" const char* request_body() { return sent; }
extern "C" int run_case(int isSchedule,int code,int connected,int fail49,int expectedOk,int expectedRows) {
 arena_used=alloc_count=0; memset(active,0,sizeof(active)); memset(sent,0,sizeof(sent));
 scenario_http=code; scenario_connected=connected; scenario_fail49=fail49;
 post_seen_49=alloc49=ends=parse_failures=calls=0;
 {
  DynamicJsonDocument response(isSchedule?0:16384);
  bool ok = isSchedule ? cloudRunQuery(String("schedules"),String("owner"),response,nullptr,true,49152)
                       : cloudRunQuery(String("sms_queue"),String("owner"),response,"pending",false);
  if(int(ok)!=expectedOk) return 1;
  if(isSchedule && post_seen_49) return 2;
  if(!isSchedule && alloc49) return 3;
  if(ok && (!response.is<JsonArray>() || int(response.as<JsonArray>().size())!=expectedRows)) return 4;
  if(connected && ends != 1) return 5;
  if(!connected && ends != 0) return 6;
  if(isSchedule && code!=200 && alloc49) return 7;
  if(connected && calls!=1) return 8;
 }
 for(unsigned i=0;i<alloc_count;i++) if(active[i]) return 9;
 return 0;
}
'''
        js = r'''
const fs=require('fs'); let mem;
const env={
 memcpy:(d,s,n)=>{new Uint8Array(mem.buffer).copyWithin(d,s,s+n);return d},
 memmove:(d,s,n)=>{new Uint8Array(mem.buffer).copyWithin(d,s,s+n);return d},
 memset:(d,c,n)=>{new Uint8Array(mem.buffer).fill(c,d,d+n);return d},
 strlen:(p)=>{const a=new Uint8Array(mem.buffer);let n=0;while(a[p+n])n++;return n},
 strcmp:(a,b)=>{const x=new Uint8Array(mem.buffer);while(x[a]&&x[a]===x[b]){a++;b++}return x[a]-x[b]},
 strncpy:(d,s,n)=>{const a=new Uint8Array(mem.buffer);let i=0;for(;i<n&&a[s+i];i++)a[d+i]=a[s+i];for(;i<n;i++)a[d+i]=0;return d},
 memcmp:(a,b,n)=>{const x=new Uint8Array(mem.buffer);for(let i=0;i<n;i++)if(x[a+i]!==x[b+i])return x[a+i]-x[b+i];return 0}
};
WebAssembly.instantiate(fs.readFileSync(process.argv[2]),{env}).then(({instance})=>{
 const e=instance.exports; mem=e.memory;
 function get(p){let a=new Uint8Array(mem.buffer),s='';for(;a[p];p++)s+=String.fromCharCode(a[p]);return s;}
 function check(name,data,schedule,http,connected,fail,ok,rows){
  const a=new TextEncoder().encode(data+'\0');new Uint8Array(mem.buffer,e.input_buffer(),a.length).set(a);
  const r=e.run_case(schedule,http,connected,fail,ok,rows);if(r)throw Error(name+': '+r);
  if(connected){const q=JSON.parse(get(e.request_body())).structuredQuery;
   if(q.from[0].collectionId!==(schedule?'schedules':'sms_queue'))throw Error(name+': collection');
   if(q.limit!==(schedule?51:20))throw Error(name+': limit');
   const fields=q.where.compositeFilter.filters.map(x=>x.fieldFilter.field.fieldPath).join(',');
   if(fields!==(schedule?'patientUid,isActive,deviceId':'patientUid,status'))throw Error(name+': filters');
   if(schedule && q.select.fields.map(x=>x.fieldPath).join(',')!==
      'patientUid,deviceId,compCode,compartment,medicationName,dosage,frequency,isActive,scheduledTime')throw Error(name+': projection');
   if(!schedule && q.select)throw Error(name+': SMS projection changed');
  }
 }
 const rows=n=>Array.from({length:n},(_,i)=>({document:{name:'projects/p/databases/(default)/documents/schedules/'+('s'.repeat(123)+String(i).padStart(5,'0')),updateTime:'2026-11-18T00:00:00Z',fields:{patientUid:{stringValue:'p'.repeat(128)},deviceId:{stringValue:'SD-0124'},compCode:{stringValue:'C7'},medicationName:{stringValue:'m'.repeat(75)+String(i).padStart(5,'0')},dosage:{stringValue:'d'.repeat(75)+String(i).padStart(5,'0')},frequency:{stringValue:'daily'},isActive:{booleanValue:true},scheduledTime:{timestampValue:'2026-11-18T00:00:00Z'}}}}));
 for(const n of [0,1,50,51])check('schedule '+n,JSON.stringify(rows(n)),1,200,1,0,1,n);
 check('allocation failure','[]',1,200,1,1,0,0);
 check('HTTP failure','[]',1,403,1,0,0,0);
 check('connection failure','[]',1,0,0,0,0,0);
 check('truncated','[{',1,200,1,0,0,0);
 check('oversized',JSON.stringify([{x:'X'.repeat(60000)}]),1,200,1,0,0,0);
 check('SMS unchanged','[{"document":{}}]',0,200,1,0,1,1);
 check('SMS HTTP failure','[]',0,403,1,0,0,0);
 console.log('Actual query / ArduinoJson6: 11 simulated network and memory cases passed');
}).catch(e=>{console.error(e.message);process.exit(1)});
'''
        with tempfile.TemporaryDirectory() as tmp:
            source, binary, runner = (Path(tmp) / name for name in ('query.cpp', 'query.wasm', 'run.cjs'))
            source.write_text(cpp, encoding='utf-8')
            runner.write_text(js, encoding='utf-8')
            build = subprocess.run([str(compiler), '--target=wasm32-unknown-unknown', '-nostdlib',
                '-fno-exceptions', '-fno-rtti', '-fno-stack-protector', '-std=c++11',
                '-D__IEEE_LITTLE_ENDIAN', '-I', str(pico), '-I', str(headers),
                '-Wl,--no-entry', '-Wl,--export=run_case', '-Wl,--export=input_buffer',
                '-Wl,--export=request_body', '-Wl,--export-memory', '-Wl,--initial-memory=4194304',
                '-Wl,-z,stack-size=1048576', '-Wl,--allow-undefined', str(source), '-o', str(binary)],
                capture_output=True, text=True, timeout=90)
            self.assertEqual(build.returncode, 0, build.stderr)
            test = subprocess.run([node, str(runner), str(binary)], capture_output=True, text=True, timeout=40)
            self.assertEqual(test.returncode, 0, test.stdout + test.stderr)
            self.assertIn('11 simulated network and memory cases passed', test.stdout)


if __name__ == '__main__':
    unittest.main()
