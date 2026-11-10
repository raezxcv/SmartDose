#!/usr/bin/env python3
"""Check that a rejected configuration provides a safe, specific reason."""
from pathlib import Path
import importlib.util
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / 'SmartDose.ino').read_text(encoding='utf8')
spec = importlib.util.spec_from_file_location('config_diag_parser', ROOT / 'tools/test-firmware-local.py')
parser = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = parser
spec.loader.exec_module(parser)
FUNCTIONS = parser.functions_for(parser.tokens_for(SOURCE))


def body(name):
    fn = FUNCTIONS[name]
    return SOURCE[fn.name_offset:fn.brace_end + 1]


class ConfigDiagnosticTest(unittest.TestCase):
    def test_fixed_stage_labels_for_each_config_failure(self):
        self.assertTrue(bool(re.search(r'static\s+const\s+char\s*\*\s*cloudConfigError\b', SOURCE)),
                        'Missing bounded static configuration failure state')
        config = body('downloadCloudConfigChecked')
        labels = re.findall(r'cloudConfigError\s*=\s*"([^"\r\n]+)"', config)
        for name, pattern in (
            ('initial ownership/access', r'(?i)initial.*(?:access|owner)|(?:access|owner).*initial'),
            ('batch download', r'(?i)batch'),
            ('invalid/incomplete records', r'(?i)(invalid|incomplete)'),
            ('final ownership/access', r'(?i)final.*(?:access|owner)|(?:access|owner).*final'),
        ):
            self.assertTrue(any(re.search(pattern, label) for label in labels), name)
        self.assertTrue(all(len(label) <= 130 for label in labels),
                        'Fixed labels must fit in the 161-byte result buffer with the no-action suffix')
        self.assertFalse(any(re.search(r'https?://|token|password|credential', label, re.I) for label in labels),
                         'Do not place URLs or credentials in result messages')
        assignments = re.findall(r'cloudConfigError\s*=\s*([^;]+);', config)
        self.assertTrue(all(re.fullmatch(r'"[^"\r\n]*"|nullptr', value.strip()) for value in assignments),
                        'Only fixed text may be returned to the app, never values from Firebase')

    def test_failed_config_rejects_command_before_hardware_queue(self):
        command = body('checkHardwareCommands')
        fail = re.search(r'!downloadCloudConfig\(request\.configRevision\).*?'
                         r'error\s*=\s*String\(cloudConfigError\)\s*\+\s*"; no action performed\."',
                         command, re.S)
        self.assertIsNotNone(fail, 'Propagate the fixed stage reason and no-action guarantee')
        rejection = re.search(r'if\s*\(!error\.isEmpty\(\)\)\s*\{\s*'
                              r'cloudSetFailedResult\(request,\s*error\);\s*return;', command)
        self.assertIsNotNone(rejection, 'A configuration failure must create a failed result and return')
        self.assertLess(fail.start(), rejection.start())
        self.assertLess(rejection.start(), command.index('xQueueSend(hardwareRequestQueue'))

    def test_command_buffers_release_after_copy_before_config_download(self):
        command = body('checkHardwareCommands')
        self.assertLess(command.index('request.quantity = command["quantity"].as<int>()'),
                        command.index('command.clear()'))
        self.assertLess(command.index('command.clear()'), command.index('!downloadCloudConfig(request.configRevision)'))
        self.assertLess(command.index('pending.clear()'), command.index('!downloadCloudConfig(request.configRevision)'))
        self.assertIn('command.shrinkToFit()', command)
        self.assertIn('pending.shrinkToFit()', command)


if __name__ == '__main__':
    unittest.main()
