#pragma once
#include <cstdint>
namespace online_only {
// This is a freshness bound, not a guarantee that connectivity survives
// between the final check and physical movement.
inline bool freshGatewayProof(bool confirmed, uint32_t confirmedAt,
                              uint32_t now, bool wifiConnected) {
  return confirmed && wifiConnected && uint32_t(now - confirmedAt) <= 2000U;
}
}
