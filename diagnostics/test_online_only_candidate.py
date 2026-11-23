"""Offline regression checks for a local candidate, never physical I/O."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_config_probe_static import function_source

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / '.tools/SmartDose_Pi_StreamCandidate/SmartDose_Pi_StreamCandidate.ino'
CANDIDATE = ROOT / '.tools/SmartDose_Pi_OnlineCandidate/SmartDose_Pi_OnlineCandidate.ino'
ZIG = ROOT / '.tools/ziglang/ziglang/zig.exe'


class OnlineOnlyCandidate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = BASE.read_text(encoding='utf-8')
        cls.candidate = CANDIDATE.read_text(encoding='utf-8')

    def test_no_cached_rtc_dose_and_no_cache_reported_ready(self):
        rtc = function_source(self.candidate, 'checkOfflineSchedules')
        self.assertNotIn('executeDispenseCycle', rtc)
        self.assertNotIn('claimLocalSchedule', rtc)
        self.assertIn('applyWorkflowScheduleCache()', rtc)
        snap = function_source(self.candidate, 'publishLocalSnapshot')
        self.assertIn('snapshot.offlineScheduleReady = false;', snap)
        self.assertIn('snapshot.offlineScheduleCount = 0;', snap)

    def test_guard_before_dose_claim_and_motor(self):
        task = function_source(self.candidate, 'processHardwareRequest')
        self.assertIn('online_only::freshGatewayProof', task)
        self.assertIn('WiFi.status() == WL_CONNECTED', task)
        self.assertLess(task.index('online_only::freshGatewayProof'), task.index('claimLocalSchedule'))
        self.assertLess(task.index('online_only::freshGatewayProof'), task.index('executeDispenseCycle'))
        self.assertIn('request.kind == HW_SCHEDULE', task[:task.index('online_only::freshGatewayProof')])

    def test_gateway_marker_no_fallback_or_retry(self):
        helper = function_source(self.candidate, 'rtdbPutScheduleMarker')
        self.assertLess(helper.index('piGatewayRequestInFlight'), helper.index('http.PUT'))
        self.assertIn('piGatewayResponseWasGateway', helper)
        self.assertEqual(helper.count('http.PUT'), 1)
        schedule = function_source(self.candidate, 'checkAndExecuteDueSchedules')
        self.assertIn('rtdbPutScheduleMarker', schedule)
        self.assertNotIn('queueOfflineScheduleCache(', schedule)
        self.assertNotIn('invalidateOfflineScheduleCache(', schedule)

    def test_physical_and_sos_logic_unchanged(self):
        for name in ('handleButtons', 'claimLocalSchedule'):
            with self.subTest(name=name):
                self.assertEqual(function_source(self.base, name), function_source(self.candidate, name))

    def test_final_schedule_guard_immediately_precedes_homing(self):
        motion = function_source(self.candidate, 'executeDispenseCycle')
        guard = motion.index('if (triggerType == "scheduled" &&')
        home = motion.index('if (!homeCarousel())')
        self.assertLess(motion.index('persistAutomaticPause(true)'), guard)
        self.assertLess(motion.index('logServoMotion("dispense"'), guard)
        self.assertLess(guard, home)
        self.assertIn('online_only::freshGatewayProof', motion[guard:home])
        self.assertIn('return false;', motion[guard:home])

    def test_real_hardware_request_gate_in_host_harness(self):
        function = function_source(self.candidate, 'processHardwareRequest')
        harness = (ROOT / 'diagnostics/online_only/hardware_request_harness.cpp').read_text(encoding='utf-8')
        self.assertEqual(harness.count('// ACTUAL_FIRMWARE_FUNCTION'), 1)
        harness = harness.replace('// ACTUAL_FIRMWARE_FUNCTION', function)
        with tempfile.TemporaryDirectory() as temporary:
            src = Path(temporary) / 'test.cpp'
            exe = Path(temporary) / 'test.exe'
            src.write_text(harness, encoding='utf-8')
            subprocess.run([str(ZIG), 'c++', '-std=c++11', '-I', str(ROOT / 'diagnostics/online_only'),
                            str(src), '-o', str(exe)], check=True, capture_output=True, timeout=60)
            subprocess.run([str(exe)], check=True, capture_output=True, timeout=10)

    def test_real_pre_motion_gate_after_slow_storage_and_lcd(self):
        actual = function_source(self.candidate, 'executeDispenseCycle')
        prefix = actual[:actual.index('  if (!homeCarousel())')]
        simulated = prefix + '  ++motionCalls; return true;\n}'
        harness = (ROOT / 'diagnostics/online_only/pre_motion_harness.cpp').read_text(encoding='utf-8')
        self.assertEqual(harness.count('// ACTUAL_PRE_MOTION_FUNCTION'), 1)
        harness = harness.replace('// ACTUAL_PRE_MOTION_FUNCTION', simulated)
        with tempfile.TemporaryDirectory() as temporary:
            src, exe = Path(temporary) / 'test.cpp', Path(temporary) / 'test.exe'
            src.write_text(harness, encoding='utf-8')
            subprocess.run([str(ZIG), 'c++', '-std=c++11', '-I', str(ROOT / 'diagnostics/online_only'),
                            str(src), '-o', str(exe)], check=True, capture_output=True, timeout=60)
            subprocess.run([str(exe)], check=True, capture_output=True, timeout=10)

    def test_real_marker_put_never_direct_fallback_or_retry(self):
        function = function_source(self.candidate, 'rtdbPutScheduleMarker')
        harness = (ROOT / 'diagnostics/online_only/marker_put_harness.cpp').read_text(encoding='utf-8')
        self.assertEqual(harness.count('// ACTUAL_MARKER_FUNCTION'), 1)
        harness = harness.replace('// ACTUAL_MARKER_FUNCTION', function)
        with tempfile.TemporaryDirectory() as temporary:
            src, exe = Path(temporary) / 'test.cpp', Path(temporary) / 'test.exe'
            src.write_text(harness, encoding='utf-8')
            subprocess.run([str(ZIG), 'c++', '-std=c++11', str(src), '-o', str(exe)],
                           check=True, capture_output=True, timeout=60)
            subprocess.run([str(exe)], check=True, capture_output=True, timeout=10)

    def test_real_rtc_branch_with_old_cache_cannot_trigger(self):
        function = function_source(self.candidate, 'checkOfflineSchedules')
        harness = r'''
#include <cstdint>
#include <cstdio>
#include <cstdlib>
using std::uint32_t;
uint32_t tick = 2000, lastOfflineScheduleTick = 0;
bool isOperationActive = false;
int updates = 0;
uint32_t millis(){return tick;}
void applyWorkflowScheduleCache(){++updates;}
FUNCTION_UNDER_TEST
int main(){
  checkOfflineSchedules(); if(updates!=1) return 1;
  checkOfflineSchedules(); if(updates!=1) return 2;
  tick+=1000; isOperationActive=true; checkOfflineSchedules(); if(updates!=1) return 3;
  isOperationActive=false; checkOfflineSchedules(); if(updates!=2) return 4;
  std::puts("cached automatic schedule disabled");
}
'''.replace('FUNCTION_UNDER_TEST', function)
        with tempfile.TemporaryDirectory() as temporary:
            src = Path(temporary) / 'test.cpp'
            exe = Path(temporary) / 'test.exe'
            src.write_text(harness, encoding='utf-8')
            subprocess.run([str(ZIG), 'c++', '-std=c++11', str(src), '-o', str(exe)],
                           check=True, capture_output=True, timeout=60)
            outcome = subprocess.run([str(exe)], check=True, capture_output=True, text=True, timeout=10)
            self.assertIn('cached automatic schedule disabled', outcome.stdout)


if __name__ == '__main__': unittest.main()
