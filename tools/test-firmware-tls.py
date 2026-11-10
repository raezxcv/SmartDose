#!/usr/bin/env python3
"""Verify the sketch's trust anchors against the live Firebase endpoints."""
from pathlib import Path
import re
import socket
import ssl
import sys

source = (Path(__file__).resolve().parents[1] / 'SmartDose.ino').read_text(encoding='utf-8-sig')
bundle = re.search(r'SMARTDOSE_ROOT_CA\[\].*?R"GTSROOTS\((.*?)\)GTSROOTS"', source, re.S)
if not bundle:
    print('Could not find firmware trust bundle')
    sys.exit(1)
context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
context.check_hostname = True
context.verify_mode = ssl.CERT_REQUIRED
context.load_verify_locations(cadata=bundle.group(1))
hosts = ('identitytoolkit.googleapis.com', 'firestore.googleapis.com',
         'smart-pill-dispenser-baa02-default-rtdb.firebaseio.com')
ok = True
for host in hosts:
    try:
        with socket.create_connection((host, 443), timeout=10) as sock:
            with context.wrap_socket(sock, server_hostname=host):
                print(host + ': certificate verified')
    except (OSError, ssl.SSLError) as error:
        ok = False
        print(host + ': ' + type(error).__name__)
sys.exit(0 if ok else 1)
