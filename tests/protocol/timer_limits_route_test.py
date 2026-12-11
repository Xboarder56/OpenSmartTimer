"""Compile the actual maximum-timer-length route with host stubs; no flash writes.

routeTimerLimitsSet() serves POST /api/v1/timer/limits and, through
manage(), Bluetooth management opcode 0x5d. The release gate pins the
dispatch; this runs the shipped decision logic and the real otaArmed().
"""
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
api = (ROOT / 'src/WebApi.cpp').read_text()
application = (ROOT / 'src/WebApplication.cpp').read_text()
methods = re.search(r'^void WebApplication::routeTimerLimitsSet\(\) \{.*?^\}', api, re.MULTILINE | re.DOTALL)[0]
methods += '\n' + re.search(r'^bool WebApplication::otaArmed\(uint32_t nowMs\) const \{.*?^\}',
                            application, re.MULTILINE | re.DOTALL)[0]
stub = r'''
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <map>
#include <string>
using String = std::string;
uint32_t nowMillis = 100;
uint32_t millis() { return nowMillis; }
constexpr uint32_t kMinimumMaximumDurationMs = 60000;
namespace Hardware { constexpr uint32_t kMaximumDurationMs = 86400000; }
struct HttpRequestFields {
  static bool unsignedInteger(const char* text, uint32_t& value) {
    if (*text == '\0') return false;
    char* end = nullptr;
    const unsigned long long parsed = std::strtoull(text, &end, 10);
    if (*end != '\0' || *text == '-' || parsed > 0xFFFFFFFFULL) return false;
    value = static_cast<uint32_t>(parsed);
    return true;
  }
};
enum class TimerEventType { MaxDurationChanged };
struct Timer {
  bool open = true;
  uint32_t maximum = 86400000;
  int events = 0;
  bool isOpen() const { return open; }
  uint32_t maximumDurationMs() const { return maximum; }
  void setMaximumDurationMs(uint32_t value) { maximum = value; }
  void recordEvent(TimerEventType, uint32_t, int32_t) { ++events; }
};
// Mirrors DeviceConfig::setMaxDurationMs: a failed lower still applies, a
// failed raise does not; the same value is a no-op.
struct DeviceConfig {
  uint32_t value = 86400000;
  bool failCommit = false;
  int commits = 0;
  uint32_t maxDurationMs() const { return value; }
  bool setMaxDurationMs(uint32_t next) {
    if (next == value) return true;
    if (failCommit) {
      if (next < value) value = next;
      return false;
    }
    ++commits;
    value = next;
    return true;
  }
};
struct Network { DeviceConfig config; DeviceConfig& settings() { return config; } };
struct WebApplication {
  Timer timer_;
  Network network_;
  std::map<std::string, std::string> fields;
  const void* capture_ = nullptr;  // set while a Bluetooth app's request runs
  bool allowed = true;
  int status = 0;
  std::string code;
  uint32_t otaArmedUntilMs_ = 0;
  bool otaUnverifiedAllowed_ = false;
  // The saved "Update without pressing Reset" waiver. The route must not
  // consult it: both report true here so any use of them would show.
  bool otaWithoutPress() const { return true; }
  bool otaPermitted(uint32_t) { return true; }
  bool otaArmed(uint32_t nowMs) const;
  bool allowRequest(bool mutation) { assert(mutation); return allowed; }
  String requestValue(const char* name) const {
    const auto found = fields.find(name);
    return found == fields.end() ? String() : found->second;
  }
  void sendError(int value, const String&, const String& error) { status = value; code = error; }
  void sendTimerLimits() { status = 200; code = ""; }
  void sendTimerLimitsConflict() { status = 409; code = "max_duration_changed"; }
  void routeTimerLimitsSet();
};
'''
checks = r'''
static void arm(WebApplication& app) { app.otaArmedUntilMs_ = 1000; app.otaUnverifiedAllowed_ = true; }
static bool armIntact(const WebApplication& app) { return app.otaArmedUntilMs_ == 1000 && app.otaUnverifiedAllowed_; }
static WebApplication limited(uint32_t current, bool bluetooth) {
  WebApplication app;
  app.network_.config.value = current;
  app.timer_.maximum = current;
  static const int bluetoothRequest = 0;
  if (bluetooth) app.capture_ = &bluetoothRequest;
  return app;
}

int main() {
  for (const bool bluetooth : {false, true}) {
    {
      // A raise without the physical arm is refused and saves nothing, even
      // with the waiver on (otaWithoutPress/otaPermitted report true here).
      WebApplication app = limited(3600000, bluetooth);
      app.fields["max_duration_ms"] = "7200000";
      app.routeTimerLimitsSet();
      assert(app.status == 403 && app.code == "reset_press_required");
      assert(app.network_.config.commits == 0 && app.network_.config.value == 3600000);
      assert(app.timer_.maximum == 3600000 && app.timer_.events == 0);
    }
    {
      // An arm that has expired is no arm.
      WebApplication app = limited(3600000, bluetooth);
      app.otaArmedUntilMs_ = 90; nowMillis = 100;
      app.fields["max_duration_ms"] = "7200000";
      app.routeTimerLimitsSet();
      assert(app.status == 403 && app.network_.config.commits == 0);
    }
    for (const char* requested : {"60000", "86400000", "3600000"}) {
      // A locked timer changes nothing, lower, raise or equal, armed or not.
      WebApplication app = limited(3600000, bluetooth);
      arm(app);
      app.timer_.open = false;
      app.fields["max_duration_ms"] = requested;
      app.routeTimerLimitsSet();
      assert(app.status == 409 && app.code == "timer_active");
      assert(app.network_.config.commits == 0 && app.network_.config.value == 3600000);
      assert(app.timer_.maximum == 3600000 && armIntact(app) && app.timer_.events == 0);
    }
    {
      // A saved raise uses up the arm and both presses' worth of override.
      WebApplication app = limited(3600000, bluetooth);
      arm(app);
      app.fields["max_duration_ms"] = "7200000";
      app.routeTimerLimitsSet();
      assert(app.status == 200 && app.network_.config.commits == 1);
      assert(app.network_.config.value == 7200000 && app.timer_.maximum == 7200000);
      assert(app.otaArmedUntilMs_ == 0 && !app.otaUnverifiedAllowed_ && app.timer_.events == 1);
    }
    {
      // A raise that cannot be saved is not applied and keeps the arm.
      WebApplication app = limited(3600000, bluetooth);
      arm(app);
      app.network_.config.failCommit = true;
      app.fields["max_duration_ms"] = "7200000";
      app.routeTimerLimitsSet();
      assert(app.status == 503 && app.code == "storage_failed");
      assert(app.network_.config.value == 3600000 && app.timer_.maximum == 3600000);
      assert(armIntact(app) && app.timer_.events == 0);
    }
    {
      // Lowering needs no arm, and an arm that is present stays.
      WebApplication app = limited(3600000, bluetooth);
      app.fields["max_duration_ms"] = "60000";
      app.routeTimerLimitsSet();
      assert(app.status == 200 && app.network_.config.value == 60000 && app.timer_.maximum == 60000);
      assert(app.timer_.events == 1);
      WebApplication armed = limited(3600000, bluetooth);
      arm(armed);
      armed.fields["max_duration_ms"] = "1800000";
      armed.routeTimerLimitsSet();
      assert(armed.status == 200 && armed.timer_.maximum == 1800000 && armIntact(armed));
    }
    {
      // A lower that cannot be saved still applies until restart.
      WebApplication app = limited(3600000, bluetooth);
      app.network_.config.failCommit = true;
      app.fields["max_duration_ms"] = "60000";
      app.routeTimerLimitsSet();
      assert(app.status == 503 && app.timer_.maximum == 60000 && app.timer_.events == 1);
    }
    {
      // The same value changes nothing and keeps the arm.
      WebApplication app = limited(3600000, bluetooth);
      arm(app);
      app.fields["max_duration_ms"] = "3600000";
      app.routeTimerLimitsSet();
      assert(app.status == 200 && app.network_.config.commits == 0);
      assert(app.timer_.maximum == 3600000 && app.timer_.events == 0 && armIntact(app));
    }
    {
      // A stale copy (if_max_duration_ms) is refused before the arm is
      // looked at: nothing saved, arm kept, the current value returned.
      WebApplication app = limited(3600000, bluetooth);
      arm(app);
      app.fields["max_duration_ms"] = "7200000";
      app.fields["if_max_duration_ms"] = "86400000";
      app.routeTimerLimitsSet();
      assert(app.status == 409 && app.code == "max_duration_changed");
      assert(app.network_.config.commits == 0 && armIntact(app) && app.timer_.events == 0);
      WebApplication lowering = limited(3600000, bluetooth);
      lowering.fields["max_duration_ms"] = "60000";
      lowering.fields["if_max_duration_ms"] = "60000";
      lowering.routeTimerLimitsSet();
      assert(lowering.status == 409 && lowering.network_.config.value == 3600000);
      // A matching copy proceeds as usual.
      WebApplication current = limited(3600000, bluetooth);
      arm(current);
      current.fields["max_duration_ms"] = "7200000";
      current.fields["if_max_duration_ms"] = "3600000";
      current.routeTimerLimitsSet();
      assert(current.status == 200 && current.network_.config.value == 7200000 && current.otaArmedUntilMs_ == 0);
      // On a locked timer the lock is reported first.
      WebApplication locked = limited(3600000, bluetooth);
      locked.timer_.open = false;
      locked.fields["max_duration_ms"] = "60000";
      locked.fields["if_max_duration_ms"] = "1";
      locked.routeTimerLimitsSet();
      assert(locked.status == 409 && locked.code == "timer_active");
    }
    for (const char* bad : {"", "59999", "86400001", "-1", "1e6", "abc"}) {
      WebApplication app = limited(3600000, bluetooth);
      arm(app);
      app.fields["max_duration_ms"] = bad;
      app.routeTimerLimitsSet();
      assert(app.status == 400 && app.network_.config.commits == 0 && armIntact(app));
    }
    {
      WebApplication app = limited(3600000, bluetooth);
      app.fields["max_duration_ms"] = "60000";
      app.fields["if_max_duration_ms"] = "x";
      app.routeTimerLimitsSet();
      assert(app.status == 400 && app.network_.config.value == 3600000);
    }
    {
      // A request the transport refuses does nothing at all.
      WebApplication app = limited(3600000, bluetooth);
      arm(app);
      app.allowed = false;
      app.fields["max_duration_ms"] = "60000";
      app.routeTimerLimitsSet();
      assert(app.status == 0 && app.network_.config.value == 3600000 && armIntact(app));
    }
  }
}
'''
with tempfile.TemporaryDirectory() as directory:
    binary = str(Path(directory) / 'timer-limits-route')
    subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++17', '-Wall', '-Wextra', '-Werror',
                    '-x', 'c++', '-', '-o', binary], input=stub + methods + checks,
                   text=True, check=True)
    subprocess.run([binary], check=True)
print('Actual maximum-timer-length route (HTTP and Bluetooth management): open timer only, '
      'raise only with the physical arm (never the waiver), arm spent only by a saved raise, '
      'stale copies refused, lower and equal need no press')
