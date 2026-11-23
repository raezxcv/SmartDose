"""Synthetic offline tests only; no Firebase, device, or medication access."""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'prototypes'))

try:
    import schedule_normalizer as normalizer
except ModuleNotFoundError:
    normalizer = None

PROJECT, OWNER, DEVICE = 'example-project', 'patient', 'device'


def document(identifier='a', **changes):
    fields = {
        'patientUid': {'stringValue': OWNER}, 'deviceId': {'stringValue': DEVICE},
        'compCode': {'stringValue': 'C7'}, 'compartment': {'stringValue': 'Compartment 7'},
        'medicationName': {'stringValue': 'Test'}, 'dosage': {'stringValue': '1 unit'},
        'frequency': {'stringValue': 'Daily'}, 'isActive': {'booleanValue': True},
        'scheduledTime': {'timestampValue': '2026-11-18T06:15:00Z'},
    }
    fields.update(changes)
    return {'document': {'name': f'projects/{PROJECT}/databases/(default)/documents/schedules/{identifier}',
                         'updateTime': '2026-11-18T05:00:00.123456Z', 'fields': fields},
            'readTime': '2026-11-18T05:00:01Z'}


def normalize(rows, dispatched=None, **kwargs):
    arguments = dict(project=PROJECT, owner=OWNER, device=DEVICE, synced_utc=1794978000,
                     dispatch_day='2026-11-18', query_complete=True, dispatch_read_complete=True)
    arguments.update(kwargs)
    return normalizer.normalize(rows, {} if dispatched is None else dispatched, **arguments)


class ScheduleNormalizerPrototypeTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(normalizer, 'schedule normalizer prototype must exist')

    def test_complete_synthetic_query_and_dispatch_state(self):
        result = normalize([document()], {'a': True})
        self.assertEqual(result.owner, OWNER)
        self.assertEqual(result.device, DEVICE)
        self.assertEqual(len(result.rows), 1)
        row = result.rows[0]
        self.assertEqual((row.identifier, row.slot, row.frequency), ('a', 7, 1))
        self.assertEqual(row.start_utc, 1794982500)
        self.assertEqual(row.dispatched_day, (1794978000 + 8 * 3600) // 86400)
        self.assertEqual(row.update_time, '2026-11-18T05:00:00.123456Z')
        self.assertEqual(result.assurance, 'unverified-offline-prototype')

    def test_explicit_empty_query_is_valid_but_empty_or_truncated_transport_is_not(self):
        result = normalize([{'readTime': '2026-11-18T05:00:01Z'}])
        self.assertEqual(result.rows, ())
        for rows, opts in [([], {}), ([document()], {'query_complete': False}),
                           ([document()], {'dispatch_read_complete': False})]:
            with self.subTest(rows=rows, opts=opts), self.assertRaises(ValueError):
                normalize(rows, **opts)

    def test_missing_fields_wrong_types_and_owner_fail_closed(self):
        cases = [
            document(patientUid={'stringValue': 'other'}),
            document(deviceId={'stringValue': 'other'}),
            document(isActive={'booleanValue': False}),
            document(isActive={'booleanValue': 1}),
            document(compCode={'stringValue': 'C11'}),
            document(frequency={'stringValue': 'As needed'}),
            document(scheduledTime={'stringValue': '2026-11-18T06:15:00Z'}),
            document(medicationName={'stringValue': ''}),
        ]
        missing = document(); del missing['document']['fields']['dosage']; cases.append(missing)
        missing = document(); del missing['document']['updateTime']; cases.append(missing)
        for row in cases:
            with self.subTest(row=row), self.assertRaises(ValueError):
                normalize([row])

    def test_query_errors_and_partial_rows_do_not_become_empty_or_partial_snapshots(self):
        for rows in [[{'error': {'message': 'hidden'}}],
                     [document(), {'error': {'message': 'hidden'}}],
                     [document(), {}], [{'readTime': '2026-11-18T05:00:01Z', 'skippedResults': 2}],
                     [document(), document()]]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                normalize(rows)

    def test_schedule_limit_counts_all_documents(self):
        self.assertEqual(len(normalize([document(str(i)) for i in range(50)]).rows), 50)
        with self.assertRaises(ValueError):
            normalize([document(str(i)) for i in range(51)])

    def test_compartment_fallback_and_frequency_codes(self):
        cases = [('C2', 'Once', 2, 3), ('Compartment 10', 'Weekly', 10, 2), ('3', 'daily', 3, 1)]
        for compartment, frequency, slot, kind in cases:
            row = document(compCode={'stringValue': ''}, compartment={'stringValue': compartment},
                           frequency={'stringValue': frequency})
            with self.subTest(compartment=compartment):
                got = normalize([row]).rows[0]
                self.assertEqual((got.slot, got.frequency), (slot, kind))

    def test_invalid_or_wrong_project_document_names_are_rejected(self):
        for name in ['schedules/a', f'projects/{PROJECT}/databases/(default)/documents/schedules/',
                     f'projects/{PROJECT}/databases/(default)/documents/schedules/a/b',
                     'projects/other/databases/(default)/documents/schedules/a']:
            row = document(); row['document']['name'] = name
            with self.subTest(name=name), self.assertRaises(ValueError):
                normalize([row])

    def test_dates_require_unambiguous_utc_and_fit_esp_integer(self):
        for timestamp in ['invalid', '2026-11-18T06:15:00', '2026-11-18T14:15:00+08:00',
                          '1960-01-01T00:00:00Z', '2200-01-01T00:00:00Z']:
            with self.subTest(timestamp=timestamp), self.assertRaises(ValueError):
                normalize([document(scheduledTime={'timestampValue': timestamp})])

    def test_byte_limits_and_invalid_unicode(self):
        self.assertEqual(len(normalize([document(medicationName={'stringValue': 'é' * 40})]).rows), 1)
        for name in ['é' * 41, '\ud800', 'a\x00b']:
            with self.subTest(name=repr(name)), self.assertRaises(ValueError):
                normalize([document(medicationName={'stringValue': name})])

    def test_dispatch_snapshot_must_be_typed_and_match_date(self):
        self.assertEqual(normalizer.normalize([document()], None, project=PROJECT, owner=OWNER, device=DEVICE,
                         synced_utc=1794978000, dispatch_day='2026-11-18', query_complete=True,
                         dispatch_read_complete=True).rows[0].dispatched_day, 0)
        for dispatch in [[], {'a': 1}, {'a': 'true'}, {'a': None}]:
            with self.subTest(dispatch=dispatch), self.assertRaises(ValueError):
                normalizer.normalize([document()], dispatch, project=PROJECT, owner=OWNER, device=DEVICE,
                                     synced_utc=1794978000, dispatch_day='2026-11-18', query_complete=True,
                                     dispatch_read_complete=True)
        with self.assertRaises(ValueError):
            normalize([document()], dispatch_day='2026-11-17')

    def test_compartment_and_medication_hash_match_extracted_presleep_cpp(self):
        root = Path(__file__).resolve().parents[2]
        sys.path.insert(0, str(root / 'diagnostics'))
        from test_config_probe_static import function_source
        sketch = (root / 'SmartDose_Pi_Gateway' / 'SmartDose_Pi_Gateway.ino').read_text(encoding='utf8')
        functions = '\n'.join(function_source(sketch, name) for name in
                              ('parseScheduleSlot', 'workflowMedicationHash'))
        cases = [('C7', 'Test', '1 unit'), ('Compartment 10', 'éé', '½ unit'),
                 ('0001', 'Pill', '2'), ('C11', 'Invalid', 'x'), ('C0', 'a', 'b'),
                 ('3x', 'Dose', '3')]
        statements = []
        for compartment, name, dosage in cases:
            arguments = [json.dumps(value, ensure_ascii=True) for value in (compartment, name, dosage)]
            statements.append('std::printf("%%d %%u\\n",parseScheduleSlot(%s),'
                              'workflowMedicationHash(%s,%s));' % tuple(arguments))
        program = ('#include <cstddef>\n#include <cstdint>\n#include <cstring>\n'
                   '#include <cstdio>\n#include <initializer_list>\n' + functions +
                   '\nint main(){\n' + '\n'.join(statements) + '\n}\n')
        zig = root / '.tools' / 'ziglang' / 'ziglang' / 'zig.exe'
        self.assertTrue(zig.is_file(), 'host C++ compiler is unavailable')
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / 'compare.cpp'
            executable = Path(directory) / 'compare.exe'
            source.write_text(program, encoding='utf8')
            subprocess.run([str(zig), 'c++', '-std=c++17', str(source), '-o', str(executable)],
                           check=True, capture_output=True, timeout=60)
            result = subprocess.run([str(executable)], check=True, capture_output=True, text=True, timeout=10)
        for (compartment, name, dosage), line in zip(cases, result.stdout.splitlines(), strict=True):
            cpp_slot, cpp_hash = map(int, line.split())
            try:
                python_slot = normalizer._slot(compartment)
            except ValueError:
                python_slot = 0
            self.assertEqual(cpp_slot, python_slot)
            self.assertEqual(cpp_hash, normalizer._medication_hash(name, dosage))


if __name__ == '__main__':
    unittest.main()
