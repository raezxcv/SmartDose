"""Static safety comparisons for the isolated ESP32 configuration probe.

These checks are not a substitute for firmware tests or physical verification.
They do not read the private gateway header or contact any device.
"""
import difflib
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'SmartDose_Pi_Gateway' / 'SmartDose_Pi_Gateway.ino'
PROBE = ROOT / 'SmartDose_Pi_ConfigProbe' / 'SmartDose_Pi_ConfigProbe.ino'


def function_source(text, name):
    # Select a definition, never its forward declaration.
    match = re.search(r'\b' + re.escape(name) + r'\s*\([^;{}]*\)\s*\{', text)
    if not match:
        raise AssertionError('Function definition not found: ' + name)
    start = text.rfind('\n', 0, match.start()) + 1
    pos = match.end() - 1
    depth, state = 0, 'code'
    while pos < len(text):
        c, following = text[pos], text[pos:pos + 2]
        if state == 'code':
            if following == '//':
                state, pos = 'line', pos + 2
                continue
            if following == '/*':
                state, pos = 'comment', pos + 2
                continue
            if c in ('"', "'"):
                state = c
            elif c == '{':
                depth += 1
            elif c == '}':
                depth -= 1
                if depth == 0:
                    return text[start:pos + 1]
        elif state == 'line':
            if c == '\n':
                state = 'code'
        elif state == 'comment':
            if following == '*/':
                state, pos = 'code', pos + 2
                continue
        else:
            if c == '\\':
                pos += 2
                continue
            if c == state:
                state = 'code'
        pos += 1
    raise AssertionError('Unterminated function: ' + name)


def strip_observer_from_identity_path(text):
    """Normalize only the reviewed passive annotations in identity reads.

    Recombining the three owner checks preserves their original left-to-right
    short-circuit behavior. Unexpected code remains and makes comparison fail.
    """
    text = re.sub(r'\s+', '', text)
    text = re.sub(r'if\(configProbeActive\)configProbeWork\.configProbe(?:Access|Http|Parse)=(?:[0-5]|code|uint8_t\(parseError\.code\(\)\));', '', text)
    text = text.replace('if(configProbeActive)configProbeCaptureMemory();', '')
    text = text.replace('if(!ok&&configProbeActive)configProbeCaptureMemory();', '')
    text = text.replace('DeserializationErrorparseError=deserializeJson(doc,http.getStream());ok=!parseError;',
                        'ok=!deserializeJson(doc,http.getStream());')
    text = text.replace('){returnfalse;}', ')returnfalse;')
    text = text.replace('if(owner.isEmpty())returnfalse;if(!fetchPatientUid())returnfalse;'
                        'if(patientUid!=owner)returnfalse;',
                        'if(owner.isEmpty()||!fetchPatientUid()||patientUid!=owner)returnfalse;')
    return text


def strip_observer_from_config_path(text, name):
    text = re.sub(r'\s+', '', text)
    if name == 'downloadCloudConfigChecked':
        text = text.replace('ConfigProbeScopeprobeScope;', '')
        text = re.sub(r'\{configProbeRecord\([1-9]\);returnfalse;\}', 'returnfalse;', text)
        text = text.replace('if(!cloudSnapshot(before))returnfalse;if(before.busy)returnfalse;'
                            'if(!verifyHardwareAccess())returnfalse;',
                            'if(!cloudSnapshot(before)||before.busy||!verifyHardwareAccess())returnfalse;')
        text = text.replace('if(!cloudReadCompartmentBatch(documents))returnfalse;'
                            'if(!documents.is<JsonArray>())returnfalse;',
                            'if(!cloudReadCompartmentBatch(documents)||!documents.is<JsonArray>())returnfalse;')
        text = text.replace('configProbeRecord(9);', '')
    else:
        text = text.replace('configProbeWork.configProbeHttp=0;', '')
        text = text.replace('{configProbeRecord(4);returnfalse;}', 'returnfalse;')
        text = text.replace('configProbeWork.configProbeHttp=code;', '')
        text = text.replace('boolok=false;if(code==200){DeserializationErrorparseError='
                            'deserializeJson(response,http.getStream());'
                            'configProbeWork.configProbeParse=uint8_t(parseError.code());ok=!parseError;}',
                            'boolok=code==200&&!deserializeJson(response,http.getStream());')
        text = text.replace('if(!ok)configProbeRecord(code==200?6:5);', '')
    return text


