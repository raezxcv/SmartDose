#!/usr/bin/env python3
"""Exercise gateway diagnostics and dispatch without hardware or live network."""
from pathlib import Path
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
candidate = root / 'SmartDose_Pi_Gateway_Diagnostic/SmartDose_Pi_Gateway_Diagnostic.ino'
baseline = root / 'SmartDose_Pi_Gateway/SmartDose_Pi_Gateway.ino'
source = (candidate if candidate.exists() else baseline).read_text(encoding='utf-8-sig')

spec = importlib.util.spec_from_file_location('gateway_diagnostic_parser', root / 'tools/test-firmware-local.py')
assert spec and spec.loader
parser = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = parser
spec.loader.exec_module(parser)
functions = parser.functions_for(parser.tokens_for(source))


def function(name, result):
    assert name in functions, f'missing diagnostic behavior: {name}'
    item = functions[name]
    return result + ' ' + source[item.name_offset:item.brace_end + 1] + '\n'


enum = re.search(r'enum\s+GatewayDiagnosticState\s*:\s*uint8_t\s*\{[^}]+\}\s*;', source)
assert enum, 'gateway diagnostic states are missing'

# Reuse the credential-free HTTP/TLS stubs from the existing gateway tests.
existing = (root / 'tools/test-firmware-pi-gateway.py').read_text(encoding='utf8')
fixture = existing.split("harness = r'''", 1)[1].split("'''.replace(", 1)[0]
fixture = fixture.replace('IPAdressPlaceholder', '')
fixture = fixture.replace('using uint32_t=unsigned int;',
                          'using uint8_t=unsigned char; using uint32_t=unsigned int;')
harness = fixture + '\n' + enum.group() + '\nuint8_t gatewayDiagnosticState = GW_WAITING;\nuint32_t gatewayDiagnosticLastResult = 0;\n'
for name, result in (
    ('gatewayDiagnosticAfterConfig', 'uint8_t'),
    ('gatewayDiagnosticAfterResponse', 'uint8_t'),
    ('gatewayDiagnosticVisibleState', 'uint8_t'),
    ('gatewayDiagnosticLabel', 'const char*'),
    ('piGatewayConfigured', 'bool'),
    ('piGatewayTarget', 'bool'),
    ('piGatewayRecordResponse', 'void'),
    ('piGatewayRecordParseFailure', 'void'),
    ('beginTlsRequest', 'bool'),
):
    harness += function(name, result)

