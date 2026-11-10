#!/usr/bin/env python3
"""Execute actual RTC-cache/journal and local-SMS code with fake NVS/queues.

No serial connection, network, motor movement, or real SMS is used.
"""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys


def main():
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("workflow_boundary", root / "tools/test-firmware-local.py")
    parser = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = parser
    spec.loader.exec_module(parser)
    source = (root / "SmartDose.ino").read_text(encoding="utf-8-sig")
    tokens = parser.tokens_for(source)
    pairs = parser.matching_pairs(tokens)
    functions = parser.functions_for(tokens)

    def declaration(kind, name):
        for i, token in enumerate(tokens[:-2]):
            if token.value != kind or tokens[i + 1].value != name:
                continue
            start = i + 2
            while tokens[start].value not in ("{", ";"):
                start += 1
            if tokens[start].value == "{":
                return source[token.offset:tokens[pairs[start]].offset + 1] + ";\n"
        raise ValueError("Missing actual declaration: " + name)

    def function(name, result):
        part = functions[name]
        return result + " " + source[part.name_offset:part.brace_end + 1] + "\n"

    cpp = r'''
using uint8_t=unsigned char; using uint32_t=unsigned int; using uint64_t=unsigned long long;
using size_t=unsigned long;
#define offsetof(type,member) __builtin_offsetof(type,member)
namespace std { template<class T> class initializer_list {
  const T* p; size_t n;
  constexpr initializer_list(const T* a,size_t b):p(a),n(b){}
public: constexpr const T* begin()const{return p;} constexpr const T* end()const{return p+n;}
}; }
extern "C" void* memcpy(void* d,const void* s,size_t n){auto* a=(uint8_t*)d;auto*b=(const uint8_t*)s;for(size_t i=0;i<n;i++)a[i]=b[i];return d;}
extern "C" void* memset(void*d,int c,size_t n){auto*a=(uint8_t*)d;for(size_t i=0;i<n;i++)a[i]=(uint8_t)c;return d;}
size_t strlen(const char*s){size_t n=0;while(s[n])n++;return n;}
int strcmp(const char*a,const char*b){while(*a&&*a==*b){a++;b++;}return (uint8_t)*a-(uint8_t)*b;}
size_t strlcpy(char*d,const char*s,size_t n){size_t len=strlen(s);if(n){size_t count=len<n-1?len:n-1;memcpy(d,s,count);d[count]=0;}return len;}
int snprintf(char*out,size_t cap,const char*fmt,...){
 __builtin_va_list args;__builtin_va_start(args,fmt);size_t n=0;
 for(size_t i=0;fmt[i];i++){
  if(fmt[i]!='%'){if(n+1<cap)out[n]=fmt[i];n++;continue;}
  i++;int pad=0;while(fmt[i]>='0'&&fmt[i]<='9'){pad=pad*10+fmt[i++]-'0';}
  bool lng=fmt[i]=='l';if(lng)i++;
  const char*text=nullptr;char digits[40];
  if(fmt[i]=='s')text=__builtin_va_arg(args,const char*);
  else {unsigned long value=lng?__builtin_va_arg(args,unsigned long):(unsigned long)__builtin_va_arg(args,unsigned int);
   unsigned base=fmt[i]=='x'?16:10;int count=0;do{digits[count++]="0123456789abcdef"[value%base];value/=base;}while(value);
   while(count<pad)digits[count++]='0';for(int a=0,b=count-1;a<b;a++,b--){char t=digits[a];digits[a]=digits[b];digits[b]=t;}digits[count]=0;text=digits;}
  for(size_t j=0;text&&text[j];j++){if(n+1<cap)out[n]=text[j];n++;}
 }
 if(cap)out[n<cap?n:cap-1]=0;__builtin_va_end(args);return (int)n;
}
class String {char data[768]={}; public:
 String(){} String(const char*s){strlcpy(data,s?s:"",sizeof(data));}
 String(int value){snprintf(data,sizeof(data),"%d",(unsigned)value);}
 const char*c_str()const{return data;} bool isEmpty()const{return !data[0];}
};
String operator+(const String&a,const String&b){char value[768];snprintf(value,sizeof(value),"%s%s",a.c_str(),b.c_str());return String(value);}
const uint8_t OFFLINE_SCHEDULE_LIMIT=50,OFFLINE_CONTACT_LIMIT=4,LOCAL_OUTBOX_CAPACITY=4;
const uint32_t LOCAL_OFFSET_SECONDS=28800;
'''
    for kind, name in [("enum", "HardwareRequestKind"), ("enum", "SmsOutcome")]:
        cpp += declaration(kind, name)
    for name in ["CachedSchedule", "ScheduleCacheUpdate", "ScheduleJournalEntry", "ScheduleJournal",
                 "ContactCacheUpdate", "OfflineSmsAlert", "OfflineSmsState", "CloudStatus", "HardwareRequest",
                 "SmsJob", "SmsResult"]:
        cpp += declaration("struct", name)
    cpp += r'''
struct Logger{void println(const char*){}} Serial;
struct StoredValue{char key[24];uint8_t data[4096];size_t size;};
struct TestPreferences{
 StoredValue values[64]={};bool writable=true;int failAt=0,writes=0;
 int find(const char*key){for(int i=0;i<64;i++)if(values[i].key[0]&&!strcmp(values[i].key,key))return i;return -1;}
 size_t putBytes(const char*key,const void*data,size_t size){writes++;if(!writable||(failAt&&writes==failAt)||size>4096)return 0;
  int i=find(key);if(i<0)for(int j=0;j<64;j++)if(!values[j].key[0]){i=j;break;}
  if(i<0)return 0;strlcpy(values[i].key,key,24);memcpy(values[i].data,data,size);values[i].size=size;return size;}
 size_t getBytesLength(const char*key){int i=find(key);return i<0?0:values[i].size;}
 size_t getBytes(const char*key,void*out,size_t size){int i=find(key);if(i<0)return 0;size_t n=values[i].size<size?values[i].size:size;memcpy(out,values[i].data,n);return n;}
 size_t putBool(const char*key,bool value){return putBytes(key,&value,1);}
 bool getBool(const char*key,bool fallback){bool value=fallback;getBytes(key,&value,1);return value;}
}localPreferences;
bool preferencesReady=true,localScheduleCacheReady=false,localAutomaticPaused=false,rtcReady=true,isOperationActive=false;
bool activeScheduleContext=false,observedScheduleContext=false;uint32_t activeScheduleDay=0,activeScheduleMinute=0,observedScheduleDay=0,observedScheduleMinute=0;
String DEVICE_ID="SD-0124",localPatientUid="patient-a",activeCommandId;
String pillNames[11],pillDosages[11];bool compartmentConfigured[11]={};
ScheduleCacheUpdate localScheduleCache={},incomingScheduleCache={},queuedCache={};
ScheduleJournal scheduleJournal={};ContactCacheUpdate localContacts={},queuedContacts={};
OfflineSmsState offlineSmsState={};char localSmsOutcome[17]="none";
bool localSmsInFlight=false,localSmsQuarantined=false,offlineOutageNotified=false,smsWorkerReady=true;
int localSmsAlertIndex=-1,localSmsRecipient=-1;
uint32_t lastOfflineScheduleTick=0,localSmsRetryAt[3][4]={},bootNonce=1;
uint32_t clockMs=1000000,utcNow=1800000000,rtcEpoch=1800000000;
unsigned long millis(){return clockMs;} long time(void*){return utcNow;}
struct FakeDate{uint32_t unixtime(){return rtcEpoch;}};
struct FakeRtc{FakeDate now(){return {};}}rtc;
bool readRtcEpoch(uint32_t& value){value=rtcEpoch;return value>=1700000000UL;}
struct FakeOutbox{uint8_t count;}localOutbox={};
CloudStatus status={};
void* scheduleCacheQueue=(void*)1;void* cloudStatusQueue=(void*)2;void* hardwareRequestQueue=(void*)3;
void* contactCacheQueue=(void*)4;void* localSmsJobQueue=(void*)5;void* localSmsResultQueue=(void*)6;
bool cacheQueued=false,contactsQueued=false,hardwarePending=false,smsResultReady=false;
SmsResult queuedResult={};SmsJob lastSmsJob={};int smsJobs=0,physicalActions=0;
int xQueueReceive(void*q,void*out,int){
 if(q==scheduleCacheQueue&&cacheQueued){memcpy(out,&queuedCache,sizeof(queuedCache));cacheQueued=false;return 1;}
 if(q==contactCacheQueue&&contactsQueued){memcpy(out,&queuedContacts,sizeof(queuedContacts));contactsQueued=false;return 1;}
 if(q==localSmsResultQueue&&smsResultReady){memcpy(out,&queuedResult,sizeof(queuedResult));smsResultReady=false;return 1;}return 0;
}
int xQueuePeek(void*q,void*out,int){if(q==cloudStatusQueue){memcpy(out,&status,sizeof(status));return 1;}if(q==hardwareRequestQueue&&hardwarePending)return 1;return 0;}
int xQueueSend(void*q,const void*job,int){if(q!=localSmsJobQueue)return 0;memcpy(&lastSmsJob,job,sizeof(lastSmsJob));smsJobs++;return 1;}
const int pdTRUE=1,WL_CONNECTED=3,WIFI_STA=1;
const char* WIFI_SSID="test-network";const char* WIFI_PASSWORD="test-only";
struct FakeWifi{bool connected=false;int begins=0,modes=0;
 int status(){return connected?WL_CONNECTED:0;}void mode(int){modes++;}
 void persistent(bool){}void setAutoReconnect(bool){}void begin(const char*,const char*){begins++;}
}WiFi;
int ntpCalls=0;void configTime(int,int,const char*,const char*){ntpCalls++;}
void showLocalNotice(const String&,const String&,uint32_t=1200){}
void publishLocalSnapshot(){}
bool executeDispenseCycle(int,int,String,String){physicalActions++;observedScheduleContext=activeScheduleContext;observedScheduleDay=activeScheduleDay;observedScheduleMinute=activeScheduleMinute;return true;}
'''
    for name, result in [("boundedLocalEventString", "bool"), ("workflowMedicationHash", "uint32_t"),
                         ("workflowDoseKey", "uint64_t"), ("cachedScheduleDue", "bool"),
                         ("scheduleJournalSlot", "int"), ("persistAutomaticPause", "bool"),
                         ("claimLocalSchedule", "bool"), ("loadWorkflowScheduleState", "void"),
                         ("applyWorkflowScheduleCache", "void"), ("checkOfflineSchedules", "void"),
                         ("scheduleRequestInWindow", "bool"), ("validOfflinePhone", "bool"), ("localCloudAvailable", "bool"),
                         ("saveOfflineSmsState", "bool"), ("loadOfflineSmsState", "void"),
                         ("queueOfflineSmsAlert", "bool"), ("serviceOfflineSms", "void"), ("connectWiFi", "void")]:
        cpp += function(name, result)
    cpp += r'''
int checks=0;
#define CHECK(value) do{checks++;if(!(value))return checks;}while(0)
void fresh(){
 memset(&localPreferences,0,sizeof(localPreferences));localPreferences.writable=true;
 localScheduleCache={};incomingScheduleCache={};queuedCache={};scheduleJournal={};
 localContacts={};offlineSmsState={};status={};localOutbox={};queuedResult={};lastSmsJob={};
 localPatientUid="patient-a";DEVICE_ID="SD-0124";preferencesReady=true;localScheduleCacheReady=false;
 localAutomaticPaused=false;rtcReady=true;isOperationActive=false;activeScheduleContext=observedScheduleContext=false;cacheQueued=contactsQueued=hardwarePending=smsResultReady=false;
 localSmsInFlight=localSmsQuarantined=offlineOutageNotified=false;localSmsAlertIndex=localSmsRecipient=-1;
 memset(localSmsRetryAt,0,sizeof(localSmsRetryAt));strlcpy(localSmsOutcome,"none",17);
 clockMs=1000000;utcNow=rtcEpoch=1800000000;lastOfflineScheduleTick=0;smsJobs=physicalActions=0;status.lastCloudSuccess=clockMs;
 pillNames[1]="Medication";pillDosages[1]="Entered dosage";compartmentConfigured[1]=true;
}
void cache(){
 queuedCache={};queuedCache.count=1;queuedCache.complete=true;queuedCache.syncedUtc=utcNow-7200;
 strlcpy(queuedCache.patientUid,"patient-a",129);strlcpy(queuedCache.deviceId,"SD-0124",33);
 auto&row=queuedCache.rows[0];row.slot=1;row.frequency=1;row.startUtc=utcNow;
 row.medicationHash=workflowMedicationHash("Medication","Entered dosage");strlcpy(row.id,"schedule-a",129);
 cacheQueued=true;applyWorkflowScheduleCache();
}
void contacts(){
 localContacts={};localContacts.count=1;localContacts.enabled=true;localContacts.syncedUtc=utcNow-7200;
 strlcpy(localContacts.patientUid,"patient-a",129);strlcpy(localContacts.deviceId,"SD-0124",33);
 strlcpy(localContacts.phones[0],"+639000000000",32);
 localPreferences.putBytes("caregiverV2",&localContacts,sizeof(localContacts));
}
void result(SmsOutcome outcome,bool quarantined=false){
 queuedResult={};queuedResult.local=true;queuedResult.sequence=offlineSmsState.sequence;
 queuedResult.outcome=outcome;queuedResult.quarantined=quarantined;smsResultReady=true;
}
extern "C" int run_workflow_tests(){
 checks=0;fresh();cache();CHECK(localScheduleCacheReady);CHECK(localPreferences.getBool("schValid",false));
 CHECK(localPreferences.getBytesLength("sch0")<sizeof(CachedSchedule));
 checkOfflineSchedules();CHECK(physicalActions==1);CHECK(observedScheduleContext&&!activeScheduleContext);CHECK(observedScheduleDay==uint32_t(((uint64_t(utcNow)+LOCAL_OFFSET_SECONDS)/86400ULL)*86400ULL));CHECK(observedScheduleMinute==uint32_t(((uint64_t(utcNow)+LOCAL_OFFSET_SECONDS)%86400ULL)/60ULL));clockMs+=1000;checkOfflineSchedules();CHECK(physicalActions==1);
 localScheduleCache={};scheduleJournal={};localScheduleCacheReady=false;loadWorkflowScheduleState();
 CHECK(localScheduleCacheReady);clockMs+=1000;checkOfflineSchedules();CHECK(physicalActions==1);
 fresh();cache();CHECK(claimLocalSchedule("schedule-a",utcNow));checkOfflineSchedules();CHECK(physicalActions==0);
 fresh();cache();localPreferences.writable=false;checkOfflineSchedules();CHECK(physicalActions==0);
 fresh();cache();localAutomaticPaused=true;checkOfflineSchedules();CHECK(physicalActions==0);
 fresh();cache();status.remotePending=true;checkOfflineSchedules();CHECK(physicalActions==0);
 fresh();cache();hardwarePending=true;checkOfflineSchedules();CHECK(physicalActions==0);
 fresh();cache();status.authenticated=true;checkOfflineSchedules();CHECK(physicalActions==0);
 fresh();cache();localPatientUid="other-patient";checkOfflineSchedules();CHECK(physicalActions==0);
 fresh();cache();pillNames[1]="Different medication";checkOfflineSchedules();CHECK(physicalActions==0);
 fresh();cache();localScheduleCache.syncedUtc=utcNow-86401;checkOfflineSchedules();CHECK(physicalActions==0);
 fresh();cache();localScheduleCache.syncedUtc=utcNow+1;checkOfflineSchedules();CHECK(physicalActions==0);
 fresh();cache();localOutbox.count=3;checkOfflineSchedules();CHECK(physicalActions==0);
 fresh();cache();queuedCache.syncedUtc=utcNow;cacheQueued=true;localPreferences.writes=0;localPreferences.failAt=2;
 applyWorkflowScheduleCache();CHECK(!localScheduleCacheReady);localPreferences.failAt=0;localScheduleCache={};loadWorkflowScheduleState();CHECK(!localScheduleCacheReady);
 fresh();cache();uint32_t bad=1;localPreferences.putBytes("doseJournal",&bad,sizeof(bad));loadWorkflowScheduleState();CHECK(localAutomaticPaused);
 fresh();HardwareRequest request={};request.scheduledDay=((uint64_t(utcNow)+28800)/86400)*86400;
 request.scheduledMinute=((uint64_t(utcNow)+28800)%86400)/60;
 CHECK(scheduleRequestInWindow(request,utcNow));CHECK(!scheduleRequestInWindow(request,utcNow+300));
 CHECK(!scheduleRequestInWindow(request,utcNow+86400));request.scheduledMinute=1440;CHECK(!scheduleRequestInWindow(request,utcNow));
 fresh();CachedSchedule row={};row.slot=1;row.frequency=1;row.startUtc=utcNow;
 CHECK(cachedScheduleDue(row,utcNow,28800));CHECK(!cachedScheduleDue(row,utcNow-1,28800));
 CHECK(cachedScheduleDue(row,utcNow+240,28800));CHECK(!cachedScheduleDue(row,utcNow+300,28800));
 row.frequency=2;CHECK(!cachedScheduleDue(row,utcNow+86400,28800));CHECK(cachedScheduleDue(row,utcNow+7*86400,28800));
 row.frequency=3;CHECK(!cachedScheduleDue(row,utcNow+86400,28800));row.frequency=0;CHECK(!cachedScheduleDue(row,utcNow,28800));
 row.frequency=1;row.dispatchedDay=(uint64_t(utcNow)+28800)/86400;CHECK(!cachedScheduleDue(row,utcNow,28800));
 CHECK(workflowMedicationHash("AB","C")!=workflowMedicationHash("A","BC"));
 CHECK(workflowDoseKey("patient-a","schedule-a")!=workflowDoseKey("patient-b","schedule-a"));
 fresh();uint32_t day=(uint64_t(utcNow)+28800)/86400;
 for(int i=0;i<50;i++){scheduleJournal.entries[i].key=i+1;scheduleJournal.entries[i].localDay=day;}
 CHECK(scheduleJournalSlot(scheduleJournal,1000,day)==-1);CHECK(scheduleJournalSlot(scheduleJournal,1,day-1)==-1);
 CHECK(scheduleJournalSlot(scheduleJournal,1000,day+1)>=0);
 fresh();contacts();CHECK(validOfflinePhone("+639000000000"));CHECK(!validOfflinePhone("+63\"AT"));CHECK(!validOfflinePhone("+"));
 CHECK(queueOfflineSmsAlert(0,"event-sos","Physical SOS"));serviceOfflineSms();CHECK(smsJobs==1);CHECK(lastSmsJob.local);
 CHECK(offlineSmsState.alerts[0].submittedMask==1);result(SMS_SENT);serviceOfflineSms();CHECK(smsJobs==1);
 CHECK(offlineSmsState.alerts[0].doneMask==1);CHECK(queueOfflineSmsAlert(0,"event-sos","Physical SOS"));serviceOfflineSms();CHECK(smsJobs==1);
 fresh();contacts();CHECK(queueOfflineSmsAlert(0,"event-sos","Physical SOS"));serviceOfflineSms();CHECK(smsJobs==1);
 offlineSmsState={};localSmsInFlight=false;loadOfflineSmsState();serviceOfflineSms();CHECK(smsJobs==1);CHECK(offlineSmsState.alerts[0].doneMask==1);
 CHECK(!strcmp(localSmsOutcome,"unknown"));
 fresh();contacts();queueOfflineSmsAlert(0,"event-sos","SOS");serviceOfflineSms();result(SMS_UNKNOWN,true);serviceOfflineSms();
 clockMs+=60001;serviceOfflineSms();CHECK(smsJobs==1);CHECK(localSmsQuarantined);
 fresh();contacts();queueOfflineSmsAlert(1,"event-fail","Check dispenser");serviceOfflineSms();result(SMS_FAILED);serviceOfflineSms();CHECK(smsJobs==1);
 clockMs+=60001;serviceOfflineSms();CHECK(smsJobs==2);result(SMS_FAILED);serviceOfflineSms();clockMs+=60001;serviceOfflineSms();CHECK(smsJobs==3);
 result(SMS_FAILED);serviceOfflineSms();clockMs+=60001;serviceOfflineSms();CHECK(smsJobs==3);
 fresh();contacts();localPreferences.writable=false;CHECK(!queueOfflineSmsAlert(0,"event-sos","SOS"));serviceOfflineSms();CHECK(smsJobs==0);
 fresh();contacts();localContacts.enabled=false;CHECK(!queueOfflineSmsAlert(0,"event-sos","SOS"));
 fresh();contacts();localContacts.syncedUtc=utcNow-86401;CHECK(!queueOfflineSmsAlert(0,"event-sos","SOS"));
 fresh();contacts();status.authenticated=true;CHECK(queueOfflineSmsAlert(0,"event-sos","SOS"));serviceOfflineSms();CHECK(smsJobs==1);
 fresh();contacts();CHECK(queueOfflineSmsAlert(0,"legacy-event","SOS"));
 strlcpy(offlineSmsState.alerts[0].phones[0],"+639111111111",32);
 serviceOfflineSms();CHECK(smsJobs==0);CHECK(offlineSmsState.alerts[0].doneMask==1);
 fresh();contacts();localPatientUid="new-owner";CHECK(!queueOfflineSmsAlert(0,"event-sos","SOS"));
 fresh();contacts();status.lastCloudSuccess=0;clockMs=899999;serviceOfflineSms();CHECK(smsJobs==0);clockMs=900000;serviceOfflineSms();CHECK(smsJobs==1);
 fresh();clockMs=1;connectWiFi();CHECK(WiFi.begins==1);clockMs=5000;connectWiFi();CHECK(WiFi.begins==1);
 clockMs=5001;connectWiFi();CHECK(WiFi.begins==2);clockMs=15000;connectWiFi();CHECK(WiFi.begins==2);
 clockMs=15001;connectWiFi();CHECK(WiFi.begins==3);clockMs=35001;connectWiFi();CHECK(WiFi.begins==4);
 clockMs=75001;connectWiFi();CHECK(WiFi.begins==5);clockMs=135001;connectWiFi();CHECK(WiFi.begins==6);
 WiFi.connected=true;connectWiFi();CHECK(ntpCalls==1);connectWiFi();CHECK(ntpCalls==1);
 WiFi.connected=false;clockMs=140000;connectWiFi();CHECK(WiFi.begins==6);clockMs=140001;connectWiFi();CHECK(WiFi.begins==7);CHECK(WiFi.modes==1);

 return 0;
}
extern "C" int workflow_assertions(){return checks;}
'''
    compiler = next((root / ".tools/android-sdk/ndk").glob("*/toolchains/llvm/prebuilt/*/bin/clang++.exe"))
    node = shutil.which("node") or str(next((Path(os.environ["LOCALAPPDATA"]) / "Programs/Python").glob("Python*/Lib/site-packages/playwright/driver/node.exe")))
    folder = root / ".tools/firmware-workflow-tests"
    folder.mkdir(exist_ok=True)
    cpp_path, wasm = folder / "workflow.cpp", folder / "workflow.wasm"
    cpp_path.write_text(cpp, encoding="utf-8")
    subprocess.run([str(compiler), "--target=wasm32-unknown-unknown", "-nostdlib", "-fno-exceptions", "-fno-rtti",
                    "-fno-stack-protector", "-std=c++11", "-O0", "-Wl,--no-entry",
                    "-Wl,--export=run_workflow_tests", "-Wl,--export=workflow_assertions", str(cpp_path), "-o", str(wasm)], check=True, timeout=30)
    runner = """const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(({instance})=>{
const result=instance.exports.run_workflow_tests();if(result)throw Error('Actual firmware workflow assertion '+result+' failed');
console.log('Actual C++ workflow passed '+instance.exports.workflow_assertions()+' assertions: RTC due windows, two-hour offline cache, reboot/online dedup, failed NVS writes, stale/foreign/replaced medication, expired caches, uncertain command hold, bounded SMS retries, unknown/reboot non-replay, owner changes, cellular use while online 15-minute outage and 5-to-60-second Wi-Fi backoff.');
}).catch(error=>{console.error(error.message);process.exitCode=1;});"""
    subprocess.run([node, "-e", runner, str(wasm)], check=True, timeout=30)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print("Firmware workflow checks failed:", error, file=sys.stderr)
        sys.exit(1)
