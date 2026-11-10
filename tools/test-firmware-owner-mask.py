#!/usr/bin/env python3
"""Keep the ownership read narrowly scoped and fail closed."""
from pathlib import Path
import importlib.util
import re
import sys
import unittest

root = Path(__file__).resolve().parents[1]
source = (root / 'SmartDose.ino').read_text(encoding='utf8')
spec = importlib.util.spec_from_file_location('owner_mask_parser', root / 'tools/test-firmware-local.py')
parser = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = parser
spec.loader.exec_module(parser)
functions = parser.functions_for(parser.tokens_for(source))


def body(name):
    fn = functions[name]
    return source[fn.name_offset:fn.brace_end + 1]


class OwnerMaskTests(unittest.TestCase):
    def test_firestore_owner_request_uses_patient_uid_field_mask(self):
        text = body('fetchPatientUid')
        self.assertTrue(bool(re.search(r'firestoreGet\s*\(\s*"devices/"\s*\+\s*DEVICE_ID\s*\+\s*"\?mask\.fieldPaths=patientUid"', text)),
                        'Owner fetch must request only patientUid using a Firestore field mask')

    def test_masked_firestore_owner_capacity(self):
        self.assertTrue(bool(re.search(r'DynamicJsonDocument\s+document\s*\(\s*2048\s*\)', body('fetchPatientUid'))),
                        'Use the agreed 2048-byte capacity for the masked Firestore response')

    def test_failed_fetch_clears_access_and_extracted_owner_is_unchanged(self):
        text = body('fetchPatientUid')
        self.assertTrue(bool(re.search(r'if\s*\(\s*!firestoreGet.*?hardwareAccessReady\s*=\s*false\s*;\s*return\s+false', text, re.S)),
                        'A failed ownership read must clear access and fail')
        self.assertTrue(bool(re.search(r'patientUid\s*=\s*fsString\s*\(\s*fields\s*,\s*"patientUid"\s*\)', text)),
                        'Read the same patientUid field')

    def test_rtdb_and_firestore_owners_must_match(self):
        text = body('verifyHardwareAccess')
        self.assertTrue('!fetchPatientUid()' in text and 'patientUid != owner' in text,
                        'Retain the two-service ownership check')

    def test_rtdb_reads_only_the_owner_child_as_a_string(self):
        text = body('verifyHardwareAccess')
        self.assertTrue(bool(re.search(r'DynamicJsonDocument\s+access\s*\(\s*512\s*\)', text)),
                        'Use the agreed 512-byte capacity for the RTDB owner string')
        self.assertTrue('"/access/patientUid"' in text,
                        'Read only the RTDB patientUid child')
        self.assertTrue('access.is<const char*>()' in text and 'access.as<String>()' in text,
                        'Validate and copy the root JSON value as a string')


if __name__ == '__main__':
    unittest.main()
