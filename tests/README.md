# Firmware and app regression tests

Use `./scripts/check.sh all` from the repository root. CI invokes the same
runner so the local command and CI cannot silently diverge. No test here
connects to a physical timer.

| Folder | What it exercises | Group |
| --- | --- | --- |
| `host/` | Actual C++ controller, GPIO assertions, HTTP parser, BLE protocol/pairing policy, bounded SSE writes | `host` |
| `host/virtual_timer/` | Virtual timer: the real controller and command paths on a simulated board, with a seeded soak | `host` |
| `protocol/` | BLE vectors, board/transport guardrails, Pages packaging and release-metadata rejection tests | `host` |
| `vectors/` | Checked-in BLE protocol fixtures, not live keys | Fixture data |
| `web/` | Shared BLE transport plus real app functions with injected failures | `web` |
| `integration/` | Mock HTTP server and UI API contracts for V1/V2 | `integration` |

`host/Arduino.h` and `host/driver/gpio.h` are deliberate host-only stubs. They
must not enter the firmware include path. Host executables go under
`.pio/host-checks/`; source files and repository root stay free of build output.

Dependencies: C++17 compiler, Python 3.12 or newer and Node.js 24 or newer, plus
the hash-locked packages in root `requirements-dev.txt`. Set up once:

```sh
python3 -m venv tmp/check-venv
tmp/check-venv/bin/python -m pip install --require-hashes -r requirements-dev.txt
./scripts/check.sh all --python=tmp/check-venv/bin/python
```

An activated environment works with the ordinary `./scripts/check.sh all`
command. The runner never installs dependencies or skips a missing validator.
Integration tests bind temporary loopback ports and require permission to do so. They do
not contact a timer or the Internet. The runner suppresses Python bytecode
cache generation. No PlatformIO SDK is needed for these source tests.

New host test files are detected but require explicit dependency registration
in `scripts/check.sh`; unknown tests fail loudly instead of being skipped.
Python protocol/integration tests and browser `*_test.mjs` files are discovered
within their respective folders.

Physical-device verification remains separate; see
[Testing and verification](../docs/VALIDATION.md) and the
[hardware utilities](../tools/README.md). Relay tests are documented
[separately](../relay/tests/README.md); server tests do not prove hardware behavior.

## Virtual timer

`host/virtual_timer_test.cpp` runs the real `TimerController` and
`TimerCommandAuthority`, plus on V2 the real `BleControlProtocol` and relay
`TimerAuthorityControl`, on a simulated board (`host/virtual_timer/`). It is
built for V1 and V2 by `./scripts/check.sh host`. The board has a clock that
can cross the 32-bit `millis()` wrap, GPIO latches and pin modes, an emergency
input, warm resets and power loss. Every change of the lock output is recorded
with its time, and the tests assert on that record, not only on controller
state.

Commands reach the controller the way the firmware sends them:

- through `TimerCommandAuthority`, as the `/api/v1/timer/...` handlers,
  Bluetooth and the relay do;
- through the V2 Bluetooth and relay parsers, with their boot, session and
  link checks;
- directly, as the legacy HTTP routes in `WebApi.cpp` do (`/setMagnetLock`,
  `/pause`, `/resume`, `/setLockMode`). These meet only the controller's own
  checks, so the scenarios cover them separately, including while the
  emergency input is held. The mirror test below checks that each route still
  makes the controller calls the scenarios make.

`WebApi.cpp` itself is not built here.

