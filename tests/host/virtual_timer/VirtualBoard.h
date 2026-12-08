#pragma once

// Simulated timer board for the virtual timer harness: a clock that can wrap,
// GPIO latches and pin modes, external input levels, power, and a recorded
// trace of what the lock output actually drives. Host-only; it supplies the
// pinMode/digitalWrite/digitalRead/gpio_set_level stubs declared in
// tests/host/Arduino.h and tests/host/driver/gpio.h.
//
// Electrical model (an assumption, stated so it can be checked against the
// hardware notes): an output pin that is unpowered or not in OUTPUT mode is
// read as inactive by the lock driver. Every supported profile is
// active-high, so "undriven" equals "released". That holds only if nothing
// pulls the lock nets up while the pin floats; this has not been checked
// against a schematic of either board.

#include <cstddef>
#include <cstdint>
#include <functional>
#include <vector>

#include "Hardware.h"

namespace sim {

static_assert(Hardware::kLockActiveHigh,
              "The board model treats an undriven lock pin as released; "
              "revisit it for an active-low lock output");

struct LockEdge {
  uint64_t atMs;  // simulated time
  bool engaged;
};

class VirtualBoard {
 public:
  static constexpr size_t kPins = 32;

  // Simulated time runs from 0 and never wraps; millis() is what the firmware
  // sees: it restarts at boot (optionally at a chosen value, to reach the
  // 32-bit wrap quickly) and wraps every 49.7 days.
  uint64_t now() const { return nowMs_; }
  uint32_t millis() const {
    return static_cast<uint32_t>(millisAtBoot_ + (nowMs_ - bootAtMs_));
  }
  void setNow(uint64_t nowMs) { nowMs_ = nowMs; }
  void restartMillis(uint32_t millisAtBoot) {
    millisAtBoot_ = millisAtBoot;
    bootAtMs_ = nowMs_;
  }

  // Power and resets. A warm reset (software restart, watchdog, panic)
  // returns pins to input mode but keeps the output latches as they were,
  // the worst case for a boot glitch. Power loss clears everything.
  void warmReset();
  void powerOff();
  void powerOn();
  bool powered() const { return powered_; }

  // External inputs (emergency, config, auxiliary).
  void setInput(uint8_t pin, bool high) { input_.at(pin) = high; }
  bool inputHigh(uint8_t pin) const { return input_.at(pin); }

  // Register-level output writes that bypass pin mode, as the emergency
  // interrupt and the V2 deadline backstop do (REG_WRITE / GPOC).
  void registerWrite(uint8_t pin, bool high);

  // Runs once, just before the next write of the active level to lock pin
  // A takes effect: the moment between a firmware check and its lock write.
  void beforeNextEngagingWrite(std::function<void()> hook) {
    beforeEngagingWrite_ = std::move(hook);
  }

  // Stub entry points.
  void pinMode(uint8_t pin, uint8_t mode);
  void digitalWrite(uint8_t pin, uint8_t value);
  int digitalRead(uint8_t pin) const;
  void gpioSetLevel(uint8_t pin, uint32_t level);

  // What the solenoid or magnet driver sees on a pin right now.
  bool drivenHigh(uint8_t pin) const {
    return powered_ && mode_.at(pin) == OUTPUT && latch_.at(pin) == HIGH;
  }
  uint8_t latch(uint8_t pin) const { return latch_.at(pin); }
  uint8_t mode(uint8_t pin) const { return mode_.at(pin); }
  bool lockEngaged() const {
    return drivenHigh(Hardware::kLockPinA) == Hardware::kLockActiveHigh;
  }
  // The second lock-driver output (V1 pin B) or the amber indicator (V2)
  // must always show the same state as lock pin A.
  bool secondaryEngaged() const;

  // Lock-output transitions in simulated time, plus counters for checks.
  const std::vector<LockEdge>& lockTrace() const { return trace_; }
  void clearTrace() { trace_.clear(); }
  // Times a lock pin became an output while its latch held the active
  // level: a boot glitch that would pulse the lock.
  uint32_t activeOutputEnables() const { return activeOutputEnables_; }
  // Writes of the active level to a lock pin that is not yet an output.
  // Arduino-ESP32 ignores these on V2; counted for visibility only.
  uint32_t ignoredWrites() const { return ignoredWrites_; }

 private:
  bool isLockPin(uint8_t pin) const;
  void recordOutputs();
  void runEngagingWriteHook(uint8_t pin, bool high);

  uint64_t nowMs_ = 0;
  uint64_t bootAtMs_ = 0;
  uint32_t millisAtBoot_ = 0;
  bool powered_ = true;
  std::vector<uint8_t> mode_ = std::vector<uint8_t>(kPins, INPUT);
  std::vector<uint8_t> latch_ = std::vector<uint8_t>(kPins, LOW);
  std::vector<bool> input_ = std::vector<bool>(kPins, false);
  std::vector<LockEdge> trace_;
  bool lastEngaged_ = false;
  uint32_t activeOutputEnables_ = 0;
  uint32_t ignoredWrites_ = 0;
  std::function<void()> beforeEngagingWrite_;
};

// The board the stubs act on. Set by VirtualTimer.
VirtualBoard*& currentBoard();

}  // namespace sim
