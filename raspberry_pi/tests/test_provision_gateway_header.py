"""Offline tests; generated keys/certificates are throwaway fixtures only."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'raspberry_pi'))
spec = importlib.util.spec_from_file_location('provision_gateway_header',
    ROOT / 'tools' / 'provision_gateway_header.py')
provision = importlib.util.module_from_spec(spec)
spec.loader.exec_module(provision)
OPENSSL = shutil.which('openssl') or (r'C:\Program Files\Git\usr\bin\openssl.exe'
    if os.path.isfile(r'C:\Program Files\Git\usr\bin\openssl.exe') else None)


@unittest.skipUnless(OPENSSL, 'OpenSSL required for offline certificate tests')
class ProvisionGatewayHeaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        folder = Path(cls.temp.name)
        cls.cert, cls.key = folder / 'ca.crt', folder / 'server.key'
        subprocess.run([OPENSSL, 'req', '-x509', '-newkey', 'ec',
            '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes',
            '-keyout', str(cls.key), '-out', str(cls.cert), '-days', '1',
            '-subj', '/CN=smartdose-gateway.local',
            '-addext', 'subjectAltName=DNS:smartdose-gateway.local'],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
        cls.shared = folder / 'gateway.key'
        cls.shared.write_text('0123456789abcdef' * 4, encoding='ascii')
        cls.shared.chmod(0o600)

    @classmethod
    def tearDownClass(cls): cls.temp.cleanup()

    def test_build_header_contains_expected_contract_without_private_tls_key(self):
        output = provision.build_header('10.200.30.40', 'smartdose-gateway.local', 8443,
                                        str(self.shared), str(self.cert), str(self.cert), OPENSSL)
        self.assertIn(b'#define SMARTDOSE_PI_GATEWAY_IPV4 "10.200.30.40"', output)
        self.assertIn(b'#define SMARTDOSE_PI_GATEWAY_TLS_NAME "smartdose-gateway.local"', output)
        self.assertIn(b'#define SMARTDOSE_PI_GATEWAY_KEY_HEX "0123456789abcdef', output)
        self.assertIn(b'#define SMARTDOSE_PI_GATEWAY_CA_PEM', output)
        self.assertNotIn(b'PRIVATE KEY', output)

    def test_rejects_untrusted_certificate_and_invalid_lan_name_or_port(self):
        for ip, name, port in [('8.8.8.8', 'smartdose-gateway.local', 8443),
                               ('127.0.0.1', 'smartdose-gateway.local', 8443),
                               ('192.168.1.2', 'smartdose-gateway.local', 443),
                               ('192.168.1.2', 'other.local', 8443),
                               ('192.168.1.2', 'bad/name', 8443)]:
            with self.subTest(ip=ip, name=name, port=port):
                with self.assertRaises(ValueError):
                    provision.build_header(ip, name, port, str(self.shared),
                                           str(self.cert), str(self.cert), OPENSSL)

    def test_never_accepts_private_key_as_ca_or_server_cert(self):
        with self.assertRaises(ValueError):
            provision.build_header('192.168.1.2', 'smartdose-gateway.local', 8443,
                                   str(self.shared), str(self.key), str(self.cert), OPENSSL)
        with self.assertRaises(ValueError):
            provision.build_header('192.168.1.2', 'smartdose-gateway.local', 8443,
                                   str(self.shared), str(self.cert), str(self.key), OPENSSL)

    def test_refuses_overwrite_and_symlink_even_when_forced(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'SmartDoseGatewaySecrets.h'
            provision.atomic_write(path, b'first', force=False)
            with self.assertRaises(FileExistsError): provision.atomic_write(path, b'second', force=False)
            self.assertEqual(path.read_bytes(), b'first')
            provision.atomic_write(path, b'second', force=True)
            self.assertEqual(path.read_bytes(), b'second')
            if os.name == 'posix': self.assertEqual(path.stat().st_mode & 0o077, 0)
            path.unlink()
            try:
                path.symlink_to(Path(directory) / 'elsewhere')
            except OSError:
                self.skipTest('Local symlinks unavailable')
            with self.assertRaises((FileExistsError, ValueError)):
                provision.atomic_write(path, b'danger', force=True)


if __name__ == '__main__': unittest.main()