The scenarios are modelled on the output, timer and emergency items of the
[post-install checks](../docs/INSTALLATION.md#post-install-checks), which
qualification records report as `physical_safety`:

- expiry on time, and staying released;
- emergency release while running, paused or with controls locked;
- an emergency edge that lands between `start()`'s check and its lock write;
- start refused while the input is held, and after a reset with it held;
- a reset mid-session booting released;
- duration limits;
- stale-boot, Bluetooth and relay rejections;
- the wrap;
- loop stalls (V2 deadline backstop and watchdog);
- commands that arrive after the deadline or a share-link limit but before
  the loop records it;
- valid releases (including of a paused session) on every path;
- share-link hold limits.

A seeded soak then runs random commands, emergency presses, stalls and resets
(some booting just before the `millis()` wrap) over thousands of simulated
days. It checks the output, and every output change since the previous check,
after each simulated loop pass, interrupt, backstop firing, command and boot.
The check is against the soak's own record of when a session started, its
deadline and its share-link limit. That record is kept by the test and decides
independently, for example, that any command arriving after the deadline must
find the lock released. It is not a second implementation of the timer rules.
Idle stretches are skipped without simulating each loop pass. Each skip stops
five loop periods plus a random 0 to 3 seconds before the next deadline or
limit, so early and late releases are still seen. On failure it prints the seed.

The soak reads three environment variables. Each prints a line when set, and
the run stops with an error on a malformed value:

- `OST_SIM_SEED=<n>`, decimal or `0x` hex, replays one seed;
- `OST_SIM_STEPS=<n>`, at least 1, sets the steps per seed (default 50000);
- `OST_SIM_SOAK_ONLY=1` skips the scenarios.

`src/main.cpp` and `src/DeadlineBackstop.cpp` cannot be built on the host.
The harness therefore copies these parts of them:

- the emergency interrupt;
- the input debounce and the emergency part of `handlePhysicalInputs()`;
- setup and loop order;
- the V2 loop watchdog;
- the V2 backstop: `armAt()`, `cancel()`, `fired()`, `ensureTimer()` and
  `onTimer()`.

`protocol/virtual_timer_mirror_test.py` fails when any of those changes:

- It compares whole function bodies, as the compiler sees them: lines joined
  at a trailing backslash, comments and `#if 0` blocks removed, whitespace
  normalised. Each compared function must have exactly one definition.
- It fails on any `#if 0` or `#if false`, or a `//` comment ending in a
  backslash, in `main.cpp`, `DeadlineBackstop.cpp`, `BluetoothApplication.cpp`
  and `WebApi.cpp`.
- The order checks look inside `installEmergencyLatch()`, `setup()` and
  `loop()`.
- It compares the whole bodies of the legacy HTTP routes (`/setMagnetLock`,
  `/pause`, `/resume`, `/setLockMode`), requires every other changing
  controller call in `WebApi.cpp` to sit inside one of them, and checks that
  `BluetoothApplication` runs a command at the current `millis()`.
- It scans `main.cpp`, and only `main.cpp`, outside the interrupt: the only
  `writeLock` allowed is `Hardware::writeLock(false)`, and `using` or
  namespace aliases of `Hardware` are refused. Every other kind of pin access
  is refused too, reads included, whether or not it touches a lock pin:
  `volatile`, raw-address pointer casts, `digitalWrite`, `analogWrite`, LEDC,
  `pinMode`, any
  `gpio_*()` call, and register macros and names. The exception is
  `digitalRead`, which the input debounce uses. This is a textual scan, not
  proof.

For the backstop, the arm and cancel calls are the real controller's. The
esp_timer that fires them is a model, tied to the firmware only by that
comparison.

What it shows: under simulated time, inputs and resets, the shared timer
rules and the command paths built here release the lock output when they
should, and engage it only while a session may hold it. What it does not cover:

- the shipped image bytes, the Arduino/ESP-IDF SDK, Wi-Fi or the Bluetooth
  stack;
- the HTTP handlers themselves;
- interrupt latency, or a V2 interrupt deferred during a flash write;
- real GPIO reset states, solenoid or power behaviour.

An undriven lock pin is assumed to be released. That assumes nothing pulls
the lock nets up while the pin floats, which has not been checked against
either board's schematic.

A controller that does not cancel the backstop in `begin()` cannot be told
apart here. A real reset also stops the esp_timer, and the simulated boot
resets the host fake the same way.

The virtual timer does not replace the physical checks in
[Testing and verification](../docs/VALIDATION.md).

## API contract checks

`integration/api_contract.py` shares an explicit method/path-to-schema map
across the V1/V2 preview tests. Successes, errors, preconditions, duplicate
mutations and SSE status are validated with Draft 2020-12. Accepted JSON
requests are also checked where a request schema exists. Unknown successful
test routes fail until a mapping is added. `schema_contract_test.py` checks
schema definitions/references and compatibility regressions, including
Bluetooth-only state, optional/null IDs, extensible errors and AP settings.

All schema references resolve from the repository without network access.
These tests validate mocks and clearly labeled synthetic examples; they do
not establish what a physical firmware image emitted. Validate a saved capture
locally with the environment above:

```sh
tmp/check-venv/bin/python tests/integration/api_contract.py status /path/to/reply.json
```

See [schema coverage and limits](../docs/schemas/local/README.md#validation-and-coverage-limits).
