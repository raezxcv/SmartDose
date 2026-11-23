"""Run candidate's actual config functions with real ArduinoJson 6 on synthetic data.

Uses isolated host stubs: no Firebase, GPIO, credentials, or dispenser access.
"""
from pathlib import Path
import copy
import json
import os
import subprocess
import unittest
from test_config_probe_static import function_source

ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path(os.environ.get('SMARTDOSE_MEMORY_CANDIDATE', str(ROOT / 'SmartDose_Pi_BoundedMemoryCandidate/SmartDose_Pi_BoundedMemoryCandidate.ino')))
PREFIX = ROOT / 'diagnostics/memory_bounded_native_prefix.cpp'
ZIG = ROOT / '.tools/ziglang/ziglang/zig.exe'
ARDUINOJSON = ROOT / '.tools/arduino-user/libraries/ArduinoJson/src'
BUILD = ROOT / '.tools/build-memory-bounded-native32'


def fixture():
    result=[]
    for slot in range(1,11):
        fields={
            'patientUid': {'stringValue':'P'*128},
            'deviceId': {'stringValue':'SD-0124'},
            'compartmentNumber': {'integerValue':str(slot)},
            'stockCount': {'integerValue':'2147483647'},
            'medicationName': {'stringValue':('N'*78)+f'{slot:02}'},
            'dosage': {'stringValue':('D'*78)+f'{slot:02}'},
        }
        result.append({'found': {'name':f'projects/prototype/databases/(default)/documents/compartments/SD-0124_comp_{slot}',
                        'fields':fields,'createTime':'2026-11-18T00:00:00.000000Z',
                        'updateTime':'2026-11-18T00:00:00.000000Z'},
                        'readTime':'2026-11-18T00:00:00.000000Z'})
    return result


def raw(value):
    return 'R"FIXTURE(' + json.dumps(value, separators=(',',':')) + ')FIXTURE"'


