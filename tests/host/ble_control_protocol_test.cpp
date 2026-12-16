#include <array>
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <utility>
#include <vector>

#include "BleControlProtocol.h"
#include "Hardware.h"

namespace {
std::array<uint8_t, 17> pinModes{};
std::array<uint8_t, 17> pinValues{};

void write16(uint8_t* destination, uint16_t value) {
  destination[0] = static_cast<uint8_t>(value);
  destination[1] = static_cast<uint8_t>(value >> 8);
}

void write32(uint8_t* destination, uint32_t value) {
  destination[0] = static_cast<uint8_t>(value);
  destination[1] = static_cast<uint8_t>(value >> 8);
  destination[2] = static_cast<uint8_t>(value >> 16);
  destination[3] = static_cast<uint8_t>(value >> 24);
}

uint32_t read32(const uint8_t* source) {
  return static_cast<uint32_t>(source[0]) |
         static_cast<uint32_t>(source[1]) << 8 |
         static_cast<uint32_t>(source[2]) << 16 |
         static_cast<uint32_t>(source[3]) << 24;
}

std::array<uint8_t, BleControlProtocol::kCommandFrameSize> command(
    BleControlOpcode opcode, uint16_t requestId, uint32_t bootId,
    uint32_t sessionSequence, int32_t valueA = 0, int32_t valueB = 0) {
  std::array<uint8_t, BleControlProtocol::kCommandFrameSize> frame{};
  frame[0] = BleControlProtocol::kProtocolVersion;
  frame[1] = static_cast<uint8_t>(opcode);
  write16(frame.data() + 2, requestId);
  write32(frame.data() + 4, bootId);
  write32(frame.data() + 8, sessionSequence);
  write32(frame.data() + 12, static_cast<uint32_t>(valueA));
  write32(frame.data() + 16, static_cast<uint32_t>(valueB));
  return frame;
}

void expect(const BleControlExecution& result, BleControlResultCode code,
            uint8_t state, uint32_t bootId, uint32_t session,
            bool changed = false, bool duplicate = false) {
  assert(result.code == code);
  assert(result.changed == changed);
  assert(result.duplicate == duplicate);
  assert(result.frame[0] == BleControlProtocol::kProtocolVersion);
  assert(result.frame[4] == static_cast<uint8_t>(code));
  assert(result.frame[6] == state);
  assert(read32(result.frame + 8) == bootId);
  assert(read32(result.frame + 12) == session);
}
}  // namespace

