#pragma once

// Only a read-only query that failed specifically because its JSON document
// was too small may be repeated. Transport/authentication failures fail closed.
enum ScheduleQueryResult {
  SCHEDULE_QUERY_COMPLETE,
  SCHEDULE_QUERY_NO_MEMORY,
  SCHEDULE_QUERY_FAILED
};

inline ScheduleQueryResult classifyScheduleResponse(int status, bool noMemory,
    bool parsed, bool isArray) {
  if (status != 200) return SCHEDULE_QUERY_FAILED;
  if (noMemory) return SCHEDULE_QUERY_NO_MEMORY;
  return parsed && isArray ? SCHEDULE_QUERY_COMPLETE : SCHEDULE_QUERY_FAILED;
}

template <typename Attempt>
bool runBoundedScheduleQuery(Attempt& attempt) {
#if ARDUINOJSON_VERSION_MAJOR >= 7
  // In v7 DynamicJsonDocument ignores its capacity argument and allocates
  // dynamically. Repeating a real allocation failure cannot increase its
  // capacity: attempt the read once and fail closed on any failure.
  return attempt(8192U) == SCHEDULE_QUERY_COMPLETE;
#else
  const unsigned capacities[] = {8192U, 16384U, 32768U, 49152U};
  for (unsigned capacity : capacities) {
    const ScheduleQueryResult result = attempt(capacity);
    if (result == SCHEDULE_QUERY_COMPLETE) return true;
    if (result != SCHEDULE_QUERY_NO_MEMORY) return false;
  }
  return false; // Too many/large schedules: do not execute a partial response.
#endif
}
