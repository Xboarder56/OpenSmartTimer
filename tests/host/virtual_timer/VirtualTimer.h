#pragma once

// The virtual timer: the real TimerController and TimerCommandAuthority (and
// on V2 the real BleControlProtocol and relay TimerAuthorityControl) running
// on a VirtualBoard. Parts of src/main.cpp and src/DeadlineBackstop.cpp that
// the unlock path depends on are reproduced here, because neither file can
// be built on the host.
//
// Reproduced, and compared with the originals (whole bodies, comments and
// whitespace removed) by tests/protocol/virtual_timer_mirror_test.py:
//   - emergencyEdgeIsr(): on an edge into the active level, drive lock pin A
//     and pin B (V1) or the indicator (V2) inactive, set the latch;
//   - DebouncedInput and the emergency part of handlePhysicalInputs();
//   - setup() order: TimerController::begin(), then the interrupt, then the
//     saved pause/lock switches;
//   - loop() order: physical inputs, then TimerController::tick();
//   - the V2 loop watchdog (20 s) as a warm reset;
//   - the V2 deadline backstop. The controller's armAt()/cancel() calls are
//     real (into the host DeadlineBackstop::host fake). The esp_timer behind
//     them is a model of DeadlineBackstop.cpp: it fires kGraceMs after the
//     release time, or kGraceMs after arming if that time has passed, and
//     drives lock pin A and the indicator inactive by register.
//
// Commands enter as the firmware sends them. command() goes through the
// authority, as /api/v1/timer/..., Bluetooth and the relay do. ble() and relay()
// go through the V2 parsers. legacy() calls the controller directly, as the
// legacy HTTP routes in WebApi.cpp do.

#include <cstdint>
#include <functional>
#include <limits>
#include <memory>

#include "DeadlineBackstop.h"
#include "Hardware.h"
#include "TimerCommandAuthority.h"
#include "TimerController.h"
#include "VirtualBoard.h"

#if defined(SMART_TIMER_HARDWARE_V2)
#include "BleControlProtocol.h"
#include "TimerAuthorityControl.h"
#endif

namespace sim {

// Saved owner settings; the only timer-related state that outlives a boot
// (DeviceConfig session switches, applied in setup()). Their storage format
// is covered by device_config_settings_test.
struct OwnerSettings {
  bool allowPause = true;
  bool allowControlLock = true;
  // DeviceConfig's maximum timer length (24 h when never saved).
  uint32_t maxDurationMs = 24UL * 60UL * 60UL * 1000UL;
};

enum class ResetKind : uint8_t { Warm, PowerLoss, Watchdog };

class VirtualTimer {
 public:
  static constexpr uint64_t kNever = std::numeric_limits<uint64_t>::max();
#if defined(SMART_TIMER_HARDWARE_V2)
  static constexpr bool kHasBackstop = true;
  static constexpr uint32_t kLoopWatchdogMs = 20000;  // main.cpp
#else
  static constexpr bool kHasBackstop = false;
#endif
  static constexpr uint32_t kDebounceMs = 35;  // main.cpp DebouncedInput

  VirtualTimer();
  ~VirtualTimer();
  VirtualTimer(const VirtualTimer&) = delete;
  VirtualTimer& operator=(const VirtualTimer&) = delete;

  VirtualBoard& board() { return board_; }
  TimerController& timer() { return *timer_; }
  TimerCommandAuthority& authority() { return *authority_; }
  uint32_t bootId() const { return bootId_; }
  uint32_t bootCount() const { return bootCount_; }

  // setup(). millisAtBoot lets a scenario start close to the 32-bit wrap.
  void boot(uint32_t millisAtBoot = 0);
  // Reset now and boot again after offMs (power loss) or at once.
  void reset(ResetKind kind, uint32_t offMs = 0, uint32_t millisAtBoot = 0);

  // One loop() pass at the current time.
  void loopPass();
  // Advance simulated time to targetMs with a loop() pass every periodMs
  // (kNever: the loop is stalled). The deadline backstop and, on V2, the
  // watchdog act at their own times. Passes before fastForwardUntilMs are
  // skipped; callers use it only when they know those passes change nothing.
  void runUntil(uint64_t targetMs, uint64_t periodMs,
                uint64_t fastForwardUntilMs = 0);
  void run(uint64_t durationMs, uint64_t periodMs = 10) {
    runUntil(board_.now() + durationMs, periodMs);
  }
  void stall(uint64_t durationMs) { runUntil(board_.now() + durationMs, kNever); }
  uint64_t lastLoopPassAt() const { return lastPassAt_; }

