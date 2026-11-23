SmartDose isolated batch/schedule memory candidate (M1)

This is an UNPROVEN candidate, not a motion-disabled diagnostic and not a
guarantee that automatic or emergency dispensing works. It retains real boot
homing, scheduled and physical dispensing, SOS, all ownership/compartment
validations and dose guards. It is not tested on the physical dispenser.

This package has no Wi-Fi/Firebase credentials, gateway keys, certificates or
compiled firmware. Its PowerShell generator creates a NEW sibling sketch from
the on-site SmartDose_Pi_ConfigProbeV2 sketch and copies that site's settings.
The resulting sketch folder contains private settings and must remain private.
The generator verifies the source/header/patch fingerprints and will not
overwrite the input or an existing destination folder.

The config batch retains the complete original 24,576-byte JSON pool but
allocates it only after HTTP success, and releases it after validating and
copying all ten records before the final ownership recheck. A failed request,
allocation, parsing, record validation, or owner check cannot queue a dose.
The schedule query retains its original 49,152-byte pool, allocates it after
HTTP success, and shrinks it before offline-cache networking. These changes
can still fail due to memory or connectivity and need physical verification.
SMS shares the schedule query helper; its overflow failure check is stricter.
The pre-existing unexpected HTTP-200 schedule-response-shape behavior remains
unchanged and is NOT addressed by this candidate.

PREPARATION, using the same Windows PC that uploaded ConfigProbeV2:
1. Extract the package; copy prepare_combined_memory.ps1 and
   combined_memory_patch.json into the existing SmartDose_Pi_ConfigProbeV2
   folder, next to the current .ino and SmartDoseGatewaySecrets.h.
2. Open that existing folder in File Explorer; press Alt+D, type powershell,
   and press Enter. The prompt must end in SmartDose_Pi_ConfigProbeV2>.
3. Run:
   powershell -NoProfile -ExecutionPolicy Bypass -File ".\prepare_combined_memory.ps1"
4. It creates a sibling SmartDose_Pi_CombinedMemoryCandidate folder. Open its
   .ino in Arduino IDE and Verify. No upload is performed by the generator.
   If it stops, share only the error; do not share sketch/header contents.

BEFORE ANY UPLOAD OR POWER-UP: someone must be beside the dispenser; account
for the tray and recent medication, confirm no pending/processing command and
no dose due during the work, and confirm Erase All Flash Before Sketch Upload
is DISABLED. Turn power off before disconnecting/reconnecting components.
Only use a non-medication test piece under observation for any test dose.

The Firebase/app firmware version remains v3.4.37 for compatibility with the
installed app's old-standby version gate, so version alone cannot identify this
build. In System Info this candidate shows the distinctive page `MEMFIX M1`.
Its CFG/GTLS/R/MEMFIX M1 pages share a # attempt for one 24-second rotation.
Only photograph those pages, not the pairing PIN. No app command is needed to
observe a periodic configuration check. A new `CFG:9` means data was validated
and queued; it does not prove an actual dispense or future schedule works.
Route C/G etc and TLS errors may be stale; heap after TLS cleanup is not peak.

The isolated sketch compiles and offline tests cover synthetic max-length
records and failure/guard paths. Firmware timing, LCD, Wi-Fi, emergency
dispensing and schedules need supervised physical verification. If anything
unexpected happens, stop and have the person there inspect the dispenser.
