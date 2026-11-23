"""Host-only tests; uses real Pi encoder and real ArduinoJson 6 and 7."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'raspberry_pi'))
import gateway_config_prototype as pi

DEVICE = 'SD-0124'
OWNER = 'P' * 128
KEY = '0123456789abcdef' * 4


class Headers:
    def get_all(self, name):
        return {'Authorization': ['Bearer test.token'],
                'X-SmartDose-Gateway-Key': [KEY]}.get(name)


def fixture(kind):
    slots = []
    for i in range(1, 11):
        # Each field is unique and exactly 80 UTF-8 bytes, preventing string
        # deduplication from making the memory measurement artificially small.
        if kind == 'ascii':
            name, dosage = 'N' * 78 + f'{i:02}', 'D' * 78 + f'{i:02}'
        elif kind == 'escaped':
            name, dosage = '\x01' * 55 + 'N' * 23 + f'{i:02}', '\x02' * 55 + 'D' * 23 + f'{i:02}'
        else:
            name, dosage = '\u00e9' * 39 + f'{i:02}', '\u00f1' * 39 + f'{i:02}'
        fields = {
            'patientUid': {'stringValue': OWNER}, 'deviceId': {'stringValue': DEVICE},
            'compartmentNumber': {'integerValue': str(i)}, 'stockCount': {'integerValue': '2147483647'},
            'medicationName': {'stringValue': name}, 'dosage': {'stringValue': dosage},
        }
        slots.append({'found': {'name': pi.PROJECT_ROOT + f'compartments/{DEVICE}_comp_{i}', 'fields': fields}})
    def fetch(kind, token, device):
        assert token == 'test.token' and device == DEVICE
        return {'access': {'patientUid': OWNER},
                'device': {'fields': {'patientUid': {'stringValue': OWNER}}},
                'batch': slots}[kind]
    result = pi.handle('GET', '/v1/device/config', Headers(), b'', KEY, DEVICE, fetch)
    assert result.status == 200
    return result.body


class DecoderTests(unittest.TestCase):
    def test_real_arduinojson_and_real_pi_output(self):
        zig = ROOT / '.tools/ziglang/ziglang/zig.exe'
        source = ROOT / 'diagnostics/compact_config_decoder/test_compact_decoder.cpp'
        libraries = (ROOT / '.tools/arduino-user/libraries/ArduinoJson/src',
                     ROOT / '.tools/arduinojson7/ArduinoJson-7.4.3/src')
        with tempfile.TemporaryDirectory(prefix='smartdose-compact-') as temporary:
            directory = Path(temporary)
            for version, library, target in ((6, libraries[0], None), (6, libraries[0], 'x86-windows-gnu'),
                                             (7, libraries[1], None)):
                exe = directory / f'test-v{version}-{target or "native"}.exe'
                flags = ['-target', target] if target else []
                subprocess.run([str(zig), 'c++', *flags, '-std=c++17', '-I', str(library), '-I', str(source.parent),
                                str(source), '-o', str(exe)], check=True)
                for kind in ('ascii', 'escaped', 'unicode'):
                    path = directory / f'{kind}.json'
                    path.write_bytes(fixture(kind))
                    result = subprocess.run([str(exe), str(path)], check=True, capture_output=True, text=True)
                    print(f'ArduinoJson {version} {target or "native"} {kind}: {result.stdout.strip()}')


if __name__ == '__main__':
    unittest.main()
