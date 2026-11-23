"""Derive a local candidate only; never upload or contact hardware."""
from pathlib import Path
from test_config_probe_static import function_source

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / '.tools/SmartDose_Pi_OwnerRouteProbe/SmartDose_Pi_OwnerRouteProbe.ino'
DEST = ROOT / '.tools/SmartDose_Pi_GatewayOnlyCandidate/SmartDose_Pi_GatewayOnlyCandidate.ino'


def one(text, old, new):
    if text.count(old) != 1:
        raise ValueError('Source changed; refusing to derive candidate')
    return text.replace(old, new, 1)


def derive(text):
    text = one(text,
        '// Only cloudTask performs HTTP work, so these fields are worker-owned. A\n'
        '// dispatched operation is NEVER retried here; a failure selects direct\n'
        '// Firebase only for a later, independently initiated request.',
        '// Only cloudTask performs HTTP work, so these fields are worker-owned.\n'
        '// A dispatched operation is NEVER retried here. After a gateway failure,\n'
        '// Firestore and RTDB remain blocked until a later Pi reconnect attempt.')
    text = one(text,
        '  uint8_t configProbePoolKiB;\n};\nstruct SmsJob {',
        '  uint8_t configProbePoolKiB;\n'
        '  char lastGatewayFailureKind;\n'
        '  int32_t lastGatewayFailureDetail;\n'
        '};\nstruct SmsJob {')
    text = one(text,
        'static bool piGatewayResponseWasGateway = false;',
        'static bool piGatewayResponseWasGateway = false;\n'
        '// Worker-owned last failure, deliberately retained across retries.\n'
        'static char lastGatewayFailureKind = \'-\';\n'
        'static int32_t lastGatewayFailureDetail = 0;')
    text = one(text,
        '  if (piGatewayRequestInFlight && (code < 0 || code == 403 || code >= 500)) {\n'
        '    piGatewayCooldown = true;',
        '  if (piGatewayRequestInFlight && (code < 0 || code == 403 || code >= 500)) {\n'
        '    lastGatewayFailureKind = \'H\';\n'
        '    lastGatewayFailureDetail = code;\n'
        '    piGatewayCooldown = true;')
    text = one(text,
        'void piGatewayRecordParseFailure() {\n'
        '  if (piGatewayResponseWasGateway) {\n'
        '    piGatewayCooldown = true;',
        'void piGatewayRecordParseFailure() {\n'
        '  if (piGatewayResponseWasGateway) {\n'
        '    lastGatewayFailureKind = \'P\';\n'
        '    lastGatewayFailureDetail = 0;\n'
        '    piGatewayCooldown = true;')
    text = one(text,
        '  status.configProbePoolKiB = configProbeWork.configProbePoolKiB;',
        '  status.configProbePoolKiB = configProbeWork.configProbePoolKiB;\n'
        '  status.lastGatewayFailureKind = lastGatewayFailureKind;\n'
        '  status.lastGatewayFailureDetail = lastGatewayFailureDetail;')
    text = one(text,
        '          second = status.configProbeClientTlsValid ? "TLS:" + String(status.configProbeClientTls) : "TLS:--";',
        '          second = "LAST:" + String(status.lastGatewayFailureKind) + " " + String(status.lastGatewayFailureDetail);')
    fn = function_source(text, 'beginTlsRequest')
    changed = one(fn,
        '  if (gatewayConfigured && piGatewayTarget(url)) {',
        '  const bool gatewayTarget = piGatewayTarget(url);\n'
        '  if (gatewayTarget && !gatewayConfigured) return false;\n'
        '  if (gatewayTarget) {')
    changed = one(changed,
        "    if (probeBatch) configProbeWork.configProbeRoute = 'C'; // Direct while gateway cooldown applies.",
        "    if (probeBatch) configProbeWork.configProbeRoute = 'C'; // Gateway cooldown: no request is sent.")
    changed = one(changed,
        "      // No HTTP request was dispatched: only here is a direct attempt safe.\n"
        "      if (probeBatch) configProbeWork.configProbeRoute = 'F'; // Direct after gateway preconnect failed.",
        "      // No HTTP request was dispatched. Wait for a later Pi reconnect.\n"
        "      if (probeBatch) configProbeWork.configProbeRoute = 'F'; // Gateway preconnect failed.")
    changed = one(changed,
        '      if (configProbeActive && configured && !gatewayConnected) {\n'
        '        // Read the numeric error before stop(); never display the description.\n'
        '        char ignored[1] = {};\n'
        '        configProbeWork.configProbeGatewayFailed = true;\n'
        '        configProbeWork.configProbeGatewayTls = client.lastError(ignored, sizeof(ignored));\n'
        '      }',
        '      if (!gatewayConnected) {\n'
        '        char ignored[1] = {};\n'
        '        lastGatewayFailureKind = configured ? \'T\' : \'B\';\n'
        '        lastGatewayFailureDetail = configured ? client.lastError(ignored, sizeof(ignored)) : 0;\n'
        '        if (configProbeActive && configured) {\n'
        '          configProbeWork.configProbeGatewayFailed = true;\n'
        '          configProbeWork.configProbeGatewayTls = lastGatewayFailureDetail;\n'
        '        }\n'
        '      }')
    changed = one(changed,
        '      piGatewayFailedAt = millis();\n'
        '    }\n'
        '  }\n'
        '  client.setCACert(SMARTDOSE_ROOT_CA);',
        '      piGatewayFailedAt = millis();\n'
        '    }\n'
        '    // All Firestore and RTDB requests fail closed while Pi is unavailable.\n'
        '    // Never replay a dispatched request, and never fall back to direct Firebase.\n'
        '    return false;\n'
        '  }\n'
        '  client.setCACert(SMARTDOSE_ROOT_CA);')
    text = one(text, fn, changed)
    text = one(text, '          first = "ROUTE V1" + attempt;',
               '          first = "GWONLY V1" + attempt;')
    return text


if __name__ == '__main__':
    DEST.parent.mkdir(parents=True, exist_ok=True)
    DEST.write_text(derive(SOURCE.read_text(encoding='utf-8')), encoding='utf-8', newline='\n')
    (DEST.parent / 'SmartDoseGatewaySecrets.h').write_bytes((SOURCE.parent / 'SmartDoseGatewaySecrets.h').read_bytes())
    print('Local candidate generated; no upload performed.')