class ProbeSafetyComparison(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = BASE.read_text(encoding='utf-8')
        cls.probe = PROBE.read_text(encoding='utf-8') if PROBE.is_file() else ''

    def test_dose_and_schedule_control_functions_match_baseline(self):
        # Any intentional changes to these require a separate medical-workflow review.
        for name in ('homeCarousel', 'moveToSlot', 'executeDispenseCycle',
                     'executeRefillCycle', 'processHardwareRequest',
                     'checkOfflineSchedules', 'checkAndExecuteDueSchedules',
                     'checkHardwareCommands', 'handleButtons',
                     'triggerEmergencySOS', 'serviceLocalEmergencyButton'):
            with self.subTest(function=name):
                self.assertEqual(function_source(self.probe, name),
                                 function_source(self.base, name))

    def test_diff_is_confined_to_diagnostic_sites(self):
        # Protect constants, pin assignments and every other unlisted function
        # from incidental edits; flagged sites still need individual review.
        lines = self.base.splitlines(keepends=True)
        allowed = []
        for name in ('updateLCDDisplay', 'beginTlsRequest', 'firestoreGet',
                     'rtdbGet', 'cloudPublishStatus', 'verifyHardwareAccess',
                     'cloudReadCompartmentBatch', 'downloadCloudConfigChecked'):
            body = function_source(self.base, name)
            position = self.base.index(body)
            first = self.base[:position].count('\n')
            allowed.append((first, first + body.count('\n') + 1))
        struct = re.search(r'(?ms)^struct CloudStatus \{.*?^\};', self.base)
        self.assertIsNotNone(struct)
        first = self.base[:struct.start()].count('\n')
        allowed.append((first, first + struct.group().count('\n') + 1))
        version = next(i for i, line in enumerate(lines)
                       if 'FIRMWARE_VERSION = ' in line)
        allowed.append((version, version + 1))
        insertion = next(i for i, line in enumerate(lines)
                         if line.startswith('static PairingCodeSnapshot localPairingCode'))
        allowed.append((insertion, insertion))
        for tag, i1, i2, _j1, _j2 in difflib.SequenceMatcher(
                None, self.base.splitlines(), self.probe.splitlines(),
                autojunk=False).get_opcodes():
            if tag != 'equal':
                with self.subTest(base_lines=(i1 + 1, i2), change=tag):
                    self.assertTrue(any(lo <= i1 <= i2 <= hi for lo, hi in allowed),
                                    'Non-diagnostic baseline lines changed')

    def test_existing_lcd_operation_and_notice_guards_are_unchanged(self):
        # Scope permitted LCD changes to the pre-existing System Info branch.
        old = function_source(self.base, 'updateLCDDisplay')
        new = function_source(self.probe, 'updateLCDDisplay')
        self.assertIn('if (isOperationActive || !lcdConnectionReady()', new)
        self.assertIn('if (noticeUntil &&', new)
        self.assertEqual(old.split('      default: {', 1)[0],
                         new.split('      default: {', 1)[0])
        for name in ('lcdWriteExpander', 'lcdConnectionReady', 'writeLcdLine',
                     'prepareLcdOperation', 'showLocalNotice'):
            with self.subTest(function=name):
                self.assertEqual(function_source(self.probe, name),
                                 function_source(self.base, name))

    def test_no_new_freertos_queues_and_no_worker_lcd_access(self):
        queues = r'\b(?:xQueueCreate|xQueueCreateStatic)\s*\('
        self.assertEqual(len(re.findall(queues, self.base)),
                         len(re.findall(queues, self.probe)))
        for name in ('downloadCloudConfigChecked', 'cloudReadCompartmentBatch',
                     'cloudTask', 'cloudPublishStatus'):
            body = function_source(self.probe, name)
            for forbidden in ('showLocalNotice(', 'updateLCDDisplay(',
                              'prepareLcdOperation(', 'lcdWrite', 'Wire.', 'lcd.'):
                with self.subTest(function=name, forbidden=forbidden):
                    self.assertNotIn(forbidden, body)

    def test_config_probe_does_not_add_network_or_state_update_calls(self):
        # This checks call counts, not the full control flow: manually review
        # the diff and simulate every failure stage before deploying firmware.
        calls = {
            'downloadCloudConfigChecked': ('verifyHardwareAccess',
                'cloudReadCompartmentBatch', 'acceptCloudCompartment',
                'completeCloudCompartmentSet', 'xQueueOverwrite', 'vTaskDelay'),
            'cloudReadCompartmentBatch': ('beginFirebaseRequest', 'POST',
                'deserializeJson', 'checkFirebaseAuthResponse',
                'piGatewayRecordParseFailure'),
        }
        for name, targets in calls.items():
            old, new = (function_source(text, name) for text in (self.base, self.probe))
            for target in targets:
                call = r'\b' + re.escape(target) + r'\s*\('
                with self.subTest(function=name, call=target):
                    self.assertEqual(len(re.findall(call, new)),
                                     len(re.findall(call, old)))
            with self.subTest(function=name, control_flow=True):
                self.assertEqual(strip_observer_from_config_path(new, name),
                                 strip_observer_from_config_path(old, name))

    def test_identity_checks_are_unchanged_except_passive_status_assignment(self):
        for name in ('fetchPatientUid', 'ensureFirebaseAuth',
                     'checkFirebaseAuthResponse'):
            with self.subTest(function=name):
                self.assertEqual(function_source(self.probe, name),
                                 function_source(self.base, name))
        for name in ('verifyHardwareAccess', 'firestoreGet', 'rtdbGet'):
            with self.subTest(function=name):
                new = strip_observer_from_identity_path(function_source(self.probe, name))
                old = strip_observer_from_identity_path(function_source(self.base, name))
                self.assertEqual(new, old)

    def test_config_failure_stages_are_recorded_without_extra_calls(self):
        config = function_source(self.probe, 'downloadCloudConfigChecked')
        batch = function_source(self.probe, 'cloudReadCompartmentBatch')
        access = re.sub(r'\s+', '', function_source(self.probe, 'verifyHardwareAccess'))
        for marker in ('configProbeAccess=1;if(!ensureFirebaseAuth())',
                       'configProbeAccess=2;if(!rtdbGet(',
                       'configProbeAccess=3;if(owner.isEmpty())',
                       'configProbeAccess=4;if(!fetchPatientUid())',
                       'configProbeAccess=5;if(patientUid!=owner)'):
            with self.subTest(access_marker=marker):
                self.assertIn(marker, access)
        for name in ('firestoreGet', 'rtdbGet'):
            body = function_source(self.probe, name)
            with self.subTest(identity_read=name):
                self.assertIn('configProbeWork.configProbeParse = uint8_t(parseError.code());', body)
                self.assertIn('configProbeCaptureMemory()', body)
        self.assertRegex(config, r'!cloudSnapshot\(before\).*?configProbeRecord\(1\)')
        self.assertRegex(config, r'before\.busy.*?configProbeRecord\(2\)')
        self.assertRegex(config, r'!verifyHardwareAccess\(\).*?configProbeRecord\(3\)')
        self.assertIn('configProbeRecord(7)', config)
        self.assertRegex(config, r'trustedPatientUid != owner.*?configProbeRecord\(8\)')
        self.assertIn('configProbeRecord(9)', config)
        self.assertIn('configProbeRecord(4)', batch)
        self.assertIn('configProbeRecord(code == 200 ? 6 : 5)', batch)

    def test_gateway_tls_path_differs_only_by_numeric_observation(self):
        def compact(source):
            source = re.sub(r'//[^\n]*', '', source)
            return re.sub(r'\s+', '', source)
        old = compact(function_source(self.base, 'beginTlsRequest'))
        new = compact(function_source(self.probe, 'beginTlsRequest'))
        connect = ('configured&&client.connect(address,uint16_t(SMARTDOSE_PI_GATEWAY_PORT),'
                   'SMARTDOSE_PI_GATEWAY_TLS_NAME,SMARTDOSE_PI_GATEWAY_CA_PEM,nullptr,nullptr)')
        observed = ('constboolgatewayConnected=' + connect + ';'
                    'if(configProbeActive&&configured&&!gatewayConnected){charignored[1]={};'
                    'configProbeWork.configProbeGatewayFailed=true;'
                    'configProbeWork.configProbeGatewayTls=client.lastError(ignored,sizeof(ignored));}'
                    'if(gatewayConnected){')
        self.assertEqual(new.count(observed), 1, 'Unexpected TLS diagnostic change')
        self.assertEqual(new.replace(observed, 'if(' + connect + '){', 1), old)

    def test_trace_is_fixed_metadata_on_existing_status_channel(self):
        # No credential, identifier, URL, or raw JSON must be displayed.
        screen = function_source(self.probe, 'updateLCDDisplay')
        for forbidden in ('patientUid', 'idToken', 'apiKey', 'password',
                          'gatewayKey', 'commandId', 'FS_BASE', 'RTDB_BASE'):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, screen)
        self.assertRegex(screen, r'configProbe\w+')
        self.assertIn('cloudStatusQueue', screen)
        status = function_source(self.probe, 'cloudPublishStatus')
        self.assertIn('xQueueOverwrite(cloudStatusQueue', status)
        self.assertRegex(status, r'configProbe\w+')


if __name__ == '__main__':
    unittest.main()
