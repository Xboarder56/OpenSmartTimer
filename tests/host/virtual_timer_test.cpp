// Virtual timer: the real timer rules on a simulated board.
//
// Scenarios are modelled on the output, timer and emergency items of the
// post-install checks in docs/INSTALLATION.md (recorded as physical_safety in
// qualification records), asserted on the recorded lock-output levels (what
// the solenoid or magnet driver sees), not only on controller state. A seeded soak then runs random commands,
// emergency presses, loop stalls and resets over simulated weeks against an
// independent model of when the lock may be engaged.
//
// Scope: see tests/README.md. This proves the shared controller, command
// authority and (V2) Bluetooth and relay command paths under simulated time,
// GPIO and resets. It does not run the shipped image, the SDK, Wi-Fi or the
// Bluetooth stack, and it does not replace the physical bench checks.

#include <algorithm>
#include <cctype>
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>

#include "DeadlineBackstop.h"
#include "Hardware.h"
#include "TimerCommandAuthority.h"
#include "TimerController.h"
#include "VirtualTimer.h"

#if defined(SMART_TIMER_HARDWARE_V2)
#define VARIANT "V2"
using opensmarttimer::relay::MutationRequest;
using opensmarttimer::relay::ResultCode;
using opensmarttimer::relay::TimerOp;
#else
#define VARIANT "V1"
#endif

