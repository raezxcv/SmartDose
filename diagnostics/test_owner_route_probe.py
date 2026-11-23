"""Offline checks for the isolated owner-route probe; no hardware calls."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from derive_owner_route_probe import ROOT, SOURCE, derive
from test_config_probe_static import function_source


class OwnerRouteProbeTests(unittest.TestCase):
    def setUp(self):
        self.base = SOURCE.read_text(encoding='utf-8')
        self.probe = derive(self.base)

    def test_motion_ownership_and_claim_functions_unchanged(self):
        for name in ('executeDispenseCycle', 'processHardwareRequest',
                     'claimHardwareCommand', 'checkHardwareCommands',
                     'fetchPatientUid', 'verifyHardwareAccess', 'rtdbGet'):
            self.assertEqual(function_source(self.base, name), function_source(self.probe, name), name)

    def test_diagnostic_only_follows_same_validator_and_body_logic(self):
        before = function_source(self.base, 'readFixedJson')
        after = function_source(self.probe, 'readFixedJson')
        after = after.replace(', bool requireEtag = false, uint8_t* why = nullptr)', ', bool requireEtag = false)')
        after = after.replace('  if (why) *why = 0;\n', '')
        after = after.replace('\n    if (why) *why = stream_retry_v3::headerFailureReason(http); return false; }', ' return false; }')
        after = after.replace('  if (why && !ok) *why = error ? uint8_t(20 + error.code()) : doc.overflowed() ? 24 : 30;\n', '')
        self.assertEqual(before, after)
        route = function_source(self.probe, 'beginTlsRequest')
        self.assertIn('configProbeWork.configProbeAccess == 4', route)
        self.assertIn('url.startsWith(FS_BASE)', route)
        route = route.replace('  const bool probeOwner = configProbeActive && configProbeWork.configProbeAccess == 4 &&\n'
                              '      url.startsWith(FS_BASE);\n'
                              '  const bool probeBatch = configProbeActive && ((configProbeBatchActive &&\n'
                              '      url.startsWith(FS_BASE) && url.endsWith(":batchGet")) || probeOwner);',
                              '  const bool probeBatch = configProbeActive && configProbeBatchActive && url.startsWith(FS_BASE) && url.endsWith(":batchGet");')
        self.assertEqual(function_source(self.base, 'beginTlsRequest'), route)
        self.assertEqual(function_source(self.base, 'validHeaders'), function_source(self.probe, 'validHeaders'))

    def test_real_header_classifier_matches_validator_cases(self):
        sections = []
        for name in ('equalAsciiCase', 'validHeaders', 'headerFailureReason'):
            body = function_source(self.probe, name)
            sections.append(body)
        prefix = r'''
#include <string>
#include <vector>
#include <utility>
#include <cstdint>
struct Http {
 std::vector<std::pair<std::string,std::string>> h;
 int size = -1;
 int headers() const {return int(h.size());}
 std::string headerName(int i) const {return h[i].first;}
 std::string header(int i) const {return h[i].second;}
 int getSize() const {return size;}
};
'''
        suffix = r'''
int main() {
 Http missing; if (validHeaders(missing,false) || headerFailureReason(missing)!=1) return 1;
 Http chunked{{{"Transfer-Encoding","chunked"}},-1}; if (validHeaders(chunked,false) || headerFailureReason(chunked)!=2) return 2;
 Http gzip{{{"Content-Encoding","gzip"},{"Content-Length","2"}},2}; if (validHeaders(gzip,false) || headerFailureReason(gzip)!=3) return 3;
 Http duplicate{{{"Content-Length","2"},{"Content-Length","2"}},2}; if (validHeaders(duplicate,false) || headerFailureReason(duplicate)!=4) return 4;
 Http mismatch{{{"Content-Length","2"}},3}; if (validHeaders(mismatch,false) || headerFailureReason(mismatch)!=6) return 5;
 Http ok{{{"Content-Length","2"}},2}; if (validHeaders(ok,false)!=2) return 6;
 return 0;
}
'''
        zig = ROOT / '.tools/ziglang/ziglang/zig.exe'
        with tempfile.TemporaryDirectory() as path:
            cpp = Path(path) / 'probe.cpp'; exe = Path(path) / 'probe.exe'
            cpp.write_text(prefix + '\n'.join(sections) + suffix, encoding='utf-8')
            build = subprocess.run([str(zig), 'c++', '-target', 'x86-windows-gnu', '-std=c++17', str(cpp), '-o', str(exe)], capture_output=True, text=True, timeout=60)
            self.assertEqual(build.returncode, 0, build.stderr)
            run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=15)
            self.assertEqual(run.returncode, 0, run.stderr)


if __name__ == '__main__': unittest.main()
