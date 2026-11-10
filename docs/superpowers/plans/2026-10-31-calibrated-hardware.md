# Calibrated hardware integration plan

**Goal:** Integrate the physical behavior of `updatedworking hardwarecalibrated.ino` into the current `SmartDose.ino`, retaining app/cloud, offline schedules, SMS, persistence, and dose guards.

**Architecture:** Keep hardware on the local task. Restore bounded sensor-aware wiggle, fresh homing per dispense, button feedback, completion chime, and quantity-based refill motion/menu. Preserve calibrated positions, timings and GPIO assignments.

**Scope decisions:** Preserve failure on missing Hall home, insufficient stock and uncertain drop instead of the reference's false homing success, invented stock and automatic second release. The reference calls wiggle for every pill; its unused `slotWiggle` array does not select slots at runtime. Keep that executed behavior. Work in the requested checkout, which already contains the current uncommitted firmware; do not replace it with a checkout of HEAD.

- [x] Add and run failing tests for actual extracted C++ wiggle/refill/dispense/chime behavior, including early drop, missing drop, partial quantity, homing failure, full outbox, quantity bounds and additive stock.
- [x] Restore physical behavior and refill menu/LCD with no cloud or modem calls in hardware paths.
- [x] Run all 11 firmware check scripts and compile using the cached Arduino CLI with the same staging, configuration and board as `tools/build-firmware.ps1`. The shell blocked direct PS1 execution under its current policy; no system setting was changed.
- [x] Review scoped changes, document the source/reference differences and report build versus physical validation separately.

**Review:** Independent read-only reviewer found no blocking issue. Addressed both minor findings: verified refill enqueue failure/stock retention and restored reference chime onset timing (100 ms between notes) with serviceable waits. Final tests cover 28 calibrated motion cases and 37 hardware/input cases; all existing firmware scripts pass. Build uses 1,176,731 bytes flash and 82,960 bytes globals.

**Verification limit:** These checks simulate GPIO/servo/sensor inputs; no live pill release or firmware upload is part of this change.
