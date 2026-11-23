// Synthetic host harness; never contacts Firebase, Wi-Fi, Pi, or hardware.
#include <cassert>
#include <cstdint>
#include <string>
using String=std::string;
using std::uint32_t;
constexpr int WL_CONNECTED=3;
struct FakeWiFi {int state; int status() const{return state;}} WiFi;
struct WiFiClientSecure {};
int putCalls=0, beginCalls=0, endCalls=0, nextCode=200;
bool beginOk=true, gatewayRoute=true;
bool piGatewayRequestInFlight=false, piGatewayResponseWasGateway=false;
uint32_t nowMs=777;
struct HTTPClient {
  void end(){++endCalls;}
  void addHeader(const char*,const char*){}
  int PUT(const char* body){assert(String(body)=="true");++putCalls;return nextCode;}
};
bool beginFirebaseRequest(HTTPClient&,WiFiClientSecure&,const String&){
  ++beginCalls; piGatewayRequestInFlight=gatewayRoute; return beginOk;
}
String rtdbUrl(const String& path){return path;}
void checkFirebaseAuthResponse(int){
  piGatewayResponseWasGateway=piGatewayRequestInFlight;piGatewayRequestInFlight=false;
}
uint32_t millis(){return nowMs;}

// ACTUAL_MARKER_FUNCTION

void reset(){WiFi.state=WL_CONNECTED;putCalls=beginCalls=endCalls=0;nextCode=200;
  beginOk=gatewayRoute=true;piGatewayRequestInFlight=piGatewayResponseWasGateway=false;}
int main(){
  uint32_t confirmed=9999;
  reset(); gatewayRoute=false;
  assert(!rtdbPutScheduleMarker("/dispatch",confirmed)); assert(putCalls==0 && endCalls==1 && confirmed==9999);
  reset(); WiFi.state=0;
  assert(!rtdbPutScheduleMarker("/dispatch",confirmed)); assert(beginCalls==0 && putCalls==0);
  reset(); beginOk=false;
  assert(!rtdbPutScheduleMarker("/dispatch",confirmed)); assert(beginCalls==1 && putCalls==0);
  reset(); nextCode=-1;
  assert(!rtdbPutScheduleMarker("/dispatch",confirmed)); assert(putCalls==1 && confirmed==9999);
  reset(); nextCode=500;
  assert(!rtdbPutScheduleMarker("/dispatch",confirmed)); assert(putCalls==1 && confirmed==9999);
  reset(); assert(rtdbPutScheduleMarker("/dispatch",confirmed));
  assert(putCalls==1 && confirmed==nowMs && endCalls==1);
}
