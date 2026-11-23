// Extracts the real dispenser prefix, replacing the first motion with a counter.
// Pure host simulation; no network, Pi, ESP or motor is contacted.
#include "gateway_proof.h"
#include <cassert>
#include <cstdint>
#include <string>
#include <utility>
using std::uint32_t;
struct String {
  std::string value;
  String() = default;
  String(const char* v):value(v){}
  String(int v):value(std::to_string(v)){}
  explicit String(std::string v):value(std::move(v)){}
  String& operator=(const char* v){value=v;return *this;}
  bool operator==(const char* rhs)const{return value==rhs;}
};
String operator+(const char* lhs,const String& rhs){return String(std::string(lhs)+rhs.value);}
struct FakeWiFi { int state; int status() const {return state;} } WiFi;
constexpr int WL_CONNECTED=3, LOCAL_OUTBOX_CAPACITY=8, EV_DISPENSE=1;
struct Outbox {int count=0;} localOutbox;
struct FakeSerial {void println(const char*){}} Serial;
bool isOperationActive=false, localAutomaticPaused=false;
bool localLoaded[11]={}; int compartmentStock[11]={};
bool delayNvs=false, disconnectNvs=false, delayLcd=false, disconnectLcd=false;
int motionCalls=0, snapshotCalls=0, noticeCalls=0;
uint32_t nowMs=10000;
String lastDispenseError;
uint32_t millis(){return nowMs;}
bool persistAutomaticPause(bool){
  if(delayNvs) nowMs+=2001; if(disconnectNvs) WiFi.state=0;
  localAutomaticPaused=true; return true;
}
void prepareLcdOperation(const String&,const String&){
  if(delayLcd) nowMs+=2001; if(disconnectLcd) WiFi.state=0;
}
void requestLcdRecovery(){}
void publishLocalSnapshot(){++snapshotCalls;}
void logServoMotion(const char*,int,int){}
void showLocalNotice(const String&,const String&,uint32_t=1200){++noticeCalls;}
bool queueLocalEvent(int,int,int,const String&,bool,const String&,const String&){return true;}

// ACTUAL_PRE_MOTION_FUNCTION

void reset(){
  WiFi.state=WL_CONNECTED; nowMs=10000; isOperationActive=false; localAutomaticPaused=false;
  localLoaded[1]=true; compartmentStock[1]=5; motionCalls=snapshotCalls=noticeCalls=0;
  delayNvs=disconnectNvs=delayLcd=disconnectLcd=false;
}
int main(){
  reset(); assert(executeDispenseCycle(1,1,"scheduled","id",true,nowMs)); assert(motionCalls==1);
  reset(); delayNvs=true; assert(!executeDispenseCycle(1,1,"scheduled","id",true,nowMs));
  assert(!motionCalls && !isOperationActive && localAutomaticPaused && noticeCalls);
  reset(); disconnectNvs=true; assert(!executeDispenseCycle(1,1,"scheduled","id",true,nowMs));
  assert(!motionCalls && !isOperationActive && localAutomaticPaused);
  reset(); delayLcd=true; assert(!executeDispenseCycle(1,1,"scheduled","id",true,nowMs));
  assert(!motionCalls && !isOperationActive && localAutomaticPaused);
  reset(); disconnectLcd=true; assert(!executeDispenseCycle(1,1,"scheduled","id",true,nowMs));
  assert(!motionCalls && !isOperationActive && localAutomaticPaused);
  reset(); WiFi.state=0; assert(executeDispenseCycle(1,1,"manual","",false,0)); assert(motionCalls==1);
  reset(); WiFi.state=0; assert(executeDispenseCycle(1,1,"emergency","",false,0)); assert(motionCalls==1);
}
