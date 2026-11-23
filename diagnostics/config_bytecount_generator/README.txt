SmartDose byte-count diagnostic generator

This package derives a separate diagnostic sketch from the exact reviewed M2
sketch and existing local gateway settings. It neither uploads nor contacts
the dispenser. It does not print Wi-Fi credentials, gateway keys, pairing
PINs, patient information, Firebase tokens, or response contents.

On the Arduino upload computer, copy this package's two files into the
SmartDose_Pi_BoundedMemoryCandidate folder. Open PowerShell in that folder,
then run:

  powershell -NoProfile -ExecutionPolicy Bypass -File .\prepare_bytecount.ps1

The command creates a sibling SmartDose_Pi_ByteCountProbe folder, and leaves
the original and all other folders untouched. If its source or header does not
match the reviewed baseline, it stops. Open the new sketch from that folder to
compile. The sketch retains its original version, motor behavior, physical
buttons, emergency dispense, and scheduling; it is not a motion-disabled build.
Compilation is not upload. No upload is performed by this generator.

The System Info pages include a BYTEPROBE marker, B (bytes read), LEN (HTTP
content length or ? if unknown), TIME (parse elapsed ms), and END KB (free
internal 8-bit heap / largest block). Photograph only pages with the same #
attempt number; omit the pairing-PIN page. These counters cannot distinguish
all causes of truncated input. They do not fix the underlying problem.
