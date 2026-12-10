#include "VirtualTimer.h"

#include <algorithm>
#include <cstdio>
#include <string>

namespace sim {

namespace {
constexpr bool kInactiveHigh = !Hardware::kLockActiveHigh;
}  // namespace

// main.cpp:87-99, unchanged apart from the board read.
bool VirtualTimer::DebouncedInput::update(uint32_t nowMs) {
  const bool next = digitalRead(pin) ==
                    (Hardware::kInputActiveHigh ? HIGH : LOW);
  if (next != raw) {
    raw = next;
    changedAtMs = nowMs;
  }
  if (stable != raw && nowMs - changedAtMs >= kDebounceMs) {
    stable = raw;
    return true;
  }
  return false;
}

VirtualTimer::VirtualTimer() {
  currentBoard() = &board_;
#if defined(SMART_TIMER_HARDWARE_V2)
  clock_.board = &board_;
#endif
}

VirtualTimer::~VirtualTimer() {
#if defined(SMART_TIMER_HARDWARE_V2)
  relay_.reset();
  ble_.reset();
#endif
  authority_.reset();
  timer_.reset();
  if (currentBoard() == &board_) currentBoard() = nullptr;
}

void VirtualTimer::boot(uint32_t millisAtBoot) {
  board_.restartMillis(millisAtBoot);
  // RAM does not survive a reset: every firmware object starts fresh.
#if defined(SMART_TIMER_HARDWARE_V2)
  relay_.reset();
  ble_.reset();
  DeadlineBackstop::host = {};
  Hardware::failOpenInitializationState() = false;
#endif
  authority_.reset();
  timer_.reset();
  Hardware::emergencyLatched = false;
  emergencyInput_ = DebouncedInput{Hardware::kEmergencyPin};
  interruptAttached_ = false;
  seenArmCount_ = 0;
  backstopDueAt_ = kNever;

  // setup(), main.cpp:310-311 and 330-333.
  timer_ = std::make_unique<TimerController>();
  timer_->begin();
  afterFirmwareCall();
  interruptAttached_ = true;
  timer_->setControlPolicy(settings_.allowPause, settings_.allowControlLock);
  timer_->setMaximumDurationMs(settings_.maxDurationMs);

  ++bootCount_;
  // WebApplication draws a random boot ID; any new nonzero value will do.
  bootId_ = (0x9E3779B9u * bootCount_) ^ 0x5A17C0DEu;
  if (bootId_ == 0) bootId_ = 1;
  authority_ = std::make_unique<TimerCommandAuthority>(*timer_);
  authority_->begin(bootId_);
#if defined(SMART_TIMER_HARDWARE_V2)
  ble_ = std::make_unique<BleControlProtocol>(*timer_);
  ble_->begin(bootId_);
  relay_ = std::make_unique<opensmarttimer::relay::TimerAuthorityControl>(
      *timer_, clock_, "0123456789abcdef01234567");
  relay_->begin(bootId_);
  relay_->setMutationsAllowed(true);
  std::snprintf(bootText_, sizeof(bootText_), "%lx",
                static_cast<unsigned long>(bootId_));
#endif
  lastPassAt_ = board_.now();
  notify("boot");
}

void VirtualTimer::reset(ResetKind kind, uint32_t offMs,
                         uint32_t millisAtBoot) {
  if (kind == ResetKind::PowerLoss) {
    board_.powerOff();
    board_.setNow(board_.now() + offMs);
    board_.powerOn();
  } else {
    board_.warmReset();
    board_.setNow(board_.now() + offMs);
  }
  boot(millisAtBoot);
}

void VirtualTimer::loopPass() {
  const uint32_t nowMs = board_.millis();
  // handlePhysicalInputs(), main.cpp:216-225.
  emergencyInput_.update(nowMs);
  const bool latchedEdge = Hardware::consumeEmergencyLatch();
  timer_->setEmergencyInputActive(
      latchedEdge || emergencyInput_.stable || Hardware::emergencyInputActive(),
      nowMs);
  // main.cpp:366.
  timer_->tick(nowMs);
  lastPassAt_ = board_.now();
  afterFirmwareCall();
  notify("loop");
}

void VirtualTimer::runUntil(uint64_t targetMs, uint64_t periodMs,
                            uint64_t fastForwardUntilMs) {
  fastForwardUntilMs = std::min(fastForwardUntilMs, targetMs);
  for (;;) {
    // Skipped passes stay strictly before fastForwardUntilMs.
    if (periodMs != kNever && lastPassAt_ + periodMs < fastForwardUntilMs) {
      lastPassAt_ += (fastForwardUntilMs - lastPassAt_ - 1) / periodMs * periodMs;
    }
    const uint64_t nextPass =
        periodMs == kNever ? kNever : lastPassAt_ + periodMs;
    uint64_t watchdogAt = kNever;
#if defined(SMART_TIMER_HARDWARE_V2)
    if (nextPass > lastPassAt_ + kLoopWatchdogMs) {
      watchdogAt = lastPassAt_ + kLoopWatchdogMs;
    }
#endif
    const uint64_t next = std::min({nextPass, backstopDueAt_, watchdogAt});
    if (next > targetMs) break;
    board_.setNow(std::max(next, board_.now()));
    if (next == backstopDueAt_) {
      fireBackstop();
    } else if (next == watchdogAt) {
      reset(ResetKind::Watchdog);
    } else {
      loopPass();
    }
  }
  board_.setNow(std::max(targetMs, board_.now()));
}

void VirtualTimer::afterFirmwareCall() {
#if defined(SMART_TIMER_HARDWARE_V2)
  const auto& host = DeadlineBackstop::host;
  if (!host.armed) {
    backstopDueAt_ = kNever;
  } else if (host.armCount != seenArmCount_) {
    // DeadlineBackstop::armAt(): delay = max(0, releaseAt - millis()) + grace.
    const int32_t untilMs =
        static_cast<int32_t>(host.releaseAtMs - board_.millis());
    backstopDueAt_ = board_.now() + static_cast<uint64_t>(std::max(untilMs, 0)) +
                     DeadlineBackstop::kGraceMs;
  }
  seenArmCount_ = host.armCount;
#endif
}

void VirtualTimer::fireBackstop() {
#if defined(SMART_TIMER_HARDWARE_V2)
  // DeadlineBackstop.cpp onTimer(): outputs off only, then mark fired.
  auto& host = DeadlineBackstop::host;
  backstopDueAt_ = kNever;
  if (!host.armed) return;
  host.armed = false;
  host.fired = true;
  ++backstopFirings_;
  board_.registerWrite(Hardware::kLockPinA, kInactiveHigh);
  board_.registerWrite(Hardware::kLockIndicatorPin, kInactiveHigh);
  notify("backstop");
#endif
}

void VirtualTimer::setEmergency(bool active) {
  if (active == emergencyPressed_) return;
  emergencyPressed_ = active;
  board_.setInput(Hardware::kEmergencyPin, active == Hardware::kInputActiveHigh);
  // attachInterrupt(..., kInputActiveHigh ? RISING : FALLING): the edge into
  // the active level runs emergencyEdgeIsr(), main.cpp:40-53.
  if (!active || !interruptAttached_ || !board_.powered()) return;
  board_.registerWrite(Hardware::kLockPinA, kInactiveHigh);
#if defined(SMART_TIMER_HARDWARE_V2)
  board_.registerWrite(Hardware::kLockIndicatorPin, kInactiveHigh);
#else
  board_.registerWrite(Hardware::kLockPinB, kInactiveHigh);
#endif
  Hardware::emergencyLatched = true;
  ++isrFirings_;
  notify("isr");
}

void VirtualTimer::setOwnerSettings(OwnerSettings settings) {
  settings_ = settings;
  timer_->setControlPolicy(settings.allowPause, settings.allowControlLock);
  // routeTimerLimitsSet applies a new limit only while the timer is open.
  if (timer_->isOpen()) timer_->setMaximumDurationMs(settings.maxDurationMs);
}

TimerCommandOutcome VirtualTimer::command(const TimerCommand& command) {
  const TimerCommandOutcome outcome =
      authority_->execute(command, board_.millis());
  afterFirmwareCall();
  notify("command");
  return outcome;
}

bool VirtualTimer::legacy(
    const std::function<bool(TimerController&, uint32_t nowMs)>& call) {
  const bool result = call(*timer_, board_.millis());
  afterFirmwareCall();
  notify("legacy");
  return result;
}

#if defined(SMART_TIMER_HARDWARE_V2)
BleControlExecution VirtualTimer::ble(BleControlOpcode opcode, uint32_t bootId,
                                      uint32_t sessionSequence, int32_t valueA,
                                      int32_t valueB, bool authorized,
                                      uint32_t randomValue) {
  uint8_t frame[BleControlProtocol::kCommandFrameSize] = {};
  const auto put32 = [&frame](size_t at, uint32_t value) {
    for (size_t i = 0; i < 4; ++i) {
      frame[at + i] = static_cast<uint8_t>(value >> (8 * i));
    }
  };
  if (++bleRequestId_ == 0) bleRequestId_ = 1;  // zero is an invalid frame
  frame[0] = BleControlProtocol::kProtocolVersion;
  frame[1] = static_cast<uint8_t>(opcode);
  frame[2] = static_cast<uint8_t>(bleRequestId_);
  frame[3] = static_cast<uint8_t>(bleRequestId_ >> 8);
  put32(4, bootId);
  put32(8, sessionSequence);
  put32(12, static_cast<uint32_t>(valueA));
  put32(16, static_cast<uint32_t>(valueB));
  // BluetoothApplication::processControlCommand() reads millis() just
  // before execute (the mirror test checks it).
  const uint32_t nowMs = bleNowSet_ ? bleNow_ : board_.millis();
  bleNowSet_ = false;
  const BleControlExecution execution = ble_->execute(frame, authorized, nowMs, randomValue);
  afterFirmwareCall();
  notify("ble");
  return execution;
}

opensmarttimer::relay::MutationOutcome VirtualTimer::relay(
    const opensmarttimer::relay::MutationRequest& request) {
  opensmarttimer::relay::MutationRequest copy = request;
  std::string operationId;
  if (copy.op_id == nullptr) {
    operationId = "op-" + std::to_string(++relayOperation_);
    copy.op_id = operationId.c_str();
  }
  const auto outcome = relay_->apply(copy);
  afterFirmwareCall();
  notify("relay");
  return outcome;
}
#endif

}  // namespace sim
