SmartDose ESP32 configuration diagnostic generator

This package contains no Wi-Fi passwords, Firebase credentials, gateway keys,
certificates, or compiled firmware. It creates a new sketch from the on-site
v3.4.35 sketch and its confirmed gateway settings; the original files are not
modified. The generated sketch contains the same private settings as the
on-site sketch, so keep the generated folder private.

IMPORTANT: This is an OBSERVATION build, not a fix and not a motion-disabled
firmware. It keeps the original boot homing, normal schedules, SOS, buttons,
commands, and medication safety behavior. It adds diagnostic display pages,
which changes idle display timing and uses a small amount of extra RAM.
It has NOT been physically tested on the dispenser.

BEFORE ANY UPLOAD / POWER-UP: have someone beside the dispenser, inspect and
account for the C7/C10 tray and recent medication, confirm no pending or
processing commands and no dose due during the work, and confirm Arduino IDE's
"Erase All Flash Before Sketch Upload" is DISABLED. Power down when physically
connecting/disconnecting the ESP32. Do not issue a dispense for this check.

Preparation on the Windows PC used for the known-working upload:
1. Extract this package to Downloads\SmartDose-ConfigProbe-Generator.
2. In File Explorer open the original SmartDose_Pi_Gateway sketch folder.
3. Press Alt+D, type powershell, and press Enter. In that new window run:

   powershell -NoProfile -ExecutionPolicy Bypass -File "$env:USERPROFILE\Downloads\SmartDose-ConfigProbe-Generator\prepare_config_probe.ps1"

The generator checks the source against the reviewed v3.4.35 baseline while
preserving local Wi-Fi and device credentials, checks the gateway header
against the previously verified fingerprint, and stops if either differs. It
will not overwrite an existing SmartDose_Pi_ConfigProbe folder. If it stops,
send only its error message; do not share the sketch or header.

After successful preparation, the new SmartDose_Pi_ConfigProbe folder is next
to the original sketch folder. Open its .ino in Arduino IDE and use Verify.
Uploading is a separate physical action; follow the safety conditions above.
If requested, use the ESP32 Dev Module board and preserve existing flash data.

After a supervised upload and startup, the version displays v3.4.36. Enter the
existing System Info menu; every four seconds the display rotates between its
normal IP / pairing display and two diagnostic pages:

  CFG:<stage> A:<access>     HTTP:<code> P:<parse>
  GTLS:<code or -->          H:<free>/<largest>K

Photograph only the CFG and GTLS pages. Never share the pairing-PIN page.
No app command is needed; existing periodic synchronization populates the code.
Wait several minutes if the page says CFG:0. A changed status may be displayed
only after the background task finishes a network attempt.

CFG stages: 0=not run; 1=snapshot unavailable; 2=busy; 3=initial access check;
4=batch request setup; 5=batch HTTP result; 6=batch JSON parsing; 7=batch shape
or record validation; 8=final access/owner check; 9=configuration read and
queued (not confirmation of physical dispense or that the update was applied).
A is useful especially for CFG 3 or 8: 1=auth, 2=RTDB access, 3=empty owner,
4=device document read, 5=owner comparison. HTTP and P are from the latest
instrumented operation. GTLS reports an earlier failed Pi gateway TLS attempt
in the same config check; a later direct Firebase fallback may have worked.
Heap numbers are free/maximum contiguous KiB at a recorded point after any
earlier TLS cleanup, not necessarily the lowest or peak TLS memory usage.

The display codes and offline build/tests do not prove that a dose is safe or
that the physical mechanism works. Stop if the LCD, network, or mechanism acts
unexpectedly and seek help. Do not retry medication until it is accounted for.
