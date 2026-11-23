"""Local tests of the candidate; no device or network calls."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from derive_scoped_command_candidate import SOURCE, derive
from test_config_probe_static import function_source

ROOT = Path(__file__).resolve().parents[1]


class ScopedCandidateTests(unittest.TestCase):
    def test_preserves_motion_and_claim_operations(self):
        before = SOURCE.read_text(encoding='utf-8'); after = derive(before)
        for name in ('claimHardwareCommand', 'executeDispenseCycle',
                     'processHardwareRequest', 'fetchPatientUid', 'cloudQueueHasUnfinishedCommand'):
            self.assertEqual(function_source(before, name), function_source(after, name), name)
        helper = function_source(after, 'readPendingCommandIds')
        self.assertLess(helper.index('int code = http.GET()'), helper.index('DynamicJsonDocument pending(8192)'))
        fn = function_source(after, 'checkHardwareCommands')
        self.assertIn('if (!claimHardwareCommand(base + "/" + id, command)) return;', fn)
        self.assertLess(fn.index('// Release claimed JSON'), fn.index('downloadCloudConfig('))
        self.assertNotIn('DynamicJsonDocument pending(', fn)
        self.assertIn('if (!readPendingCommandIds(base, ids, count) || !count || !verifyHardwareAccess()) return;', fn)

    def test_owner_verifier_releases_access_pool_before_next_read(self):
        fn = function_source(derive(SOURCE.read_text(encoding='utf-8')), 'verifyHardwareAccess')
        self.assertLess(fn.index('// Release RTDB JSON'), fn.index('fetchPatientUid()'))
        self.assertIn('patientUid != owner', fn)
        self.assertIn('!rtdbGet(', fn)

    def test_actual_scoped_owner_reads_fail_closed(self):
        source = derive(SOURCE.read_text(encoding='utf-8'))
        funcs = '\n'.join(function_source(source, name) for name in ('fsString', 'fetchPatientUid', 'verifyHardwareAccess')).replace('owner.isEmpty()', 'owner.empty()')
        prefix = (ROOT / 'diagnostics/owner_mask_native_prefix.cpp').read_text(encoding='utf-8')
        suffix = r'''
int main() {
  accessResponse=R"({"patientUid":"same-owner"})";
  documentResponse=R"({"fields":{"patientUid":{"stringValue":"same-owner"}}})";
  if (!verifyHardwareAccess() || trustedPatientUid!="same-owner") return 1;
  rtdbOk=false;
  if (verifyHardwareAccess() || hardwareAccessReady || !trustedPatientUid.empty()) return 2;
  rtdbOk=true; documentResponse=R"({"fields":{"patientUid":{"stringValue":"other-owner"}}})";
  if (verifyHardwareAccess() || hardwareAccessReady || !trustedPatientUid.empty()) return 3;
  return 0;
}
'''
        zig = ROOT / '.tools/ziglang/ziglang/zig.exe'
        headers = ROOT / '.tools/arduino-user/libraries/ArduinoJson/src'
        with tempfile.TemporaryDirectory() as path:
            cpp = Path(path) / 'owner.cpp'; exe = Path(path) / 'owner.exe'
            cpp.write_text(prefix + '\n' + funcs + '\n' + suffix, encoding='utf-8')
            build = subprocess.run([str(zig), 'c++', '-target', 'x86-windows-gnu', '-std=c++17', '-I', str(headers), str(cpp), '-o', str(exe)], capture_output=True, text=True, timeout=60)
            self.assertEqual(build.returncode, 0, build.stderr)
            run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=15)
            self.assertEqual(run.returncode, 0, run.stderr)

    def test_failed_claim_never_claims_another_or_actuates(self):
        code = function_source(derive(SOURCE.read_text(encoding='utf-8')), 'checkHardwareCommands')
        code = code.replace('error.isEmpty()', 'error.empty()').replace('id.startsWith("emergency_")', 'id.rfind("emergency_", 0) == 0')
        prefix = r'''
#include <ArduinoJson.h>
#include <string>
#include <cstring>
#include <cstdio>
#include <ctime>
using String=std::string;
enum K {HW_EMERGENCY, HW_DISPENSE, HW_SYNC, HW_RESUME_SCHEDULES, HW_RESTART};
struct HardwareRequest { K kind; int slot=0, quantity=0; unsigned queuedAt=0, configRevision=0; char commandId[129]={}, patientUid[129]={}; };
struct LocalSnapshot {bool busy=false;};
String DEVICE_ID="SD-TEST", trustedPatientUid="owner";
HardwareRequest cloudRequest; bool cloudRequestInFlight=false, cloudHasResult=false, cloudSmsInFlight=false;
int claims=0, queued=0; bool ambiguous=true; int hardwareRequestQueue=0;
bool cloudSnapshot(LocalSnapshot&) {return true;}
bool readPendingCommandIds(const String&, String (&ids)[10], size_t& count) {ids[0]="emergency_a"; ids[1]="emergency_b"; count=2; return true;}
bool verifyHardwareAccess() {return true;}
bool cloudQueueHasUnfinishedCommand() {return false;}
bool claimHardwareCommand(const String&, JsonDocument& doc) {++claims; if(ambiguous) return false; doc["id"]="emergency_a"; doc["patientUid"]="owner"; doc["type"]="dispense"; doc["slot"]=10; doc["quantity"]=1; doc["requestedAt"]=double(time(nullptr))*1000; return true;}
void cloudCopy(char* target,size_t n,const String& s) {std::snprintf(target,n,"%s",s.c_str());}
bool downloadCloudConfig(unsigned&) {return true;}
void cloudSetFailedResult(const HardwareRequest&, const String&) {}
unsigned millis() {return 42;}
int xQueueSend(int, HardwareRequest*, int) {++queued; return 1;}
const int pdTRUE=1;
'''
        suffix = r'''
int main() {
  checkHardwareCommands();
  if (claims!=1 || queued!=0 || cloudRequestInFlight) return 1;
  claims=0; ambiguous=false;
  checkHardwareCommands();
  if (claims!=1 || queued!=1 || !cloudRequestInFlight || cloudRequest.slot!=10) return 2;
  std::puts("claim ambiguity and normal enqueue passed");
}
'''
        zig = ROOT / '.tools/ziglang/ziglang/zig.exe'
        headers = ROOT / '.tools/arduino-user/libraries/ArduinoJson/src'
        with tempfile.TemporaryDirectory() as path:
            cpp = Path(path) / 'test.cpp'; exe = Path(path) / 'test.exe'
            cpp.write_text(prefix + '\n' + code + '\n' + suffix, encoding='utf-8')
            build = subprocess.run([str(zig), 'c++', '-target', 'x86-windows-gnu', '-std=c++17', '-I', str(headers), str(cpp), '-o', str(exe)], capture_output=True, text=True, timeout=60)
            self.assertEqual(build.returncode, 0, build.stderr)
            result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('claim ambiguity and normal enqueue passed', result.stdout)
