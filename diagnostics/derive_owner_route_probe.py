"""Generate an isolated device-owner route probe; never upload or contact hardware."""
from pathlib import Path
from test_config_probe_static import function_source

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / '.tools/SmartDose_Pi_ScopedCommandsCandidate/SmartDose_Pi_ScopedCommandsCandidate.ino'
DEST = ROOT / '.tools/SmartDose_Pi_OwnerRouteProbe/SmartDose_Pi_OwnerRouteProbe.ino'


def one(source, before, after):
    if source.count(before) != 1:
        raise ValueError('Unexpected source; refusing candidate')
    return source.replace(before, after, 1)


def derive(source):
    # Only the route selection for the checked Firestore owner GET is observed;
    # all existing network choices and return conditions remain the same.
    before = '  const bool probeBatch = configProbeActive && configProbeBatchActive && url.startsWith(FS_BASE) && url.endsWith(":batchGet");'
    after = '''  const bool probeOwner = configProbeActive && configProbeWork.configProbeAccess == 4 &&
      url.startsWith(FS_BASE);
  const bool probeBatch = configProbeActive && ((configProbeBatchActive &&
      url.startsWith(FS_BASE) && url.endsWith(":batchGet")) || probeOwner);'''
    source = one(source, before, after)
    source = one(source, '          second = "POOL:" + String(status.configProbePoolKiB) + "K";',
        '          second = status.configProbeStage == 3 && status.configProbeAccess == 4 ?\n'
        '              "WHY:" + String(status.configProbePoolKiB) : "POOL:" + String(status.configProbePoolKiB) + "K";')
    source = one(source, '          first = "ONLINE V1" + attempt;', '          first = "ROUTE V1" + attempt;')
    # Classify failed headers separately without exposing values or changing
    # whether the original strict header validator accepts a response.
    marker = 'template<class C, class Clock, class Yield> class Reader {'
    helper = '''// Diagnostic only: report header category, never values or credentials.
template<class Http> uint8_t headerFailureReason(Http& http) {
  unsigned lengths = 0, encodings = 0, etags = 0;
  for (int i=0; i<http.headers(); ++i) {
    const auto name = http.headerName(i); const auto value = http.header(i);
    if (equalAsciiCase(name.c_str(), "Transfer-Encoding")) return 2;
    if (equalAsciiCase(name.c_str(), "Content-Encoding") &&
        (++encodings != 1 || !equalAsciiCase(value.c_str(), "identity"))) return 3;
    if (equalAsciiCase(name.c_str(), "ETag") && (++etags != 1 || value.length() == 0)) return 5;
    if (equalAsciiCase(name.c_str(), "Content-Length")) {
      if (++lengths != 1 || value.length() == 0 || value.length() > 5) return 4;
      size_t parsed = 0;
      for (size_t j=0; j<value.length(); ++j) {
        char c = value.c_str()[j];
        if (c < '0' || c > '9') return 4;
        parsed = parsed*10 + size_t(c-'0');
        if (parsed > 65536) return 4;
      }
      if (!parsed) return 4;
      if (http.getSize() < 0 || size_t(http.getSize()) != parsed) return 6;
    }
  }
  return lengths == 0 ? 1 : 7;
}
'''
    source = one(source, marker, helper + marker)
    source = one(source,
        '                   uint8_t* parseCode = nullptr, bool requireEtag = false) {\n'
        '  const size_t length = stream_retry_v3::validHeaders(http, requireEtag);\n'
        '  if (!length) { if (parseCode) *parseCode = uint8_t(DeserializationError::IncompleteInput); return false; }',
        '                   uint8_t* parseCode = nullptr, bool requireEtag = false, uint8_t* why = nullptr) {\n'
        '  if (why) *why = 0;\n'
        '  const size_t length = stream_retry_v3::validHeaders(http, requireEtag);\n'
        '  if (!length) { if (parseCode) *parseCode = uint8_t(DeserializationError::IncompleteInput);\n'
        '    if (why) *why = stream_retry_v3::headerFailureReason(http); return false; }')
    source = one(source,
        '  const bool ok = !error && !doc.overflowed() && reader.finish();\n'
        '  if (!ok) {',
        '  const bool ok = !error && !doc.overflowed() && reader.finish();\n'
        '  if (why && !ok) *why = error ? uint8_t(20 + error.code()) : doc.overflowed() ? 24 : 30;\n'
        '  if (!ok) {')
    firestore_get = function_source(source, 'firestoreGet')
    patched_get = one(firestore_get,
        '    ok = readFixedJson(http, client, doc, &parseCode);\n'
        '    if (configProbeActive) configProbeWork.configProbeParse = parseCode;',
        '    uint8_t* why = configProbeActive && configProbeWork.configProbeAccess == 4 ?\n'
        '        &configProbeWork.configProbePoolKiB : nullptr;\n'
        '    ok = readFixedJson(http, client, doc, &parseCode, false, why);\n'
        '    if (configProbeActive) configProbeWork.configProbeParse = parseCode;')
    source = one(source, firestore_get, patched_get)
    return source


if __name__ == '__main__':
    DEST.parent.mkdir(parents=True, exist_ok=True)
    DEST.write_text(derive(SOURCE.read_text(encoding='utf-8')), encoding='utf-8', newline='\n')
    print('Isolated probe generated; no upload performed.')
