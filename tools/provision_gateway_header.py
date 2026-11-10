#!/usr/bin/env python3
"""Generate the ignored ESP gateway header from locally provisioned files.

Never reads the Pi's TLS private key or prints the shared gateway key.
Nothing is uploaded, deployed, or sent to Firebase by this script.
"""
from __future__ import annotations

import argparse
import ipaddress
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'raspberry_pi'))
import gateway_proxy as gateway


def _public_certificate(path):
    file = Path(path)
    # The helper accepts public certificate files only. Never ask the user for
    # a Pi TLS private-key path; the private key stays on the Pi.
    if (file.suffix.lower() not in ('.crt', '.cer', '.pem') or file.is_symlink()
            or not file.is_file() or file.stat().st_size > 32768):
        raise ValueError('Invalid public certificate')
    try:
        text = file.read_text(encoding='ascii').replace('\r\n', '\n')
        pattern = (r'-----BEGIN CERTIFICATE-----\n'
                   r'(?:[A-Za-z0-9+/=]{1,76}\n)+'
                   r'-----END CERTIFICATE-----(?:\n)?')
        if re.fullmatch(pattern, text) is None:
            raise ValueError('Expected a single public certificate')
        ssl.PEM_cert_to_DER_cert(text)
    except (OSError, UnicodeError, ValueError) as error:
        raise ValueError('Invalid public certificate') from error
    return text.rstrip('\n') + '\n'


def _tls_name(value):
    if not isinstance(value, str) or len(value) > 253 or not value:
        raise ValueError('Invalid TLS name')
    labels = value.split('.')
    if any(not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', item)
           for item in labels):
        raise ValueError('Invalid TLS name')
    return value


def _openssl_path():
    binary = shutil.which('openssl')
    if binary:
        return binary
    windows_git = Path(r'C:\Program Files\Git\usr\bin\openssl.exe')
    return str(windows_git) if windows_git.is_file() else None


def build_header(address, tls_name, port, key_file, ca_file, server_cert, openssl):
    try:
        ip = ipaddress.ip_address(address)
        if ip.version != 4 or not any(ip in network for network in gateway.PRIVATE_NETWORKS):
            raise ValueError('Pi address must be a private LAN IPv4 address')
        tls_name = _tls_name(tls_name)
        if not isinstance(port, int) or not 1024 <= port <= 65535:
            raise ValueError('Invalid gateway port')
        # abspath preserves a final symlink so read_gateway_key can reject it.
        key = gateway.read_gateway_key(os.path.abspath(key_file))
        ca = _public_certificate(ca_file)
        _public_certificate(server_cert)
        if not openssl:
            raise ValueError('OpenSSL is required to verify the server certificate')
        result = subprocess.run([str(openssl), 'verify', '-purpose', 'sslserver',
            '-CAfile', str(ca_file), '-verify_hostname', tls_name, str(server_cert)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, check=False)
        if result.returncode:
            raise ValueError('Server certificate does not match the CA and TLS name')
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise ValueError('Gateway provisioning input is invalid') from error
    # All interpolation is constrained to IPv4, DNS labels, hex and a validated
    # PEM alphabet. The generated file is private and ignored by Git.
    cert_lines = ca.splitlines()
    pieces = ['#pragma once',
              '#define SMARTDOSE_PI_GATEWAY_IPV4 "' + str(ip) + '"',
              '#define SMARTDOSE_PI_GATEWAY_TLS_NAME "' + tls_name + '"',
              '#define SMARTDOSE_PI_GATEWAY_PORT ' + str(port),
              '#define SMARTDOSE_PI_GATEWAY_KEY_HEX "' + key + '"',
              '#define SMARTDOSE_PI_GATEWAY_CA_PEM \\']
    for index, line in enumerate(cert_lines):
        pieces.append('"' + line + '\\n"' + (' \\' if index + 1 < len(cert_lines) else ''))
    return ('\n'.join(pieces) + '\n').encode('ascii')


def atomic_write(path, contents, *, force=False):
    path = Path(path)
    if path.parent.is_symlink() or not path.parent.is_dir():
        raise ValueError('Gateway sketch directory is unavailable')
    if path.is_symlink():
        raise ValueError('Refusing a symbolic-link output')
    if path.exists() and not force:
        raise FileExistsError('Gateway header already exists')
    fd, temporary = tempfile.mkstemp(prefix='.smartdose-gateway-', suffix='.tmp', dir=path.parent)
    try:
        if os.name == 'posix': os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'wb') as handle:
            handle.write(contents)
            handle.flush()
            os.fsync(handle.fileno())
        if force:
            if path.is_symlink(): raise ValueError('Refusing a symbolic-link output')
            os.replace(temporary, path)
        else:
            # Hard-link creation is atomic and fails if any output already
            # exists, unlike a check followed by os.replace().
            os.link(temporary, path)
    finally:
        try: os.unlink(temporary)
        except FileNotFoundError: pass


def main():
    parser = argparse.ArgumentParser(description='Create the local ignored ESP gateway header.')
    parser.add_argument('--ip', required=True, help='Private IPv4 address of the Pi')
    parser.add_argument('--tls-name', required=True, help='DNS name in the Pi server certificate')
    parser.add_argument('--port', type=int, default=8443)
    parser.add_argument('--key-file', required=True, help='Local private gateway key file')
    parser.add_argument('--ca-file', required=True, help='Local public gateway CA certificate')
    parser.add_argument('--server-cert-file', required=True, help='Local public Pi server certificate')
    parser.add_argument('--force', action='store_true', help='Replace an existing local header')
    args = parser.parse_args()
    output = ROOT / 'SmartDose_Pi_Gateway' / 'SmartDoseGatewaySecrets.h'
    try:
        ignore = output.parent / '.gitignore'
        if (output.parent.is_symlink() or not ignore.is_file() or
                'SmartDoseGatewaySecrets.h' not in ignore.read_text(encoding='utf8').splitlines()):
            raise ValueError('The private header is not protected by the local ignore file')
        contents = build_header(args.ip, args.tls_name, args.port, args.key_file,
                                args.ca_file, args.server_cert_file, _openssl_path())
        atomic_write(output, contents, force=args.force)
    except (OSError, ValueError) as error:
        # Never include secret file contents or OpenSSL output in diagnostics.
        print('Gateway header not created: check the inputs, permissions and existing file.', file=sys.stderr)
        return 1
    print('Created the private local gateway header; no device was changed.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