harness += r'''
extern "C" int run() {
  const String target("https://firestore.googleapis.com/v1/projects/project/databases/(default)/documents/devices/d");
  const String signin("https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key=key");
  if (gatewayDiagnosticAfterConfig(false) != GW_UNCONFIGURED) return 1;
  if (gatewayDiagnosticAfterConfig(true) != GW_WAITING) return 2;
  if (gatewayDiagnosticAfterResponse(200) != GW_CONNECTED ||
      gatewayDiagnosticAfterResponse(299) != GW_CONNECTED ||
      gatewayDiagnosticAfterResponse(401) != GW_ERROR ||
      gatewayDiagnosticAfterResponse(-1) != GW_ERROR) return 3;
  if (gatewayDiagnosticVisibleState(false,true,GW_CONNECTED,1000,1001)!=GW_UNCONFIGURED) return 16;
  if (gatewayDiagnosticVisibleState(true,false,GW_CONNECTED,1000,1001)!=GW_WAITING) return 17;
  if (gatewayDiagnosticVisibleState(true,true,GW_CONNECTED,0,1001)!=GW_WAITING) return 18;
  if (gatewayDiagnosticVisibleState(true,true,GW_CONNECTED,1000,90999)!=GW_CONNECTED) return 19;
  if (gatewayDiagnosticVisibleState(true,true,GW_CONNECTED,1000,91000)!=GW_WAITING) return 20;
  if (gatewayDiagnosticVisibleState(true,true,GW_FALLBACK,0xfffffff0U,0x20U)!=GW_FALLBACK) return 21;
  for (int a=GW_UNCONFIGURED; a<=GW_ERROR; a++) {
    const char* label=gatewayDiagnosticLabel((uint8_t)a);
    if (!label || !strlen(label) || strlen(label)>16) return 4;
    for (int b=GW_UNCONFIGURED; b<a; b++)
      if (!strcmp(label,gatewayDiagnosticLabel((uint8_t)b))) return 5;
  }
  // A failed pre-dispatch connection can fall back, but must report it.
  { WiFiClientSecure c; HTTPClient h; c.result=false;
    if (!beginTlsRequest(h,c,target) || h.direct!=1 || c.connects!=1 ||
        h.upstreamHeaders || gatewayDiagnosticState!=GW_FALLBACK) return 6;
    piGatewayRecordResponse(200);
    if (gatewayDiagnosticState!=GW_FALLBACK) return 7;
  }
  // The next request during cooldown must not pretend to use the gateway.
  { WiFiClientSecure c; HTTPClient h;
    if (!beginTlsRequest(h,c,target) || h.direct!=1 || c.connects ||
        gatewayDiagnosticState!=GW_FALLBACK) return 8;
  }
  ticks+=30001;
  { WiFiClientSecure c; HTTPClient h;
    if (!beginTlsRequest(h,c,target) || h.gateway!=1 || h.direct || c.connects!=1) return 9;
    piGatewayRecordResponse(200);
    if (gatewayDiagnosticState!=GW_CONNECTED || h.direct) return 10;
    piGatewayRecordParseFailure();
    if (gatewayDiagnosticState!=GW_ERROR || h.direct) return 11;
  }
  // Direct identity authentication must not overwrite the prior gateway result.
  { WiFiClientSecure c; HTTPClient h;
    if (!beginTlsRequest(h,c,signin) || h.direct!=1 || h.gateway || c.connects) return 12;
    piGatewayRecordResponse(200);
    if (gatewayDiagnosticState!=GW_ERROR) return 13;
  }
  ticks+=30001;
  { WiFiClientSecure c; HTTPClient h;
    if (!beginTlsRequest(h,c,target) || h.gateway!=1 || h.direct) return 14;
    piGatewayRecordResponse(503);
    if (gatewayDiagnosticState!=GW_ERROR || h.direct || !piGatewayCooldown) return 15;
  }
  return 0;
}
'''

# The worker must transfer its state using the existing queue; the LCD must
# continue to skip writes during active motion.
publish = function('cloudPublishStatus', 'void')
display = function('updateLCDDisplay', 'void')
assert 'gatewayState' in publish and 'xQueueOverwrite' in publish, 'gateway status not sent through worker queue'
assert 'gatewayState' in display and 'gatewayDiagnosticLabel' in display and 'xQueuePeek' in display, 'gateway status not shown on LCD'
assert 'isOperationActive' in display, 'LCD motion lockout is missing'

clang = next((root / '.tools/android-sdk/ndk').glob('*/toolchains/llvm/prebuilt/*/bin/clang++.exe'))
node = shutil.which('node') or next(str(p) for p in (Path(os.environ['LOCALAPPDATA']) / 'Programs/Python').glob('Python*/Lib/site-packages/playwright/driver/node.exe'))
with tempfile.TemporaryDirectory() as tmp:
    cpp, wasm = Path(tmp) / 'diagnostic.cpp', Path(tmp) / 'diagnostic.wasm'
    cpp.write_text(harness, encoding='utf8')
    subprocess.run([str(clang), '--target=wasm32-unknown-unknown', '-nostdlib', '-fno-exceptions', '-fno-rtti', '-fno-stack-protector', '-std=c++11', '-Wl,--no-entry', '-Wl,--export=run', str(cpp), '-o', str(wasm)], check=True, timeout=30)
    runner = "const fs=require('fs');WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(x=>{let n=x.instance.exports.run();if(n){console.error('Gateway diagnostic case '+n+' failed');process.exitCode=1}else console.log('Gateway diagnostics and dispatch passed: 21 cases')})"
    subprocess.run([node, '-e', runner, str(wasm)], check=True, timeout=15)
