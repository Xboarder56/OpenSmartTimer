"""Compile the actual WebApplication::headerText() against both cores' header models.

ESP8266 (V1) returns a reference to a String it forgets by setting the length to
zero, leaving the old bytes unterminated behind it. ESP32 (V2) returns a String
by value. headerText() must give the current request's header, "" when absent,
on both, without reading freed or out-of-scope memory (AddressSanitizer).
"""
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
source = (ROOT / 'src/WebRequests.cpp').read_text(encoding='utf-8')
match = re.search(r'^String WebApplication::headerText\(const char\* name\) const (\{.*?^\})',
                  source, re.MULTILINE | re.DOTALL)
assert match, 'WebApplication::headerText must return a String copy'
body = match[1]

program = r'''
#include <cassert>
#include <cstring>
#include <utility>

// Heap-backed, so a dangling c_str() is a heap use-after-free under ASan.
class String {
 public:
  String(const char* text = "") { assign(text, std::strlen(text)); }
  String(const String& other) { assign(other.buffer_, other.length_); }
  String(String&& other) noexcept : buffer_(other.buffer_), length_(other.length_) {
    other.buffer_ = nullptr;
    other.length_ = 0;
  }
  String& operator=(const char* text) { delete[] buffer_; assign(text, std::strlen(text)); return *this; }
  ~String() { delete[] buffer_; }
  // The ESP8266 core: the length drops to zero, the old bytes stay.
  void clear() { length_ = 0; }
  unsigned length() const { return length_; }
  const char* c_str() const { return buffer_; }

 private:
  void assign(const char* text, unsigned length) {
    buffer_ = new char[length + 1];
    std::memcpy(buffer_, text, length);
    buffer_[length] = '\0';
    length_ = length;
  }
  char* buffer_ = nullptr;
  unsigned length_ = 0;
};

struct Esp8266Server {
  String value;
  const String& header(const char*) const { return value; }
};
struct Esp32Server {
  String value;
  String header(const char*) const { return value; }
};

template <typename Server>
struct WebApplication {
  Server server_;
  String headerText(const char* name) const BODY
};

int main() {
  WebApplication<Esp8266Server> v1;
  v1.server_.value = "example-app";
  assert(std::strcmp(v1.headerText("X-OST-Client").c_str(), "example-app") == 0);
  v1.server_.value.clear();  // the next request did not send the header
  assert(std::strcmp(v1.server_.value.c_str(), "example-app") == 0);  // the stale bytes
  assert(std::strcmp(v1.headerText("X-OST-Client").c_str(), "") == 0);

  WebApplication<Esp32Server> v2;
  v2.server_.value = "192.168.1.42";
  assert(std::strcmp(v2.headerText("Host").c_str(), "192.168.1.42") == 0);
  v2.server_.value = "";
  assert(std::strcmp(v2.headerText("Host").c_str(), "") == 0);
  return 0;
}
'''.replace('BODY', body)

with tempfile.TemporaryDirectory() as directory:
    binary = str(Path(directory) / 'header-text')
    subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++17', '-Wall', '-Wextra', '-Werror',
                    '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
                    '-x', 'c++', '-', '-o', binary], input=program, text=True, check=True)
    subprocess.run([binary], check=True)
print('Actual headerText() returns the current header, or "" when absent, '
      'on the ESP8266 (stale bytes after clear) and ESP32 (by value) header models')
