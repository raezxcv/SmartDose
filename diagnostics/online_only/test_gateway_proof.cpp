#include "gateway_proof.h"
#include <cassert>
#include <cstdint>
#include <iostream>

int main() {
  using online_only::freshGatewayProof;
  assert(!freshGatewayProof(false, 1000, 1001, true));
  assert(!freshGatewayProof(true, 1000, 1001, false));
  assert(freshGatewayProof(true, 1000, 1000, true));
  assert(freshGatewayProof(true, 1000, 3000, true));
  assert(!freshGatewayProof(true, 1000, 3001, true));
  assert(freshGatewayProof(true, UINT32_MAX - 500, 499, true));
  assert(!freshGatewayProof(true, UINT32_MAX - 500, 1500, true));
  assert(!freshGatewayProof(false, 0, 0, false));
  std::cout << "online schedule gateway proof passed\n";
}