// ost-ble/1 frames that src/BluetoothApplication.cpp encodes. That file needs
// NimBLE and is not built on the host, so its frame encoders are copied here
// and fed by the real TimerController. tests/protocol/ost_ble_v1_vectors_test.py
// fails unless every copied body, constant and the capabilities block below is
// identical (comments and whitespace aside) to the firmware's; if it fails,
// copy the firmware text here again and regenerate the vectors.
namespace ble_frames {
using String = std::string;
using IPAddress = std::array<uint8_t, 4>;
#define portENTER_CRITICAL(mux) ((void)(mux))
#define portEXIT_CRITICAL(mux) ((void)(mux))

// Example platform readings for the system information vector.
int esp_reset_reason() { return 1; }
namespace Platform {
uint32_t freeHeapBytes() { return 61440; }
uint32_t largestFreeBlockBytes() { return 40960; }
uint32_t minimumFreeHeapBytes() { return 51200; }
uint32_t sketchSizeBytes() { return 1572864; }
uint32_t freeSketchSpaceBytes() { return 1966080; }
uint32_t flashSizeBytes() { return 4194304; }
uint8_t heapFragmentationPercent() { return 33; }
}  // namespace Platform
struct {
  IPAddress localIP() const { return {192, 168, 1, 50}; }
} WiFi;

// Bluetooth only: Wi-Fi temporarily disabled, no station, no setup network.
struct BluetoothOnlyNetwork {
  String stationState(uint32_t) const { return "disabled"; }
  bool stationConnected() const { return false; }
  bool accessPointRunning() const { return false; }
  bool standaloneMode() const { return false; }
  bool stationRetryPaused() const { return true; }
  int8_t stationRssi() const { return 0; }
  uint8_t accessPointClients() const { return 0; }
  uint8_t accessPointClientLimit() const { return 0; }
};

uint8_t stateCode(TimerState state) {
  switch (state) {
    case TimerState::Running:
      return 1;
    case TimerState::Paused:
      return 2;
    case TimerState::Open:
    default:
      return 0;
  }
}

uint8_t releaseReasonCode(ReleaseReason reason) {
  switch (reason) {
    case ReleaseReason::Expired:
      return 1;
    case ReleaseReason::User:
      return 2;
    case ReleaseReason::Emergency:
      return 3;
    case ReleaseReason::AdjustedToZero:
      return 4;
    case ReleaseReason::ShareLinkExpired:
      return 5;
    case ReleaseReason::Boot:
    default:
      return 0;
  }
}

uint8_t eventCode(TimerEventType type) {
  switch (type) {
    case TimerEventType::Boot: return 0;
    case TimerEventType::Started: return 1;
    case TimerEventType::RemainingSet: return 2;
    case TimerEventType::Paused: return 3;
    case TimerEventType::Resumed: return 4;
    case TimerEventType::Adjusted: return 5;
    case TimerEventType::ControlsLocked: return 6;
    case TimerEventType::Expired: return 7;
    case TimerEventType::OpenedByUser: return 8;
    case TimerEventType::EmergencyRelease: return 9;
    case TimerEventType::EmergencyInputActivated: return 10;
    case TimerEventType::EmergencyInputCleared: return 11;
    case TimerEventType::AdjustedToZero: return 12;
    case TimerEventType::WifiConnecting: return 13;
    case TimerEventType::WifiConnected: return 14;
    case TimerEventType::WifiFailed: return 15;
    case TimerEventType::WifiStandalone: return 16;
    case TimerEventType::WifiDisconnected: return 17;
    case TimerEventType::WifiDhcpTimeout: return 18;
    case TimerEventType::OtaStarted: return 19;
    case TimerEventType::OtaSucceeded: return 20;
    case TimerEventType::OtaFailed: return 21;
    case TimerEventType::RestartRequested: return 22;
    case TimerEventType::DeviceRenamed: return 23;
    case TimerEventType::IdentifyStarted: return 24;
    case TimerEventType::AccessPointConfigured: return 25;
    case TimerEventType::BluetoothPairingStarted: return 26;
    case TimerEventType::BluetoothPairingCompleted: return 27;
    case TimerEventType::BluetoothPairingRevoked: return 28;
    case TimerEventType::ShareLinkExpired: return 29;
    case TimerEventType::OtaWithoutPressChanged: return 30;
    case TimerEventType::MaxDurationChanged: return 31;
    default: return 255;
  }
}

class FrameMirror {
 public:
  explicit FrameMirror(TimerController& timer) : timer_(timer) {}

  static constexpr size_t kStatusFrameSize = 20;
  static constexpr size_t kSystemInfoFrameSize = 44;
  static constexpr size_t kCapabilitiesFrameSize = 24;
  static constexpr size_t kEventFrameSize = 20;
  static constexpr uint32_t kNotificationRefreshMs = 15000;
  static constexpr size_t kAuthenticationFrameSize = 20;
  static constexpr size_t kAuthenticationMacSize = kAuthenticationFrameSize - 6;
  static constexpr size_t kControlFrameSize =
      BleControlProtocol::kCommandFrameSize;
  static constexpr size_t kControlResultFrameSize =
      BleControlProtocol::kResultFrameSize;
  static constexpr size_t kControlMacSize = 8;
  static constexpr uint32_t kPairingWindowMs = 120000;
  static constexpr uint8_t kOperationCapabilities = 0xff;
  static constexpr uint8_t kSecurityCapabilities = 0xff;

  void writeCapabilities();
  void refreshMaximum();
  void updateStatusFrame(uint32_t nowMs);
  void updateEventFrame(const TimerEvent& event, bool truncated);
  void updateSystemInfoFrame(uint32_t nowMs);
  uint8_t connectionLimit() const;
  static void writeUint32Le(uint8_t* destination, uint32_t value);

