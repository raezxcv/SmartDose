"""Construct the isolated, private v3.4.37 probe from reviewed v3.4.36.

Never logs credentials, contacts hardware, or edits the original sketch.
"""
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'SmartDose_Pi_ConfigProbe' / 'SmartDose_Pi_ConfigProbe.ino'
HEADER = SOURCE.with_name('SmartDoseGatewaySecrets.h')
TARGET = ROOT / 'SmartDose_Pi_ConfigProbeV2'


def once(text, before, after):
    if text.count(before) != 1:
        raise ValueError('Unexpected source structure; no output generated')
    return text.replace(before, after, 1)


def transform(text):
    text = once(text, 'const char* FIRMWARE_VERSION = "v3.4.36"; // Isolated configuration diagnostic, based on v3.4.35.',
                'const char* FIRMWARE_VERSION = "v3.4.37"; // Isolated route diagnostic, based on v3.4.36.')
    text = once(text, '  uint32_t configProbeLargest;\n};', '''  uint32_t configProbeLargest;
  uint8_t configProbeAttempt;
  char configProbeRoute;
  bool configProbeGatewayChecked;
  bool configProbeGatewayConfigured;
  bool configProbeClientTlsValid;
  int32_t configProbeClientTls;
  uint32_t configProbePreHeap;
  uint32_t configProbePreLargest;
  uint32_t configProbePostHeap;
  uint32_t configProbePostLargest;
};''')
    text = once(text, 'static bool configProbeMemoryCaptured = false;', '''static bool configProbeMemoryCaptured = false;
static bool configProbeBatchActive = false;
static uint8_t configProbeSequence = 0;''')
    text = once(text, '    configProbeWork = {};\n    configProbeMemoryCaptured = false;', '''    configProbeWork = {};
    configProbeSequence = configProbeSequence % 99 + 1;
    configProbeWork.configProbeAttempt = configProbeSequence;
    configProbeWork.configProbeRoute = 'U';
    configProbeMemoryCaptured = false;''')
    old = '''        const uint8_t page = (millis() / 4000) % 4;
        if (page < 2) {
          first = DEVICE_ID + " " + FIRMWARE_VERSION;
          second = page == 1 && localPairingCode.pin[0] ?
              "PAIR PIN: " + String(localPairingCode.pin) : status.wifi ? String(status.ip) : "Local mode ready";
        } else if (page == 2) {
          first = "CFG:" + String(status.configProbeStage) + " A:" + String(status.configProbeAccess);
          second = "HTTP:" + String(status.configProbeHttp) + " P:" + String(status.configProbeParse);
        } else {
          first = status.configProbeGatewayFailed ? "GTLS:" + String(status.configProbeGatewayTls) : "GTLS:--";
          second = "H:" + String(status.configProbeHeap / 1024) + "/" + String(status.configProbeLargest / 1024) + "K";
        }'''
    new = '''        const uint32_t pageTick = millis() / 4000;
        const uint32_t cycle = pageTick / 6;
        const uint8_t page = pageTick % 6;
        // One main-task-only snapshot per rotation keeps pages from mixing
        // results when the background worker completes another retry.
        static CloudStatus latchedProbeStatus = {};
        static uint32_t latchedProbeCycle = UINT32_MAX;
        if (latchedProbeCycle != cycle) {
          latchedProbeStatus = status;
          latchedProbeCycle = cycle;
        }
        if (page >= 2) status = latchedProbeStatus;
        const String attempt = " #" + String(status.configProbeAttempt);
        if (page < 2) {
          first = DEVICE_ID + " " + FIRMWARE_VERSION;
          second = page == 1 && localPairingCode.pin[0] ?
              "PAIR PIN: " + String(localPairingCode.pin) : status.wifi ? String(status.ip) : "Local mode ready";
        } else if (page == 2) {
          first = "CFG:" + String(status.configProbeStage) + " A:" + String(status.configProbeAccess) + attempt;
          second = "HTTP:" + String(status.configProbeHttp) + " P:" + String(status.configProbeParse);
        } else if (page == 3) {
          first = (status.configProbeGatewayFailed ? "GTLS:" + String(status.configProbeGatewayTls) : "GTLS:--") + attempt;
          second = "H:" + String(status.configProbeHeap / 1024) + "/" + String(status.configProbeLargest / 1024) + "K";
        } else if (page == 4) {
          first = "R:" + String(status.configProbeRoute) + " " +
              (status.configProbeGatewayChecked ? "C:" + String(status.configProbeGatewayConfigured ? 1 : 0) : "C:?") + attempt;
          second = status.configProbeClientTlsValid ? "TLS:" + String(status.configProbeClientTls) : "TLS:--";
        } else {
          first = "MEM KB" + attempt;
          second = String(status.configProbePreHeap / 1024) + "/" + String(status.configProbePreLargest / 1024) + ">" +
              String(status.configProbePostHeap / 1024) + "/" + String(status.configProbePostLargest / 1024);
        }'''
    text = once(text, old, new)
    text = once(text, '  if (piGatewayConfigured() && piGatewayTarget(url)) {', '''  // Compute the same gateway decision once; record it only for the batch URL.
  const bool probeBatch = configProbeActive && configProbeBatchActive && url.startsWith(FS_BASE) && url.endsWith(":batchGet");
  const bool gatewayConfigured = piGatewayConfigured();
  if (probeBatch) {
    configProbeWork.configProbeGatewayChecked = true;
    configProbeWork.configProbeGatewayConfigured = gatewayConfigured;
    configProbeWork.configProbeRoute = 'D'; // Direct: gateway unconfigured or URL ineligible.
  }
  if (gatewayConfigured && piGatewayTarget(url)) {
    if (probeBatch) configProbeWork.configProbeRoute = 'U'; // Decision not made yet.''')
    text = once(text, '''    const uint32_t now = millis();
    if (!piGatewayCooldown || uint32_t(now - piGatewayFailedAt) >= 30000UL) {''', '''    const uint32_t now = millis();
    if (probeBatch) configProbeWork.configProbeRoute = 'C'; // Direct while gateway cooldown applies.
    if (!piGatewayCooldown || uint32_t(now - piGatewayFailedAt) >= 30000UL) {''')
    text = once(text, '''      if (gatewayConnected) {
        piGatewayCooldown = false;''', '''      if (gatewayConnected) {
        if (probeBatch) configProbeWork.configProbeRoute = 'G'; // Gateway socket preconnected.
        piGatewayCooldown = false;''')
    text = once(text, '''      const bool gatewayConnected = configured && client.connect(address, uint16_t(SMARTDOSE_PI_GATEWAY_PORT),''', '''      if (probeBatch) {
        configProbeWork.configProbePreHeap = ESP.getFreeHeap();
        configProbeWork.configProbePreLargest = ESP.getMaxAllocHeap();
      }
      const bool gatewayConnected = configured && client.connect(address, uint16_t(SMARTDOSE_PI_GATEWAY_PORT),''')
    text = once(text, '''      // No HTTP request was dispatched: only here is a direct attempt safe.
      client.stop();''', '''      // No HTTP request was dispatched: only here is a direct attempt safe.
      if (probeBatch) configProbeWork.configProbeRoute = 'F'; // Direct after gateway preconnect failed.
      client.stop();''')
    text = once(text, '''  status.configProbeLargest = configProbeWork.configProbeLargest;
  if (status.wifi)''', '''  status.configProbeLargest = configProbeWork.configProbeLargest;
  status.configProbeAttempt = configProbeWork.configProbeAttempt;
  status.configProbeRoute = configProbeWork.configProbeRoute;
  status.configProbeGatewayChecked = configProbeWork.configProbeGatewayChecked;
  status.configProbeGatewayConfigured = configProbeWork.configProbeGatewayConfigured;
  status.configProbeClientTlsValid = configProbeWork.configProbeClientTlsValid;
  status.configProbeClientTls = configProbeWork.configProbeClientTls;
  status.configProbePreHeap = configProbeWork.configProbePreHeap;
  status.configProbePreLargest = configProbeWork.configProbePreLargest;
  status.configProbePostHeap = configProbeWork.configProbePostHeap;
  status.configProbePostLargest = configProbeWork.configProbePostLargest;
  if (status.wifi)''')
    old = '''  configProbeWork.configProbeHttp = 0;
  if (!beginFirebaseRequest(http, client, FS_BASE + ":batchGet")) {
    configProbeRecord(4); return false;
  }
  http.addHeader("Content-Type", "application/json");
  int code = http.POST(body); checkFirebaseAuthResponse(code);
  configProbeWork.configProbeHttp = code;'''
    new = '''  configProbeWork.configProbeHttp = 0;
  configProbeWork.configProbePreHeap = ESP.getFreeHeap();
  configProbeWork.configProbePreLargest = ESP.getMaxAllocHeap();
  configProbeBatchActive = true;
  const bool requestReady = beginFirebaseRequest(http, client, FS_BASE + ":batchGet");
  configProbeBatchActive = false;
  if (!requestReady) {
    configProbeWork.configProbePostHeap = ESP.getFreeHeap();
    configProbeWork.configProbePostLargest = ESP.getMaxAllocHeap();
    configProbeRecord(4); return false;
  }
  http.addHeader("Content-Type", "application/json");
  if (configProbeWork.configProbeRoute != 'G') {
    // For direct routes the HTTP client connects inside POST.
    configProbeWork.configProbePreHeap = ESP.getFreeHeap();
    configProbeWork.configProbePreLargest = ESP.getMaxAllocHeap();
  }
  int code = http.POST(body);
  if (code < 0) {
    char ignored[1] = {};
    configProbeWork.configProbeClientTls = client.lastError(ignored, sizeof(ignored));
    configProbeWork.configProbeClientTlsValid = true;
  }
  configProbeWork.configProbePostHeap = ESP.getFreeHeap();
  configProbeWork.configProbePostLargest = ESP.getMaxAllocHeap();
  checkFirebaseAuthResponse(code);
  configProbeWork.configProbeHttp = code;'''
    return once(text, old, new)


def main():
    source = SOURCE.read_text(encoding='utf8')
    updated = transform(source)
    if TARGET.exists():
        raise SystemExit('Target exists; no files overwritten')
    TARGET.mkdir()
    (TARGET / '.gitignore').write_text('*\n', encoding='utf8')
    (TARGET / 'SmartDose_Pi_ConfigProbeV2.ino').write_text(updated, encoding='utf8', newline='\n')
    shutil.copyfile(HEADER, TARGET / 'SmartDoseGatewaySecrets.h')
    print('Private isolated diagnostic created; no deployment performed.')


if __name__ == '__main__':
    main()
