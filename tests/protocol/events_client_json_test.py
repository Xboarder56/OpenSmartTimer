"""Compile the actual GET /api/v1/events writer with the real TimerController.

A name a local HTTP client reported (X-OST-Client) appears in the events
JSON as "client", JSON-escaped, only on the events its request recorded.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
status = (ROOT / 'src/WebStatus.cpp').read_text()
methods = '\n'.join(re.search(r'^[^\n]*WebApplication::' + name + r'\([^)]*\) \{.*?^\}',
                              status, re.MULTILINE | re.DOTALL)[0]
                    for name in ('sendEvents', 'jsonEscape', 'stateName'))
stub = r'''
#include <cstdint>
#include <cstdio>
#include <string>
#include "Hardware.h"
#include "TimerController.h"
void pinMode(uint8_t, uint8_t) {}
void digitalWrite(uint8_t, uint8_t) {}
int digitalRead(uint8_t) { return 0; }
constexpr int HEX = 16;
struct String : std::string {
  String() = default;
  String(const std::string& value) : std::string(value) {}
  String(const char* value) : std::string(value) {}
  String(uint32_t value, int base = 10) {
    char text[16];
    std::snprintf(text, sizeof(text), base == HEX ? "%x" : "%u", static_cast<unsigned>(value));
    assign(text);
  }
  String(int32_t value) : std::string(std::to_string(value)) {}
};
struct HttpRequestFields {
  static bool unsignedInteger(const char*, uint32_t&) { return false; }
};
struct LocalNetwork { static const char* disconnectReasonName(uint8_t) { return "unknown"; } };
struct WebApplication {
  explicit WebApplication(TimerController& timer) : timer_(timer) {}
  TimerController& timer_;
  uint32_t bootId_ = 0x1234;
  String sent;
  String requestValue(const char*) const { return String(); }
  void sendError(int, const char*, const char*) {}
  void sendJson(int, const String& body) { sent = body; }
  static String jsonEscape(const String& input);
  static const char* stateName(uint8_t state);
  void sendEvents();
};
'''
checks = r'''
int main() {
  TimerController timer;
  timer.begin();
  {
    const TimerEventClientScope scope(timer);
    timer.setEventClient("a\"b\\c <x>");
    timer.recordEvent(TimerEventType::MaxDurationChanged, 10, 3600000);
  }
  timer.recordEvent(TimerEventType::RestartRequested, 20);
  WebApplication app(timer);
  app.sendEvents();
  std::fputs(app.sent.c_str(), stdout);
}
'''
with tempfile.TemporaryDirectory() as directory:
    binary = str(Path(directory) / 'events-client')
    harness = Path(directory) / 'harness.cpp'
    harness.write_text(stub + methods + checks)
    subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++17', '-Wall', '-Wextra', '-Werror',
                    '-I', str(ROOT / 'tests/host'), '-I', str(ROOT / 'include'),
                    str(ROOT / 'src/TimerController.cpp'), str(harness), '-o', binary], check=True)
    output = subprocess.run([binary], check=True, capture_output=True, text=True).stdout
body = json.loads(output)
named = [event for event in body['events'] if event['type'] == 'max_duration_changed']
assert len(named) == 1 and named[0]['client'] == 'a"b\\c <x>', named
assert named[0]['value_ms'] == 3600000
assert '"client":"a\\"b\\\\c <x>"' in output, output
for event in body['events']:
    if event['type'] != 'max_duration_changed':
        assert 'client' not in event, event
print('Events JSON carries a reported client name, escaped, only on the events its request recorded')
