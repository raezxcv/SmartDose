SMARTDOSE EXPERIMENTAL STREAM CANDIDATE — REVIEW ONLY

Do not upload this experimental candidate or use it for medication. No physical
ESP32, Pi, actuator, Firebase or end-to-end test has validated this build.
The generated sketch retains normal schedules, buttons and dispensing; it is
NOT motion-disabled. Generating it does not perform an upload or erase flash.

This patch is an isolated test of a possible partial-response failure. It adds a
yielding, deadline-aware reader for fixed-length JSON responses, checks response
headers and validates schedule/dispatch shapes. It keeps existing owner checks,
command CAS, local schedule journal, physical buttons and SOS paths.

Known limitations requiring resolution or explicit review before any deployment:
- Sign-in still uses the original reader because actual Firebase sign-in returned
  HTTP/1.0 EOF framing; it may still fail on the temporary TLS-read gap.
- The modified Firestore and RTDB JSON reads require a complete fixed-length
  identity response. Direct Firebase EOF-framed fallback fails closed: if the Pi
  gateway is unavailable, owner/config/command/other reads may stop working.
- The schedule pool is capped at 16 KiB or 12 KiB on ArduinoJson 6. Large valid
  sets (including 50 typical records in host testing) can overflow and stop
  automatic schedules. ArduinoJson 7 does not enforce this fixed pool bound.
- A malformed query queues cache invalidation, but a race or power loss before
  the main task persists it can leave an older offline schedule cache valid.
  This change does not solve stale cache, canceled-dose or power-loss safety.
- Duplicate JSON member keys are not detected by ArduinoJson; a full body is not
  proof of authoritative freshness. The existing owner and version checks stay.
- Collecting all HTTP headers and TLS traffic can still exhaust or fragment ESP
  heap. No actual hardware memory or performance measurement was performed.
- Software deadlines do not strictly bound a blocking underlying socket call.
- The camera, other cloud paths, sign-in, SMS behavior and entire physical
  dispenser remain unverified under this experimental build.

For local review only: put prepare_stream_candidate.ps1 and stream_patch.json
in the M2 SmartDose_Pi_BoundedMemoryCandidate folder. Open PowerShell in that
folder and run:
  powershell -NoProfile -ExecutionPolicy Bypass -File .\prepare_stream_candidate.ps1

The script verifies the M2 source and local header fingerprints, creates a new
sibling SmartDose_Pi_StreamCandidate folder, never overwrites an existing folder
and never prints settings. Do not distribute the generated sketch or header;
they contain local credentials. Never upload this as a finished system.
