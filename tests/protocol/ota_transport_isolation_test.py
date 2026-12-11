"""Compile the actual HTTP OTA callbacks with host spies; no radio/flash writes."""
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
source = (ROOT / 'src/WebApplication.cpp').read_text()
methods = '\n'.join(re.search(r'void WebApplication::' + name + r'\(\) \{.*?^\}',
                               source, re.MULTILINE | re.DOTALL)[0]
                    for name in ('handleOtaUpload', 'handleOtaComplete'))
# The real admission rules, so the waiver cases below test the shipped logic.
methods += '\n' + '\n'.join(re.search(r'bool WebApplication::' + name + r'\([^)]*\) \{.*?^\}',
                                     source, re.MULTILINE | re.DOTALL)[0]
                           for name in ('otaPermitted', 'otaUnverifiedPermitted', 'otaWaiverReachable'))
stub = r'''
#include <cassert>
#include <cstdint>
#include <cstring>
#include <string>
using String = std::string;
#define ESP32 1
void esp_task_wdt_reset() {}
void yield() {}
uint32_t millis() { return 100; }
namespace ReleaseUpdate { struct Descriptor { uint8_t sha256[32]{}; }; bool memory = true; bool hasVerificationMemory() { return memory; } }
enum { UPLOAD_FILE_START, UPLOAD_FILE_WRITE, UPLOAD_FILE_END, UPLOAD_FILE_ABORTED };
struct HTTPUpload { int status = 0; uint8_t* buf = nullptr; unsigned currentSize = 1; };
struct { HTTPUpload data; String host = "192.168.1.42", fetchSite; HTTPUpload& upload() { return data; }
  String header(const char* name) { return std::string(name) == "Sec-Fetch-Site" ? fetchSite : host; } } server_;
struct HttpRequestFields { static bool localHost(const char* host) { return std::string(host) != "evil.example.com"; } };
struct { int ended = 0; bool isRunning() { return true; } void end() { ++ended; } } Update;
enum class TimerEventType { OtaFailed, OtaSucceeded };
struct { bool isOpen() { return true; } void recordEvent(TimerEventType, uint32_t, int32_t = 0) {} } timer_;
struct { bool secured = false; bool scanInProgress() { return false; }
  bool accessPointStartedSecured() const { return secured; } } network_;
struct WebApplication {
  bool bluetoothOtaActive_ = false, httpOtaRejectedDuringBluetooth_ = false;
  bool otaAllowed_ = true, otaSucceeded_ = false, otaInstallActive_ = true;
  bool otaUploadUnverifiedAllowed_ = false;
  uint32_t otaArmedUntilMs_ = 700, otaQuietUntilMs_ = 800, restartAtMs_ = 0;
  uint32_t otaPrepareExpiresAtMs_ = 0, otaPreparedSize_ = 0, otaPreparedCrc32_ = 0;
  uint32_t otaExpectedSize_ = 1000, otaExpectedCrc32_ = 123, otaReceivedSize_ = 100;
  bool otaUnverifiedAllowed_ = true;
  bool signedRequested = false;
  bool otaSignedRelease_ = false, otaPreparedSignedRelease_ = false;
  ReleaseUpdate::Descriptor otaRelease_;
  uint8_t otaPreparedSha256_[32]{};
  String otaError_;
  int resets = 0, begins = 0, writes = 0, finishes = 0, aborts = 0, busy = 0;
  bool interlock = false;  // e.g. V2 relay flash maintenance
  bool mutationInterlockActive() const { return interlock; }
  void otaResetUploadState() { ++resets; }
  bool armed = true, secondPress = true;  // the physical Reset arm, and its second press
  bool otaArmed(uint32_t) { return armed; }
  bool otaUnverifiedAllowed(uint32_t) { return secondPress; }
  bool withoutPress = false;  // the owner's saved setting; off by default
  bool otaWithoutPress() const { return withoutPress; }
  const void* capture_ = nullptr;  // set while a Bluetooth app's request runs
  bool otaPermitted(uint32_t nowMs);
  bool otaUnverifiedPermitted(uint32_t nowMs);
  bool otaWaiverReachable();
  bool origin = true, fromAccessPoint = false;
  bool sameOrigin() { return origin; }
  String headerText(const char* name) const { return server_.header(name); }  // a copy, as the firmware reads it
  bool requestFromAccessPoint() { return fromAccessPoint; }
  bool parseOtaMetadata(uint32_t&, uint32_t&) { return true; }
  String requestValue(const char*) const { return signedRequested ? "signature" : ""; }
  bool parseReleaseMetadata(uint32_t, uint32_t, ReleaseUpdate::Descriptor&, bool&) { return true; }
  void otaBeginImage(uint32_t) { ++begins; }
  void otaAcceptBytes(uint8_t*, unsigned) { ++writes; }
  void otaCompleteImage() { ++finishes; otaSucceeded_ = true; }
  void otaAbortImage() { ++aborts; }
  void sendOtaBusy() { ++busy; }
  void sendError(int, String) {}
  void sendJson(int, String) {}
  void handleOtaUpload(); void handleOtaComplete();
};
'''
checks = r'''
int main() {
  {
    WebApplication app;
    app.signedRequested = true; ReleaseUpdate::memory = false;
    server_.data.status = UPLOAD_FILE_START; app.handleOtaUpload();
    assert(app.begins == 0 && !app.otaError_.empty());
    ReleaseUpdate::memory = true;
  }
  for (const int terminal : {UPLOAD_FILE_END, UPLOAD_FILE_ABORTED}) {
    WebApplication app;
    app.bluetoothOtaActive_ = true;
    server_.data.status = UPLOAD_FILE_START; app.handleOtaUpload();
    server_.data.status = UPLOAD_FILE_WRITE; app.handleOtaUpload();
    // Even if the BLE transfer is cancelled meanwhile, this HTTP request
    // must stay rejected and must not operate on the shared Update instance.
    app.bluetoothOtaActive_ = false;
    server_.data.status = terminal; app.handleOtaUpload();
    app.handleOtaComplete();
    assert(app.busy == 1 && app.resets == 0 && app.begins == 0);
    assert(app.writes == 0 && app.finishes == 0 && app.aborts == 0 && Update.ended == 0);
    assert(app.otaArmedUntilMs_ == 700 && app.otaQuietUntilMs_ == 800);
    assert(app.otaInstallActive_ && app.otaAllowed_ && app.otaError_.empty());
    assert(app.otaExpectedSize_ == 1000 && app.otaExpectedCrc32_ == 123 && app.otaReceivedSize_ == 100);
    assert(app.restartAtMs_ == 0 && app.otaUnverifiedAllowed_);
    // The next ordinary HTTP transfer remains usable, including on V1.
    server_.data.status = UPLOAD_FILE_START; app.handleOtaUpload();
    server_.data.status = UPLOAD_FILE_WRITE; app.handleOtaUpload();
    server_.data.status = UPLOAD_FILE_END; app.handleOtaUpload();
    app.handleOtaComplete();
    assert(app.resets == 1 && app.begins == 1 && app.writes == 1 && app.finishes == 1);
    assert(app.restartAtMs_ == 1600);
  }
  {
    // A subsystem holding the mutation interlock (relay flash maintenance)
    // refuses a new HTTP image before any Update call.
    WebApplication app;
    app.interlock = true;
    server_.data.status = UPLOAD_FILE_START; app.handleOtaUpload();
    server_.data.status = UPLOAD_FILE_WRITE; app.handleOtaUpload();
    server_.data.status = UPLOAD_FILE_END; app.handleOtaUpload();
    assert(!app.otaAllowed_ && !app.otaError_.empty());
    assert(app.begins == 0 && app.writes == 0 && app.finishes == 0);
  }
  for (const bool foreignHost : {false, true}) {
    // A rejected upload (another site, or a public name pointed at the timer)
    // must not use up the owner's physical arm or recovery override.
    WebApplication app;
    app.origin = foreignHost;
    server_.host = foreignHost ? "evil.example.com" : "192.168.1.42";
    server_.data.status = UPLOAD_FILE_START; app.handleOtaUpload();
    assert(!app.otaAllowed_ && app.begins == 0);
    assert(app.otaArmedUntilMs_ == 700 && app.otaUnverifiedAllowed_);
    server_.host = "192.168.1.42";
  }
  // "Update without pressing Reset": the saved setting replaces both presses,
  // but only for a request that names the timer, is not cross-site and does
  // not arrive over an open setup network.
  struct Case { bool withoutPress, fromAp, apSecured; const char* host; const char* site; bool accepted; };
  const Case cases[] = {
    {false, false, false, "192.168.1.42", "", false},           // no press, setting off
    {true, false, false, "192.168.1.42", "", true},             // setting on
    {true, false, false, "smarttimer.local", "same-origin", true},
    {true, false, false, "evil.example.com", "", false},        // DNS rebinding
    {true, false, false, "192.168.1.42", "cross-site", false},  // another site
    {true, true, false, "192.168.4.1", "", false},              // open setup network
    {true, true, true, "192.168.4.1", "", true},                // WPA2 setup network
    {true, true, true, "evil.example.com", "", false},          // rebinding over the AP
  };
  for (const Case& c : cases) {
    WebApplication app;
    app.armed = false; app.secondPress = false; app.otaArmedUntilMs_ = 0; app.otaUnverifiedAllowed_ = false;
    app.withoutPress = c.withoutPress; app.fromAccessPoint = c.fromAp;
    network_.secured = c.apSecured;
    server_.host = c.host; server_.fetchSite = c.site;
    server_.data.status = UPLOAD_FILE_START; app.handleOtaUpload();
    assert(app.otaAllowed_ == c.accepted && app.begins == (c.accepted ? 1 : 0));
    // Without a press, an accepted upload may carry unrecognized firmware.
    assert(app.otaUploadUnverifiedAllowed_ == c.accepted);
    server_.host = "192.168.1.42"; server_.fetchSite = ""; network_.secured = false;
  }
  {
    // One press, setting off: the upload is accepted, but unrecognized
    // firmware still needs the second press.
    WebApplication app;
    app.secondPress = false;
    server_.data.status = UPLOAD_FILE_START; app.handleOtaUpload();
    assert(app.otaAllowed_ && app.begins == 1 && !app.otaUploadUnverifiedAllowed_);
  }
  {
    // A cross-site upload is refused even with the physical arm.
    WebApplication app;
    server_.fetchSite = "cross-site";
    server_.data.status = UPLOAD_FILE_START; app.handleOtaUpload();
    assert(!app.otaAllowed_ && app.begins == 0 && app.otaArmedUntilMs_ == 700);
    server_.fetchSite = "";
  }
  {
    // An approved Bluetooth app (authenticated by its session key) has no Host.
    WebApplication app;
    app.armed = false; app.secondPress = false; app.withoutPress = true;
    static const int bluetoothRequest = 0;
    app.capture_ = &bluetoothRequest; server_.host = "";
    assert(app.otaPermitted(100) && app.otaUnverifiedPermitted(100));
    app.withoutPress = false;
    assert(!app.otaPermitted(100) && !app.otaUnverifiedPermitted(100));
    server_.host = "192.168.1.42";
  }
}
'''
with tempfile.TemporaryDirectory() as directory:
    binary = str(Path(directory) / 'ota-isolation')
    subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++17', '-Wall', '-Wextra', '-Werror',
                    '-x', 'c++', '-', '-o', binary], input=stub + methods + checks,
                   text=True, check=True)
    subprocess.run([binary], check=True)
print('Actual HTTP OTA callbacks preserve an active BLE upload, accept the next HTTP upload, honor the mutation interlock, '
      'and apply "Update without pressing Reset" only to local, same-site, secured-network or Bluetooth requests')