  // Physical emergency input.
  void setEmergency(bool active);
  // Press the emergency input (running the interrupt) just before the next
  // lock-engaging write: the race TimerController::start() re-checks for.
  void pressEmergencyBeforeNextEngage() {
    board_.beforeNextEngagingWrite([this] { setEmergency(true); });
  }
  bool emergencyPressed() const { return emergencyPressed_; }
  // The harness's copy of the debouncer has caught up with the pin and no
  // interrupt edge is waiting: further loop passes change nothing until the
  // pin moves or a timed release is due.
  bool inputsSettled() const {
    return emergencyInput_.raw == emergencyPressed_ &&
           emergencyInput_.stable == emergencyPressed_ &&
           !Hardware::emergencyLatchPending();
  }

  // Owner settings: saved and applied, as the settings routes do.
  void setOwnerSettings(OwnerSettings settings);
  OwnerSettings ownerSettings() const { return settings_; }

  // Remote commands at the current time through TimerCommandAuthority, as
  // the REST /api/v1/timer/... handlers, Bluetooth and the relay use it. WebApi.cpp
  // is not host-built.
  TimerCommandOutcome command(const TimerCommand& command);
  // The legacy HTTP routes (/setMagnetLock, /pause, /resume, /setLockMode;
  // WebApi.cpp:248-284) call TimerController directly with millis(), not
  // the authority. This makes such a call at the current time.
  bool legacy(const std::function<bool(TimerController&, uint32_t nowMs)>& call);
#if defined(SMART_TIMER_HARDWARE_V2)
  BleControlExecution ble(BleControlOpcode opcode, uint32_t bootId,
                          uint32_t sessionSequence, int32_t valueA = 0,
                          int32_t valueB = 0, bool authorized = true,
                          uint32_t randomValue = 0);
  // The next ble() call runs at this millis() value instead of the current
  // one, as BluetoothApplication did when it passed loop()'s nowMs.
  void nextBleAt(uint32_t millisValue) {
    bleNowSet_ = true;
    bleNow_ = millisValue;
  }
  opensmarttimer::relay::MutationOutcome relay(
      const opensmarttimer::relay::MutationRequest& request);
  // The relay's boot text, as the partner page would send it.
  const char* relayBootText() const { return bootText_; }
#endif

  // Backstop activity, for assertions.
  uint64_t backstopDueAt() const { return backstopDueAt_; }
  uint32_t backstopFirings() const { return backstopFirings_; }
  uint32_t isrFirings() const { return isrFirings_; }

  // Called after every loop pass, ISR and backstop firing; the soak uses it
  // to check invariants at every point where the outputs can change.
  std::function<void(const char* where)> observer;

 private:
  struct DebouncedInput {  // main.cpp:81-100
    uint8_t pin;
    bool raw = false;
    bool stable = false;
    uint32_t changedAtMs = 0;
    bool update(uint32_t nowMs);
  };

  void afterFirmwareCall();
  void fireBackstop();
  void notify(const char* where) {
    if (observer) observer(where);
  }

  VirtualBoard board_;
  std::unique_ptr<TimerController> timer_;
  std::unique_ptr<TimerCommandAuthority> authority_;
#if defined(SMART_TIMER_HARDWARE_V2)
  struct Clock : opensmarttimer::relay::IClock {
    VirtualBoard* board = nullptr;
    uint32_t uptime_ms() override { return board->millis(); }
  };
  Clock clock_;
  std::unique_ptr<BleControlProtocol> ble_;
  std::unique_ptr<opensmarttimer::relay::TimerAuthorityControl> relay_;
  char bootText_[12] = {};
#endif
  DebouncedInput emergencyInput_{Hardware::kEmergencyPin};
  OwnerSettings settings_;
  bool interruptAttached_ = false;
  bool emergencyPressed_ = false;
  uint32_t bootId_ = 0;
  uint32_t bootCount_ = 0;
  uint64_t lastPassAt_ = 0;
  uint64_t backstopDueAt_ = kNever;
  uint32_t seenArmCount_ = 0;
  uint32_t backstopFirings_ = 0;
  uint32_t isrFirings_ = 0;
#if defined(SMART_TIMER_HARDWARE_V2)
  uint16_t bleRequestId_ = 0;
  bool bleNowSet_ = false;
  uint32_t bleNow_ = 0;
  uint32_t relayOperation_ = 0;
#endif
};

}  // namespace sim
