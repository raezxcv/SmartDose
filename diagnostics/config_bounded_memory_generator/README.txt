SmartDose isolated M2 batch-memory candidate

This is an UNPROVEN candidate, not a motion-disabled diagnostic or guarantee
of working schedules or emergency dispensing. Normal boot homing, scheduled
and physical dispensing, SOS, authorization and dose checks remain active.
Extra diagnostic LCD and heap activity can affect timing and has not been
tested on the physical dispenser.

The generator creates a NEW sibling sketch using the on-site M1 sketch and
gateway header. It preserves their private settings, checks the source/header
and patch fingerprints, and does not overwrite existing folders. The resulting
sketch contains private data; keep it private. This package contains no Wi-Fi,
Firebase, gateway credentials, certificates or compiled firmware.

M2 preserves the complete unfiltered batch response and all ten-compartment,
ownership and duplicate checks. Under ArduinoJson 6 it tries a 16 KiB JSON
response pool, then 12 KiB only if the first allocation fails. If a valid but
unusually large response does not fit, parsing fails and this configuration
request is not queued for dispensing. It does not retry the network request.
The scheduler is unchanged from M1: no schedule-pool fallback is added, and
the existing unexpected schedule-response-shape and offline-cache caveats
remain unresolved. An allocation failure can still prevent a schedule.

PREPARATION on the Windows PC which uploaded M1:
1. Extract this archive. Copy prepare_bounded_memory.ps1 and
   bounded_memory_patch.json to the existing
   SmartDose_Pi_CombinedMemoryCandidate folder, alongside its .ino and .h.
2. Open that folder in File Explorer. Press Alt+D, type powershell, and Enter.
3. Run:
   powershell -NoProfile -ExecutionPolicy Bypass -File ".\prepare_bounded_memory.ps1"
4. The generator makes the new sibling SmartDose_Pi_BoundedMemoryCandidate
   folder. Open its .ino in Arduino IDE, select ESP32 Dev Module, and Verify.
   No upload is performed by the generator. If it fails, send only the error.

BEFORE ANY UPLOAD OR POWER-UP: someone must be beside the dispenser; account
for recent medication and the tray; confirm no unfinished command and no dose
due during work; verify Erase All Flash Before Sketch Upload is DISABLED.
Power down before connecting/disconnecting components. Only use a supervised
non-medication test piece for any test dose.

The firmware version remains v3.4.37 to avoid the installed app's unrelated
standby compatibility gate. In System Info, `MEMFIX M2` distinguishes this
candidate from M1. Pages rotate every 4 seconds and are latched as a set for
one rotation; compare CFG/GTLS/R/MEMFIX pages with the SAME # attempt number.
Do not photograph the pairing PIN. Periodic configuration checks populate
these values; no diagnostic dispense is necessary.

The MEMFIX M2 line shows free/largest INTERNAL+8BIT heap in KiB before and
after the network request (after can be after TLS cleanup). The GTLS page's
POOL field shows the allocated batch JSON pool in KiB: 16 or 12 means it was
allocated; 0 means unavailable/not attempted (and on ArduinoJson 7 this field
is not a meaningful fixed pool size). A nonzero pool with CFG:6 HTTP:200 P:4
means parsing ran out of capacity; POOL:0 for that same stage means the pool
allocation did not succeed. These figures do not report peak TLS memory.
CFG:9 indicates that configuration was validated and queued; it does not
prove physical dispensing or scheduled dosing works.