  TimerController& timer_;
  BluetoothOnlyNetwork network_;
  int frameMux_ = 0;
  bool connected_ = true;
  bool controlAuthenticated_ = true;
  uint16_t connectionMtu_ = 247;
  int8_t connectionRssi_ = -60;
  uint8_t statusFrame_[kStatusFrameSize]{};
  uint8_t systemInfoFrame_[kSystemInfoFrameSize]{};
  uint8_t capabilitiesFrame_[kCapabilitiesFrameSize]{};
  uint8_t eventFrame_[kEventFrameSize]{};
};

// The capabilities statements of BluetoothApplication::begin().
void FrameMirror::writeCapabilities() {
  memset(capabilitiesFrame_, 0, sizeof(capabilitiesFrame_));
  capabilitiesFrame_[0] = BleControlProtocol::kProtocolVersion;
  capabilitiesFrame_[1] = kOperationCapabilities;
  capabilitiesFrame_[2] = kSecurityCapabilities;
  capabilitiesFrame_[3] = connectionLimit();
  // The owner's maximum timer length; loop() rewrites it when it changes.
  writeUint32Le(capabilitiesFrame_ + 4, timer_.maximumDurationMs());
  writeUint32Le(capabilitiesFrame_ + 8, kNotificationRefreshMs);
  writeUint32Le(capabilitiesFrame_ + 12, kPairingWindowMs);
  capabilitiesFrame_[16] = kControlFrameSize;
  capabilitiesFrame_[17] = kControlResultFrameSize;
  capabilitiesFrame_[18] = kStatusFrameSize;
  capabilitiesFrame_[19] = TimerController::eventCapacity();
  capabilitiesFrame_[20] = kEventFrameSize;
  capabilitiesFrame_[21] = kSystemInfoFrameSize;
  capabilitiesFrame_[22] = kControlMacSize;
  capabilitiesFrame_[23] = kAuthenticationMacSize;
}

// The owner-maximum statements at the start of BluetoothApplication::loop().
void FrameMirror::refreshMaximum() {
  const uint32_t maximumMs = timer_.maximumDurationMs();
  uint8_t encodedMaximum[4];
  writeUint32Le(encodedMaximum, maximumMs);
  if (std::memcmp(capabilitiesFrame_ + 4, encodedMaximum, sizeof(encodedMaximum)) != 0) {
    portENTER_CRITICAL(&frameMux_);
    std::memcpy(capabilitiesFrame_ + 4, encodedMaximum, sizeof(encodedMaximum));
    portEXIT_CRITICAL(&frameMux_);
  }
}

uint8_t FrameMirror::connectionLimit() const { return 1; }

void FrameMirror::updateEventFrame(const TimerEvent& event,
                                   bool truncated) {
  uint8_t frame[kEventFrameSize]{};
  frame[0] = BleControlProtocol::kProtocolVersion;
  frame[1] = eventCode(event.type);
  frame[2] = stateCode(event.state);
  if (event.sealed) {
    frame[3] |= 0x01;
  }
  if (event.emergencyInputActive) {
    frame[3] |= 0x02;
  }
  if (truncated) {
    frame[3] |= 0x04;
  }
  writeUint32Le(frame + 4, event.id);
  writeUint32Le(frame + 8, event.atMs);
  writeUint32Le(frame + 12, static_cast<uint32_t>(event.valueMs));
  writeUint32Le(frame + 16, event.sessionSequence);
  portENTER_CRITICAL(&frameMux_);
  memcpy(eventFrame_, frame, sizeof(eventFrame_));
  portEXIT_CRITICAL(&frameMux_);
}

void FrameMirror::updateStatusFrame(uint32_t nowMs) {
  const TimerSnapshot snapshot = timer_.snapshot(nowMs);
  uint8_t frame[kStatusFrameSize]{};
  frame[0] = BleControlProtocol::kProtocolVersion;
  frame[1] = stateCode(snapshot.state);
  if (snapshot.sealed) {
    frame[2] |= 0x01;
  }
  if (snapshot.emergencyInputActive) {
    frame[2] |= 0x02;
  }
  if (snapshot.state != TimerState::Open) {
    frame[2] |= 0x04;
  }
  // Set when the owner switched the control off; clear means allowed, which
  // is also what an app written before these bits existed assumes.
  if (!snapshot.pauseAllowed) {
    frame[2] |= 0x08;
  }
  if (!snapshot.sealAllowed) {
    frame[2] |= 0x10;
  }
  frame[3] = releaseReasonCode(snapshot.lastReleaseReason);
  writeUint32Le(frame + 4, snapshot.remainingMs);
  writeUint32Le(frame + 8, snapshot.sessionDurationMs);
  writeUint32Le(frame + 12, timer_.eventRevision());
  writeUint32Le(frame + 16, timer_.sessionSequence());

  portENTER_CRITICAL(&frameMux_);
  memcpy(statusFrame_, frame, sizeof(frame));
  portEXIT_CRITICAL(&frameMux_);
}

void FrameMirror::updateSystemInfoFrame(uint32_t nowMs) {
  uint8_t frame[kSystemInfoFrameSize]{};
  frame[0] = BleControlProtocol::kProtocolVersion;
  frame[1] = static_cast<uint8_t>(esp_reset_reason());
  const String wifiState = network_.stationState(nowMs);
  frame[2] = wifiState == "disabled" ? 5
             : wifiState == "standalone" ? 0
             : wifiState == "connecting" ? 1
             : wifiState == "connected" ? 2
             : wifiState == "failed" ? 3
             : 4;
  if (network_.stationConnected()) frame[3] |= 0x01;
  if (network_.accessPointRunning()) frame[3] |= 0x02;
  if (network_.standaloneMode()) frame[3] |= 0x04;
  if (network_.stationRetryPaused()) frame[3] |= 0x08;
  if (connected_) frame[3] |= 0x10;
  if (controlAuthenticated_) frame[3] |= 0x20;
  writeUint32Le(frame + 4, nowMs);
  writeUint32Le(frame + 8, Platform::freeHeapBytes());
  writeUint32Le(frame + 12, Platform::largestFreeBlockBytes());
  writeUint32Le(frame + 16, Platform::minimumFreeHeapBytes());
  writeUint32Le(frame + 20, Platform::sketchSizeBytes());
  writeUint32Le(frame + 24, Platform::freeSketchSpaceBytes());
  writeUint32Le(frame + 28, Platform::flashSizeBytes());
  if (network_.stationConnected()) {
    const IPAddress address = WiFi.localIP();
    for (uint8_t index = 0; index < 4; ++index) frame[32 + index] = address[index];
  }
  frame[36] = static_cast<uint8_t>(network_.stationRssi());
  frame[37] = network_.accessPointClients();
  frame[38] = network_.accessPointClientLimit();
  frame[39] = Platform::heapFragmentationPercent();
  frame[40] = static_cast<uint8_t>(connectionMtu_);
  frame[41] = static_cast<uint8_t>(connectionMtu_ >> 8);
  frame[42] = static_cast<uint8_t>(connectionRssi_);

  portENTER_CRITICAL(&frameMux_);
  memcpy(systemInfoFrame_, frame, sizeof(frame));
  portEXIT_CRITICAL(&frameMux_);
}

void FrameMirror::writeUint32Le(uint8_t* destination,
                                uint32_t value) {
  destination[0] = static_cast<uint8_t>(value);
  destination[1] = static_cast<uint8_t>(value >> 8);
  destination[2] = static_cast<uint8_t>(value >> 16);
  destination[3] = static_cast<uint8_t>(value >> 24);
}

#undef portENTER_CRITICAL
#undef portEXIT_CRITICAL

std::string toHex(const uint8_t* data, size_t length) {
  static const char digits[] = "0123456789abcdef";
  std::string text;
  for (size_t i = 0; i < length; ++i) {
    text += digits[data[i] >> 4];
    text += digits[data[i] & 0x0f];
  }
  return text;
}

std::vector<uint8_t> fromHex(const std::string& text) {
  std::vector<uint8_t> bytes;
  for (size_t i = 0; i + 1 < text.size(); i += 2) {
    bytes.push_back(static_cast<uint8_t>(std::stoi(text.substr(i, 2), nullptr, 16)));
  }
  return bytes;
}

// The value of a top-level key in tests/vectors/ost_ble_v1.json, without its
// quotes; "" when the key is absent.
std::string vectorValue(const std::string& json, const std::string& key) {
  const std::string marker = "\"" + key + "\"";
  const size_t at = json.find(marker);
  if (at == std::string::npos) {
    return "";
  }
  const size_t colon = json.find(':', at + marker.size());
  if (colon == std::string::npos) {
    return "";
  }
  size_t begin = colon + 1;
  while (begin < json.size() && (json[begin] == ' ' || json[begin] == '"')) {
    ++begin;
  }
  const size_t end = json.find_first_of("\",\n}", begin);
  return json.substr(begin, end - begin);
}

// Builds the ost-ble/1 frames this firmware encodes and compares each with
// tests/vectors/ost_ble_v1.json. With OST_PRINT_BLE_VECTORS=1 it prints them
// instead, for copying into that file after an intended wire change.
void checkFrameVectors(uint32_t bootId) {
  std::string path = __FILE__;
  path = path.substr(0, path.rfind("/host/")) + "/vectors/ost_ble_v1.json";
  std::ifstream file(path);
  assert(file.good());
  std::stringstream text;
  text << file.rdbuf();
  const std::string json = text.str();
  std::vector<std::pair<std::string, std::string>> produced;
  const auto record = [&produced](const char* key, const uint8_t* data, size_t length) {
    produced.emplace_back(key, toHex(data, length));
  };
  const auto execute = [&json](BleControlProtocol& protocol, const char* key, uint32_t nowMs) {
    const std::vector<uint8_t> frame = fromHex(vectorValue(json, key));
    assert(frame.size() == BleControlProtocol::kCommandFrameSize);
    return protocol.execute(frame.data(), true, nowMs, 0);
  };

  TimerController timer;
  timer.begin();
  BleControlProtocol protocol(timer);
  protocol.begin(bootId);
  FrameMirror mirror(timer);

  // Factory default: a 24-hour maximum, as before 1.1.0.
  mirror.writeCapabilities();
  record("capabilities_frame_hex", mirror.capabilitiesFrame_, sizeof(mirror.capabilitiesFrame_));

  // 1.1.0: the owner lowers the maximum timer length (as WebApi records it).
  const uint32_t ownerMaximumMs = static_cast<uint32_t>(std::stoul(vectorValue(json, "owner_maximum_ms")));
  timer.setMaximumDurationMs(ownerMaximumMs);
  assert(timer.maximumDurationMs() == ownerMaximumMs);
  timer.recordEvent(TimerEventType::MaxDurationChanged, 1000,
                    static_cast<int32_t>(timer.maximumDurationMs()));
  mirror.updateEventFrame(timer.eventAt(timer.eventCount() - 1), false);
  record("max_duration_changed_event_frame_hex", mirror.eventFrame_, sizeof(mirror.eventFrame_));
  // The frame begin() wrote still advertises 24 hours until loop() runs.
  assert(toHex(mirror.capabilitiesFrame_, sizeof(mirror.capabilitiesFrame_)) ==
         vectorValue(json, "capabilities_frame_hex"));
  mirror.refreshMaximum();
  record("owner_maximum_capabilities_frame_hex", mirror.capabilitiesFrame_,
         sizeof(mirror.capabilitiesFrame_));

  // A start longer than the owner's maximum fails the value check
  // (invalid_duration, not maximum_duration_reached); a shorter one runs.
  BleControlExecution result = execute(protocol, "over_maximum_start_command_frame_hex", 2000);
  assert(result.code == BleControlResultCode::InvalidDuration);
  assert(!result.changed);
  assert(timer.isOpen());
  record("over_maximum_start_result_frame_hex", result.frame, sizeof(result.frame));
  result = execute(protocol, "owner_limits_start_command_frame_hex", 3000);
  assert(result.code == BleControlResultCode::Applied);
  assert(result.changed);
  record("owner_limits_start_result_frame_hex", result.frame, sizeof(result.frame));

  // The owner switched Pause and control locking off: status flags 0x08 and
  // 0x10, and Pause answers control_disabled (13).
  timer.setControlPolicy(false, false);
  mirror.updateStatusFrame(4000);
  assert(mirror.statusFrame_[2] == (0x04 | 0x08 | 0x10));
  record("controls_disabled_status_frame_hex", mirror.statusFrame_, sizeof(mirror.statusFrame_));
  result = execute(protocol, "control_disabled_pause_command_frame_hex", 5000);
  assert(result.code == BleControlResultCode::ControlDisabled);
  assert(!result.changed);
  record("control_disabled_pause_result_frame_hex", result.frame, sizeof(result.frame));
  // Adding time that would put more than the owner's maximum on the
  // countdown answers maximum_duration_reached and leaves the session as is.
  const uint32_t remainingBefore = timer.snapshot(5500).remainingMs;
  result = execute(protocol, "over_maximum_adjust_command_frame_hex", 5500);
  assert(result.code == BleControlResultCode::MaximumDurationReached);
  assert(!result.changed);
  assert(timer.snapshot(5500).remainingMs == remainingBefore);
  record("over_maximum_adjust_result_frame_hex", result.frame, sizeof(result.frame));

  // 1.1.0: "Update without pressing Reset" turned on (value 1).
  timer.recordEvent(TimerEventType::OtaWithoutPressChanged, 6000, 1);
  mirror.updateEventFrame(timer.eventAt(timer.eventCount() - 1), false);
  record("ota_without_press_changed_event_frame_hex", mirror.eventFrame_, sizeof(mirror.eventFrame_));

  // Wi-Fi state 5: temporarily disabled while Bluetooth is in use.
  mirror.updateSystemInfoFrame(7000);
  assert(mirror.systemInfoFrame_[2] == 5);
  record("bluetooth_only_system_info_frame_hex", mirror.systemInfoFrame_,
         sizeof(mirror.systemInfoFrame_));

  const char* print = std::getenv("OST_PRINT_BLE_VECTORS");
  for (const auto& [key, value] : produced) {
    if (print != nullptr && std::strcmp(print, "1") == 0) {
      std::cout << "  \"" << key << "\": \"" << value << "\",\n";
      continue;
    }
    if (vectorValue(json, key) != value) {
      std::cerr << key << ": firmware encodes " << value << "\n";
      assert(false);
    }
  }
}
}  // namespace ble_frames

