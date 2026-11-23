SmartDose ESP32 batch-connection observer (v3.4.37)

This is an isolated OBSERVATION sketch, not a fix or a motion-disabled build.
It retains the existing boot homing, scheduled dispensing, SOS, buttons,
commands, authorization and dose safety checks. Extra idle LCD updates and RAM
can affect timing; this version has not been tested on the physical dispenser.
It does not itself start a diagnostic network request or a dispense.

This package has no hotspot passwords, Firebase credentials, gateway keys,
certificates, or compiled firmware. The generator derives a new sketch from
the on-site v3.4.36 ConfigProbe and copies the existing gateway settings file.
The generated sketch folder contains private data and must remain private.
The original sketch and header are not modified or overwritten.

PREPARATION on the Windows PC used to upload v3.4.36:
1. Extract this archive. Keep prepare_config_probe_v2.ps1 and
   probe_v2_patch.json in the same folder.
2. Open the on-site SmartDose_Pi_ConfigProbe folder in File Explorer.
3. Press Alt+D, type powershell, press Enter. The prompt must end in
   SmartDose_Pi_ConfigProbe>.
4. Run the generator using its actual extracted path. For example, if the
   two files were copied into this sketch folder, run:

   powershell -NoProfile -ExecutionPolicy Bypass -File ".\prepare_config_probe_v2.ps1"

The generator verifies the reviewed source structure, header fingerprint and
package patch, and refuses to overwrite an existing output. If it stops, share
only the error, not the contents of the sketch or its settings. A partial NEW
folder can remain after a filesystem failure; the original remains untouched.

The new SmartDose_Pi_ConfigProbeV2 folder is beside the original folder.
Open SmartDose_Pi_ConfigProbeV2.ino in Arduino IDE, select ESP32 Dev Module,
and Verify. The version will display v3.4.37. Upload is a separate action.

BEFORE ANY UPLOAD / POWER-UP: someone must be beside the dispenser, account
for recent medication and the tray, confirm no unfinished command and no dose
due during the work, and confirm Erase All Flash Before Sketch Upload is
Disabled. Power off the dispenser before physically reconnecting the ESP32.
No diagnostic dispense is needed. Normal schedules may still execute.

In System Info, screens rotate every four seconds and diagnostic data is
latched for one 24-second rotation. Photograph only CFG, GTLS, R, and MEM
pages, never the pairing PIN page. All pages must show the same # attempt
number; if not, wait for a matching set. CFG:0 means no completed result.

  CFG:<stage> A:<access> #<n>   HTTP:<code> P:<parse>
  GTLS:<code/--> #<n>          H:<free>/<largest>K
  R:<route> C:<0/1> #<n>       TLS:<raw code/-->
  MEM KB #<n>                  <free>/<largest>><free>/<largest>

R is the path selected for the most recent batch request: G = gateway was
preconnected; D = direct due to unconfigured/ineligible gateway; C = direct
while gateway cooldown applied; F = direct after a failed gateway preconnect;
U = unavailable. C=1 means gateway settings were syntactically configured;
C=0 means they were not, and C=? means the gateway was not checked.
R=G does not prove the server received or the ESP parsed the request.
TLS is the client's raw lastError after a negative POST; it may be zero or
stale, including after DNS failure or fallback, and is not always the cause.
GTLS denotes an earlier gateway preconnect failure within the same attempt;
there may have been a later direct fallback.

MEM shows free heap/largest contiguous block in KiB before connection and
after the POST. For a gateway route the pre-values are sampled immediately
before gateway preconnect; for direct routes just before POST. After-values
may follow TLS cleanup and do not prove the minimum memory during TLS.
All output is fixed numeric/status metadata; no keys or patient data appear.
If the LCD, network or mechanism behaves unexpectedly, stop and seek help.
Do not repeat medication requests until the prior dose is accounted for.
