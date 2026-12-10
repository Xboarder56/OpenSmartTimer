#include <array>
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <iostream>
#include <utility>
#include <string>
#include <vector>

#include "DeadlineBackstop.h"
#include "Hardware.h"
#include "OtaImageValidation.h"
#include "TimerController.h"

namespace {
std::array<uint8_t, 17> pinModes{};
std::array<uint8_t, 17> pinValues{};
std::vector<std::pair<char, uint8_t>> gpioOperations;
// Simulates the emergency interrupt firing just before the next energizing
// lock write, after start() has already checked the input.
bool emergencyEdgeBeforeNextLockWrite = false;
}

void pinMode(uint8_t pin, uint8_t mode) {
  gpioOperations.emplace_back('M', pin);
  pinModes.at(pin) = mode;
}
void digitalWrite(uint8_t pin, uint8_t value) {
  if (emergencyEdgeBeforeNextLockWrite && pin == Hardware::kLockPinA &&
      value == (Hardware::kLockActiveHigh ? HIGH : LOW)) {
    emergencyEdgeBeforeNextLockWrite = false;
    Hardware::emergencyLatched = true;
  }
  gpioOperations.emplace_back('W', pin);
  pinValues.at(pin) = value;
}
int digitalRead(uint8_t pin) { return pinValues.at(pin); }

#if defined(SMART_TIMER_HARDWARE_V2)
extern "C" esp_err_t gpio_set_level(gpio_num_t gpioNumber,
                                      std::uint32_t level) {
  gpioOperations.emplace_back('L', static_cast<uint8_t>(gpioNumber));
  pinValues.at(static_cast<size_t>(gpioNumber)) =
      static_cast<uint8_t>(level);
  return ESP_OK;
}
#endif