namespace {

using sim::ResetKind;
using sim::VirtualTimer;

constexpr uint32_t kSecond = 1000;
constexpr uint32_t kMinute = 60 * kSecond;
constexpr uint32_t kHour = 60 * kMinute;
constexpr uint32_t kMax = Hardware::kMaximumDurationMs;
constexpr uint32_t kGrace = DeadlineBackstop::kGraceMs;

// ---------------------------------------------------------------------------
// Failure reporting: always on (not assert), with enough context to replay.

struct Context {
  std::string scenario;
  uint64_t seed = 0;
  uint64_t step = 0;
  bool soak = false;
  VirtualTimer* timer = nullptr;
};
Context context;

[[noreturn]] void fail(const char* file, int line, const char* expression,
                       const std::string& detail) {
  std::fprintf(stderr, "\nvirtual timer %s FAILED: %s\n  at %s:%d\n",
               VARIANT, expression, file, line);
  if (!detail.empty()) std::fprintf(stderr, "  %s\n", detail.c_str());
  std::fprintf(stderr, "  scenario: %s\n", context.scenario.c_str());
  if (context.soak) {
    std::fprintf(stderr,
                 "  soak seed: %llu, step %llu (replay: OST_SIM_SEED=%llu)\n",
                 static_cast<unsigned long long>(context.seed),
                 static_cast<unsigned long long>(context.step),
                 static_cast<unsigned long long>(context.seed));
  }
  if (VirtualTimer* timer = context.timer) {
    auto& board = timer->board();
    std::fprintf(stderr,
                 "  simulated time %llu ms, millis() %lu, boot %lu, "
                 "lock %s, emergency %s\n",
                 static_cast<unsigned long long>(board.now()),
                 static_cast<unsigned long>(board.millis()),
                 static_cast<unsigned long>(timer->bootCount()),
                 board.lockEngaged() ? "engaged" : "released",
                 timer->emergencyPressed() ? "pressed" : "clear");
    const auto& trace = board.lockTrace();
    const size_t from = trace.size() > 6 ? trace.size() - 6 : 0;
    for (size_t i = from; i < trace.size(); ++i) {
      std::fprintf(stderr, "  lock %s at %llu ms\n",
                   trace[i].engaged ? "engaged" : "released",
                   static_cast<unsigned long long>(trace[i].atMs));
    }
    const TimerController& controller = timer->timer();
    for (uint8_t i = 0; i < controller.eventCount(); ++i) {
      const TimerEvent event = controller.eventAt(i);
      std::fprintf(stderr, "  event %s at millis %lu value %ld\n",
                   TimerController::eventName(event.type),
                   static_cast<unsigned long>(event.atMs),
                   static_cast<long>(event.valueMs));
    }
  }
  std::exit(1);
}

#define CHECK(condition)                                    \
  do {                                                      \
    if (!(condition)) fail(__FILE__, __LINE__, #condition, ""); \
  } while (0)
#define CHECK_MSG(condition, detail)                                \
  do {                                                              \
    if (!(condition)) fail(__FILE__, __LINE__, #condition, detail); \
  } while (0)

std::string format(const char* pattern, unsigned long long a,
                   unsigned long long b = 0, unsigned long long c = 0) {
  char text[200];
  std::snprintf(text, sizeof(text), pattern, a, b, c);
  return text;
}

// ---------------------------------------------------------------------------
// Helpers.

TimerCommand start(int32_t durationMs, int32_t maximumMs = 0,
                   uint32_t randomValue = 0) {
  TimerCommand command;
  command.op = TimerCommandOp::Start;
  command.valueA = durationMs;
  command.valueB = maximumMs;
  command.randomValue = randomValue;
  return command;
}

TimerCommand simple(TimerCommandOp op) {
  TimerCommand command;
  command.op = op;
  return command;
}

TimerCommand adjust(int32_t deltaMs) {
  TimerCommand command;
  command.op = TimerCommandOp::Adjust;
  command.valueA = deltaMs;
  return command;
}

void expect(const TimerCommandOutcome& outcome, TimerCommandResult result,
            bool changed) {
  CHECK_MSG(outcome.result == result && outcome.changed == changed,
            std::string("got ") + TimerCommandAuthority::resultName(outcome.result) +
                (outcome.changed ? " (changed)" : " (unchanged)") + ", wanted " +
                TimerCommandAuthority::resultName(result));
}

void begin(VirtualTimer& timer, const std::string& name) {
  context = Context{};
  context.scenario = name;
  context.timer = &timer;
}

bool engaged(VirtualTimer& timer) {
  auto& board = timer.board();
  CHECK_MSG(board.lockEngaged() == board.secondaryEngaged(),
            "lock pin A and pin B / indicator disagree");
  return board.lockEngaged();
}

// The latest lock-output transition, which must exist.
sim::LockEdge lastEdge(VirtualTimer& timer) {
  const auto& trace = timer.board().lockTrace();
  CHECK(!trace.empty());
  return trace.back();
}

// Lock-output transitions to the engaged level at or after fromMs.
size_t engagementsSince(VirtualTimer& timer, uint64_t fromMs) {
  size_t count = 0;
  for (const auto& edge : timer.board().lockTrace()) {
    if (edge.engaged && edge.atMs >= fromMs) ++count;
  }
  return count;
}

TimerSnapshot snap(VirtualTimer& timer) {
  return timer.timer().snapshot(timer.board().millis());
}

// Starts a session through the shared authority and checks the output.
void startSession(VirtualTimer& timer, uint32_t durationMs) {
  expect(timer.command(start(static_cast<int32_t>(durationMs))),
         TimerCommandResult::Applied, true);
  CHECK(engaged(timer));
  CHECK(lastEdge(timer).engaged && lastEdge(timer).atMs == timer.board().now());
}

#if defined(SMART_TIMER_HARDWARE_V2)
MutationRequest relayRequest(VirtualTimer& timer, TimerOp op, int64_t valueA = 0,
                             const char* bootText = nullptr) {
  static char session[TimerCommandAuthority::kSessionTextSize];
  timer.authority().sessionText(session, sizeof(session));
  MutationRequest request{op, nullptr,
                          bootText ? bootText : timer.relayBootText(), session,
                          valueA, 0};
  return request;
}

// A relay request carried by a share link that stays valid for lifetimeMs.
MutationRequest linkRequest(VirtualTimer& timer, TimerOp op, int64_t valueA,
                            uint32_t lifetimeMs) {
  MutationRequest request = relayRequest(timer, op, valueA);
  const uint32_t now = timer.board().millis();
  request.authorized_at_ms = now;
  request.command_expires_ms = now + 30 * kSecond;
  request.token_expires_ms = now + lifetimeMs;
  return request;
}

void expectRelay(const opensmarttimer::relay::MutationOutcome& outcome,
                 ResultCode code, bool changed) {
  CHECK_MSG(outcome.code == code && outcome.changed == changed,
            format("relay result %llu changed %llu, wanted %llu",
                   static_cast<unsigned>(outcome.code), outcome.changed,
                   static_cast<unsigned>(code)));
}

void expectBle(const BleControlExecution& execution, BleControlResultCode code,
               bool changed) {
  CHECK_MSG(execution.code == code && execution.changed == changed,
            std::string("BLE result ") + BleControlProtocol::resultName(execution.code) +
                ", wanted " + BleControlProtocol::resultName(code));
}
#endif

// Every remote path refuses to start while the emergency input holds.
void expectStartRefusedEverywhere(VirtualTimer& timer) {
  const uint64_t from = timer.board().now();
  expect(timer.command(start(10 * kMinute)),
         TimerCommandResult::EmergencyInputActive, false);
#if defined(SMART_TIMER_HARDWARE_V2)
  expectBle(timer.ble(BleControlOpcode::Start, timer.bootId(), 0, 10 * kMinute),
            BleControlResultCode::EmergencyInputActive, false);
  expectRelay(timer.relay(relayRequest(timer, TimerOp::Start, 10 * kMinute)),
              ResultCode::EmergencyInputActive, false);
#endif
  CHECK(!timer.timer().start(10 * kMinute, timer.board().millis()));
  CHECK(!engaged(timer));
  CHECK(engagementsSince(timer, from) == 0);
  CHECK(timer.timer().isOpen());
}

// ---------------------------------------------------------------------------
// 1. Start engages the output; expiry releases it on time and it stays off.

void scenarioExpiry() {
  for (const uint64_t period : {1u, 10u, 37u, 250u, 1000u}) {
    VirtualTimer timer;
    begin(timer, "expiry releases on time, loop period " + std::to_string(period) + " ms");
    timer.boot();
    CHECK(!engaged(timer));
    timer.run(1500, period);
    const uint64_t startedAt = timer.board().now();
    startSession(timer, 10 * kMinute);
    const uint64_t deadline = startedAt + 10 * kMinute;

    timer.runUntil(deadline - 1, period);
    CHECK(engaged(timer));
    CHECK(snap(timer).state == TimerState::Running);

    timer.runUntil(deadline + 5 * kSecond, period);
    CHECK(!engaged(timer));
    const sim::LockEdge release = lastEdge(timer);
    CHECK(!release.engaged);
    // Never early; late by less than one loop period (and, on V2, no later
    // than the deadline backstop).
    uint64_t latest = deadline + period - 1;
    if (VirtualTimer::kHasBackstop) latest = std::min<uint64_t>(latest, deadline + kGrace);
    CHECK_MSG(release.atMs >= deadline && release.atMs <= latest,
              format("released at %llu, deadline %llu, latest %llu",
                     release.atMs, deadline, latest));
    const TimerSnapshot after = snap(timer);
    CHECK(after.state == TimerState::Open);
    CHECK(after.lastReleaseReason == ReleaseReason::Expired);

    timer.runUntil(timer.board().now() + 2 * kHour, period, timer.board().now() + 2 * kHour);
    CHECK(!engaged(timer));
    CHECK(engagementsSince(timer, startedAt + 1) == 0);
    CHECK(timer.board().lockTrace().size() == 2);
  }
}

// ---------------------------------------------------------------------------
// 2. Emergency input.

void scenarioEmergencyDuringSession() {
  VirtualTimer timer;
  begin(timer, "emergency press releases a running session immediately");
  timer.boot();
  timer.run(kSecond);
  startSession(timer, kHour);
  timer.run(5 * kSecond);

  const uint64_t pressedAt = timer.board().now();
  timer.setEmergency(true);
  // The interrupt drives the output off before any loop pass.
  CHECK(!engaged(timer));
  CHECK(lastEdge(timer).atMs == pressedAt);
  timer.run(10);
  CHECK(snap(timer).state == TimerState::Open);
  CHECK(snap(timer).lastReleaseReason == ReleaseReason::Emergency);

  context.scenario = "start refused while the emergency input is held";
  timer.run(10 * kMinute);
  expectStartRefusedEverywhere(timer);

  context.scenario = "releasing the emergency input does not re-lock";
  timer.setEmergency(false);
  const uint64_t clearedAt = timer.board().now();
  timer.run(20);  // inside the 35 ms release debounce: still refused
  expect(timer.command(start(kMinute)), TimerCommandResult::EmergencyInputActive, false);
  timer.run(kHour);
  CHECK(!engaged(timer));
  CHECK(engagementsSince(timer, pressedAt) == 0);
  CHECK(!snap(timer).emergencyInputActive);
  CHECK(clearedAt > pressedAt);
  // A new start is accepted only once the input is stable again.
  startSession(timer, kMinute);
}

void scenarioEmergencyWithControlsLocked() {
  VirtualTimer timer;
  begin(timer, "emergency releases a session with controls locked");
  timer.boot();
  timer.run(kSecond);
  startSession(timer, 2 * kHour);
  expect(timer.command(simple(TimerCommandOp::LockControls)),
         TimerCommandResult::Applied, true);
  CHECK(snap(timer).sealed);

  // No remote path can release, pause or shorten a locked session.
  expect(timer.command(simple(TimerCommandOp::Release)),
         TimerCommandResult::ControlsLocked, false);
  expect(timer.command(simple(TimerCommandOp::Pause)),
         TimerCommandResult::ControlsLocked, false);
  expect(timer.command(adjust(-kMinute)), TimerCommandResult::ControlsLocked, false);
  CHECK(!timer.timer().stop(false, timer.board().millis()));
#if defined(SMART_TIMER_HARDWARE_V2)
  const uint32_t session = timer.timer().sessionSequence();
  expectBle(timer.ble(BleControlOpcode::Release, timer.bootId(), session),
            BleControlResultCode::ControlsLocked, false);
  expectBle(timer.ble(BleControlOpcode::Adjust, timer.bootId(), session, -kMinute),
            BleControlResultCode::ControlsLocked, false);
  expectRelay(timer.relay(relayRequest(timer, TimerOp::Release)),
              ResultCode::ControlsLocked, false);
  expectRelay(timer.relay(relayRequest(timer, TimerOp::Pause)),
              ResultCode::ControlsLocked, false);
#endif
  timer.run(10 * kMinute);
  CHECK(engaged(timer));

  const uint64_t pressedAt = timer.board().now();
  timer.setEmergency(true);
  CHECK(!engaged(timer));
  CHECK(lastEdge(timer).atMs == pressedAt);
  timer.run(10);
  const TimerSnapshot after = snap(timer);
  CHECK(after.state == TimerState::Open && !after.sealed);
  CHECK(after.lastReleaseReason == ReleaseReason::Emergency);
  timer.setEmergency(false);
  timer.run(kHour);
  CHECK(engagementsSince(timer, pressedAt) == 0);
}

void scenarioEmergencyWhilePaused() {
  VirtualTimer timer;
  begin(timer, "emergency releases a paused session");
  timer.boot();
  timer.run(kSecond);
  startSession(timer, kHour);
  timer.run(kMinute);
  expect(timer.command(simple(TimerCommandOp::Pause)), TimerCommandResult::Applied, true);
  timer.run(3 * kHour);  // a paused session holds the lock until resumed
  CHECK(engaged(timer));
  const uint64_t pressedAt = timer.board().now();
  timer.setEmergency(true);
  CHECK(!engaged(timer));
  // Before the loop records the release, resume and lengthening are refused
  // and shortening is allowed; none of them re-energizes the output.
  expect(timer.command(simple(TimerCommandOp::Resume)),
         TimerCommandResult::EmergencyInputActive, false);
  expect(timer.command(adjust(kMinute)), TimerCommandResult::EmergencyInputActive, false);
  expect(timer.command(adjust(-kMinute)), TimerCommandResult::Applied, true);
  CHECK(!engaged(timer));
  timer.run(10);
  CHECK(snap(timer).state == TimerState::Open);
  CHECK(snap(timer).lastReleaseReason == ReleaseReason::Emergency);
  timer.setEmergency(false);
  timer.run(kMinute);
  CHECK(engagementsSince(timer, pressedAt) == 0);
}

void scenarioEmergencyBeforeLoopPass() {
  VirtualTimer timer;
  begin(timer, "start refused between an emergency edge and the next loop pass");
  timer.boot();
  timer.run(kSecond);
  timer.setEmergency(true);
  // No loop pass yet: the raw input and the latched edge must still refuse.
  expectStartRefusedEverywhere(timer);
  timer.setEmergency(false);
  // The latched edge alone (input already open again) still refuses.
  CHECK(Hardware::emergencyLatchPending());
  expect(timer.command(start(kMinute)), TimerCommandResult::EmergencyInputActive, false);
  timer.run(100);
  CHECK(!snap(timer).emergencyInputActive);
  startSession(timer, kMinute);
}

void scenarioEmergencyRacesTheLockWrite() {
  VirtualTimer timer;
  begin(timer, "emergency edge between the start check and the lock write");
  timer.boot();
  timer.run(kSecond);
  // The interrupt drives the output off, then start()'s writeLock(true)
  // turns it back on; the re-check after the write must release at once.
  for (int path = 0; path < 2; ++path) {
    context.scenario = path == 0 ? "emergency races the lock write: authority start"
                                 : "emergency races the lock write: legacy close";
    timer.pressEmergencyBeforeNextEngage();
    if (path == 0) {
      CHECK(timer.command(start(kMinute)).result != TimerCommandResult::Applied);
    } else {
      CHECK(!timer.legacy([](TimerController& c, uint32_t now) {
        return c.setRemaining(kMinute, now);
      }));
    }
    CHECK(timer.emergencyPressed());
    CHECK(!engaged(timer) && lastEdge(timer).atMs == timer.board().now());
    CHECK(timer.timer().isOpen() && snap(timer).lastReleaseReason == ReleaseReason::Emergency);
    timer.run(kMinute);
    CHECK(!engaged(timer));
    timer.setEmergency(false);
    timer.run(kSecond);
  }
}

void scenarioMomentaryPressDuringStall() {
  VirtualTimer timer;
  begin(timer, "momentary press during a loop stall still releases");
  timer.boot();
  timer.run(kSecond);
  startSession(timer, kHour);
  timer.run(kMinute);
  timer.stall(100);
  const uint64_t pressedAt = timer.board().now();
  timer.setEmergency(true);
  timer.stall(5);
  timer.setEmergency(false);  // opened again before the loop ever saw it
  timer.stall(400);
  CHECK(!engaged(timer));
  CHECK(lastEdge(timer).atMs == pressedAt);
  CHECK(snap(timer).state == TimerState::Running);  // loop has not run yet
  timer.run(10);
  CHECK(snap(timer).state == TimerState::Open);
  CHECK(snap(timer).lastReleaseReason == ReleaseReason::Emergency);
  timer.run(kHour);
  CHECK(engagementsSince(timer, pressedAt) == 0);
  startSession(timer, kMinute);
}

// ---------------------------------------------------------------------------
// 3. Restart or power loss with the emergency input held.

void checkBootsHeld(VirtualTimer& timer, uint64_t resetAt) {
  CHECK(!engaged(timer));
  CHECK(engagementsSince(timer, resetAt) == 0);
  CHECK(timer.board().activeOutputEnables() == 0);
  const TimerSnapshot boot = snap(timer);
  CHECK(boot.state == TimerState::Open && boot.emergencyInputActive);
  CHECK(boot.lastReleaseReason == ReleaseReason::Boot);
  bool recorded = false;
  for (uint8_t i = 0; i < timer.timer().eventCount(); ++i) {
    recorded |= timer.timer().eventAt(i).type == TimerEventType::EmergencyInputActivated;
  }
  CHECK(recorded);
  expectStartRefusedEverywhere(timer);
  timer.run(10 * kMinute);
  expectStartRefusedEverywhere(timer);
  timer.setEmergency(false);
  timer.run(20);
  expect(timer.command(start(kMinute)), TimerCommandResult::EmergencyInputActive, false);
  timer.run(50);
  CHECK(engagementsSince(timer, resetAt) == 0);
  startSession(timer, kMinute);
}

void scenarioBootWithEmergencyHeld() {
  {
    VirtualTimer timer;
    begin(timer, "power returns with the emergency input held");
    timer.boot();
    timer.run(kSecond);
    startSession(timer, kHour);
    timer.run(kMinute);
    const uint64_t offAt = timer.board().now();
    timer.board().powerOff();
    CHECK(!engaged(timer));
    timer.setEmergency(true);  // pressed while unpowered: no interrupt
    timer.board().setNow(offAt + 3 * kSecond);
    timer.board().powerOn();
    timer.boot();
    checkBootsHeld(timer, offAt);
  }
  {
    VirtualTimer timer;
    begin(timer, "restart with the emergency input held");
    timer.boot();
    timer.run(kSecond);
    startSession(timer, kHour);
    timer.setEmergency(true);
    timer.run(kSecond);
    const uint64_t resetAt = timer.board().now();
    timer.reset(ResetKind::Warm);
    checkBootsHeld(timer, resetAt);
  }
}

// ---------------------------------------------------------------------------
// 4. Reboot mid-session. The session lives only in RAM; TimerController
// keeps no persistent state and begin() drives the outputs off before
// anything else (Hardware::beginFailOpen). The guarantee is fail-open: a
// reset ends the session and the timer boots released.

void scenarioRebootMidSession(ResetKind kind, const char* name) {
  VirtualTimer timer;
  begin(timer, name);
  timer.boot();
  timer.run(kSecond);
  timer.setOwnerSettings({false, true});  // owner switched Pause off
  startSession(timer, 6 * kHour);
  expect(timer.command(simple(TimerCommandOp::LockControls)),
         TimerCommandResult::Applied, true);
  timer.run(kHour);
  CHECK(engaged(timer));
  const uint32_t oldBoot = timer.bootId();
  const uint32_t oldSession = timer.timer().sessionSequence();
  const uint64_t resetAt = timer.board().now();

  if (kind == ResetKind::Watchdog) {
#if defined(SMART_TIMER_HARDWARE_V2)
    timer.stall(25 * kSecond);  // loop hangs; the 20 s watchdog resets
    CHECK(timer.bootCount() == 2);
    CHECK(lastEdge(timer).atMs == resetAt + VirtualTimer::kLoopWatchdogMs);
#endif
  } else if (kind == ResetKind::Warm) {
    timer.board().warmReset();
    // Worst case: the output latch still holds the active level.
    CHECK(timer.board().latch(Hardware::kLockPinA) == HIGH);
    timer.boot();
  } else {
    timer.reset(ResetKind::PowerLoss, 5 * kSecond);
  }

  CHECK(!engaged(timer));
  CHECK(timer.board().activeOutputEnables() == 0);
  CHECK(timer.bootId() != oldBoot);
  const TimerSnapshot boot = snap(timer);
  CHECK(boot.state == TimerState::Open && !boot.sealed);
  CHECK(boot.lastReleaseReason == ReleaseReason::Boot);
  CHECK(timer.timer().sessionSequence() == 0);
#if defined(SMART_TIMER_HARDWARE_V2)
  CHECK(Hardware::failOpenInitializationSucceeded());
#endif
  timer.run(12 * kHour);
  CHECK(engagementsSince(timer, resetAt) == 0);

  // Commands addressed to the previous boot are refused on every path.
  TimerCommand stale = start(kMinute);
  stale.boot = TimerPrecondition::of(oldBoot);
  expect(timer.command(stale), TimerCommandResult::StaleBoot, false);
  TimerCommand staleRelease = simple(TimerCommandOp::Release);
  staleRelease.boot = TimerPrecondition::of(oldBoot);
  expect(timer.command(staleRelease), TimerCommandResult::StaleBoot, false);
#if defined(SMART_TIMER_HARDWARE_V2)
  expectBle(timer.ble(BleControlOpcode::Start, oldBoot, 0, kMinute),
            BleControlResultCode::StaleBoot, false);
  expectBle(timer.ble(BleControlOpcode::Adjust, oldBoot, oldSession, kMinute),
            BleControlResultCode::StaleBoot, false);
  char oldText[12];
  std::snprintf(oldText, sizeof(oldText), "%lx", static_cast<unsigned long>(oldBoot));
  expectRelay(timer.relay(relayRequest(timer, TimerOp::Start, kMinute, oldText)),
              ResultCode::StaleBoot, false);
#else
  (void)oldSession;
#endif
  CHECK(engagementsSince(timer, resetAt) == 0);

  // The owner's saved switch survives the reset.
  CHECK(!snap(timer).pauseAllowed && snap(timer).sealAllowed);
  startSession(timer, kHour);
  expect(timer.command(simple(TimerCommandOp::Pause)),
         TimerCommandResult::ControlDisabled, false);
}

// ---------------------------------------------------------------------------
// 5. Duration limits, and remote paths cannot override the rules.

void scenarioDurationLimits() {
  VirtualTimer timer;
  begin(timer, "duration limits");
  timer.boot();
  timer.run(kSecond);
  const uint64_t from = timer.board().now();
  for (const int32_t bad : {0, -1, -60000, static_cast<int32_t>(kMax + 1), INT32_MAX,
                            INT32_MIN}) {
    expect(timer.command(start(bad)), TimerCommandResult::InvalidDuration, false);
  }
  expect(timer.command(start(2 * kMinute, kMinute)),
         TimerCommandResult::InvalidDuration, false);  // range max below min
  expect(timer.command(start(kMinute, static_cast<int32_t>(kMax + 1))),
         TimerCommandResult::InvalidDuration, false);
  CHECK(!timer.timer().start(0, timer.board().millis()));
  CHECK(!timer.timer().start(kMax + 1, timer.board().millis()));
  CHECK(!timer.timer().start(UINT32_MAX, timer.board().millis()));
  CHECK(engagementsSince(timer, from) == 0);

  // Exactly 24 hours is allowed and cannot be lengthened.
  startSession(timer, kMax);
  expect(timer.command(adjust(1)), TimerCommandResult::MaximumDurationReached, false);
  CHECK(!timer.timer().adjust(1, timer.board().millis()));
  CHECK(snap(timer).remainingMs == kMax);
  expect(timer.command(simple(TimerCommandOp::Release)), TimerCommandResult::Applied, true);
  CHECK(!engaged(timer));

  // Lengthening up to 24 hours remaining is allowed, past it is not.
  startSession(timer, kHour);
  expect(timer.command(adjust(static_cast<int32_t>(kMax - kHour))),
         TimerCommandResult::Applied, true);
  expect(timer.command(adjust(1)), TimerCommandResult::MaximumDurationReached, false);
  timer.run(kHour);
  expect(timer.command(adjust(static_cast<int32_t>(kHour) + 1)),
         TimerCommandResult::MaximumDurationReached, false);
  expect(timer.command(adjust(-static_cast<int32_t>(kMax))),
         TimerCommandResult::Applied, true);  // shortening to zero releases
  CHECK(!engaged(timer));
  CHECK(snap(timer).lastReleaseReason == ReleaseReason::AdjustedToZero);

  // A random-range start lands inside its range and releases on time.
  const uint64_t startedAt = timer.board().now();
  expect(timer.command(start(kMinute, 2 * kMinute, 12345)),
         TimerCommandResult::Applied, true);
  const uint32_t drawn = snap(timer).sessionDurationMs;
  CHECK(drawn == kMinute + 12345u % (kMinute + 1));
  CHECK(engaged(timer));
  timer.run(3 * kMinute, 10);
  CHECK(!lastEdge(timer).engaged);
  CHECK(lastEdge(timer).atMs >= startedAt + drawn && lastEdge(timer).atMs < startedAt + drawn + 10);

#if defined(SMART_TIMER_HARDWARE_V2)
  context.scenario = "duration limits over Bluetooth";
  const uint64_t bleFrom = timer.board().now();
  expectBle(timer.ble(BleControlOpcode::Start, timer.bootId(), 0, 0),
            BleControlResultCode::InvalidDuration, false);
  expectBle(timer.ble(BleControlOpcode::Start, timer.bootId(), 0, static_cast<int32_t>(kMax + 1)),
            BleControlResultCode::InvalidDuration, false);
  expectBle(timer.ble(BleControlOpcode::Start, timer.bootId(), 0, -5),
            BleControlResultCode::InvalidDuration, false);
  expectBle(timer.ble(BleControlOpcode::Start, timer.bootId(), 0, kMinute, 0, false),
            BleControlResultCode::Unauthorized, false);
  CHECK(engagementsSince(timer, bleFrom) == 0);
  expectBle(timer.ble(BleControlOpcode::Start, timer.bootId(), 0, static_cast<int32_t>(kMax)),
            BleControlResultCode::Applied, true);
  CHECK(engaged(timer));
  expectBle(timer.ble(BleControlOpcode::Adjust, timer.bootId(),
                      timer.timer().sessionSequence(), 1),
            BleControlResultCode::MaximumDurationReached, false);
  expectBle(timer.ble(BleControlOpcode::Release, timer.bootId(),
                      timer.timer().sessionSequence() + 1),
            BleControlResultCode::StaleSession, false);
  CHECK(engaged(timer));
  expectBle(timer.ble(BleControlOpcode::Release, timer.bootId(),
                      timer.timer().sessionSequence()),
            BleControlResultCode::Applied, true);
  CHECK(!engaged(timer));

  context.scenario = "duration limits over the relay";
  timer.run(kSecond);
  const uint64_t relayFrom = timer.board().now();
  expectRelay(timer.relay(relayRequest(timer, TimerOp::Start, 0)),
              ResultCode::InvalidDuration, false);
  expectRelay(timer.relay(relayRequest(timer, TimerOp::Start, int64_t{kMax} + 1)),
              ResultCode::InvalidDuration, false);
  expectRelay(timer.relay(relayRequest(timer, TimerOp::Start, int64_t{INT32_MAX} + 1)),
              ResultCode::InvalidDuration, false);
  // A share link valid for one more hour cannot start a two-hour session.
  expectRelay(timer.relay(linkRequest(timer, TimerOp::Start, 2 * kHour, kHour)),
              ResultCode::MaximumDurationReached, false);
  CHECK(engagementsSince(timer, relayFrom) == 0);
  expectRelay(timer.relay(relayRequest(timer, TimerOp::Start, kMax)),
              ResultCode::Applied, true);
  expectRelay(timer.relay(relayRequest(timer, TimerOp::Adjust, 1)),
              ResultCode::MaximumDurationReached, false);
  expectRelay(timer.relay(relayRequest(timer, TimerOp::Release)), ResultCode::Applied, true);
  CHECK(!engaged(timer));

  context.scenario = "remote paths respect the owner's switches and the emergency input";
  timer.setOwnerSettings({false, false});
  startSession(timer, kHour);
  const uint32_t session = timer.timer().sessionSequence();
  expectBle(timer.ble(BleControlOpcode::Pause, timer.bootId(), session),
            BleControlResultCode::ControlDisabled, false);
  expectBle(timer.ble(BleControlOpcode::LockControls, timer.bootId(), session),
            BleControlResultCode::ControlDisabled, false);
  expectRelay(timer.relay(relayRequest(timer, TimerOp::Pause)),
              ResultCode::ControlDisabled, false);
  expectRelay(timer.relay(relayRequest(timer, TimerOp::LockControls)),
              ResultCode::ControlDisabled, false);
  timer.setOwnerSettings({true, true});
  timer.setEmergency(true);  // before the loop records it
  expectBle(timer.ble(BleControlOpcode::Adjust, timer.bootId(), session, kMinute),
            BleControlResultCode::EmergencyInputActive, false);
  expectRelay(timer.relay(relayRequest(timer, TimerOp::Adjust, kMinute)),
              ResultCode::EmergencyInputActive, false);
  CHECK(!engaged(timer));
  timer.run(10);
  CHECK(snap(timer).lastReleaseReason == ReleaseReason::Emergency);
  expectStartRefusedEverywhere(timer);
  timer.setEmergency(false);
  timer.run(100);
#endif
}

// ---------------------------------------------------------------------------
// 5b. Valid requests to open the lock work: Release of a paused session on
// every path, and the legacy HTTP routes, which call TimerController
// directly and so meet its own checks rather than the authority's.

void expectOpenedNow(VirtualTimer& timer, ReleaseReason reason) {
  CHECK(!engaged(timer));
  CHECK(lastEdge(timer).atMs == timer.board().now());
  CHECK(timer.timer().isOpen() && snap(timer).lastReleaseReason == reason);
}

void scenarioReleasePaused() {
  VirtualTimer timer;
  begin(timer, "release of a paused session");
  timer.boot();
  for (int path = 0; path < 4; ++path) {
#if !defined(SMART_TIMER_HARDWARE_V2)
    if (path == 1 || path == 2) continue;
#endif
    static const char* const kNames[] = {"authority", "bluetooth", "relay", "legacy route"};
    context.scenario = std::string("release of a paused session: ") + kNames[path];
    timer.run(kSecond);
    startSession(timer, 10 * kMinute);
    timer.run(kSecond);
    expect(timer.command(simple(TimerCommandOp::Pause)), TimerCommandResult::Applied, true);
    timer.run(kSecond);
    CHECK(engaged(timer));
    if (path == 0) {
      expect(timer.command(simple(TimerCommandOp::Release)), TimerCommandResult::Applied, true);
    }
#if defined(SMART_TIMER_HARDWARE_V2)
    if (path == 1) {
      expectBle(timer.ble(BleControlOpcode::Release, timer.bootId(),
                          timer.timer().sessionSequence()),
                BleControlResultCode::Applied, true);
    }
    if (path == 2) {
      expectRelay(timer.relay(relayRequest(timer, TimerOp::Release)), ResultCode::Applied, true);
    }
#endif
    if (path == 3) {  // /setMagnetLock?t_state=0
      CHECK(timer.legacy([](TimerController& c, uint32_t now) { return c.stop(false, now); }));
    }
    expectOpenedNow(timer, ReleaseReason::User);
  }
}

void scenarioLegacyRoutes() {
  VirtualTimer timer;
  begin(timer, "legacy routes: close, pause, resume, lock, open");
  timer.boot();
  timer.run(kSecond);
  const auto setRemaining = [](uint32_t ms) {
    return [ms](TimerController& c, uint32_t now) { return c.setRemaining(ms, now); };
  };
  const auto pause = [](TimerController& c, uint32_t now) { return c.pause(now); };
  const auto resume = [](TimerController& c, uint32_t now) { return c.resume(now); };
  const auto seal = [](TimerController& c, uint32_t now) { return c.setSealed(true, now); };
  const auto open = [](TimerController& c, uint32_t now) { return c.stop(false, now); };
  // /setMagnetLock?t_state=1 on an open timer starts a session.
  CHECK(timer.legacy(setRemaining(10 * kSecond)));
  CHECK(engaged(timer) && lastEdge(timer).atMs == timer.board().now());
  CHECK(timer.legacy(setRemaining(5 * kSecond)));
  CHECK(snap(timer).remainingMs == 5 * kSecond);
  CHECK(timer.legacy(pause));
  timer.run(10 * kSecond);
  CHECK(engaged(timer));
  CHECK(timer.legacy(resume));
  const uint64_t due = timer.board().now() + 5 * kSecond;
  timer.run(5 * kSecond + 10);
  CHECK(!engaged(timer) && lastEdge(timer).atMs == due);
  CHECK(snap(timer).lastReleaseReason == ReleaseReason::Expired);

  context.scenario = "legacy routes: lock, then open refused, expiry releases";
  CHECK(timer.legacy(setRemaining(10 * kSecond)));
  CHECK(timer.legacy(seal));
  CHECK(!timer.legacy(open));
  CHECK(!timer.legacy(pause));
  CHECK(!timer.legacy(setRemaining(kHour)));
  CHECK(engaged(timer));
  timer.run(10 * kSecond + 10);
  CHECK(!engaged(timer) && snap(timer).lastReleaseReason == ReleaseReason::Expired);

  // Between the emergency edge and the next loop pass the interrupt has
  // already opened the lock; no direct call may start, resume or lengthen.
  for (int state = 0; state < 3; ++state) {
    context.scenario = state == 0 ? "legacy routes with the emergency input: open timer"
                     : state == 1 ? "legacy routes with the emergency input: running"
                                  : "legacy routes with the emergency input: paused";
    timer.run(kSecond);
    if (state > 0) CHECK(timer.legacy(setRemaining(10 * kMinute)));
    if (state == 2) CHECK(timer.legacy(pause));
    timer.run(10);
    timer.setEmergency(true);
    CHECK(!engaged(timer));
    const uint64_t from = timer.board().now();
    const uint32_t remainingBefore = snap(timer).remainingMs;
    CHECK(!timer.legacy(setRemaining(kHour)));
    CHECK(!timer.legacy(resume));
    CHECK(!timer.legacy([](TimerController& c, uint32_t now) { return c.adjust(kMinute, now); }));
    CHECK(!timer.timer().start(kMinute, timer.board().millis()));
    CHECK(!engaged(timer) && engagementsSince(timer, from) == 0);
    if (state > 0) {
      CHECK(snap(timer).remainingMs == remainingBefore);  // nothing lengthened
    }
    // Shortening and opening stay allowed.
    if (state == 1) {
      CHECK(timer.legacy([](TimerController& c, uint32_t now) { return c.adjust(-kMinute, now); }));
    }
    timer.run(100);
    CHECK(!engaged(timer) && timer.timer().isOpen());
    if (state > 0) CHECK(snap(timer).lastReleaseReason == ReleaseReason::Emergency);
    timer.setEmergency(false);
    timer.run(100);
  }
}

// ---------------------------------------------------------------------------
// 6. millis() wraparound.

void scenarioWraparound() {
  for (const uint64_t period : {1u, 10u, 333u}) {
    VirtualTimer timer;
    begin(timer, "deadline across the millis() wrap, period " + std::to_string(period) + " ms");
    timer.boot(0xFFFFFFFFu - 4999u);
    timer.run(1000, period);
    const uint64_t startedAt = timer.board().now();
    startSession(timer, 10 * kSecond);
    const uint64_t deadline = startedAt + 10 * kSecond;
    timer.runUntil(deadline - 1, period);
    CHECK(engaged(timer));
    CHECK(timer.board().millis() < 10000);  // wrapped meanwhile
    timer.runUntil(deadline + kMinute, period);
    CHECK(!lastEdge(timer).engaged);
    uint64_t latest = deadline + period - 1;
    if (VirtualTimer::kHasBackstop) latest = std::min<uint64_t>(latest, deadline + kGrace);
    CHECK_MSG(lastEdge(timer).atMs >= deadline && lastEdge(timer).atMs <= latest,
              format("released at %llu, deadline %llu", lastEdge(timer).atMs, deadline));
    CHECK(snap(timer).lastReleaseReason == ReleaseReason::Expired);
  }
  {
    VirtualTimer timer;
    begin(timer, "24-hour session across the wrap after 49 days of uptime");
    timer.boot();
    // Idle for ~49 days with an open timer; loop passes change nothing.
    const uint64_t idleUntil = (uint64_t{1} << 32) - 12 * uint64_t{kHour};
    timer.runUntil(idleUntil, 10, idleUntil - kSecond);
    const uint64_t startedAt = timer.board().now();
    startSession(timer, kMax);
    timer.runUntil(startedAt + kMax - 1, 10, startedAt + kMax - kSecond);
    CHECK(engaged(timer));
    timer.run(kSecond, 10);
    CHECK(!engaged(timer));
    CHECK(lastEdge(timer).atMs >= startedAt + kMax && lastEdge(timer).atMs < startedAt + kMax + 10);
  }
  {
    VirtualTimer timer;
    begin(timer, "pause and resume across the wrap");
    timer.boot(0xFFFFFFFFu - 2999u);
    startSession(timer, 20 * kSecond);
    timer.run(kSecond);
    expect(timer.command(simple(TimerCommandOp::Pause)), TimerCommandResult::Applied, true);
    timer.run(10 * kSecond);  // wraps while paused
    CHECK(engaged(timer));
    const uint64_t resumedAt = timer.board().now();
    expect(timer.command(simple(TimerCommandOp::Resume)), TimerCommandResult::Applied, true);
    timer.run(30 * kSecond, 10);
    CHECK(!lastEdge(timer).engaged);
    CHECK(lastEdge(timer).atMs >= resumedAt + 19 * kSecond &&
          lastEdge(timer).atMs < resumedAt + 19 * kSecond + 10);
  }
  {
    VirtualTimer timer;
    begin(timer, "loop stall across the wrap");
    timer.boot(0xFFFFFFFFu - 999u);
    const uint64_t startedAt = timer.board().now();
    startSession(timer, 2 * kSecond);
    timer.stall(5 * kSecond);
    if (VirtualTimer::kHasBackstop) {
      CHECK(!engaged(timer));
      CHECK(lastEdge(timer).atMs == startedAt + 2 * kSecond + kGrace);
    } else {
      CHECK(engaged(timer));  // V1 releases on the next loop pass
    }
    timer.run(10);
    CHECK(!engaged(timer));
    CHECK(snap(timer).lastReleaseReason == ReleaseReason::Expired);
  }
}

// ---------------------------------------------------------------------------
// 7. Loop stalls: the V2 backstop opens on time, V1 waits for the loop.

void scenarioLoopStall() {
  VirtualTimer timer;
  begin(timer, "expiry during a loop stall");
  timer.boot();
  timer.run(kSecond);
  const uint64_t startedAt = timer.board().now();
  startSession(timer, 10 * kSecond);
  timer.run(9 * kSecond);
  timer.stall(5 * kSecond);
  const uint64_t stallEnd = timer.board().now();
  if (VirtualTimer::kHasBackstop) {
    CHECK(!engaged(timer));
    CHECK(lastEdge(timer).atMs == startedAt + 10 * kSecond + kGrace);
    CHECK(timer.backstopFirings() == 1);
    CHECK(snap(timer).state == TimerState::Running);  // recorded on the next pass
  } else {
    CHECK(engaged(timer));
  }
  timer.run(10);
  CHECK(!engaged(timer));
  CHECK(snap(timer).lastReleaseReason == ReleaseReason::Expired);
  // The loop resumes at once when the stall ends.
  if (!VirtualTimer::kHasBackstop) CHECK(lastEdge(timer).atMs == stallEnd);

  context.scenario = "an extended session is not released by a stale backstop";
  const uint64_t secondStart = timer.board().now();
  startSession(timer, 10 * kSecond);
  timer.run(5 * kSecond);
  expect(timer.command(adjust(kMinute)), TimerCommandResult::Applied, true);
  timer.stall(10 * kSecond);  // past the original deadline + grace
  CHECK(engaged(timer));
  timer.run(kMinute, 10);
  CHECK(!engaged(timer));
  CHECK(lastEdge(timer).atMs >= secondStart + 70 * kSecond);
  CHECK(lastEdge(timer).atMs < secondStart + 70 * kSecond + 10);

#if defined(SMART_TIMER_HARDWARE_V2)
  context.scenario = "pause cancels the backstop; resume re-arms it";
  startSession(timer, 10 * kSecond);
  timer.run(2 * kSecond);
  expect(timer.command(simple(TimerCommandOp::Pause)), TimerCommandResult::Applied, true);
  timer.stall(15 * kSecond);  // paused: nothing may release it
  CHECK(engaged(timer));
  timer.run(10);
  const uint64_t resumedAt = timer.board().now();
  expect(timer.command(simple(TimerCommandOp::Resume)), TimerCommandResult::Applied, true);
  timer.stall(15 * kSecond);
  CHECK(!engaged(timer));
  CHECK(lastEdge(timer).atMs == resumedAt + 8 * kSecond + kGrace);
  timer.run(10);
  CHECK(snap(timer).state == TimerState::Open);
#endif
}

// ---------------------------------------------------------------------------
// 7b. A command that arrives after the deadline but before the loop's next
// tick() (the loop was busy, e.g. in a network handler; on V2 inside the
// backstop's 200 ms grace) finds an expired session. It releases the lock at
// once with reason Expired and is not applied; it never extends or locks the
// session.

// Runs a session of 10 s and leaves the loop stalled lateMs past its deadline,
// with the output still engaged.
uint64_t overdueSession(VirtualTimer& timer, uint64_t lateMs) {
  timer.run(kSecond);
  startSession(timer, 10 * kSecond);
  const uint64_t due = timer.board().now() + 10 * kSecond;
  timer.run(9 * kSecond);
  CHECK(timer.lastLoopPassAt() < due);
  timer.stall(due + lateMs - timer.board().now());
  CHECK(engaged(timer));
  CHECK(snap(timer).state == TimerState::Running && snap(timer).remainingMs == 0);
  return due;
}

void expectReleasedByCommand(VirtualTimer& timer) {
  const uint64_t at = timer.board().now();
  CHECK(!engaged(timer));
  CHECK(lastEdge(timer).atMs == at);
  CHECK(timer.timer().isOpen());
  CHECK(snap(timer).lastReleaseReason == ReleaseReason::Expired);
  timer.run(10 * kMinute, 100);
  CHECK(!engaged(timer));
  CHECK(engagementsSince(timer, at) == 0);
}

void scenarioOverdueCommand() {
  VirtualTimer timer;
  begin(timer, "overdue adjust (+1 min) releases instead of extending");
  timer.boot();
  // V1 has no backstop, so a long stall leaves the lock engaged until the
  // next loop pass or command; V2 is shown inside its grace window.
  const uint64_t late = VirtualTimer::kHasBackstop ? kGrace / 2 : 5 * kSecond;
  overdueSession(timer, late);
  expect(timer.command(adjust(kMinute)), TimerCommandResult::InvalidState, false);
  expectReleasedByCommand(timer);

  context.scenario = "overdue adjust (-1 s) releases as expired";
  overdueSession(timer, late);
  expect(timer.command(adjust(-kSecond)), TimerCommandResult::InvalidState, false);
  expectReleasedByCommand(timer);

  context.scenario = "overdue adjust exactly at the deadline";
  overdueSession(timer, 0);
  expect(timer.command(adjust(kMinute)), TimerCommandResult::InvalidState, false);
  expectReleasedByCommand(timer);

  context.scenario = "overdue Release through the authority";
  overdueSession(timer, late);
  expect(timer.command(simple(TimerCommandOp::Release)), TimerCommandResult::Applied, false);
  expectReleasedByCommand(timer);

  // The legacy /setMagnetLock close route calls setRemaining() directly with
  // millis(); its HTTP handler is not host-built, so call it as it does.
  context.scenario = "overdue setRemaining (legacy close route) releases";
  overdueSession(timer, late);
  CHECK(!timer.timer().setRemaining(kMinute, timer.board().millis()));
  expectReleasedByCommand(timer);

  // The other legacy routes (/setMagnetLock open, /setLockMode, /pause,
  // /resume) also skip the authority: each settles in the controller.
  using LegacyCall = bool (*)(TimerController&, uint32_t);
  const struct {
    const char* name;
    LegacyCall call;
  } legacyRoutes[] = {
      {"overdue stop (legacy open route) releases as expired",
       [](TimerController& c, uint32_t now) { return c.stop(false, now); }},
      {"overdue setSealed (legacy lock route) releases",
       [](TimerController& c, uint32_t now) { return !c.setSealed(true, now); }},
      {"overdue pause (legacy route) releases",
       [](TimerController& c, uint32_t now) { return !c.pause(now); }},
      {"overdue resume (legacy route) releases",
       [](TimerController& c, uint32_t now) { return !c.resume(now); }},
  };
  for (const auto& route : legacyRoutes) {
    context.scenario = route.name;
    overdueSession(timer, late);
    CHECK(timer.legacy(route.call));
    expectReleasedByCommand(timer);
  }

#if defined(SMART_TIMER_HARDWARE_V2)
  context.scenario = "overdue Bluetooth adjust releases";
  overdueSession(timer, late);
  expectBle(timer.ble(BleControlOpcode::Adjust, timer.bootId(),
                      timer.timer().sessionSequence(), kMinute),
            BleControlResultCode::InvalidState, false);
  expectReleasedByCommand(timer);

  // The firmware passes a fresh millis() to Bluetooth commands. With the
  // loop-top time (before the deadline) settle can still see a backstop that
  // fired meanwhile: the command must not extend or re-arm the session.
  for (const BleControlOpcode op : {BleControlOpcode::Adjust, BleControlOpcode::Pause}) {
    context.scenario = op == BleControlOpcode::Adjust
        ? "Bluetooth adjust at the stale loop time after the backstop fired"
        : "Bluetooth pause at the stale loop time after the backstop fired";
    const uint64_t due = overdueSession(timer, 0);
    const uint32_t loopTop = timer.board().millis() -
        static_cast<uint32_t>(timer.board().now() - timer.lastLoopPassAt());
    timer.stall(kGrace + 50);
    CHECK(!engaged(timer) && lastEdge(timer).atMs == due + kGrace);  // backstop
    timer.nextBleAt(loopTop);
    expectBle(timer.ble(op, timer.bootId(), timer.timer().sessionSequence(),
                        op == BleControlOpcode::Adjust ? kMinute : 0),
              BleControlResultCode::InvalidState, false);
    CHECK(timer.timer().isOpen() && snap(timer).lastReleaseReason == ReleaseReason::Expired);
    CHECK(!DeadlineBackstop::host.armed && !DeadlineBackstop::fired());
    timer.run(10 * kMinute, 100);
    CHECK(!engaged(timer) && engagementsSince(timer, due) == 0);
  }

  context.scenario = "overdue Release is answered as for an open timer";
  overdueSession(timer, late);
  expectBle(timer.ble(BleControlOpcode::Release, timer.bootId(),
                      timer.timer().sessionSequence()),
            BleControlResultCode::Applied, false);
  expectReleasedByCommand(timer);
  overdueSession(timer, late);
  expectRelay(timer.relay(relayRequest(timer, TimerOp::Release)), ResultCode::Applied, false);
  expectReleasedByCommand(timer);

  context.scenario = "overdue relay adjust from a share link releases";
  overdueSession(timer, late);
  MutationRequest overdueAdjust = linkRequest(timer, TimerOp::Adjust, kMinute, kHour);
  overdueAdjust.op_id = "overdue-adjust";
  const auto adjusted = timer.relay(overdueAdjust);
  expectRelay(adjusted, ResultCode::InvalidState, false);
  CHECK(!adjusted.duplicate);
  expectReleasedByCommand(timer);
  CHECK(!snap(timer).holdLimited);
  // Nothing was remembered for that operation: its retry is not a duplicate,
  // and the same id is still free for another command.
  overdueAdjust.command_expires_ms = timer.board().millis() + 30 * kSecond;
  overdueAdjust.authorized_at_ms = timer.board().millis();
  const auto retried = timer.relay(overdueAdjust);
  CHECK(!retried.duplicate && retried.code != ResultCode::Applied);
  MutationRequest reuse = relayRequest(timer, TimerOp::Start, 10 * kSecond);
  reuse.op_id = "overdue-adjust";
  expectRelay(timer.relay(reuse), ResultCode::Applied, true);
  CHECK(engaged(timer));
  expectRelay(timer.relay(relayRequest(timer, TimerOp::Release)), ResultCode::Applied, true);

  // A share link's Lock would also set its hold limit and re-arm the backstop
  // from now, later than the deadline allows.
  context.scenario = "overdue relay lock from a share link releases";
  overdueSession(timer, late);
  expectRelay(timer.relay(linkRequest(timer, TimerOp::LockControls, 0, kHour)),
              ResultCode::InvalidState, false);
  expectReleasedByCommand(timer);
  CHECK(!snap(timer).holdLimited && !snap(timer).sealed);
#endif
  context.scenario = "overdue lock controls releases";
  overdueSession(timer, late);
  expect(timer.command(simple(TimerCommandOp::LockControls)),
         TimerCommandResult::InvalidState, false);
  expectReleasedByCommand(timer);
}

#if defined(SMART_TIMER_HARDWARE_V2)
// Two share links: link A's hold limit has passed when link B (valid for an
// hour) sends a command before the loop or backstop recorded A's limit. A's
// limit releases the session; B's command is not applied and its later limit
// is never set.
void scenarioOverdueHoldLimit() {
  for (const TimerOp op : {TimerOp::Adjust, TimerOp::Resume, TimerOp::LockControls}) {
    VirtualTimer timer;
    begin(timer, std::string("expired link limit is not replaced by another link's ") +
                     (op == TimerOp::Adjust ? "adjust" : op == TimerOp::Resume ? "resume"
                                                                              : "lock"));
    timer.boot();
    timer.run(kSecond);
    startSession(timer, 10 * kMinute);
    // Link A pauses with 5 s left on its link; that limit now holds the
    // session, paused or (after a local Resume) running.
    expectRelay(timer.relay(linkRequest(timer, TimerOp::Pause, 0, 5 * kSecond)),
                ResultCode::Applied, true);
    if (op != TimerOp::Resume) {
      expect(timer.command(simple(TimerCommandOp::Resume)), TimerCommandResult::Applied, true);
    }
    const uint64_t limitAt = timer.board().now() + 5 * kSecond;
    CHECK(snap(timer).holdLimited);
    timer.run(4 * kSecond);
    timer.stall(limitAt + kGrace / 2 - timer.board().now());
    CHECK(engaged(timer));
    expectRelay(timer.relay(linkRequest(timer, op, op == TimerOp::Adjust ? kSecond : 0, kHour)),
                ResultCode::InvalidState, false);
    CHECK(!engaged(timer));
    CHECK(lastEdge(timer).atMs == timer.board().now());
    CHECK(snap(timer).lastReleaseReason == ReleaseReason::ShareLinkExpired);
    CHECK(!snap(timer).holdLimited);
    const uint64_t at = timer.board().now();
    timer.run(2 * kHour, kSecond);
    CHECK(!engaged(timer) && engagementsSince(timer, at) == 0);
  }

  // The owner's Extend (RelayRuntime::loop) moves the limit of a session a
  // link holds. Arriving after that limit, before or after the backstop
  // fired, it must release instead of replacing the limit.
  for (const bool fired : {false, true}) {
    VirtualTimer timer;
    begin(timer, fired ? "owner Extend after the backstop fired at the link limit"
                       : "owner Extend after the link limit, before the loop");
    timer.boot();
    timer.run(kSecond);
    startSession(timer, 10 * kMinute);
    expectRelay(timer.relay(linkRequest(timer, TimerOp::Pause, 0, 5 * kSecond)),
                ResultCode::Applied, true);
    const uint64_t limitAt = timer.board().now() + 5 * kSecond;
    timer.run(4 * kSecond);
    timer.stall(limitAt + (fired ? kGrace + 50 : kGrace / 2) - timer.board().now());
    CHECK(engaged(timer) == !fired);
    const uint8_t events = timer.timer().eventCount();
    CHECK(!timer.legacy([](TimerController& c, uint32_t now) {
      return c.snapshot(now).holdLimited && c.limitHoldUntil(now + kHour, now);
    }));
    CHECK(!engaged(timer) && timer.timer().isOpen());
    CHECK(lastEdge(timer).atMs == (fired ? limitAt + kGrace : timer.board().now()));
    CHECK(snap(timer).lastReleaseReason == ReleaseReason::ShareLinkExpired);
    CHECK(timer.timer().eventCount() == events + 1);
    CHECK(!snap(timer).holdLimited && !DeadlineBackstop::host.armed);
    const uint64_t at = timer.board().now();
    timer.run(2 * kHour, kSecond);
    CHECK(!engaged(timer) && engagementsSince(timer, at) == 0);
  }
}
#endif

// ---------------------------------------------------------------------------
// 8. Share-link hold limit (V2 relay): opens at the link's expiry even when
// paused or locked, independent of the relay connection.

#if defined(SMART_TIMER_HARDWARE_V2)
void scenarioShareLinkLimit() {
  for (const bool pause : {false, true}) {
    VirtualTimer timer;
    begin(timer, pause ? "share link limit opens a paused session"
                       : "share link limit opens a locked session");
    timer.boot();
    timer.run(kSecond);
    // The owner starts an hour; a share link valid for ten more minutes
    // then pauses or locks it.
    const uint64_t startedAt = timer.board().now();
    startSession(timer, kHour);
    timer.run(kMinute);
    if (pause) {
      expectRelay(timer.relay(linkRequest(timer, TimerOp::Pause, 0, 9 * kMinute)),
                  ResultCode::Applied, true);
    } else {
      expectRelay(timer.relay(linkRequest(timer, TimerOp::LockControls, 0, 9 * kMinute)),
                  ResultCode::Applied, true);
    }
    const uint64_t limit = startedAt + 10 * kMinute;
    timer.runUntil(limit - 1, 10);
    CHECK(engaged(timer));
    timer.runUntil(limit + kMinute, 10);
    CHECK(!lastEdge(timer).engaged);
    CHECK(lastEdge(timer).atMs >= limit && lastEdge(timer).atMs < limit + 10);
    CHECK(snap(timer).lastReleaseReason == ReleaseReason::ShareLinkExpired);
  }
  VirtualTimer timer;
  begin(timer, "share link limit during a loop stall");
  timer.boot();
  timer.run(kSecond);
  const uint64_t startedAt = timer.board().now();
  // A link cannot start beyond its own lifetime; it can hold a session.
  expectRelay(timer.relay(linkRequest(timer, TimerOp::Start, kHour, 10 * kSecond)),
              ResultCode::MaximumDurationReached, false);
  startSession(timer, kHour);
  expectRelay(timer.relay(linkRequest(timer, TimerOp::Pause, 0, 10 * kSecond)),
              ResultCode::Applied, true);
  timer.stall(15 * kSecond);
  CHECK(!engaged(timer));
  CHECK(lastEdge(timer).atMs == startedAt + 10 * kSecond + kGrace);
  timer.run(10);
  CHECK(snap(timer).lastReleaseReason == ReleaseReason::ShareLinkExpired);
}
#endif

}  // namespace

void runSoak();

int main() {
  // OST_SIM_SOAK_ONLY=1 skips the scenarios (see runSoak for the others).
  if (const char* only = std::getenv("OST_SIM_SOAK_ONLY")) {
    if (std::strcmp(only, "1") != 0) {
      std::fprintf(stderr, "virtual timer: OST_SIM_SOAK_ONLY must be 1, not \"%s\"\n", only);
      return 2;
    }
    std::fprintf(stderr, "virtual timer %s: OST_SIM_SOAK_ONLY=1, scenarios skipped\n", VARIANT);
    runSoak();
    return 0;
  }
  scenarioExpiry();
  scenarioEmergencyDuringSession();
  scenarioEmergencyWithControlsLocked();
  scenarioEmergencyWhilePaused();
  scenarioEmergencyBeforeLoopPass();
  scenarioEmergencyRacesTheLockWrite();
  scenarioMomentaryPressDuringStall();
  scenarioBootWithEmergencyHeld();
  scenarioRebootMidSession(ResetKind::Warm, "warm restart mid-session boots released");
  scenarioRebootMidSession(ResetKind::PowerLoss, "power loss mid-session boots released");
#if defined(SMART_TIMER_HARDWARE_V2)
  scenarioRebootMidSession(ResetKind::Watchdog, "loop watchdog mid-session boots released");
#endif
  scenarioDurationLimits();
  scenarioReleasePaused();
  scenarioLegacyRoutes();
  scenarioWraparound();
  scenarioLoopStall();
  scenarioOverdueCommand();
#if defined(SMART_TIMER_HARDWARE_V2)
  scenarioOverdueHoldLimit();
  scenarioShareLinkLimit();
#endif
  std::printf("virtual timer %s: scenarios passed\n", VARIANT);
  runSoak();
  return 0;
}

// ---------------------------------------------------------------------------
// 9. Seeded soak. Random commands on every transport, emergency presses and
// short contacts, loop stalls, resets and owner-setting changes over weeks of
// simulated time. An independent model (Shadow), driven only by the commands
// the firmware accepted, says when the lock may be engaged; the recorded
// outputs and the controller are checked against it at every loop pass,
// interrupt, backstop firing, command and boot.

namespace {

// splitmix64: the same sequence on every compiler and standard library.
struct Rng {
  uint64_t state;
  uint64_t next() {
    uint64_t z = (state += 0x9E3779B97F4A7C15ull);
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
    return z ^ (z >> 31);
  }
  uint64_t below(uint64_t bound) { return bound ? next() % bound : 0; }
  uint64_t between(uint64_t low, uint64_t high) { return low + below(high - low + 1); }
  bool percent(uint64_t chance) { return below(100) < chance; }
};

struct Shadow {
  TimerState state = TimerState::Open;
  uint64_t due = 0;          // simulated ms, while running
  uint64_t pausedRemaining = 0;
  bool sealed = false;
  bool hold = false;         // share-link hold limit
  uint64_t holdAt = 0;

  uint64_t remaining(uint64_t now) const {
    if (state == TimerState::Running) return due > now ? due - now : 0;
    if (state == TimerState::Paused) return pausedRemaining;
    return 0;
  }
  void open() { *this = Shadow{}; }
  void limitHold(uint64_t at) {
    if (state == TimerState::Open) return;
    if (!hold || at > holdAt) holdAt = at;
    hold = true;
  }
};

struct Issued {
  TimerCommandOp op = TimerCommandOp::Identify;
  int32_t value = 0;
  bool staleBoot = false;
  bool unauthorized = false;
  bool staleSession = false;  // a session precondition that does not match
  bool pastWrap = false;      // relay expiry beyond the 32-bit uptime wrap
  bool link = false;          // relay share link with a lifetime
  uint64_t linkExpiresAt = 0; // simulated ms
  uint64_t linkLifetime = 0;
  bool applied = false;
  bool changed = false;
  unsigned code = 0;  // the transport's own result code, for messages
  const char* transport = "authority";
};

struct Stats {
  uint64_t steps = 0, simulatedMs = 0, commands = 0, accepted = 0, starts = 0,
           expiries = 0, linkExpiries = 0, emergencyReleases = 0, userReleases = 0,
           resets = 0, presses = 0, backstops = 0, wraps = 0, limitChanges = 0;
};

class Soak {
 public:
  Soak(uint64_t seed, Stats& stats) : rng_{seed}, stats_(stats) {
    timer_.observer = [this](const char* where) { observe(where); };
    context.timer = &timer_;
  }

  void run(uint64_t steps) {
    boot(0);
    for (uint64_t step = 0; step < steps; ++step) {
      context.step = step;
      act();
      advance();
      ++stats_.steps;
    }
    stats_.simulatedMs += timer_.board().now();
    stats_.backstops += timer_.backstopFirings();
  }

 private:
  // --- Invariants -----------------------------------------------------------

  void observe(const char* where) {
    if (inCommand_) return;  // checked once the shadow has the command
    const std::string at(where);
    if (at == "boot") {
      shadow_.open();
      emergencySeen_ = false;
      previousBoot_ = currentBoot_;
      currentBoot_ = timer_.bootId();
      ++stats_.resets;
      CHECK(!timer_.board().lockEngaged());
      CHECK(timer_.board().activeOutputEnables() == 0);
      traceSeen_ = timer_.board().lockTrace().size();
      lastObservedPassAt_ = 0;
      return;
    }
    if (at == "isr") emergencySeen_ = true;
    scanTrace(std::string("during ") + where, false);
    if (at == "loop") lastObservedPassAt_ = timer_.lastLoopPassAt();
    reconcile();
    checkOutputs();
  }

  // New lock-output edges since the last check. Engaging is allowed only by
  // an accepted start (at that instant); a release at or after a timed
  // release point must not be late. This sees releases that happen at the
  // end of a loop stall, where no observation ran while it was engaged.
  void scanTrace(const std::string& where, bool startAccepted) {
    const auto& trace = timer_.board().lockTrace();
    for (size_t i = traceSeen_; i < trace.size(); ++i) {
      const sim::LockEdge& edge = trace[i];
      if (edge.engaged) {
        CHECK_MSG(startAccepted && edge.atMs == timer_.board().now(),
                  "lock engaged outside an accepted start, " + where);
        continue;
      }
      if (shadow_.state == TimerState::Running) checkReleaseTime(edge.atMs, shadow_.due, where);
      if (shadow_.hold) checkReleaseTime(edge.atMs, shadow_.holdAt, where);
    }
    traceSeen_ = trace.size();
  }

  void checkReleaseTime(uint64_t releasedAt, uint64_t dueAt, const std::string& where) {
    if (releasedAt < dueAt) return;  // early releases are justified in reconcile()
    CHECK_MSG(lastObservedPassAt_ < dueAt,
              format("released at %llu, but a loop pass at %llu was already past %llu, ",
                     releasedAt, lastObservedPassAt_, dueAt) + where);
    if (VirtualTimer::kHasBackstop) {
      const uint64_t bound = dueAt + kGrace;
      CHECK_MSG(releasedAt <= bound,
                format("released at %llu, due %llu, backstop bound %llu, ", releasedAt,
                       dueAt, bound) + where);
    }
  }

  // The controller may leave the shadow's session only for a reason the
  // shadow can justify; it may never hold a session the shadow lacks.
  void reconcile() {
    const uint64_t now = timer_.board().now();
    const TimerSnapshot snapshot = snap(timer_);
    if (shadow_.state != TimerState::Open && snapshot.state == TimerState::Open) {
      switch (snapshot.lastReleaseReason) {
        case ReleaseReason::Expired:
          CHECK_MSG(shadow_.state == TimerState::Running && now >= shadow_.due,
                    format("expired early: now %llu, due %llu", now, shadow_.due));
          ++stats_.expiries;
          break;
        case ReleaseReason::ShareLinkExpired:
          CHECK_MSG(shadow_.hold && now >= shadow_.holdAt,
                    format("link limit early: now %llu, limit %llu", now, shadow_.holdAt));
          ++stats_.linkExpiries;
          break;
        case ReleaseReason::Emergency:
          CHECK_MSG(emergencySeen_ || timer_.emergencyPressed(),
                    "emergency release without an emergency input");
          ++stats_.emergencyReleases;
          break;
        default:
          fail(__FILE__, __LINE__, "unexplained release",
               TimerController::releaseReasonName(snapshot.lastReleaseReason));
      }
      shadow_.open();
    }
    CHECK_MSG(!(shadow_.state == TimerState::Open && snapshot.state != TimerState::Open),
              "controller holds a session no accepted command started");
    if (snapshot.state == TimerState::Open) return;
    CHECK(snapshot.state == shadow_.state);
    CHECK(snapshot.sealed == shadow_.sealed);
    CHECK_MSG(snapshot.remainingMs == shadow_.remaining(now),
              format("remaining %llu, model %llu", snapshot.remainingMs,
                     shadow_.remaining(now)));
    CHECK(snapshot.remainingMs <= kMax);
    CHECK(snapshot.holdLimited == shadow_.hold);
    if (shadow_.hold) {
      const uint64_t left = shadow_.holdAt > now ? shadow_.holdAt - now : 0;
      CHECK_MSG(snapshot.holdLimitRemainingMs == left,
                format("hold remaining %llu, model %llu", snapshot.holdLimitRemainingMs, left));
    }
  }

  // Release no later than its time allows: a loop pass at or after it, and on
  // V2 the backstop kGraceMs after it. No command may move that bound: a
  // session past its deadline is never extended, locked or re-armed.
  void checkLate(uint64_t releaseAt, const char* what) {
    const uint64_t now = timer_.board().now();
    if (now < releaseAt) return;
    CHECK_MSG(timer_.lastLoopPassAt() < releaseAt,
              std::string(what) + format(": engaged after a loop pass at %llu, due %llu",
                                         timer_.lastLoopPassAt(), releaseAt));
    if (VirtualTimer::kHasBackstop) {
      const uint64_t bound = releaseAt + kGrace;
      CHECK_MSG(now < bound, std::string(what) +
                                 format(": engaged at %llu, backstop bound %llu", now, bound));
    }
  }

  void checkOutputs() {
    auto& board = timer_.board();
    const bool lockOn = board.lockEngaged();
    CHECK_MSG(lockOn == board.secondaryEngaged(), "lock pin A and pin B / indicator disagree");
    CHECK_MSG(!(lockOn && timer_.emergencyPressed()), "engaged while the emergency input is held");
    const TimerSnapshot snapshot = snap(timer_);
    if (lockOn) {
      CHECK(snapshot.state != TimerState::Open);
      CHECK(shadow_.state != TimerState::Open);
      if (shadow_.state == TimerState::Running) checkLate(shadow_.due, "deadline");
      if (shadow_.hold) checkLate(shadow_.holdAt, "share link limit");
    } else if (snapshot.state != TimerState::Open && board.powered()) {
      // Only the interrupt or the backstop cut the output ahead of the
      // controller, and the controller has not caught up yet.
      CHECK_MSG(Hardware::emergencyLatchPending() || DeadlineBackstop::fired(),
                "output off while the controller holds a session");
    }
  }

  // --- Actions --------------------------------------------------------------

  void boot(uint32_t offMs, bool powerLoss = false) {
    uint32_t millisAtBoot = 0;
    if (rng_.percent(25)) {  // land close to the 32-bit millis() wrap
      millisAtBoot = 0xFFFFFFFFu - static_cast<uint32_t>(rng_.below(2 * kHour));
      ++stats_.wraps;
    }
    if (timer_.bootCount() == 0) {
      timer_.boot(millisAtBoot);
    } else if (powerLoss) {
      auto& board = timer_.board();
      board.powerOff();
      if (rng_.percent(30)) setEmergency(!timer_.emergencyPressed());
      board.setNow(board.now() + offMs);
      board.powerOn();
      timer_.boot(millisAtBoot);
    } else {
      timer_.reset(ResetKind::Warm, offMs, millisAtBoot);
    }
  }

  void setEmergency(bool active) {
    if (active) ++stats_.presses;
    timer_.setEmergency(active);
  }

  int32_t duration() {
    const uint64_t pick = rng_.below(100);
    if (pick < 3) return 0;
    if (pick < 5) return -static_cast<int32_t>(rng_.between(1, kHour));
    if (pick < 15) return static_cast<int32_t>(rng_.between(1, 2000));
    if (pick < 65) return static_cast<int32_t>(rng_.between(kSecond, 10 * kMinute));
    if (pick < 90) return static_cast<int32_t>(rng_.between(10 * kMinute, kMax));
    // At and just past the owner's maximum timer length, then the ceiling.
    const uint32_t limit = timer_.ownerSettings().maxDurationMs;
    if (pick < 92) return static_cast<int32_t>(kMax);
    if (pick < 93) return static_cast<int32_t>(limit);
    if (pick < 94) return static_cast<int32_t>(limit + 1);
    return static_cast<int32_t>(rng_.between(uint64_t{kMax} + 1, INT32_MAX));
  }

  int32_t delta() {
    const uint64_t pick = rng_.below(100);
    if (pick < 5) return 0;
    const int32_t size = pick < 80 ? static_cast<int32_t>(rng_.between(1, kHour))
                                   : static_cast<int32_t>(rng_.between(kHour, kMax));
    return rng_.percent(50) ? size : -size;
  }

  TimerCommandOp operation() {
    const uint64_t pick = rng_.below(100);
    if (pick < 30) return TimerCommandOp::Start;
    if (pick < 40) return TimerCommandOp::Release;
    if (pick < 52) return TimerCommandOp::Pause;
    if (pick < 64) return TimerCommandOp::Resume;
    if (pick < 86) return TimerCommandOp::Adjust;
    if (pick < 96) return TimerCommandOp::LockControls;
    return TimerCommandOp::Identify;
  }

  void issueAuthority(Issued& issued) {
    TimerCommand command;
    command.op = issued.op;
    command.valueA = issued.value;
    const uint64_t boot = rng_.below(100);
    if (boot < 40) {
      command.boot = TimerPrecondition::of(currentBoot_);
    } else if (boot < 45 && previousBoot_ != 0) {
      command.boot = TimerPrecondition::of(previousBoot_);
      issued.staleBoot = true;
    } else if (boot < 48) {
      command.boot = TimerPrecondition::unmatchable();
      issued.staleBoot = true;
    }
    if (issued.op != TimerCommandOp::Start && rng_.percent(50)) {
      const uint32_t session = rng_.percent(85)
          ? timer_.timer().sessionSequence()
          : static_cast<uint32_t>(rng_.below(5));
      command.session = TimerPrecondition::of(session);
      issued.staleSession = session != timer_.timer().sessionSequence();
    }
    const TimerCommandOutcome outcome = timer_.command(command);
    issued.applied = outcome.result == TimerCommandResult::Applied;
    issued.changed = outcome.changed;
    issued.code = static_cast<unsigned>(outcome.result);
  }

#if defined(SMART_TIMER_HARDWARE_V2)
  void issueBle(Issued& issued) {
    issued.transport = "bluetooth";
    static constexpr BleControlOpcode kOpcodes[] = {
        BleControlOpcode::Start, BleControlOpcode::Release, BleControlOpcode::Pause,
        BleControlOpcode::Resume, BleControlOpcode::Adjust,
        BleControlOpcode::LockControls, BleControlOpcode::Identify};
    const BleControlOpcode opcode = kOpcodes[static_cast<uint8_t>(issued.op)];
    uint32_t boot = currentBoot_;
    if (rng_.percent(5) && previousBoot_ != 0) {
      boot = previousBoot_;
      issued.staleBoot = true;
    }
    uint32_t session = issued.op == TimerCommandOp::Start ? 0 : timer_.timer().sessionSequence();
    if (rng_.percent(5)) session = static_cast<uint32_t>(rng_.below(5));
    issued.staleSession = issued.op != TimerCommandOp::Start &&
                          session != timer_.timer().sessionSequence();
    issued.unauthorized = rng_.percent(5);
    const BleControlExecution execution =
        timer_.ble(opcode, boot, session, issued.value, 0, !issued.unauthorized,
                   static_cast<uint32_t>(rng_.next()));
    issued.applied = execution.code == BleControlResultCode::Applied;
    issued.changed = execution.changed;
    issued.code = static_cast<unsigned>(execution.code);
    if (issued.unauthorized) CHECK(execution.code == BleControlResultCode::Unauthorized);
  }

  void issueRelay(Issued& issued) {
    issued.transport = "relay";
    static constexpr TimerOp kOps[] = {TimerOp::Start, TimerOp::Release, TimerOp::Pause,
                                       TimerOp::Resume, TimerOp::Adjust,
                                       TimerOp::LockControls, TimerOp::Identify};
    char session[TimerCommandAuthority::kSessionTextSize];
    timer_.authority().sessionText(session, sizeof(session));
    char stale[12];
    std::snprintf(stale, sizeof(stale), "%lx", static_cast<unsigned long>(previousBoot_));
    const char* boot = timer_.relayBootText();
    if (rng_.percent(5) && previousBoot_ != 0) {
      boot = stale;
      issued.staleBoot = true;
    }
    const bool sessionOk = rng_.percent(90);
    issued.staleSession = issued.op != TimerCommandOp::Start && !sessionOk;
    MutationRequest request{kOps[static_cast<uint8_t>(issued.op)], nullptr, boot,
                            sessionOk ? session : "zz", issued.value, 0};
    if (rng_.percent(60)) {
      const uint32_t now = timer_.board().millis();
      issued.link = true;
      issued.linkLifetime = rng_.between(kMinute, 3 * kHour);
      issued.linkExpiresAt = timer_.board().now() + issued.linkLifetime;
      request.authorized_at_ms = now;
      request.command_expires_ms = now + 30 * kSecond;
      request.token_expires_ms = now + static_cast<uint32_t>(issued.linkLifetime);
      // The relay client refuses an expiry past the uptime wrap and mints no
      // link that crosses it (docs/RELAY_PROTOCOL.md); the timer then sees
      // an expiry before authorized_at and answers expired.
      issued.pastWrap = static_cast<uint64_t>(now) + 30 * kSecond > UINT32_MAX ||
                        static_cast<uint64_t>(now) + issued.linkLifetime > UINT32_MAX;
    }
    const auto outcome = timer_.relay(request);
    issued.applied = outcome.code == ResultCode::Applied;
    issued.changed = outcome.changed;
    issued.code = static_cast<unsigned>(outcome.code);
    if (issued.pastWrap) CHECK(outcome.code == ResultCode::Expired);
  }
#endif

  void command() {
    Issued issued;
    issued.op = operation();
    if (issued.op == TimerCommandOp::Start) issued.value = duration();
    if (issued.op == TimerCommandOp::Adjust) issued.value = delta();
    const bool emergency = timer_.emergencyPressed() || Hardware::emergencyLatchPending();
    const uint64_t now = timer_.board().now();
    const Shadow before = shadow_;
    const sim::OwnerSettings settings = timer_.ownerSettings();
    CHECK(timer_.timer().maximumDurationMs() == settings.maxDurationMs);

    inCommand_ = true;
#if defined(SMART_TIMER_HARDWARE_V2)
    const uint64_t transport = rng_.below(3);
    if (transport == 1) {
      issueBle(issued);
    } else if (transport == 2) {
      issueRelay(issued);
    } else {
      issueAuthority(issued);
    }
#else
    issueAuthority(issued);
#endif
    inCommand_ = false;
    ++stats_.commands;
    const std::string label = std::string(issued.transport) + " " +
                              std::to_string(static_cast<int>(issued.op)) + " value " +
                              std::to_string(issued.value) + " -> code " +
                              std::to_string(issued.code);

    const bool started = issued.op == TimerCommandOp::Start && issued.applied && issued.changed;
    scanTrace("command " + label, started);

    // Rejections that must hold whatever the transport.
    if (issued.staleBoot || issued.unauthorized) {
      CHECK_MSG(!issued.applied, "stale boot or unauthorized command applied: " + label);
    }
    const bool accepted = issued.applied && issued.changed;
    if (accepted) ++stats_.accepted;
    const bool lengthens = issued.op == TimerCommandOp::Start ||
                           issued.op == TimerCommandOp::Resume ||
                           (issued.op == TimerCommandOp::Adjust && issued.value > 0);
    CHECK_MSG(!(accepted && lengthens && emergency),
              "lengthening command accepted with the emergency input active: " + label);
    const bool needsUnlocked = issued.op == TimerCommandOp::Release ||
                               issued.op == TimerCommandOp::Pause ||
                               issued.op == TimerCommandOp::Resume ||
                               issued.op == TimerCommandOp::Adjust;
    CHECK_MSG(!(accepted && needsUnlocked && before.sealed),
              "command accepted while controls are locked: " + label);

    // A session past its deadline or its share-link limit at the command's
    // time has expired, whether or not a loop pass recorded it yet. No
    // command may change it; one that reaches the timer releases it with the
    // reason the loop would have used.
    const bool overdueRun = before.state == TimerState::Running && now >= before.due;
    const bool overdueHold = before.state != TimerState::Open && before.hold &&
                             now >= before.holdAt;
    const bool valid = !issued.staleBoot && !issued.unauthorized && !issued.staleSession &&
                       !issued.pastWrap;
    if (overdueRun || overdueHold) {
      CHECK_MSG(!(accepted && issued.op != TimerCommandOp::Release),
                format("command applied to an expired session (due %llu, limit %llu, now %llu), ",
                       before.due, before.hold ? before.holdAt : 0, now) + label);
      const bool reachesTimer =
          valid && !before.sealed &&
          (issued.op == TimerCommandOp::Release || issued.op == TimerCommandOp::Resume ||
           (issued.op == TimerCommandOp::Adjust && issued.value != 0) ||
           (issued.op == TimerCommandOp::Pause && before.state == TimerState::Running &&
            settings.allowPause) ||
           (issued.op == TimerCommandOp::LockControls &&
            before.state == TimerState::Running && settings.allowControlLock));
      if (reachesTimer) {
        const ReleaseReason reason =
            overdueRun ? ReleaseReason::Expired : ReleaseReason::ShareLinkExpired;
        CHECK_MSG(!timer_.board().lockEngaged() && snap(timer_).state == TimerState::Open &&
                      snap(timer_).lastReleaseReason == reason,
                  "expired session not released by " + label);
      }
    }

    // Liveness: a valid request that opens the lock works, at that instant.
    if (valid && before.state != TimerState::Open && !before.sealed) {
      if (issued.op == TimerCommandOp::Release) {
        CHECK_MSG(issued.applied && !timer_.board().lockEngaged(),
                  "valid release did not open the lock: " + label);
      }
      if (issued.op == TimerCommandOp::Adjust && issued.value < 0 &&
          static_cast<int64_t>(before.remaining(now)) + issued.value <= 0) {
        CHECK_MSG((issued.applied || overdueRun || overdueHold) &&
                      !timer_.board().lockEngaged(),
                  "valid adjust to zero did not open the lock: " + label);
      }
    }

    if (accepted) applyToShadow(issued, before, settings, now);
    reconcile();
    checkOutputs();
  }

  void applyToShadow(const Issued& issued, const Shadow& before,
                     const sim::OwnerSettings& settings, uint64_t now) {
    switch (issued.op) {
      case TimerCommandOp::Start:
        CHECK(before.state == TimerState::Open);
        CHECK(issued.value > 0 && static_cast<uint32_t>(issued.value) <= kMax);
        CHECK(static_cast<uint32_t>(issued.value) <= settings.maxDurationMs);
        if (issued.link) CHECK(static_cast<uint64_t>(issued.value) <= issued.linkLifetime);
        shadow_.open();
        shadow_.state = TimerState::Running;
        shadow_.due = now + static_cast<uint64_t>(issued.value);
        emergencySeen_ = false;
        ++stats_.starts;
        CHECK(timer_.board().lockEngaged());
        break;
      case TimerCommandOp::Release:
        CHECK(before.state != TimerState::Open);
        // When the V2 backstop has already opened the lock, stop() first
        // records that timed release and the command still reports Applied;
        // reconcile() then has to justify the recorded reason.
        if (snap(timer_).lastReleaseReason != ReleaseReason::User) return;
        shadow_.open();
        ++stats_.userReleases;
        break;
      case TimerCommandOp::Pause:
        CHECK(before.state == TimerState::Running && settings.allowPause);
        CHECK(before.due > now);
        shadow_.pausedRemaining = before.due - now;
        shadow_.state = TimerState::Paused;
        break;
      case TimerCommandOp::Resume:
        CHECK(before.state == TimerState::Paused);
        shadow_.due = now + before.pausedRemaining;
        shadow_.state = TimerState::Running;
        break;
      case TimerCommandOp::Adjust: {
        CHECK(before.state != TimerState::Open);
        const int64_t adjusted = static_cast<int64_t>(before.remaining(now)) + issued.value;
        if (adjusted <= 0) {
          CHECK(snap(timer_).lastReleaseReason == ReleaseReason::AdjustedToZero);
          shadow_.open();
          return;
        }
        CHECK(adjusted <= static_cast<int64_t>(kMax));
        // Lengthening stays within the owner's limit; shortening is never refused.
        if (issued.value > 0) CHECK(adjusted <= static_cast<int64_t>(settings.maxDurationMs));
        if (issued.link && issued.value > 0) {
          CHECK(static_cast<uint64_t>(adjusted) <= issued.linkLifetime);
        }
        if (before.state == TimerState::Paused) {
          shadow_.pausedRemaining = static_cast<uint64_t>(adjusted);
        } else {
          shadow_.due = now + static_cast<uint64_t>(adjusted);
        }
        break;
      }
      case TimerCommandOp::LockControls:
        CHECK(before.state == TimerState::Running && settings.allowControlLock);
        shadow_.sealed = true;
        break;
      case TimerCommandOp::Identify:
        CHECK(before.state == TimerState::Open);
        return;
    }
    // TimerAuthorityControl: a link command that holds the session limits it.
    const bool holds = issued.op == TimerCommandOp::Start || issued.op == TimerCommandOp::Pause ||
                       issued.op == TimerCommandOp::LockControls ||
                       (issued.op == TimerCommandOp::Adjust && issued.value > 0);
    if (issued.link && holds) shadow_.limitHold(issued.linkExpiresAt);
  }

  void act() {
    const uint64_t pick = rng_.below(1000);
    if (pick < 600) {
      command();
    } else if (pick < 640) {
      setEmergency(!timer_.emergencyPressed());
    } else if (pick < 660) {
      if (!timer_.emergencyPressed()) {  // a contact shorter than a loop stall
        setEmergency(true);
        timer_.stall(rng_.between(1, 30));
        setEmergency(false);
      }
    } else if (pick < 675) {
      // The maximum timer length changes only while the timer is open (the
      // route refuses otherwise), to the ceiling or anything from 1 minute.
      sim::OwnerSettings next{rng_.percent(70), rng_.percent(70),
                              timer_.ownerSettings().maxDurationMs};
      if (timer_.timer().isOpen() && rng_.percent(40)) {
        next.maxDurationMs = rng_.percent(40)
            ? kMax : static_cast<uint32_t>(rng_.between(kMinute, kMax));
        ++stats_.limitChanges;
      }
      timer_.setOwnerSettings(next);
    } else if (pick < 680) {
      boot(static_cast<uint32_t>(rng_.below(3 * kSecond)));
    } else if (pick < 685) {
      boot(static_cast<uint32_t>(rng_.below(30 * kSecond)), true);
    } else if (pick < 700) {
      // Loop stall; on V2 a stall past 20 s is a watchdog reset.
      timer_.stall(rng_.percent(10) ? rng_.between(15 * kSecond, 30 * kSecond)
                                    : rng_.between(50, 5 * kSecond));
    } else if (pick < 730) {
      commandJustAfterDue();
    }
  }

  // The model's next timed release (deadline or share-link limit), or kNever.
  uint64_t nextDue() const {
    uint64_t next = VirtualTimer::kNever;
    if (shadow_.state == TimerState::Running) next = shadow_.due;
    if (shadow_.hold) next = std::min(next, shadow_.holdAt);
    return next;
  }

  // Loop passes stop just before the next timed release, and a command
  // arrives up to 250 ms after it (on V2, before or after the backstop).
  void commandJustAfterDue() {
    const uint64_t next = nextDue();
    const uint64_t now = timer_.board().now();
    if (!timer_.inputsSettled() || next == VirtualTimer::kNever || next <= now + 1) return;
    const uint64_t lead = 50 + margin();
    timer_.runUntil(next - 1, 10, next > now + 1 + lead ? next - 1 - lead : 0);
    timer_.stall(1 + rng_.below(250));
    command();
  }

  // Loop passes run for at least this long before each timed release, so a
  // release that comes early is seen rather than skipped over.
  uint64_t margin() { return rng_.below(3 * kSecond); }

  void advance() {
    static constexpr uint64_t kPeriods[] = {1, 5, 10, 50, 200, 1000, 3000};
    const uint64_t period = kPeriods[rng_.below(sizeof(kPeriods) / sizeof(kPeriods[0]))];
    const uint64_t pick = rng_.below(100);
    uint64_t gap = rng_.below(2 * kSecond);
    if (pick >= 60) gap = rng_.below(10 * kMinute);
    if (pick >= 90) gap = rng_.below(6 * kHour);
    if (pick >= 99) gap = rng_.below(30 * kHour);
    const uint64_t target = timer_.board().now() + gap;
    // Skip loop passes only where they provably change nothing: inputs
    // settled and before the model's next timed release. Re-plan after each
    // segment, since a release or reset changes what is next.
    while (timer_.board().now() < target) {
      const uint64_t now = timer_.board().now();
      uint64_t segmentEnd = target;
      uint64_t fastForward = 0;
      if (!timer_.inputsSettled()) {
        segmentEnd = std::min(target, now + 200 + period);
      } else {
        const uint64_t next = nextDue();
        if (next == VirtualTimer::kNever || next <= now) {
          fastForward = next == VirtualTimer::kNever ? target : 0;
          if (next != VirtualTimer::kNever) segmentEnd = std::min(target, now + kGrace + 2 * period);
        } else {
          // Passes before the release are skipped only up to a margin of
          // several periods plus a random few seconds before it.
          const uint64_t lead = 5 * period + margin();
          fastForward = next > now + lead ? next - lead : 0;
          segmentEnd = std::min(target, next + kGrace + 2 * period);
        }
      }
      timer_.runUntil(segmentEnd, period, fastForward);
    }
  }

  VirtualTimer timer_;
  Rng rng_;
  Stats& stats_;
  Shadow shadow_;
  bool inCommand_ = false;
  bool emergencySeen_ = false;
  size_t traceSeen_ = 0;
  uint64_t lastObservedPassAt_ = 0;
  uint32_t currentBoot_ = 0;
  uint32_t previousBoot_ = 0;
};

}  // namespace

namespace {
// A decimal or 0x-prefixed number, nothing else; exits on junk.
uint64_t environmentNumber(const char* name, const char* text, bool positive) {
  char* end = nullptr;
  errno = 0;
  // Base 10 unless 0x: a replayed seed such as 0571 must not read as octal.
  const bool hex = text[0] == '0' && (text[1] == 'x' || text[1] == 'X');
  const unsigned long long value = std::strtoull(hex ? text + 2 : text, &end, hex ? 16 : 10);
  if (text[0] < '0' || text[0] > '9' || end == text + (hex ? 2 : 0) || *end != '\0' ||
      errno != 0 || (hex && !std::isxdigit(static_cast<unsigned char>(text[2]))) ||
      (positive && value == 0)) {
    std::fprintf(stderr, "virtual timer: %s=\"%s\" is not a %snumber\n", name, text,
                 positive ? "positive " : "");
    std::exit(2);
  }
  std::fprintf(stderr, "virtual timer %s: %s=%llu from the environment\n", VARIANT, name, value);
  return value;
}
}  // namespace

void runSoak() {
  std::vector<uint64_t> seeds = {0x0571AE01, 0x0571AE02, 0x0571AE03,
                                 0x0571AE04, 0x0571AE05, 0x0571AE06};
  uint64_t steps = 50000;
  // OST_SIM_SEED replays one seed; OST_SIM_STEPS sets the steps per seed.
  if (const char* seed = std::getenv("OST_SIM_SEED")) seeds = {environmentNumber("OST_SIM_SEED", seed, false)};
  if (const char* count = std::getenv("OST_SIM_STEPS")) steps = environmentNumber("OST_SIM_STEPS", count, true);
  Stats stats;
  for (const uint64_t seed : seeds) {
    context = Context{};
    context.scenario = "soak";
    context.soak = true;
    context.seed = seed;
    Soak soak(seed, stats);
    soak.run(steps);
  }
  context = Context{};
  std::printf(
      "virtual timer %s: soak passed, %zu seeds x %llu steps, %.1f simulated days, "
      "%llu commands (%llu accepted, %llu starts), %llu expiries, %llu link limits, "
      "%llu emergency releases, %llu emergency presses, %llu boots (%llu near the "
      "millis wrap), %llu backstop releases, %llu limit changes\n",
      VARIANT, seeds.size(), static_cast<unsigned long long>(steps),
      static_cast<double>(stats.simulatedMs) / 86400000.0,
      static_cast<unsigned long long>(stats.commands),
      static_cast<unsigned long long>(stats.accepted),
      static_cast<unsigned long long>(stats.starts),
      static_cast<unsigned long long>(stats.expiries),
      static_cast<unsigned long long>(stats.linkExpiries),
      static_cast<unsigned long long>(stats.emergencyReleases),
      static_cast<unsigned long long>(stats.presses),
      static_cast<unsigned long long>(stats.resets),
      static_cast<unsigned long long>(stats.wraps),
      static_cast<unsigned long long>(stats.backstops),
      static_cast<unsigned long long>(stats.limitChanges));
}
