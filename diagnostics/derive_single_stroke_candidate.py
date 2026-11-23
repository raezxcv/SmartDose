"""Build the isolated single-stroke sketch from the local PRECON source."""
from pathlib import Path

from test_config_probe_static import function_source

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / '.tools/SmartDose_Pi_PreconnectCandidate/SmartDose_Pi_PreconnectCandidate.ino'
DEST = ROOT / '.tools/SmartDose_Pi_SingleStroke/SmartDose_Pi_SingleStroke.ino'


def once(text, old, new):
    if text.count(old) != 1:
        raise ValueError('Unexpected PRECON source at ' + old.splitlines()[0])
    return text.replace(old, new, 1)


def derive(source):
    old = function_source(source, 'executeDispenseCycle')
    cycle = once(old, '  if (localOutbox.count', '''  if (localAutomaticPaused) {
    lastDispenseError = "Dispensing paused. Inspect the tray and reconcile stock before resuming.";
    showLocalNotice("Inspect dispenser", "Review to resume");
    return false;
  }
  if (localOutbox.count''')
    cycle = once(cycle, '''  const bool wasAutomaticallyPaused = localAutomaticPaused;
  const bool durableHold = persistAutomaticPause(true);
  if (!durableHold && (triggerType == "scheduled" || triggerType == "rtc_schedule"))''',
                 '''  // A reset during any release leaves the existing inspection hold in NVS.
  if (!persistAutomaticPause(true))''')
    cycle = once(cycle, 'Cannot persist the automatic dose safety state; no action performed.',
                 'Could not save the inspection hold; no dispense performed.')
    cycle = once(cycle, '  bool verified = false;', '''  bool verified = false;
  bool releaseUncertain = false;''')
    start = cycle.index('    bool detected = false;')
    end = cycle.index('    verified = true;', start)
    cycle = cycle[:start] + '''    if (pillDropLatched || digitalRead(LDR_PIN) == LDR_ACTIVE_LEVEL) {
      monitorPillDrop = false;
      lastDispenseError = "Unexpected drop signal before stroke; inspect the tray.";
      break;
    }
    const int targetAngle = slotDispenseAngles[slot];
    smoothServoMove(dispenseServo, dispenseServo.read(), targetAngle, 3);
    waitForLocalHardware(200);
    smoothServoMove(dispenseServo, targetAngle, 180, 3);
    // Observe the entire stroke and its aftermath. A silent sensor can miss
    // a real release, so an unconfirmed stroke must never cause more motion
    // of the dispensing servo, even for an unfulfilled multi-item request.
    const uint32_t started = millis();
    bool detected = pillDropLatched || digitalRead(LDR_PIN) == LDR_ACTIVE_LEVEL;
    while (!detected && millis() - started < 3000) {
      waitForLocalHardware(1);
      detected = pillDropLatched || digitalRead(LDR_PIN) == LDR_ACTIVE_LEVEL;
    }
    monitorPillDrop = false;
    if (!detected) {
      releaseUncertain = true;
      lastDispenseError = "Release unconfirmed after one stroke. Inspect tray and stock before resuming.";
      serviceLocalEmergencyButton();
      break;
    }
''' + cycle[end:]
    cycle = once(cycle, 'success ? "dispensed" : droppedCount ? "partial" : "missed"',
                 'success ? "dispensed" : releaseUncertain ? "unconfirmed" : droppedCount ? "partial" : "dispense_blocked"')
    cycle = once(cycle, '    if (!wasAutomaticallyPaused) persistAutomaticPause(false);',
                 '    persistAutomaticPause(false);')
    cycle = once(cycle, '''  showLocalNotice(success ? "Dispense complete" : "Check dispenser",
      eventQueued ? "C" + String(slot) + " stock: " + String(compartmentStock[slot]) : "Cloud log full", 1800);''',
                 '''  if (releaseUncertain) {
    showLocalNotice("Drop unconfirmed", "Check tray+stock", 5000);
  } else {
    showLocalNotice(success ? "Dispense complete" : "Check dispenser",
        eventQueued ? "C" + String(slot) + " stock: " + String(compartmentStock[slot]) : "Cloud log full", 1800);
  }''')
    cycle = once(cycle, '    lastDispenseError = "Dispensing ended but the return-home Hall check failed. Inspect the device.";',
                 '''    if (!releaseUncertain) {
      lastDispenseError = "Dispensing ended but the return-home Hall check failed. Inspect the device.";
    }''')
    source = once(source, old, cycle)
    source = once(source, '  fields["quantity"]["integerValue"] = String(event.quantity);',
                  '''  fields["quantity"]["integerValue"] = String(event.quantity);
  // Each monitored stroke can contribute at most one sensor confirmation.
  // The beam cannot count pieces that pass together.
  fields["sensorConfirmedCount"]["integerValue"] = String(event.quantity);
  if (strcmp(event.status, "unconfirmed") == 0) {
    fields["reason"]["stringValue"] = "Release unconfirmed. Check the tray and stock before resuming.";
  }''')
    old_buttons = function_source(source, 'handleButtons')
    buttons = once(old_buttons, '        else if (pressed[3]) dispState = DISP_SELECT_QTY;', '''        else if (pressed[3]) {
          dispenseQty = 1;
          dispState = DISP_SELECT_QTY;
        }''')
    source = once(source, old_buttons, buttons)
    source = once(source, "  145,  // C1 - preserve the current working sketch's calibration",
                  "  147,  // C1")
    return once(source, 'first = "PRECON V1" + attempt;', 'first = "ONE STROKE V3" + attempt;')


if __name__ == '__main__':
    candidate = derive(SOURCE.read_text(encoding='utf-8'))
    DEST.parent.mkdir(parents=True, exist_ok=True)
    DEST.write_text(candidate, encoding='utf-8', newline='\n')
    header = 'SmartDoseGatewaySecrets.h'
    DEST.with_name(header).write_bytes(SOURCE.with_name(header).read_bytes())
    print('Prepared local single-stroke candidate.')
