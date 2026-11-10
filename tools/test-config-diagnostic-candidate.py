"""Checks fail-closed and bounded configuration diagnostics in the candidate."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / 'SmartDose_Config_Diagnostics/SmartDose_Config_Diagnostics.ino').read_text(encoding='utf-8-sig')

def body(signature):
    start = SOURCE.index(signature + ' {')
    brace = SOURCE.index('{', start)
    depth = 1
    for end in range(brace + 1, len(SOURCE)):
        depth += (SOURCE[end] == '{') - (SOURCE[end] == '}')
        if depth == 0:
            return SOURCE[brace + 1:end]
    raise ValueError(signature)

class ConfigDiagnosticTests(unittest.TestCase):
    def test_http_and_json_failures_have_distinct_safe_diagnostics(self):
        b = body('bool cloudReadCompartmentBatch(JsonDocument& response)')
        self.assertIn('cloudConfigError', b)
        self.assertRegex(b, r'HTTP\s*%d')
        self.assertIn('deserializeJson(response, http.getStream())', b)
        self.assertIn('parseError.c_str()', b)
        self.assertNotRegex(b, r'cloudConfigError[^;]*(?:body|token|password|credentials)')

    def test_configuration_validation_remains_fail_closed_and_identifies_stages(self):
        b = body('bool downloadCloudConfigChecked(uint32_t& revision, CloudConfigUpdate* downloaded)')
        for stage in ('snapshot', 'busy', 'initial access', 'batch', 'invalid', 'incomplete', 'final access'):
            self.assertIn(stage, b.lower())
        self.assertIn('if (!completeCloudCompartmentSet(seen))', b)
        self.assertIn('if (!verifyHardwareAccess() || trustedPatientUid != owner)', b)
        self.assertIn('acceptCloudCompartment(', b)
        self.assertIn('!cloudReadCompartmentBatch(documents)', b)

    def test_failed_configuration_is_reported_before_queueing_without_actuation(self):
        b = body('void checkHardwareCommands()')
        self.assertRegex(b, re.compile(r'!downloadCloudConfig\(request\.configRevision\).*?cloudConfigError', re.S))
        self.assertIn('no action performed', b)
        self.assertLess(b.index('!downloadCloudConfig(request.configRevision)'), b.index('xQueueSend(hardwareRequestQueue'))
        self.assertIn('request.kind != HW_RESUME_SCHEDULES', b)

if __name__ == '__main__':
    unittest.main()
