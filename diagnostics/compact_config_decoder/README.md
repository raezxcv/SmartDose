# Compact configuration decoder prototype

This is an isolated host-tested prototype, not firmware or a deployment. It
does not authenticate the Pi, read a network stream, recheck current ownership,
apply device state, schedule a dose, or interact with the dispenser.

Run from the workspace root:

```
python diagnostics/compact_config_decoder/test_actual_pi_fixture.py
```

The test invokes the real offline Pi prototype encoder and compiles against the
locally installed ArduinoJson 6.21.5 and 7.4.3 headers on the host. It runs
ArduinoJson 6 on 32- and 64-bit Windows targets, and 7 on the 64-bit target.
Fixtures have ten distinct records, 80-byte medication and dosage values,
128-byte owner, maximum 32-bit stock and ASCII, Unicode and heavily escaped
JSON. They are synthetic and contain no device credentials or medical data.

The decoder expects an already available, authenticated, complete response
buffer of at most 8192 bytes. The ArduinoJson 6 document reserves 8192 bytes
on the heap; the input buffer and candidate struct also occupy memory. Host
pool usage does not measure peak ESP32 memory and does not show RAM savings.
Only exactly ten unique slot numbers and the expected owner and device are
accepted. Destination is not changed on failure.

ArduinoJson silently retains one value for duplicate object member names; this
prototype does not detect duplicate member keys in raw JSON. It rejects
duplicate slot numbers. The Pi prototype itself generates unique member keys,
but an independently robust parser, transport framing, bounded socket reading,
peer authentication and ownership rechecks are all required before use.
