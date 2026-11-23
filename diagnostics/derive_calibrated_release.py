"""Package the no-standby Pi firmware with the Scheduler Fix local calibration."""
import re
from zipfile import ZIP_DEFLATED, ZipFile

from derive_calibrated_wiggle_candidate import DEST as SOURCE, HEADER, ROOT, once
from test_config_probe_static import function_source

NAME = 'SmartDose_Pi_CalibratedRelease'
DEST = ROOT / '.tools' / NAME / (NAME + '.ino')
REFERENCE = ROOT / 'SmartDose_Pi_Scheduler_Fix/SmartDose_Pi_Scheduler_Fix.ino'
PACKAGE = ROOT / 'release/SmartDose-ESP32-Calibrated-Release-V5.zip'


def angle_table(source):
    return re.search(r'^const int slotDispenseAngles\[11\] = \{[^}]+\};', source, re.M)[0]


def derive(source, reference):
    source = once(source, angle_table(source), angle_table(reference))
    # Use the proven wiggle motion, retaining a sampled drop until the caller
    # has seen it even if the beam clears during the return to rest.
    helper = function_source(reference, 'wiggleDispenseServo')
    helper = once(helper, 'void wiggleDispenseServo', 'bool wiggleDispenseServo')
    helper = once(helper, '  const int cycles', '  bool detected = false;\n  const int cycles')
    sample = 'pillDropLatched || digitalRead(LDR_PIN) == LDR_ACTIVE_LEVEL'
    check = '    if (' + sample + ') break;'
    if helper.count(check) != 2:
        raise ValueError('Unexpected sensor checks in the reference wiggle')
    helper = helper.replace(check, '    detected = ' + sample + ';\n    if (detected) break;')
    helper = once(helper, '  dispenseServo.write(baseAngle);',
                  '  dispenseServo.write(baseAngle);\n  return detected || ' + sample + ';')
    source = once(source, function_source(source, 'wiggleDispenseServo'), helper)

    cycle = function_source(source, 'executeDispenseCycle')
    start = cycle.index('    // Wiggle at rest')
    end = cycle.index('    monitorPillDrop = false;', start)
    observed = '''    // Keep the LDR armed through the stroke and wiggle. A slow drop gets
    // the full observation window after the dispensing servo returns to rest.
    bool detected = wiggleDispenseServo(180, slot);
    const uint32_t started = millis();
    while (!detected && millis() - started < 3000) {
      detected = pillDropLatched || digitalRead(LDR_PIN) == LDR_ACTIVE_LEVEL;
      if (!detected) waitForLocalHardware(1);
    }
    detected = detected || pillDropLatched || digitalRead(LDR_PIN) == LDR_ACTIVE_LEVEL;
'''
    source = once(source, cycle, cycle[:start] + observed + cycle[end:])
    return once(source, '"CAL WIGGLE V4"', '"CAL RELEASE V5"')


def main():
    candidate = derive(SOURCE.read_text(encoding='utf-8'), REFERENCE.read_text(encoding='utf-8'))
    DEST.parent.mkdir(parents=True, exist_ok=True)
    DEST.write_text(candidate, encoding='utf-8', newline='\n')
    settings = DEST.with_name(HEADER)
    settings.write_bytes(SOURCE.with_name(HEADER).read_bytes())
    with ZipFile(PACKAGE, 'w', ZIP_DEFLATED) as archive:
        for path in (DEST, settings):
            archive.write(path, NAME + '/' + path.name)
    print(PACKAGE.name)


if __name__ == '__main__':
    main()
