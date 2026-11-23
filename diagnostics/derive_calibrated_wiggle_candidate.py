"""Restore the calibrated extraction motion on the deployed Pi gateway sketch."""
from zipfile import ZIP_DEFLATED, ZipFile

from derive_single_stroke_candidate import DEST as SOURCE, ROOT, once
from test_config_probe_static import function_source

NAME = 'SmartDose_Pi_CalibratedWiggle'
DEST = ROOT / '.tools' / NAME / (NAME + '.ino')
PACKAGE = ROOT / 'release' / 'SmartDose-ESP32-Calibrated-Wiggle-V4.zip'
HEADER = 'SmartDoseGatewaySecrets.h'


def derive(source):
    # Preserve an observed active beam even if it clears while returning to rest.
    helper = function_source(source, 'wiggleDispenseServo')
    calibrated = '''bool wiggleDispenseServo(int baseAngle, int slot) {
  const int cycles = (slot == 2 || slot == 10) ? 10 : WIGGLE_CYCLES;
  for (int i = 0; i < cycles; i++) {
    if (pillDropLatched || digitalRead(LDR_PIN) == LDR_ACTIVE_LEVEL) return true;
    dispenseServo.write(constrain(baseAngle - WIGGLE_MAX_DEG, 0, 180));
    waitForLocalHardware(WIGGLE_STEP_MS);
    const bool detected = pillDropLatched || digitalRead(LDR_PIN) == LDR_ACTIVE_LEVEL;
    dispenseServo.write(constrain(baseAngle - WIGGLE_MIN_DEG, 0, 180));
    waitForLocalHardware(WIGGLE_STEP_MS);
    if (detected) return true;
  }
  return pillDropLatched || digitalRead(LDR_PIN) == LDR_ACTIVE_LEVEL;
}'''
    source = once(source, helper, calibrated)
    source = once(source, 'void wiggleDispenseServo(int baseAngle, int slot);',
                  'bool wiggleDispenseServo(int baseAngle, int slot);')
    source = once(source, '''    // Observe the entire stroke and its aftermath. A silent sensor can miss
    // a real release, so an unconfirmed stroke must never cause more motion
    // of the dispensing servo, even for an unfulfilled multi-item request.
    const uint32_t started = millis();
    bool detected = pillDropLatched || digitalRead(LDR_PIN) == LDR_ACTIVE_LEVEL;''',
                  '''    // Wiggle at rest after the calibrated release. The LDR stays armed
    // throughout the stroke, wiggle, and remaining 3-second observation window.
    const uint32_t started = millis();
    bool detected = wiggleDispenseServo(180, slot);''')
    return once(source, '"ONE STROKE V3"', '"CAL WIGGLE V4"')


def main():
    candidate = derive(SOURCE.read_text(encoding='utf-8'))
    DEST.parent.mkdir(parents=True, exist_ok=True)
    DEST.write_text(candidate, encoding='utf-8', newline='\n')
    settings = DEST.with_name(HEADER)
    settings.write_bytes(SOURCE.with_name(HEADER).read_bytes())
    PACKAGE.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(PACKAGE, 'w', ZIP_DEFLATED) as archive:
        for path in (DEST, settings):
            archive.write(path, NAME + '/' + path.name)
    print(PACKAGE.name)


if __name__ == '__main__':
    main()
