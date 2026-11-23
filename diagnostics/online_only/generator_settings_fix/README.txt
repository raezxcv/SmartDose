SMARTDOSE ONLINE SCHEDULE CANDIDATE -- REVIEW ONLY

Do not use this experimental firmware for medication or upload it to a live
dispenser. It has not been tested with the Pi, the physical ESP32, motor,
sensors, Firebase, the app, or a patient. Generating it does not upload,
erase flash, contact devices, or change the original sketch.

Automatic RTC-cache dispensing is disabled as requested. Local physical buttons
and SOS remain enabled. Existing local cache and dose journals are retained;
the cloud scheduler remains active and requires a recent confirmed response
through the pinned Pi gateway before it will dispatch a scheduled dose. Wi-Fi
and proof age are checked before the local claim, after the claim, and just
before initial homing. Connectivity can change immediately after any check;
this is not a guarantee of an uninterrupted connection. A physical cycle that
has already begun must complete rather than stop midway. Reverting to older
firmware can re-enable the old stored RTC schedule cache.

Known limitations: If proof expires after the cloud dispatch marker is written,
the marker and any local claim remain set to avoid an automatic retry; LCD and
Serial show no release, but the app may receive no missed-dose alert. Internet
or Pi loss can also occur after the last check. The direct Firebase auth reader
is unchanged and may still fail; direct Firebase JSON fallback without fixed
length fails closed, making the Pi gateway necessary for this test. ArduinoJson
6 schedule responses larger than a 12/16 KiB pool fail closed; a 50-schedule
set does not generally fit. Actual ESP memory and latency have not been
measured. ArduinoJson does not detect duplicate JSON keys. Existing stock,
outbox and schedule NVS writes are not one atomic transaction. Old offline
schedule state remains on flash. The app may describe offline readiness as
"not ready" because the offline feature is intentionally disabled.

This version permits only the two reviewed quoted gateway fallback values to differ; it still verifies the entire normalized sketch and exact settings-header fingerprint.

Only to prepare a review copy: place prepare_online_candidate.ps1 and
online_patch.json in the SmartDose_Pi_BoundedMemoryCandidate folder. Open
PowerShell in that folder and run:

  powershell -NoProfile -ExecutionPolicy Bypass -File .\prepare_online_candidate.ps1

The command verifies baseline and local header fingerprints, preserves the
local settings, and creates a new sibling SmartDose_Pi_OnlineCandidate
folder. It refuses to overwrite an existing folder. The result and header
contain private settings; do not share them or use this as a finished system.
