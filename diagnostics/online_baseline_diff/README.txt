READ-ONLY SMARTDOSE SKETCH COMPARISON

This only checks which line numbers in the M2 sketch differ from the reviewed
baseline. It reports counts and line numbers; it does not print Wi-Fi settings,
credentials, source code or hashes. It does not read SmartDoseGatewaySecrets.h.
It does not change the sketch, compile, upload, erase flash, contact the Pi,
or operate the dispenser.

Copy compare_m2_lines.ps1 and m2_line_hashes.json into the existing
SmartDose_Pi_BoundedMemoryCandidate folder. Open PowerShell in that folder:

  powershell -NoProfile -ExecutionPolicy Bypass -File .\compare_m2_lines.ps1

Send a photo of the numeric output. The line hashes are for the reviewed local
baseline with six connection settings replaced before hashing; they do not
include the sketch text. The local connection settings are also normalized
before comparing so changing a setting alone does not cause a difference.

Do not upload a sketch based on this comparison. It only locates differences;
it cannot decide whether changed code is safe or explain why it was changed.
