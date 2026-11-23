// Synthetic host harness; no network, devices, filesystem, or real medication.
#include "gateway_proof.h"
#include <cassert>
#include <cstdint>
#include <cstring>
#include <string>
#include <ctime>
using String = std::string;
using std::uint32_t;
enum HardwareRequestKind : uint8_t { HW_DISPENSE, HW_EMERGENCY, HW_SYNC, HW_RESTART, HW_SCHEDULE, HW_RESUME_SCHEDULES };
struct HardwareRequest {
  HardwareRequestKind kind; int slot; int quantity; uint32_t queuedAt, configRevision;
  uint32_t scheduledDay, scheduledMinute; bool scheduleGatewayConfirmed;
  uint32_t scheduleGatewayConfirmedAt; char commandId[129], patientUid[129], scheduleId[129];
};
struct HardwareResult {
  HardwareRequestKind kind; bool ok; char commandId[129], patientUid[129], scheduleId[129], error[161];
};
struct FakeWiFi { int state; int status() const { return state; } } WiFi;
constexpr int WL_CONNECTED = 3, pdTRUE = 1;
struct FakeSerial { void println(const char*) {} } Serial;
void *hardwareRequestQueue=(void*)1, *hardwareResultQueue=(void*)2;
HardwareRequest nextRequest{};
HardwareResult lastResult{};
bool queueHasRequest=true, isOperationActive=false, localAutomaticPaused=false;
bool configured[11]={}; bool* compartmentConfigured=configured;
bool disconnectDuringClaim=false, delayDuringClaim=false;
String localPatientUid="patient", activeCommandId, lastDispenseError;
uint32_t currentMillis=10000, lastAppliedConfigBase=42;
int claimCalls=0, motionCalls=0, resultCount=0, noticeCount=0;
uint32_t millis(){return currentMillis;}
size_t strlcpy(char* dst, const char* src, size_t cap) {
  size_t n=std::strlen(src); if(cap){size_t copy=n<cap-1?n:cap-1; std::memcpy(dst,src,copy);dst[copy]=0;} return n;
}
int xQueueReceive(void*,HardwareRequest* request,int) {
  if(!queueHasRequest) return 0; *request=nextRequest; queueHasRequest=false; return pdTRUE;
}
int xQueueSend(void*,HardwareResult* result,int) { lastResult=*result; ++resultCount; return pdTRUE; }
void showLocalNotice(const char*,const char*,uint32_t){++noticeCount;}
const char* resumeSchedulesAfterReview(){return nullptr;}
bool scheduleRequestInWindow(const HardwareRequest&,uint32_t){return true;}
bool claimLocalSchedule(const char*,uint32_t){
  ++claimCalls;
  if(disconnectDuringClaim) WiFi.state=0;
  if(delayDuringClaim) currentMillis+=2001;
  return true;
}
bool executeDispenseCycle(int,int,const char*,const char*,bool,uint32_t){++motionCalls;return true;}
void publishLocalSnapshot(){}

// ACTUAL_FIRMWARE_FUNCTION

void reset(HardwareRequestKind kind) {
  nextRequest={}; nextRequest.kind=kind; nextRequest.slot=1; nextRequest.quantity=1;
  nextRequest.queuedAt=currentMillis; nextRequest.configRevision=lastAppliedConfigBase;
  nextRequest.scheduleGatewayConfirmed=true; nextRequest.scheduleGatewayConfirmedAt=currentMillis;
  strlcpy(nextRequest.patientUid,"patient",sizeof(nextRequest.patientUid));
  strlcpy(nextRequest.scheduleId,"scheduled-1",sizeof(nextRequest.scheduleId));
  configured[1]=true; queueHasRequest=true; WiFi.state=WL_CONNECTED;
  claimCalls=motionCalls=resultCount=noticeCount=0; lastResult={};
  disconnectDuringClaim=delayDuringClaim=false;
}
int main(){
  reset(HW_SCHEDULE); WiFi.state=0; processHardwareRequest();
  assert(!motionCalls && !claimCalls && resultCount==1 && noticeCount==1 && !lastResult.ok);
  assert(std::strstr(lastResult.error,"no action performed"));
  processHardwareRequest(); assert(!motionCalls && resultCount==1); // no request replay
  reset(HW_SCHEDULE); nextRequest.scheduleGatewayConfirmed=false; processHardwareRequest();
  assert(!motionCalls && !claimCalls && noticeCount==1);
  reset(HW_SCHEDULE); nextRequest.scheduleGatewayConfirmedAt=currentMillis-2001;
  processHardwareRequest(); assert(!motionCalls && !claimCalls && noticeCount==1);
  reset(HW_SCHEDULE); processHardwareRequest(); assert(motionCalls==1 && claimCalls==1 && lastResult.ok);
  reset(HW_SCHEDULE); disconnectDuringClaim=true; processHardwareRequest();
  assert(!motionCalls && claimCalls==1 && !lastResult.ok);
  reset(HW_SCHEDULE); delayDuringClaim=true; processHardwareRequest();
  assert(!motionCalls && claimCalls==1 && !lastResult.ok);
  reset(HW_EMERGENCY); WiFi.state=0; nextRequest.scheduleGatewayConfirmed=false;
  processHardwareRequest(); assert(motionCalls==1 && claimCalls==0 && lastResult.ok);
  reset(HW_DISPENSE); WiFi.state=0; nextRequest.scheduleGatewayConfirmed=false;
  processHardwareRequest(); assert(motionCalls==1 && claimCalls==0 && lastResult.ok);
}