int main() {
#if defined(SMART_TIMER_HARDWARE_V2)
  const uint8_t validOtaHeader[] = {
      0xE9, 0x06, 0x02, 0x2F, 0, 0, 0, 0, 0, 0, 0, 0, 0x05, 0x00};
  static_assert(OtaImageValidation::kRequiredHeaderLength == 14,
                "V2 OTA validation length changed");
  assert(OtaImageValidation::matchesTarget(validOtaHeader,
                                            sizeof(validOtaHeader)));
  for (const size_t index : {size_t{0}, size_t{2}, size_t{3}, size_t{12}}) {
    uint8_t invalid[sizeof(validOtaHeader)];
    std::copy(std::begin(validOtaHeader), std::end(validOtaHeader), invalid);
    invalid[index] ^= 0x01;
    assert(!OtaImageValidation::matchesTarget(invalid, sizeof(invalid)));
  }
#else
  const uint8_t validOtaHeader[] = {0xE9, 0x02, 0x03, 0x40};
  static_assert(OtaImageValidation::kRequiredHeaderLength == 4,
                "V1 OTA validation length changed");
  assert(OtaImageValidation::matchesTarget(validOtaHeader,
                                            sizeof(validOtaHeader)));
  for (const size_t index : {size_t{0}, size_t{2}, size_t{3}}) {
    uint8_t invalid[sizeof(validOtaHeader)];
    std::copy(std::begin(validOtaHeader), std::end(validOtaHeader), invalid);
    invalid[index] ^= 0x01;
    assert(!OtaImageValidation::matchesTarget(invalid, sizeof(invalid)));
  }
#endif
  assert(!OtaImageValidation::matchesTarget(validOtaHeader,
                                             sizeof(validOtaHeader) - 1));

  TimerController timer;
  timer.begin();
  assert(timer.isOpen());
  assert(timer.eventCount() == 1);
  assert(timer.eventRevision() == 1);
  assert(timer.eventAt(0).type == TimerEventType::Boot);
  assert(timer.eventAt(0).id == 1);
  assert(timer.eventAt(0).state == TimerState::Open);
  assert(!timer.eventAt(0).sealed);
  assert(!timer.eventAt(0).emergencyInputActive);
  assert(timer.eventAt(0).sessionSequence == 0);
  assert(timer.sessionSequence() == 0);
  assert(!timer.snapshot(0).emergencyInputActive);
  assert(pinModes[Hardware::kLockPinA] == OUTPUT);
  assert(pinValues[Hardware::kLockPinA] == LOW);
  assert(pinValues[Hardware::kLockPinB] == LOW);
#if defined(SMART_TIMER_HARDWARE_V2)
  assert(Hardware::failOpenInitializationSucceeded());
  const std::vector<std::pair<char, uint8_t>> expectedFailOpenPrefix = {
      {'L', Hardware::kLockPinA},
      {'L', Hardware::kLockIndicatorPin},
      {'L', Hardware::kStatusPin},
      {'M', Hardware::kLockPinA},
      {'M', Hardware::kLockIndicatorPin},
      {'M', Hardware::kStatusPin},
  };
  assert(gpioOperations.size() >= expectedFailOpenPrefix.size());
  assert(std::equal(expectedFailOpenPrefix.begin(),
                    expectedFailOpenPrefix.end(), gpioOperations.begin()));
  static_assert(Hardware::kLockPinA == 3, "V2 lock-output GPIO changed");
  static_assert(Hardware::kLockIndicatorPin == 6,
                "V2 amber-indicator GPIO changed");
  static_assert(Hardware::kStatusPin == 5, "V2 blue-indicator GPIO changed");
  static_assert(Hardware::kEmergencyPin == 0,
                "V2 emergency-input GPIO changed");
  static_assert(Hardware::kConfigPin == 4,
                "V2 Reset-button GPIO changed");
  static_assert(Hardware::kAuxiliaryInputPin == 1,
                "V2 auxiliary-input GPIO changed");
  assert(pinModes[Hardware::kLockIndicatorPin] == OUTPUT);
  assert(pinValues[Hardware::kLockIndicatorPin] == LOW);
  assert(pinModes[Hardware::kAuxiliaryInputPin] == INPUT);
#else
  static_assert(Hardware::kLockPinA == 4, "V1 lock GPIO A changed");
  static_assert(Hardware::kLockPinB == 13, "V1 lock GPIO B changed");
  static_assert(Hardware::kStatusPin == 12, "V1 blue-indicator GPIO changed");
  static_assert(Hardware::kEmergencyPin == 10,
                "V1 emergency-input GPIO changed");
  static_assert(Hardware::kConfigPin == 5,
                "V1 Reset-button GPIO changed");
#endif
  assert(pinValues[Hardware::kStatusPin] == LOW);
  assert(Hardware::statusLedOn(0, true, false, true));
  assert(Hardware::statusLedOn(500, true, false, true));
  assert(Hardware::statusLedOn(100, false, true, false));
  assert(Hardware::statusLedOn(100, true, false, false));
  assert(!Hardware::statusLedOn(750, true, false, false));
  assert(Hardware::statusLedOn(50, false, false, false));
  assert(!Hardware::statusLedOn(200, false, false, false));
  assert(Hardware::otaArmedLedOn(50));
  assert(!Hardware::otaArmedLedOn(150));
  assert(Hardware::otaArmedLedOn(300));
  assert(!Hardware::otaArmedLedOn(500));
  assert(Hardware::otaUnverifiedLedOn(50));
  assert(!Hardware::otaUnverifiedLedOn(150));
  assert(Hardware::otaUnverifiedLedOn(300));
  assert(Hardware::otaUnverifiedLedOn(550));
  assert(!Hardware::otaUnverifiedLedOn(700));
  assert(Hardware::otaInstallLedOn(0, false));
  assert(Hardware::otaInstallLedOn(1000, false));
  assert(Hardware::otaInstallLedOn(40, true));
  assert(!Hardware::otaInstallLedOn(120, true));
  assert(Hardware::factoryResetHoldLedOn(100, 1000));
  assert(!Hardware::factoryResetHoldLedOn(200, 1000));
  assert(Hardware::factoryResetHoldLedOn(50, 8000));
  assert(!Hardware::factoryResetHoldLedOn(180, 8000));

  // A held emergency circuit at boot must keep every output open and reject
  // an attempted start without requiring a new input edge.
  pinValues[Hardware::kEmergencyPin] = HIGH;
  TimerController heldAtBoot;
  heldAtBoot.begin();
  assert(heldAtBoot.emergencyInputActive());
  assert(heldAtBoot.eventCount() == 2);
  assert(heldAtBoot.eventAt(1).type ==
         TimerEventType::EmergencyInputActivated);
  assert(!heldAtBoot.start(1000, 0));
  assert(pinValues[Hardware::kLockPinA] == LOW);
  pinValues[Hardware::kEmergencyPin] = LOW;
  heldAtBoot.setEmergencyInputActive(false, 1);
  assert(heldAtBoot.eventAt(heldAtBoot.eventCount() - 1).type ==
         TimerEventType::EmergencyInputCleared);
  assert(heldAtBoot.start(1000, 1));
  heldAtBoot.setEmergencyInputActive(true, 2);
  assert(heldAtBoot.isOpen());
  assert(pinValues[Hardware::kLockPinA] == LOW);
  assert(heldAtBoot.snapshot(2).lastReleaseReason == ReleaseReason::Emergency);
  assert(heldAtBoot.eventAt(heldAtBoot.eventCount() - 2).type ==
         TimerEventType::EmergencyInputActivated);
  assert(heldAtBoot.eventAt(heldAtBoot.eventCount() - 1).type ==
         TimerEventType::EmergencyRelease);
  assert(!heldAtBoot.start(1000, 3));
  heldAtBoot.setEmergencyInputActive(false, 4);
  assert(heldAtBoot.eventAt(heldAtBoot.eventCount() - 1).type ==
         TimerEventType::EmergencyInputCleared);

  // A circuit asserted immediately before start must be observed from the raw
  // pin level even if the main-loop debouncer has not run yet.
  pinValues[Hardware::kEmergencyPin] = HIGH;
  assert(!timer.start(1000, 99));
  assert(timer.isOpen());
  pinValues[Hardware::kEmergencyPin] = LOW;

  assert(!timer.start(0, 100));
  assert(!timer.start(Hardware::kMaximumDurationMs + 1, 100));
  assert(timer.start(1000, 100));
  assert(timer.sessionSequence() == 1);
  const TimerEvent startedEvent = timer.eventAt(timer.eventCount() - 1);
  assert(startedEvent.type == TimerEventType::Started);
  assert(startedEvent.state == TimerState::Running);
  assert(startedEvent.sessionSequence == 1);
  assert(timer.eventRevision() > 1);
  assert(timer.snapshot(100).sessionDurationMs == 1000);
  assert(pinValues[Hardware::kLockPinA] == HIGH);
#if defined(SMART_TIMER_HARDWARE_V2)
  assert(pinValues[Hardware::kLockIndicatorPin] == HIGH);
#endif

  // A raw emergency assertion before the debounced release must refuse any
  // lengthening adjustment, while shortening toward release stays allowed.
  pinValues[Hardware::kEmergencyPin] = HIGH;
  const uint32_t revisionBeforeRefusedAdjust = timer.eventRevision();
  assert(!timer.adjust(500, 100));
  assert(timer.eventRevision() == revisionBeforeRefusedAdjust);
  assert(timer.snapshot(100).remainingMs == 1000);
  assert(timer.adjust(-100, 100));
  assert(timer.snapshot(100).remainingMs == 900);
  assert(timer.adjust(100, 100) == false);
  pinValues[Hardware::kEmergencyPin] = LOW;
  assert(timer.adjust(100, 100));
  assert(timer.snapshot(100).remainingMs == 1000);
  assert(timer.snapshot(100).sessionDurationMs == 1000);
  assert(pinValues[Hardware::kStatusPin] == LOW);
  assert(!timer.start(100, 100));  // An active session cannot be shortened.
  assert(timer.setRemaining(800, 100));  // Legacy absolute adjustment.
  assert(timer.snapshot(400).remainingMs == 500);
  timer.tick(899);
  assert(!timer.isOpen());
  timer.tick(900);
  assert(timer.isOpen());
  assert(pinValues[Hardware::kLockPinB] == LOW);

  assert(timer.start(1000, 0xFFFFFF00UL));
  assert(timer.sessionSequence() == 2);
  assert(timer.snapshot(0x000000F4UL).remainingMs == 500);  // millis() wrap.
  timer.tick(0x000002E8UL);
  assert(timer.isOpen());

  assert(timer.start(5000, 2000));
  assert(timer.sessionSequence() == 3);
  assert(timer.pause(3000));
  assert(!timer.setSealed(true, 3000));  // A paused sealed timer would never expire.
  assert(timer.snapshot(9000).remainingMs == 4000);
  assert(timer.resume(9000));
  assert(timer.adjust(1000, 10000));
  assert(timer.snapshot(10000).remainingMs == 4000);
  const uint32_t revisionBeforeNoop = timer.eventRevision();
  assert(timer.adjust(0, 10000));
  assert(timer.snapshot(10000).remainingMs == 4000);
  assert(timer.eventRevision() == revisionBeforeNoop);

  assert(timer.setSealed(true, 10000));
  const TimerEvent sealedEvent = timer.eventAt(timer.eventCount() - 1);
  assert(sealedEvent.type == TimerEventType::ControlsLocked);
  assert(sealedEvent.sealed);
  assert(sealedEvent.state == TimerState::Running);
  assert(!timer.setSealed(false, 10000));
  assert(!timer.setRemaining(1000, 10000));
  assert(!timer.stop(false, 10000));
  assert(!timer.pause(10000));
  assert(!timer.adjust(-1000, 10000));
  assert(timer.stop(true, 10100));  // Physical emergency release always wins.
  assert(timer.isOpen());
  assert(timer.snapshot(10100).lastReleaseReason == ReleaseReason::Emergency);
  assert(timer.eventAt(timer.eventCount() - 1).type ==
         TimerEventType::EmergencyRelease);
  const TimerEvent emergencyReleaseEvent =
      timer.eventAt(timer.eventCount() - 1);
  assert(emergencyReleaseEvent.state == TimerState::Open);
  assert(!emergencyReleaseEvent.sealed);
  assert(!emergencyReleaseEvent.emergencyInputActive);
  assert(!timer.setSealed(true, 10100));

  for (uint32_t index = 0; index < 12; ++index) {
    assert(timer.start(10, 11000 + index * 20));
    assert(timer.stop(false, 11001 + index * 20));
  }
  assert(timer.eventCount() == 16);  // The history remains strictly bounded.
  assert(timer.eventAt(timer.eventCount() - 1).type ==
         TimerEventType::OpenedByUser);
  assert(timer.eventAt(0).id + timer.eventCount() - 1 ==
         timer.eventAt(timer.eventCount() - 1).id);
  assert(timer.eventAt(timer.eventCount() - 1).id == timer.eventRevision());
  assert(timer.snapshot(12000).lastReleaseReason == ReleaseReason::User);

  // A momentary emergency contact caught only by the interrupt latch: the
  // pin is LOW again by the time loop() runs, yet nothing may start, resume
  // or extend while the edge is pending, and handling it releases the lock.
  assert(timer.start(60000, 13000));
  pinValues[Hardware::kEmergencyPin] = LOW;
  Hardware::emergencyLatched = true;
  assert(timer.emergencyInputActive());
  assert(!timer.adjust(1000, 13010));
  assert(timer.pause(13010));
  assert(!timer.resume(13020));
  const bool latchedEdge = Hardware::consumeEmergencyLatch();
  assert(latchedEdge && !Hardware::emergencyLatchPending());
  timer.setEmergencyInputActive(latchedEdge || Hardware::emergencyInputActive(), 13030);
  assert(timer.isOpen());
  assert(pinValues[Hardware::kLockPinA] == LOW);
  assert(timer.snapshot(13030).lastReleaseReason == ReleaseReason::Emergency);
  // The next loop pass sees the contact open and records the clear edge.
  timer.setEmergencyInputActive(Hardware::consumeEmergencyLatch() ||
                                    Hardware::emergencyInputActive(), 13040);
  assert(!timer.emergencyInputActive());
  assert(timer.eventAt(timer.eventCount() - 1).type ==
         TimerEventType::EmergencyInputCleared);
  Hardware::emergencyLatched = true;
  assert(!timer.start(1000, 13050));  // A pending edge also blocks a new start.
  assert(Hardware::consumeEmergencyLatch());
  assert(timer.start(1000, 13060));
  assert(timer.stop(false, 13070));

  // An emergency edge between start()'s check and its lock write: the write
  // undoes the interrupt's output-off, so start() must release before it
  // returns instead of leaving the lock energized until the next loop pass.
  emergencyEdgeBeforeNextLockWrite = true;
  assert(!timer.start(60000, 13080));
  assert(!emergencyEdgeBeforeNextLockWrite);
  assert(timer.isOpen() && pinValues[Hardware::kLockPinA] == LOW);
  assert(timer.snapshot(13080).lastReleaseReason == ReleaseReason::Emergency);
  assert(Hardware::consumeEmergencyLatch());
  assert(timer.start(1000, 13090));

  {
    // The owner's switches bind the controller itself, so the legacy /pause
    // and /setLockMode routes, which call it directly, honour them too.
    TimerController policy;
    policy.begin();
    policy.setControlPolicy(false, false);
    assert(policy.start(60000, 0));
    assert(!policy.pause(10));
    assert(!policy.setSealed(true, 20));
    TimerSnapshot unchanged = policy.snapshot(20);
    assert(unchanged.state == TimerState::Running && !unchanged.sealed);
    policy.setControlPolicy(true, true);
    assert(policy.pause(30));
    assert(policy.resume(40));
    assert(policy.setSealed(true, 50));
  }

  {
    // A share link's hold limit fails open by itself: paused or sealed, the
    // lock releases at the limit; the later of two limits wins; a new session
    // and every release clear it; an open timer ignores it.
    TimerController linked;
    linked.begin();
    assert(!linked.limitHoldUntil(5000, 1000));
    assert(!linked.snapshot(1000).holdLimited);
    assert(linked.start(60000, 1000));
    assert(linked.limitHoldUntil(11000, 1000));
    assert(linked.limitHoldUntil(6000, 1000));
    TimerSnapshot limited = linked.snapshot(1000);
    assert(limited.holdLimited && limited.holdLimitRemainingMs == 10000);
    assert(linked.pause(2000));
    linked.tick(10999);
    assert(!linked.isOpen());
    linked.tick(11000);
    assert(linked.isOpen() && pinValues[Hardware::kLockPinA] == LOW);
    assert(linked.snapshot(11000).lastReleaseReason == ReleaseReason::ShareLinkExpired);
    assert(!linked.snapshot(11000).holdLimited);
    assert(linked.eventAt(linked.eventCount() - 1).type == TimerEventType::ShareLinkExpired);
    assert(std::string(TimerController::releaseReasonName(ReleaseReason::ShareLinkExpired)) ==
           "share_link_expired");
    assert(linked.start(60000, 20000));
    assert(linked.limitHoldUntil(25000, 20000));
    assert(linked.setSealed(true, 21000));
    assert(!linked.stop(false, 22000));  // software release still refused
    linked.tick(25000);
    assert(linked.isOpen());
    assert(linked.start(60000, 30000));
    assert(!linked.snapshot(30000).holdLimited);  // a new session starts unlimited
    linked.tick(40000);
    assert(!linked.isOpen());
  }

  {
    // A deadline that has passed before the loop's tick() ran (a stall, or
    // V2's backstop grace) is an expiry: Adjust in either direction and
    // setRemaining with any value release the lock, as pause() does, and
    // never set a new deadline.
    const auto expectOverdueRelease = [](TimerController& overdue,
                                         uint32_t nowMs) {
      assert(overdue.isOpen() && pinValues[Hardware::kLockPinA] == LOW);
      assert(overdue.snapshot(nowMs).lastReleaseReason == ReleaseReason::Expired);
      assert(overdue.eventAt(overdue.eventCount() - 1).type == TimerEventType::Expired);
      overdue.tick(nowMs + 600000);
      assert(overdue.isOpen() && pinValues[Hardware::kLockPinA] == LOW);
    };
    TimerController overdue;
    overdue.begin();
    assert(overdue.start(1000, 2000));
    assert(pinValues[Hardware::kLockPinA] == HIGH);
    assert(!overdue.adjust(60000, 3000));
    expectOverdueRelease(overdue, 3000);

    assert(overdue.start(1000, 10000));
    assert(!overdue.adjust(-500, 11000));  // exactly at the deadline
    expectOverdueRelease(overdue, 11000);

    assert(overdue.start(1000, 20000));
    assert(!overdue.setRemaining(60000, 25000));
    expectOverdueRelease(overdue, 25000);

    assert(overdue.start(1000, 30000));
    assert(!overdue.setRemaining(0, 32000));  // even an invalid duration
    expectOverdueRelease(overdue, 32000);

    // Locking the controls of an expired session releases it instead.
    assert(overdue.start(1000, 35000));
    assert(!overdue.setSealed(true, 36100));
    expectOverdueRelease(overdue, 36100);

    // Controls locked or the emergency input asserted do not keep it engaged.
    assert(overdue.start(1000, 40000));
    assert(overdue.setSealed(true, 40100));
    assert(!overdue.adjust(60000, 42000));
    expectOverdueRelease(overdue, 42000);
    assert(overdue.start(1000, 43000));
    assert(overdue.setSealed(true, 43100));
    assert(overdue.stop(false, 44500));  // sealed, but already expired
    expectOverdueRelease(overdue, 44500);
    assert(overdue.start(1000, 45000));
    pinValues[Hardware::kEmergencyPin] = Hardware::kInputActiveHigh ? HIGH : LOW;
    assert(!overdue.adjust(-100, 46500));  // input raw, loop has not run
    expectOverdueRelease(overdue, 46500);
    pinValues[Hardware::kEmergencyPin] = Hardware::kInputActiveHigh ? LOW : HIGH;

    // Across the uint32 millis() wrap.
    assert(overdue.start(1000, 0xFFFFFF00u));
    assert(!overdue.adjust(60000, 0x00000400u));
    expectOverdueRelease(overdue, 0x00000400u);

    // Release and Start find it expired too: Release succeeds (it is open),
    // reason Expired; Start does not begin a new session in the same call.
    assert(overdue.start(1000, 60000));
    assert(overdue.stop(false, 61500));
    expectOverdueRelease(overdue, 61500);
    assert(overdue.start(1000, 62000));
    assert(!overdue.start(5000, 63500));
    expectOverdueRelease(overdue, 63500);

    // An expired share-link hold limit is settled the same way before any
    // command: a second link's command cannot replace it with a later one.
    assert(overdue.start(600000, 70000));
    assert(overdue.limitHoldUntil(75000, 70000));
    assert(!overdue.pause(75100));
    assert(overdue.isOpen() && pinValues[Hardware::kLockPinA] == LOW);
    assert(overdue.snapshot(75100).lastReleaseReason == ReleaseReason::ShareLinkExpired);
    assert(!overdue.limitHoldUntil(75100 + 3600000, 75100));  // open: no-op
    assert(!overdue.snapshot(75100).holdLimited);
    // An owner Extend (RelayRuntime) after link A's limit passed releases
    // instead of replacing that limit.
    assert(overdue.start(600000, 76000));
    assert(overdue.limitHoldUntil(77000, 76000));
    assert(!overdue.limitHoldUntil(77100 + 3600000, 77100));
    assert(overdue.isOpen() && pinValues[Hardware::kLockPinA] == LOW);
    assert(!overdue.snapshot(77100).holdLimited);
    assert(overdue.snapshot(77100).lastReleaseReason == ReleaseReason::ShareLinkExpired);
    overdue.tick(77100 + 600000);
    assert(overdue.isOpen());
    assert(overdue.start(600000, 80000));
    assert(overdue.limitHoldUntil(85000, 80000));
    assert(overdue.pause(81000));
    assert(!overdue.resume(85000));  // paused, at the limit
    assert(overdue.isOpen() &&
           overdue.snapshot(85000).lastReleaseReason == ReleaseReason::ShareLinkExpired);
    assert(overdue.start(600000, 90000));
    assert(overdue.limitHoldUntil(95000, 90000));
    for (const int phase : {0, 1, 2}) {
      const uint32_t at = 95000 + 10 * static_cast<uint32_t>(phase);
      if (phase == 0) assert(!overdue.adjust(60000, at));
      if (phase == 1) assert(!overdue.setSealed(true, at));
      if (phase == 2) assert(!overdue.setRemaining(60000, at));
      assert(overdue.isOpen() && pinValues[Hardware::kLockPinA] == LOW);
      assert(overdue.snapshot(at).lastReleaseReason == ReleaseReason::ShareLinkExpired);
      if (phase < 2) {
        assert(overdue.start(600000, at + 1));
        assert(overdue.limitHoldUntil(at + 10, at + 1));
      }
    }

    // One millisecond before the deadline the session is still running and
    // both commands apply; a paused session has no deadline to pass.
    assert(overdue.start(1000, 50000));
    assert(overdue.adjust(1000, 50999));
    assert(overdue.snapshot(50999).remainingMs == 1001);
    assert(overdue.setRemaining(1000, 51999));  // 1 ms left
    assert(overdue.pause(52998));
    assert(overdue.adjust(60000, 900000));
    assert(overdue.setRemaining(5000, 900000));
    assert(overdue.snapshot(900000).state == TimerState::Paused);
    assert(overdue.stop(false, 900000));
  }

#if defined(SMART_TIMER_HARDWARE_V2)
  {
    // The deadline backstop is armed for the next timed release, follows
    // every change to it, and is cancelled when nothing timed is pending.
    auto& backstop = DeadlineBackstop::host;
    TimerController guarded;
    guarded.begin();
    assert(!backstop.armed);
    assert(guarded.start(60000, 1000));
    assert(backstop.armed && backstop.releaseAtMs == 61000);
    assert(guarded.adjust(30000, 2000));
    assert(backstop.armed && backstop.releaseAtMs == 91000);
    assert(guarded.setRemaining(10000, 3000));
    assert(backstop.armed && backstop.releaseAtMs == 13000);
    assert(guarded.pause(4000));
    assert(!backstop.armed);  // a paused session has no deadline
    assert(guarded.limitHoldUntil(50000, 4000));
    assert(backstop.armed && backstop.releaseAtMs == 50000);  // but a hold limit
    assert(guarded.resume(5000));
    assert(backstop.armed && backstop.releaseAtMs == 14000);  // own deadline first
    assert(guarded.stop(false, 6000));
    assert(!backstop.armed);

    // A loop pass that comes after the backstop fired records the release
    // even though millis() has not yet reached the deadline, and no command
    // can act on the session first: it is already open.
    assert(guarded.start(60000, 10000));
    backstop.fired = true;
    assert(!guarded.adjust(60000, 70100));
    assert(guarded.isOpen() && !backstop.armed && !backstop.fired);
    assert(guarded.snapshot(70100).lastReleaseReason == ReleaseReason::Expired);
    assert(guarded.eventAt(guarded.eventCount() - 1).type == TimerEventType::Expired);

    assert(guarded.start(60000, 80000));
    backstop.fired = true;
    guarded.tick(80001);
    assert(guarded.isOpen());
    assert(guarded.snapshot(80001).lastReleaseReason == ReleaseReason::Expired);

    // When the share link's limit came first, that is the recorded reason.
    assert(guarded.start(60000, 90000));
    assert(guarded.limitHoldUntil(95000, 90000));
    assert(backstop.releaseAtMs == 95000);
    backstop.fired = true;
    assert(!guarded.pause(95100));
    assert(guarded.isOpen());
    assert(guarded.snapshot(95100).lastReleaseReason == ReleaseReason::ShareLinkExpired);

    // An owner Extend after the backstop fired records that release; arming
    // again would clear the fired flag and lose it.
    assert(guarded.start(60000, 96000));
    assert(guarded.limitHoldUntil(97000, 96000));
    backstop.fired = true;
    pinValues[Hardware::kLockPinA] = LOW;  // the esp_timer task's register write
    const uint8_t eventsBefore = guarded.eventCount();
    assert(!guarded.limitHoldUntil(97300 + 3600000, 97300));
    assert(guarded.isOpen() && !backstop.armed && !backstop.fired);
    assert(guarded.eventCount() == eventsBefore + 1);
    assert(guarded.eventAt(guarded.eventCount() - 1).type == TimerEventType::ShareLinkExpired);
    assert(guarded.snapshot(97300).lastReleaseReason == ReleaseReason::ShareLinkExpired);

    // A release that was due before a command is not that command's: it
    // records no app or share-link source; the command keeps its own.
    assert(guarded.start(1000, 98000));
    guarded.setShareLinkEventSource(true);
    guarded.setBluetoothEventAppId(7);
    assert(!guarded.adjust(60000, 99500));
    const TimerEvent expired = guarded.eventAt(guarded.eventCount() - 1);
    assert(expired.type == TimerEventType::Expired);
    assert(!expired.viaShareLink && expired.bluetoothAppId == 0);
    assert(guarded.start(1000, 99600));
    const TimerEvent started = guarded.eventAt(guarded.eventCount() - 1);
    assert(started.type == TimerEventType::Started);
    assert(started.viaShareLink && started.bluetoothAppId == 7);
    guarded.setShareLinkEventSource(false);
    guarded.setBluetoothEventAppId(0);
    assert(guarded.stop(false, 99700));

    // A sealed session still opens by the backstop; Unlock now stays refused.
    assert(guarded.start(60000, 100000));
    assert(guarded.setSealed(true, 100500));
    assert(backstop.armed && backstop.releaseAtMs == 160000);
    assert(!guarded.stop(false, 101000));
    backstop.fired = true;
    guarded.tick(160100);
    assert(guarded.isOpen() && pinValues[Hardware::kLockPinA] == LOW);
  }
#endif

  {
    // Every event type has its own wire name; only Boot is "boot".
    std::vector<std::string> names;
    for (uint8_t value = 0; value <= static_cast<uint8_t>(TimerEventType::MaxDurationChanged); ++value) {
      const std::string name = TimerController::eventName(static_cast<TimerEventType>(value));
      assert(value == 0 || name != "boot");
      assert(std::find(names.begin(), names.end(), name) == names.end());
      names.push_back(name);
    }
    assert(names[30] == "ota_without_press_changed");
    assert(names[31] == "max_duration_changed");
  }
  {
    // A client-reported name (X-OST-Client) is attached to the events its
    // request records, never to boot, expiry or emergency events, and the
    // scope guard clears it on every exit.
    TimerController named;
    named.begin();
    assert(named.eventClient(named.eventAt(0))[0] == '\0');
    {
      const TimerEventClientScope scope(named);
      named.setEventClient("EOM plugin");
      assert(named.start(1000, 1000));
      const TimerEvent started = named.eventAt(named.eventCount() - 1);
      assert(started.type == TimerEventType::Started && std::string(named.eventClient(started)) == "EOM plugin");
      // A deadline that passed before this request is not the client's doing.
      assert(!named.adjust(60000, 2500));
      const TimerEvent expired = named.eventAt(named.eventCount() - 1);
      assert(expired.type == TimerEventType::Expired && named.eventClient(expired)[0] == '\0');
      assert(named.start(60000, 3000));  // the request keeps its own name
      assert(std::string(named.eventClient(named.eventAt(named.eventCount() - 1))) == "EOM plugin");
      named.setEmergencyInputActive(true, 3100);  // releases inside the request
      const TimerEvent emergency = named.eventAt(named.eventCount() - 1);
      assert(emergency.type == TimerEventType::EmergencyRelease && named.eventClient(emergency)[0] == '\0');
      assert(named.eventAt(named.eventCount() - 2).type == TimerEventType::EmergencyInputActivated);
      assert(named.eventClient(named.eventAt(named.eventCount() - 2))[0] == '\0');
      named.setEmergencyInputActive(false, 3200);
      assert(named.eventClient(named.eventAt(named.eventCount() - 1))[0] == '\0');
      named.recordEvent(TimerEventType::OtaWithoutPressChanged, 3300, 1);
      assert(std::string(named.eventClient(named.eventAt(named.eventCount() - 1))) == "EOM plugin");
    }
    // The scope ended: later events carry no name.
    assert(named.start(60000, 4000));
    assert(named.eventClient(named.eventAt(named.eventCount() - 1))[0] == '\0');
    assert(named.stop(false, 4100));
    {
      const TimerEventClientScope scope(named);
      // Longer names are cut to the stored 16 characters.
      named.setEventClient("0123456789abcdefXYZ");
      named.recordEvent(TimerEventType::MaxDurationChanged, 4200, 3600000);
      assert(std::string(named.eventClient(named.eventAt(named.eventCount() - 1))) == "0123456789abcdef");
      named.setEventClient("");  // cleared mid-request
      named.recordEvent(TimerEventType::MaxDurationChanged, 4300, 7200000);
      assert(named.eventClient(named.eventAt(named.eventCount() - 1))[0] == '\0');
      named.setEventClient("app");
    }
    named.recordEvent(TimerEventType::RestartRequested, 4400);
    assert(named.eventClient(named.eventAt(named.eventCount() - 1))[0] == '\0');
    // A guard clears a name left behind by an earlier setter, too.
    named.setEventClient("stale");
    { const TimerEventClientScope scope(named); named.recordEvent(TimerEventType::DeviceRenamed, 4500); }
    assert(named.eventClient(named.eventAt(named.eventCount() - 1))[0] == '\0');
    {
      // Names live in a four-slot table; each event holds an index. A fifth
      // name reuses the slot whose latest event is oldest, and the older
      // events that pointed at it lose their name rather than show another.
      TimerController table;
      table.begin();
      const char* names[] = {"alpha", "bravo", "charlie", "delta"};
      for (uint8_t i = 0; i < 4; ++i) {
        const TimerEventClientScope scope(table);
        table.setEventClient(names[i]);
        table.recordEvent(TimerEventType::DeviceRenamed, 5000 + i);
      }
      {
        const TimerEventClientScope scope(table);
        table.setEventClient("bravo");  // an existing name keeps its slot
        table.recordEvent(TimerEventType::DeviceRenamed, 5010);
      }
      const uint8_t base = table.eventCount() - 5;
      assert(std::string(table.eventClient(table.eventAt(base))) == "alpha");
      assert(table.eventAt(base + 1).clientIndex == table.eventAt(base + 4).clientIndex);
      {
        const TimerEventClientScope scope(table);
        table.setEventClient("echo");  // reuses alpha's slot (oldest use)
        table.recordEvent(TimerEventType::DeviceRenamed, 5020);
      }
      assert(table.eventAt(base).clientIndex == kNoEventClient);
      assert(table.eventClient(table.eventAt(base))[0] == '\0');
      assert(std::string(table.eventClient(table.eventAt(base + 1))) == "bravo");
      assert(std::string(table.eventClient(table.eventAt(base + 2))) == "charlie");
      assert(std::string(table.eventClient(table.eventAt(base + 3))) == "delta");
      assert(std::string(table.eventClient(table.eventAt(base + 4))) == "bravo");
      assert(std::string(table.eventClient(table.eventAt(base + 5))) == "echo");
      // No event ever names a client other than the one that made it, and
      // the four most recent named events always keep their names.
      for (uint8_t round = 0; round < 40; ++round) {
        const TimerEventClientScope scope(table);
        const char name[4] = {'n', static_cast<char>('a' + round % 7), static_cast<char>('a' + round % 5), 0};
        table.setEventClient(round % 3 == 0 ? nullptr : name);
        table.recordEvent(TimerEventType::DeviceRenamed, 6000 + round, round);
      }
      uint8_t kept = 0;
      for (int i = table.eventCount() - 1; i >= 0; --i) {
        const TimerEvent event = table.eventAt(static_cast<uint8_t>(i));
        const char* shown = table.eventClient(event);
        const uint8_t round = static_cast<uint8_t>(event.valueMs);
        if (round % 3 == 0) {
          assert(shown[0] == '\0');
          continue;
        }
        if (kept < 4) {
          assert(shown[0] != '\0');
          ++kept;
        }
        if (shown[0] != '\0') {
          const char expected[4] = {'n', static_cast<char>('a' + round % 7), static_cast<char>('a' + round % 5), 0};
          assert(std::string(shown) == expected);
        }
      }
      assert(kept == 4);
    }
  }

  {
    // Owner maximum timer length at the controller: start and setRemaining
    // stop at it, lengthening adjustments stop at it, shortening never does,
    // and a lower setting leaves a running session's time alone.
    TimerController limited;
    limited.begin();
    assert(limited.maximumDurationMs() == Hardware::kMaximumDurationMs);
    limited.setMaximumDurationMs(120000);
    assert(!limited.start(120001, 1000) && limited.isOpen());
    assert(!limited.setRemaining(120001, 1000) && limited.isOpen());
    assert(limited.start(120000, 1000));
    assert(!limited.adjust(1, 1000));
    assert(limited.snapshot(1000).remainingMs == 120000);
    assert(limited.adjust(-60000, 1000) && limited.snapshot(1000).remainingMs == 60000);
    assert(!limited.setRemaining(120001, 1000));
    assert(limited.setRemaining(120000, 1000));
    assert(limited.stop(false, 2000));
    // Raised again: a session of the old limit runs on; nothing is shortened.
    limited.setMaximumDurationMs(Hardware::kMaximumDurationMs);
    assert(limited.start(3600000, 3000));
    limited.setMaximumDurationMs(60000);  // the route refuses this while running
    assert(limited.snapshot(3000).remainingMs == 3600000);
    assert(!limited.adjust(1000, 3000));
    assert(limited.adjust(-1000, 3000));
    limited.tick(3000 + 3600000);
    assert(limited.isOpen());
  }

  std::cout << "timer safety tests passed\n";
  return 0;
}
