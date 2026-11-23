// Offline-only capacity probe; reads a JSON document from stdin and prints
// size/error metrics only. Do not print its contents or credentials.
#include <ArduinoJson.h>
#include <iostream>
#include <iterator>
#include <string>

struct ByteReader {
  const std::string& input;
  size_t position = 0;
  int read() { return position < input.size() ? (unsigned char)input[position++] : -1; }
  size_t readBytes(char* buffer, size_t length) {
    size_t count = 0;
    while (count < length && position < input.size()) buffer[count++] = input[position++];
    return count;
  }
};

int main() {
  std::string input((std::istreambuf_iterator<char>(std::cin)), {});
  DynamicJsonDocument doc(4096);
  ByteReader reader{input};
  auto error = deserializeJson(doc, reader);
  std::cout << "Input bytes: " << input.size() << "\n";
  std::cout << "Parse error code: " << int(error.code()) << "\n";
  std::cout << "Memory used bytes: " << doc.memoryUsage() << "\n";
  std::cout << "Overflowed: " << (doc.overflowed() ? "yes" : "no") << "\n";
}
