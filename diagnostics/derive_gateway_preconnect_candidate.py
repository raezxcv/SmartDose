"""Create an isolated ESP32 gateway preconnect candidate; no hardware access."""
from pathlib import Path
from test_config_probe_static import function_source

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / '.tools/SmartDose_Pi_GatewayOnlyCandidate/SmartDose_Pi_GatewayOnlyCandidate.ino'
DEST = ROOT / '.tools/SmartDose_Pi_PreconnectCandidate/SmartDose_Pi_PreconnectCandidate.ino'


def derive(source):
    before = function_source(source, 'beginTlsRequest')
    old = '''      if (gatewayConnected) {
        if (probeBatch) configProbeWork.configProbeRoute = 'G'; // Gateway socket preconnected.'''
    new = '''      if (gatewayConnected) {
        // ESP32 core 3.3.12 HTTPClient::connect() discards a fresh socket
        // when reuse is disabled by useHTTP10(true). Preserve this one
        // preconnected, certificate-verified Pi socket for the first request.
        // Pi replies HTTP/1.0 with Connection: close; HTTPClient and the
        // local client lifetime close it after this request, without replay.
        http.setReuse(true);
        http.setFollowRedirects(HTTPC_DISABLE_FOLLOW_REDIRECTS);
        if (probeBatch) configProbeWork.configProbeRoute = 'G'; // Gateway socket preconnected.'''
    if before.count(old) != 1:
        raise ValueError('Gateway transport changed; refusing candidate')
    after = before.replace(old, new, 1)
    if source.count(before) != 1:
        raise ValueError('Ambiguous gateway transport')
    source = source.replace(before, after, 1)
    if source.count('first = "GWONLY V1" + attempt;') != 1:
        raise ValueError('Unexpected LCD marker')
    return source.replace('first = "GWONLY V1" + attempt;', 'first = "PRECON V1" + attempt;', 1)


if __name__ == '__main__':
    DEST.parent.mkdir(parents=True, exist_ok=True)
    DEST.write_text(derive(SOURCE.read_text(encoding='utf-8')), encoding='utf-8', newline='\n')
    (DEST.parent / 'SmartDoseGatewaySecrets.h').write_bytes((SOURCE.parent / 'SmartDoseGatewaySecrets.h').read_bytes())
    print('Local candidate generated; no upload performed.')
