#pragma once
#include <stdint.h>

// A separate, checksummed key: never rewrite the dose journal or auto hold.
struct StandbyRecord {
  uint32_t magic;
  uint32_t cutoffUtc;
  uint32_t checksum;
  uint8_t active;
  char requestId[65];
};

struct StandbyRuntime {
  StandbyRecord record;
  bool known;
};

inline bool standbyValidRequestId(const char* id) {
  if (!id || !id[0]) return false;
  for (unsigned i = 0; i < 65; ++i) {
    const char c = id[i];
    if (!c) return true;
    if (i == 64 || !((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
        (c >= '0' && c <= '9') || c == '-' || c == '_')) return false;
  }
  return false;
}

inline uint32_t standbyChecksum(const StandbyRecord& r) {
  uint32_t hash = 2166136261UL;
  const uint32_t values[3] = {r.magic, r.cutoffUtc, r.active};
  for (unsigned i = 0; i < 3; ++i) for (unsigned b = 0; b < 4; ++b) {
    hash ^= (values[i] >> (b * 8)) & 0xffU;
    hash *= 16777619UL;
  }
  for (unsigned i = 0; i < 65; ++i) {
    hash ^= static_cast<uint8_t>(r.requestId[i]);
    hash *= 16777619UL;
  }
  return hash;
}

inline bool standbyRecordValid(const StandbyRecord& r) {
  return r.magic == 0x53425331UL && r.active <= 1 &&
      standbyValidRequestId(r.requestId) &&
      (r.active ? (r.cutoffUtc == 0 || r.cutoffUtc >= 1700000000UL) :
                  r.cutoffUtc >= 1700000000UL) &&
      r.checksum == standbyChecksum(r);
}

inline bool standbyMakeRecord(StandbyRecord& out, bool active, uint32_t cutoffUtc,
                              const char* id) {
  if (!standbyValidRequestId(id) ||
      (active ? (cutoffUtc && cutoffUtc < 1700000000UL) : cutoffUtc < 1700000000UL)) return false;
  StandbyRecord r = {};
  r.magic = 0x53425331UL;
  r.active = active ? 1 : 0;
  r.cutoffUtc = cutoffUtc;
  for (unsigned i = 0; id[i] && i < 64; ++i) r.requestId[i] = id[i];
  r.checksum = standbyChecksum(r);
  out = r;
  return true;
}

// Skip the full wake minute. Invalid time or overflow fails closed.
inline uint32_t standbyWakeCutoff(uint32_t now) {
  if (now < 1700000000UL) return 0;
  const uint64_t cutoff = (uint64_t(now) / 60ULL + 1ULL) * 60ULL;
  return cutoff > 0xffffffffULL ? 0 : static_cast<uint32_t>(cutoff);
}

// Bound server time using elapsed monotonic time measured since a successful
// server-timestamp heartbeat began; reject implausible local clocks.
inline uint32_t standbyVerifiedWakeCutoff(uint32_t serverEpoch, uint32_t localNow,
                                          uint32_t elapsedMs) {
  if (serverEpoch < 1700000000UL || localNow < 1700000000UL || elapsedMs > 45000UL) return 0;
  const uint64_t upper = uint64_t(serverEpoch) + (uint64_t(elapsedMs) + 999ULL) / 1000ULL + 2ULL;
  if (upper > 0xffffffffULL || uint64_t(localNow) > upper + 5ULL ||
      uint64_t(localNow) + 5ULL < serverEpoch) return 0;
  return standbyWakeCutoff(static_cast<uint32_t>(uint64_t(localNow) > upper ? localNow : upper));
}

inline bool standbyClockProofAllowed(bool known, bool active, const char* currentId,
    const char* proofId, uint32_t serverEpoch, uint32_t localNow, uint32_t elapsedMs) {
  if (!known || active || !standbyValidRequestId(currentId) || !standbyValidRequestId(proofId)) return false;
  for (unsigned i = 0; i < 65; ++i) {
    if (currentId[i] != proofId[i]) return false;
    if (!currentId[i]) return standbyVerifiedWakeCutoff(serverEpoch, localNow, elapsedMs) != 0;
  }
  return false;
}

inline bool standbyCanDispense(const StandbyRecord& r) {
  return standbyRecordValid(r) && !r.active;
}

inline bool standbyCanSchedule(const StandbyRecord& r, uint32_t dueUtc) {
  return standbyCanDispense(r) && dueUtc >= r.cutoffUtc;
}

inline bool standbyCanScheduleSnapshot(bool known, bool active, uint32_t cutoffUtc,
                                       uint32_t dueUtc) {
  return known && !active && cutoffUtc >= 1700000000UL && dueUtc >= cutoffUtc;
}

inline uint32_t standbyUtcForLocalMinute(uint32_t localDay, uint32_t minute,
                                         uint32_t offsetSeconds) {
  if (minute >= 1440 || localDay % 86400UL || localDay < offsetSeconds) return 0;
  const uint64_t value = uint64_t(localDay) + uint64_t(minute) * 60ULL - offsetSeconds;
  return value < 1700000000ULL || value > 0xffffffffULL ? 0 : static_cast<uint32_t>(value);
}

inline uint32_t standbyUtcForCachedMinute(uint32_t utc, uint32_t startUtc,
                                          uint32_t offsetSeconds) {
  const uint64_t local = uint64_t(utc) + offsetSeconds;
  const uint64_t start = uint64_t(startUtc) + offsetSeconds;
  const uint64_t localDay = (local / 86400ULL) * 86400ULL;
  if (localDay > 0xffffffffULL) return 0;
  return standbyUtcForLocalMinute(static_cast<uint32_t>(localDay),
      static_cast<uint32_t>((start % 86400ULL) / 60ULL), offsetSeconds);
}

inline bool standbyRtcTimesAgree(bool rtcReadable, uint32_t rtcUtc, uint32_t systemUtc) {
  if (!rtcReadable || rtcUtc < 1700000000UL || systemUtc < 1700000000UL) return false;
  const uint32_t delta = rtcUtc >= systemUtc ? rtcUtc - systemUtc : systemUtc - rtcUtc;
  return delta <= 3UL;
}

// RTC and system must remain close to the previously server-verified wake
// anchor as monotonic time passes; two clocks jumping together is not proof.
inline bool standbyAnchoredClocksAgree(bool verified, uint32_t anchorUtc,
    uint32_t anchorMs, uint32_t rtcUtc, uint32_t systemUtc, uint32_t nowMs) {
  const uint32_t elapsed = uint32_t(nowMs - anchorMs);
  if (!verified || anchorUtc < 1700000000UL || elapsed >= 86400000UL) return false;
  const uint64_t expected64 = uint64_t(anchorUtc) + elapsed / 1000UL;
  if (expected64 > 0xffffffffULL) return false;
  const uint32_t expected = static_cast<uint32_t>(expected64);
  return standbyRtcTimesAgree(true, rtcUtc, expected) &&
      standbyRtcTimesAgree(true, systemUtc, expected);
}

// Whether a given boot must reconcile with the cloud is a product policy.
// An unreconciled boot can never start a scheduled dispense.
inline bool standbyBootCanSchedule(bool reconciled, const StandbyRecord& r,
                                   uint32_t dueUtc) {
  return reconciled && standbyCanSchedule(r, dueUtc);
}

// Manual action during unknown state is opt-in; a known active standby always
// blocks it. The SOS path is independent and does not use this function.
inline bool standbyBootCanManual(bool reconciled, bool allowManualWhileUnknown,
                                 const StandbyRecord& r) {
  if (reconciled) return standbyCanDispense(r);
  if (!allowManualWhileUnknown) return false;
  return !standbyRecordValid(r) || !r.active;
}

// Any uncertain write/read leaves the caller in unknown, action-blocked state.
// Only one dedicated key is touched; dose journal and safety hold are untouched.
template<class Store>
bool standbyCommit(Store& store, StandbyRuntime& runtime, const StandbyRecord& next) {
  if (!standbyRecordValid(next)) return false;
  runtime.known = false;
  if (store.putBytes("standbyMode", &next, sizeof(next)) != sizeof(next)) return false;
  StandbyRecord readback = {};
  if (store.getBytesLength("standbyMode") != sizeof(readback) ||
      store.getBytes("standbyMode", &readback, sizeof(readback)) != sizeof(readback) ||
      !standbyRecordValid(readback) || readback.magic != next.magic ||
      readback.cutoffUtc != next.cutoffUtc || readback.active != next.active ||
      readback.checksum != next.checksum) return false;
  for (unsigned i = 0; i < sizeof(next.requestId); ++i)
    if (readback.requestId[i] != next.requestId[i]) return false;
  runtime.record = readback;
  runtime.known = true;
  return true;
}