void pinMode(uint8_t pin, uint8_t mode) { pinModes.at(pin) = mode; }
void digitalWrite(uint8_t pin, uint8_t value) { pinValues.at(pin) = value; }
int digitalRead(uint8_t pin) { return pinValues.at(pin); }

extern "C" esp_err_t gpio_set_level(gpio_num_t gpioNumber,
                                    std::uint32_t level) {
  pinValues.at(static_cast<size_t>(gpioNumber)) =
      static_cast<uint8_t>(level);
  return ESP_OK;
}

int main() {
  constexpr uint32_t kBootId = 0x78563412;
  pinValues[Hardware::kEmergencyPin] = LOW;
  TimerController timer;
  timer.begin();
  BleControlProtocol protocol(timer);
  protocol.begin(kBootId);

  auto start = command(BleControlOpcode::Start, 1, kBootId, 0, 10000);
  auto result = protocol.execute(start.data(), false, 100, 0);
  expect(result, BleControlResultCode::Unauthorized, 0, kBootId, 0);
  assert(timer.isOpen());

  result = protocol.execute(start.data(), true, 100, 0, false);
  expect(result, BleControlResultCode::SystemTransition, 0, kBootId, 0);
  assert(timer.isOpen());

  result = protocol.execute(start.data(), true, 100, 0);
  expect(result, BleControlResultCode::Applied, 1, kBootId, 1, true);
  assert(read32(result.frame + 16) == 10000);
  assert(pinValues[Hardware::kLockPinA] == HIGH);

  auto retriedStart = start;
  // A reconnect creates a new authenticated session, counter and MAC. Request
  // idempotency is based on the semantic 20-byte operation prefix so a lost
  // response can be retried safely across BLE connections.
  for (size_t index = BleControlProtocol::kSemanticCommandSize;
       index < retriedStart.size(); ++index) {
    retriedStart[index] = static_cast<uint8_t>(0xa0 + index);
  }
  result = protocol.execute(retriedStart.data(), true, 200, 0);
  expect(result, BleControlResultCode::Applied, 1, kBootId, 1, true, true);
  assert(timer.sessionSequence() == 1);

  auto conflict = start;
  write32(conflict.data() + 12, 20000);
  result = protocol.execute(conflict.data(), true, 200, 0);
  expect(result, BleControlResultCode::OperationConflict, 1, kBootId, 1);

  auto staleBoot = command(BleControlOpcode::Release, 2, kBootId + 1, 1);
  result = protocol.execute(staleBoot.data(), true, 200, 0);
  expect(result, BleControlResultCode::StaleBoot, 1, kBootId, 1);

  auto pause = command(BleControlOpcode::Pause, 3, kBootId, 1);
  result = protocol.execute(pause.data(), true, 200, 0);
  expect(result, BleControlResultCode::Applied, 2, kBootId, 1, true);

  auto resume = command(BleControlOpcode::Resume, 4, kBootId, 1);
  result = protocol.execute(resume.data(), true, 300, 0);
  expect(result, BleControlResultCode::Applied, 1, kBootId, 1, true);

  const uint32_t beforeAdjust = timer.snapshot(300).remainingMs;
  auto adjust = command(BleControlOpcode::Adjust, 5, kBootId, 1, 1000);
  result = protocol.execute(adjust.data(), true, 300, 0);
  expect(result, BleControlResultCode::Applied, 1, kBootId, 1, true);
  assert(read32(result.frame + 16) == beforeAdjust + 1000);

  const uint32_t revisionBeforeNoop = timer.eventRevision();
  auto noopAdjust = command(BleControlOpcode::Adjust, 15, kBootId, 1, 0);
  result = protocol.execute(noopAdjust.data(), true, 300, 0);
  expect(result, BleControlResultCode::Applied, 1, kBootId, 1);
  assert(timer.eventRevision() == revisionBeforeNoop);

  auto tooLong = command(BleControlOpcode::Adjust, 6, kBootId, 1,
                         static_cast<int32_t>(Hardware::kMaximumDurationMs));
  result = protocol.execute(tooLong.data(), true, 300, 0);
  expect(result, BleControlResultCode::MaximumDurationReached, 1, kBootId, 1);

  auto malformedRelease = command(BleControlOpcode::Release, 7, kBootId, 1, 1);
  result = protocol.execute(malformedRelease.data(), true, 300, 0);
  expect(result, BleControlResultCode::InvalidFrame, 1, kBootId, 1);

  auto staleSession = command(BleControlOpcode::Release, 8, kBootId, 0);
  result = protocol.execute(staleSession.data(), true, 300, 0);
  expect(result, BleControlResultCode::StaleSession, 1, kBootId, 1);

  auto release = command(BleControlOpcode::Release, 9, kBootId, 1);
  result = protocol.execute(release.data(), true, 300, 0);
  expect(result, BleControlResultCode::Applied, 0, kBootId, 1, true);
  assert(pinValues[Hardware::kLockPinA] == LOW);

  pinValues[Hardware::kEmergencyPin] = HIGH;
  auto blockedStart = command(BleControlOpcode::Start, 10, kBootId, 0, 1000);
  result = protocol.execute(blockedStart.data(), true, 400, 0);
  expect(result, BleControlResultCode::EmergencyInputActive, 0, kBootId, 1);
  pinValues[Hardware::kEmergencyPin] = LOW;

  auto randomStart = command(BleControlOpcode::Start, 11, kBootId, 0,
                             1000, 2000);
  result = protocol.execute(randomStart.data(), true, 500, 500);
  expect(result, BleControlResultCode::Applied, 1, kBootId, 2, true);
  assert(read32(result.frame + 16) == 1500);

  // A raw emergency assertion refuses lengthening before the debounced
  // release, with the specific result code; shortening remains allowed.
  pinValues[Hardware::kEmergencyPin] = HIGH;
  auto blockedExtend = command(BleControlOpcode::Adjust, 100, kBootId, 2, 1000);
  result = protocol.execute(blockedExtend.data(), true, 500, 0);
  expect(result, BleControlResultCode::EmergencyInputActive, 1, kBootId, 2);
  assert(read32(result.frame + 16) == 1500);
  auto allowedShorten = command(BleControlOpcode::Adjust, 101, kBootId, 2, -100);
  result = protocol.execute(allowedShorten.data(), true, 500, 0);
  expect(result, BleControlResultCode::Applied, 1, kBootId, 2, true);
  assert(read32(result.frame + 16) == 1400);
  pinValues[Hardware::kEmergencyPin] = LOW;

  auto lock =command(BleControlOpcode::LockControls, 12, kBootId, 2);
  result = protocol.execute(lock.data(), true, 500, 0);
  expect(result, BleControlResultCode::Applied, 1, kBootId, 2, true);
  auto sealedRelease = command(BleControlOpcode::Release, 13, kBootId, 2);
  result = protocol.execute(sealedRelease.data(), true, 500, 0);
  expect(result, BleControlResultCode::ControlsLocked, 1, kBootId, 2);
  assert(timer.stop(true, 500));
  assert(timer.isOpen());

  auto identify = command(BleControlOpcode::Identify, 16, kBootId, 2);
  result = protocol.execute(identify.data(), true, 600, 0);
  expect(result, BleControlResultCode::Applied, 0, kBootId, 2, true);
  const uint32_t revisionAfterIdentify = timer.eventRevision();
  result = protocol.execute(identify.data(), true, 600, 0);
  expect(result, BleControlResultCode::Applied, 0, kBootId, 2, true, true);
  assert(timer.eventRevision() == revisionAfterIdentify);

  auto unsupported = command(static_cast<BleControlOpcode>(0x7f), 14,
                             kBootId, 2);
  result = protocol.execute(unsupported.data(), true, 500, 0);
  expect(result, BleControlResultCode::UnsupportedOpcode, 0, kBootId, 2);

  assert(std::strcmp(BleControlProtocol::resultName(
                         BleControlResultCode::StaleSession),
                     "stale_session") == 0);
  assert(std::strcmp(BleControlProtocol::resultName(
                         BleControlResultCode::SystemTransition),
                     "system_transition") == 0);
  // The owner's "switched off" refusal has its own wire code.
  assert(static_cast<int>(BleControlResultCode::ControlDisabled) == 13);
  assert(std::strcmp(BleControlProtocol::resultName(
                         BleControlResultCode::ControlDisabled),
                     "control_disabled") == 0);

  // Same vector is recalculated by tests/protocol/ost_ble_v1_vectors_test.py. The C++
  // parser intentionally ignores only the already-verified counter/MAC tail.
  const std::array<uint8_t, 32> goldenStart = {
      0x01, 0x10, 0x34, 0x12, 0x12, 0x34, 0x56, 0x78,
      0x00, 0x00, 0x00, 0x00, 0xc0, 0x27, 0x09, 0x00,
      0x00, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
      0x04, 0x8d, 0x77, 0x8f, 0x26, 0x27, 0xe3, 0x6d};
  const std::array<uint8_t, 20> goldenResult = {
      0x01, 0x10, 0x34, 0x12, 0x00, 0x01, 0x01, 0x00,
      0x12, 0x34, 0x56, 0x78, 0x01, 0x00, 0x00, 0x00,
      0xc0, 0x27, 0x09, 0x00};
  TimerController goldenTimer;
  goldenTimer.begin();
  BleControlProtocol goldenProtocol(goldenTimer);
  goldenProtocol.begin(kBootId);
  const BleControlExecution goldenExecution = goldenProtocol.execute(
      goldenStart.data(), true, 1000, 0);
  assert(std::memcmp(goldenExecution.frame, goldenResult.data(),
                     goldenResult.size()) == 0);
  // Three apps may use exactly the same request IDs and semantics. Each gets
  // an independent result; reconnects retain only that credential's retries.
  timer.stop(true, 40000);
  protocol.begin(kBootId);
  identify = command(BleControlOpcode::Identify, 42, kBootId, timer.sessionSequence());
  auto a = protocol.execute(identify.data(), true, 40001, 0, true, 101, 0);
  auto b = protocol.execute(identify.data(), true, 40002, 0, true, 102, 1);
  auto c = protocol.execute(identify.data(), true, 40003, 0, true, 103, 2);
  assert(!a.duplicate && !b.duplicate && !c.duplicate);
  assert(protocol.execute(identify.data(), true, 40004, 0, true, 101, 0).duplicate);
  // Filling B's history cannot evict A's eight-operation retry window.
  for (unsigned i = 1; i <= 12; ++i) {
    auto request = command(BleControlOpcode::Identify, 100 + i, kBootId, timer.sessionSequence());
    protocol.execute(request.data(), true, 40004 + i, 0, true, 102, 1);
  }
  assert(protocol.execute(identify.data(), true, 40020, 0, true, 101, 0).duplicate);
  assert(!protocol.execute(identify.data(), true, 40021, 0, true, 104, 0).duplicate);
  assert(protocol.execute(identify.data(), true, 40022, 0, true, 0, 0).code == BleControlResultCode::Unauthorized);
  assert(protocol.execute(identify.data(), true, 40023, 0, true, 101, 3).code == BleControlResultCode::Unauthorized);
  timer.setBluetoothEventAppId(102);
  timer.recordEvent(TimerEventType::IdentifyStarted, 41000);
  timer.setBluetoothEventAppId(0);
  assert(timer.eventAt(timer.eventCount() - 1).bluetoothAppId == 102);
  ble_frames::checkFrameVectors(kBootId);
  std::cout << "BLE control protocol, three-app retry isolation and frame vector tests passed\n";
  return 0;
}
