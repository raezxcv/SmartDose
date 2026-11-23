# Durable command journal prototype

This is a host-only thought experiment, not production firmware. It has no
real persistent backend, motor access, Firebase integration, authenticated
transport, scheduler, SOS, inventory, or automatic recovery path.

The caller asks `begin(id, digest)` and may consider actuation only when it
returns `Prepared`. An identifier is retained after completion. The digest is
supplied by the caller and must be computed cryptographically from a canonical
immutable identity including patient, device, action, slot, amount, and, for a
schedule, the unique due occurrence. The same logical occurrence must have
the same identifier across Pi-online and ESP-offline paths. This prototype does
not compute or authenticate that digest. A differing digest is rejected.

The abstract backend must atomically and durably replace a single full image,
with no rollback after `save` reports success. An I/O failure may have committed,
so it latches the runtime closed. A reboot with an unfinished entry remains
unknown and blocks all further new IDs. Missing, truncated, corrupted, or
structurally invalid images block operation; there is no automatic reset.
An actual backend must establish these properties on the target hardware,
including power-loss tests. The image checksum only detects accidental
corruption; it neither authenticates the data nor prevents rollback or forgery.

The test uses a synthetic provisioned empty image. This design does not define
safe initial provisioning, migration from existing ESP records, operator review
and reconciliation, a safe retention/archival policy, or synchronization with
Firebase acknowledgments. It retains eight IDs and then fails closed rather
than evicting one. Before any implementation is connected to medication
dispensing, these unresolved requirements and all transport/ownership/RTC,
sensor, physical actuation, and cloud consistency checks require a design and
hardware verification. `finish` merely records a caller-provided terminal
result; it does not prove a pill moved, was removed, or was taken.

Run from the workspace root on the available Windows test environment:

```powershell
& .tools/ziglang/ziglang/zig.exe c++ -std=c++17 -Wall -Wextra -Werror -I diagnostics/durable_command_journal diagnostics/durable_command_journal/test_journal.cpp -o .tools/durable-journal-test.exe
& .tools/durable-journal-test.exe
& .tools/ziglang/ziglang/zig.exe c++ -target x86-windows-gnu -std=c++11 -Wall -Wextra -Werror -I diagnostics/durable_command_journal diagnostics/durable_command_journal/test_journal.cpp -o .tools/durable-journal-test-32.exe
& .tools/durable-journal-test-32.exe
```