class NativeTests(unittest.TestCase):
    def test_real_json_capacity_and_all_fail_closed_cases(self):
        self.assertTrue(ZIG.exists(), 'Native test compiler is unavailable')
        text=SOURCE.read_text(encoding='utf8')
        funcs='\n\n'.join(function_source(text, n) for n in (
            'acceptCloudCompartment','completeCloudCompartmentSet',
            'cloudReadCompartmentBatch','downloadCloudConfigChecked'))
        valid=fixture()
        missing=copy.deepcopy(valid); missing[3]={'missing':'a'}
        duplicate=copy.deepcopy(valid); duplicate[9]=copy.deepcopy(duplicate[0])
        owner=copy.deepcopy(valid); owner[3]['found']['fields']['patientUid']['stringValue']='wrong'
        stock=copy.deepcopy(valid); stock[2]['found']['fields']['stockCount']['integerValue']='-1'
        too_long=copy.deepcopy(valid); too_long[0]['found']['fields']['medicationName']['stringValue']='A'*81
        huge=copy.deepcopy(valid); huge[0]['found']['fields']['untrustedExtra']={'stringValue':'A'*30000}
        suffix=r'''
static void reset() {
  if (!allocations.empty()) { std::fprintf(stderr,"leftover allocations\n"); std::exit(2); }
  events.clear(); failResponseAllocation=false; truncateRequest=false; failRequestAllocation=false; failBegin=false; accessChecks=0;
  failFinalAccess=false; wrongFinalOwner=false; queued=false; httpCode=200; sentBody.clear(); maxResponseAllocation=SIZE_MAX; responseSizes.clear(); configProbeWork.configProbePoolKiB=0;
}
static bool run() { uint32_t revision=0; CloudConfigUpdate update={}; return downloadCloudConfigChecked(revision,&update); }
static void expect(bool condition,const char* message) { if(!condition) {std::fprintf(stderr,"FAIL: %s\n",message);std::exit(1);} }
static int at(const char* label) { for(size_t i=0;i<events.size();i++) if(events[i]==label) return int(i); return -1; }
int main() {
  reset();
  {
    DynamicJsonDocument maxValid(12288);
    expect(!deserializeJson(maxValid,VALID) && !maxValid.overflowed(),"max-valid full unfiltered response fits 12KiB");
    std::printf("Synthetic full max-valid JSON pool: %lu bytes, pointer width: %lu bytes.\n", (unsigned long)maxValid.memoryUsage(), (unsigned long)sizeof(void*));
  }
  reset(); mockResponse=VALID;
  expect(run(),"valid ten maximal records accepted");
  expect(queued && queuedUpdate.stock[10]==2147483647 && std::strlen(queuedUpdate.names[10])==80,"all records copied");
  expect(configProbeWork.configProbePoolKiB==16,"reports 16KiB pool");
  expect(at("begin")>=0 && at("post")>at("begin") && at("response_alloc")>at("post"),"allocation after successful post");
  expect(at("response_free")>=0 && at("final_access")>at("response_free"),"response freed before final ownership recheck");
  {
    DynamicJsonDocument request(3072);
    expect(!deserializeJson(request,sentBody),"serialized request parses");
    expect(request["documents"].size()==10 && request["mask"]["fieldPaths"].size()==6,"complete ten-record request");
  }
  reset(); mockResponse=VALID; maxResponseAllocation=12288;
  expect(run() && queued,"full max-valid response parsed with 12KiB fallback");
  expect(configProbeWork.configProbePoolKiB==12,"reports fallback pool");
  expect(responseSizes.size()==2 && responseSizes[0]==16384 && responseSizes[1]==12288,"fallback capacities checked in order");
  expect(std::count(events.begin(),events.end(),"post")==1,"fallback never retries network");
  reset(); mockResponse=VALID; maxResponseAllocation=11000;
  expect(!run() && !queued && at("http_end")>=0,"both allocations unavailable fails closed");
  expect(configProbeWork.configProbePoolKiB==0,"reports pool allocation failure");
  expect(responseSizes.size()==2,"both supported capacities attempted before parsing");
  reset(); mockResponse=VALID; httpCode=503;
  expect(!run() && !queued && at("response_alloc")<0 && at("http_end")>=0,"HTTP error fails closed without response allocation");
  expect(std::count(events.begin(),events.end(),"post")==1,"HTTP error is not retried");
  reset(); mockResponse=VALID; failBegin=true;
  expect(!run() && !queued && at("response_alloc")<0 && at("post")<0,"connection setup failure does not allocate or post");
  reset(); mockResponse=VALID; failRequestAllocation=true;
  expect(!run() && !queued && at("begin")<0,"request pool allocation failure does not connect");
  reset(); mockResponse=VALID; failResponseAllocation=true;
  expect(!run() && !queued && at("final_access")<0 && at("http_end")>=0,"allocation failure fails closed and closes HTTP");
  reset(); mockResponse="[broken";
  expect(!run() && !queued && at("final_access")<0,"invalid JSON fails closed");
  reset(); mockResponse=HUGE;
  expect(!run() && !queued && at("final_access")<0,"response overflow fails closed");
  reset(); mockResponse=MISSING;
  expect(!run() && !queued && at("final_access")<0,"missing record fails closed");
  reset(); mockResponse=DUPLICATE;
  expect(!run() && !queued && at("final_access")<0,"duplicate slot fails closed");
  reset(); mockResponse=WRONG_OWNER;
  expect(!run() && !queued && at("final_access")<0,"owner mismatch fails closed");
  reset(); mockResponse=BAD_STOCK;
  expect(!run() && !queued && at("final_access")<0,"invalid stock fails closed");
  reset(); mockResponse=TOO_LONG;
  expect(!run() && !queued && at("final_access")<0,"oversize medication fails closed");
  reset(); mockResponse=VALID; truncateRequest=true;
  expect(!run() && !queued && at("begin")<0,"truncated request does not connect");
  reset(); mockResponse=VALID; failFinalAccess=true;
  expect(!run() && !queued && at("response_free")>=0,"final access failure does not queue");
  reset(); mockResponse=VALID; wrongFinalOwner=true;
  expect(!run() && !queued && at("response_free")>=0,"changed owner does not queue");
  std::puts("Real ArduinoJson 6 configuration behavior: 15 scenarios passed.");
}
'''
        values={'VALID':valid,'MISSING':missing,'DUPLICATE':duplicate,'WRONG_OWNER':owner,
                'BAD_STOCK':stock,'TOO_LONG':too_long,'HUGE':huge}
        for name,value in values.items(): suffix=suffix.replace(name,raw(value))
        BUILD.mkdir(parents=True,exist_ok=True)
        src=BUILD/'candidate_harness.cpp'; exe=BUILD/'candidate_harness.exe'
        src.write_text(PREFIX.read_text(encoding='utf8')+'\n'+funcs+'\n'+suffix,encoding='utf8')
        build=subprocess.run([str(ZIG),'c++','-target','x86-windows-gnu','-std=c++17','-O0','-I',str(ARDUINOJSON),str(src),'-o',str(exe)],
                             capture_output=True,text=True,timeout=240)
        self.assertEqual(build.returncode,0,build.stderr[-7000:])
        run=subprocess.run([str(exe)],capture_output=True,text=True,timeout=30)
        self.assertEqual(run.returncode,0,run.stdout+run.stderr)
        self.assertIn('15 scenarios passed',run.stdout)


if __name__ == '__main__': unittest.main()
