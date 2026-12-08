#include "VirtualBoard.h"

#include <cstdio>
#include <cstdlib>

namespace sim {

VirtualBoard*& currentBoard() {
  static VirtualBoard* board = nullptr;
  return board;
}

namespace {
VirtualBoard& board() {
  VirtualBoard* board = currentBoard();
  if (board == nullptr) {
    std::fprintf(stderr, "virtual timer: GPIO used without a board\n");
    std::exit(1);
  }
  return *board;
}
}  // namespace

bool VirtualBoard::isLockPin(uint8_t pin) const {
#if defined(SMART_TIMER_HARDWARE_V2)
  return pin == Hardware::kLockPinA || pin == Hardware::kLockIndicatorPin;
#else
  return pin == Hardware::kLockPinA || pin == Hardware::kLockPinB;
#endif
}

bool VirtualBoard::secondaryEngaged() const {
#if defined(SMART_TIMER_HARDWARE_V2)
  return drivenHigh(Hardware::kLockIndicatorPin) == Hardware::kLockActiveHigh;
#else
  return drivenHigh(Hardware::kLockPinB) == Hardware::kLockActiveHigh;
#endif
}

void VirtualBoard::recordOutputs() {
  const bool engaged = lockEngaged();
  if (engaged != lastEngaged_) {
    trace_.push_back({nowMs_, engaged});
    lastEngaged_ = engaged;
  }
}

void VirtualBoard::warmReset() {
  for (auto& mode : mode_) mode = INPUT;
  recordOutputs();
}

void VirtualBoard::powerOff() {
  powered_ = false;
  for (auto& mode : mode_) mode = INPUT;
  for (auto& latch : latch_) latch = LOW;
  recordOutputs();
}

void VirtualBoard::powerOn() {
  powered_ = true;
  recordOutputs();
}

void VirtualBoard::runEngagingWriteHook(uint8_t pin, bool high) {
  if (!beforeEngagingWrite_ || pin != Hardware::kLockPinA ||
      high != Hardware::kLockActiveHigh) {
    return;
  }
  const std::function<void()> hook = std::move(beforeEngagingWrite_);
  beforeEngagingWrite_ = nullptr;
  hook();
}

void VirtualBoard::registerWrite(uint8_t pin, bool high) {
  latch_.at(pin) = high ? HIGH : LOW;
  recordOutputs();
}

void VirtualBoard::pinMode(uint8_t pin, uint8_t mode) {
  if (mode == OUTPUT && isLockPin(pin) &&
      latch_.at(pin) == (Hardware::kLockActiveHigh ? HIGH : LOW)) {
    ++activeOutputEnables_;
  }
  mode_.at(pin) = mode;
  recordOutputs();
}

void VirtualBoard::digitalWrite(uint8_t pin, uint8_t value) {
#if defined(SMART_TIMER_HARDWARE_V2)
  // Arduino-ESP32 ignores digitalWrite() until pinMode() registers the pin
  // (see Hardware::beginFailOpen), so only gpio_set_level preloads a latch.
  if (mode_.at(pin) != OUTPUT) {
    if (isLockPin(pin) && value == (Hardware::kLockActiveHigh ? HIGH : LOW)) {
      ++ignoredWrites_;
    }
    return;
  }
#endif
  runEngagingWriteHook(pin, value == HIGH);
  latch_.at(pin) = value;
  recordOutputs();
}

int VirtualBoard::digitalRead(uint8_t pin) const {
  if (mode_.at(pin) == OUTPUT) return latch_.at(pin);
  return input_.at(pin) ? HIGH : LOW;
}

void VirtualBoard::gpioSetLevel(uint8_t pin, uint32_t level) {
  runEngagingWriteHook(pin, level != 0);
  latch_.at(pin) = level ? HIGH : LOW;
  recordOutputs();
}

}  // namespace sim

void pinMode(uint8_t pin, uint8_t mode) { sim::board().pinMode(pin, mode); }
void digitalWrite(uint8_t pin, uint8_t value) {
  sim::board().digitalWrite(pin, value);
}
int digitalRead(uint8_t pin) { return sim::board().digitalRead(pin); }

#if defined(SMART_TIMER_HARDWARE_V2)
extern "C" esp_err_t gpio_set_level(gpio_num_t gpioNumber,
                                    std::uint32_t level) {
  sim::board().gpioSetLevel(static_cast<uint8_t>(gpioNumber), level);
  return ESP_OK;
}
#endif
