#!/usr/bin/env python3
"""Fail when firmware the virtual timer reproduces changes.

src/main.cpp, src/DeadlineBackstop.cpp, src/WebApi.cpp and
src/BluetoothApplication.cpp are not built on the host, so tests/host/virtual_timer
copies their emergency interrupt, input debounce, setup and loop order, the
deadline backstop, the legacy routes' controller calls and the Bluetooth
command clock. This test pins those parts: whole function bodies as the
compiler sees them (lines spliced, comments and #if 0 removed, whitespace
normalised, one definition each), plus a text scan that no other code in
main.cpp drives a lock output. If one of them changes, update
tests/host/virtual_timer/VirtualTimer.cpp to match and then the stored copy
here.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]


TOKENS = re.compile(r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|/\*.*?\*/|//[^\n]*', re.S)
DEAD_IF = re.compile(r'#\s*if\s+(?:0|false)\b')
SPLICED_COMMENT = re.compile(r'//[^\n]*\\\n')


def strip_comments(text):
    """Remove C++ comments, leaving string and character literals intact."""
    return TOKENS.sub(lambda m: m.group(0) if m.group(0)[0] in '"\'' else ' ', text)


def strip_dead(text):
    """Drop #if 0 / #if false regions (keeping any #else branch)."""
    kept, depth = [], 0  # depth > 0: inside a dead region, counting nesting
    for line in text.split('\n'):
        directive = line.strip()
        if depth:
            if re.match(r'#\s*if', directive):
                depth += 1
            elif re.match(r'#\s*endif', directive):
                depth -= 1
            elif depth == 1 and re.match(r'#\s*(else|elif)', directive):
                depth = 0
            continue
        if DEAD_IF.match(directive):
            depth = 1
            continue
        kept.append(line)
    return '\n'.join(kept)


def clean(text):
    """The code the compiler sees: lines spliced, comments and #if 0 removed."""
    return strip_dead(strip_comments(text.replace('\\\n', '')))


def normalize(text):
    return ' '.join(strip_comments(text).split())


def block(source, header):
    """The brace-balanced body of the only definition matching the header regex.

    Pass clean() source: a second definition, or a copy in a comment or #if 0,
    fails here instead of being compared in place of the real one.
    """
    starts = []
    for match in re.finditer(header, source):
        brace = source.find('{', match.end())
        semicolon = source.find(';', match.end())
        if brace != -1 and (semicolon == -1 or brace < semicolon):
            starts.append(brace)
    if len(starts) != 1:
        raise AssertionError(f'{len(starts)} definitions of {header}, expected 1')
    start = starts[0]
    depth = 0
    for index in range(start, len(source)):
        if source[index] == '{':
            depth += 1
        elif source[index] == '}':
            depth -= 1
            if depth == 0:
                return source[start:index + 1]
    raise AssertionError(f'unbalanced braces after {header}')


# Stored copies (normalised) of what VirtualTimer.cpp reproduces.
ISR = (
    '{ #if defined(SMART_TIMER_HARDWARE_V2) const uint32_t mask = (1UL << '
    'Hardware::kLockPinA) | (1UL << Hardware::kLockIndicatorPin); if '
    '(Hardware::kLockActiveHigh) REG_WRITE(GPIO_OUT_W1TC_REG, mask); else '
    'REG_WRITE(GPIO_OUT_W1TS_REG, mask); #else static_assert(Hardware::kLockPinA '
    '< 16 && Hardware::kLockPinB < 16, "GPOC/GPOS address GPIO0-15"); const '
    'uint32_t mask = (1UL << Hardware::kLockPinA) | (1UL << Hardware::kLockPinB); '
    'if (Hardware::kLockActiveHigh) GPOC = mask; else GPOS = mask; #endif '
    'Hardware::emergencyLatched = true; }')
DEBOUNCER = (
    '{ uint8_t pin; bool raw = false; bool stable = false; uint32_t changedAtMs = '
    '0; bool update(uint32_t nowMs) { const bool next = digitalRead(pin) == '
    '(Hardware::kInputActiveHigh ? HIGH : LOW); if (next != raw) { raw = next; '
    'changedAtMs = nowMs; } if (stable != raw && nowMs - changedAtMs >= 35) { '
    'stable = raw; return true; } return false; } }')
# handlePhysicalInputs() up to and including the emergency decision.
EMERGENCY_INPUT = (
    '{ emergencyInput.update(nowMs); const bool latchedEdge = '
    'Hardware::consumeEmergencyLatch(); timerController.setEmergencyInputActive( '
    'latchedEdge || emergencyInput.stable || Hardware::emergencyInputActive(), '
    'nowMs);')
BACKSTOP_FIRE = (
    '{ bool due = false; portENTER_CRITICAL(&mux); if (armed && '
    'esp_timer_get_time() - targetUs >= 0) { armed = false; firedFlag = true; '
    '++firedTotal; due = true; } portEXIT_CRITICAL(&mux); if (!due) return; const '
    'uint32_t mask = (1UL << Hardware::kLockPinA) | (1UL << '
    'Hardware::kLockIndicatorPin); if (Hardware::kLockActiveHigh) '
    'REG_WRITE(GPIO_OUT_W1TC_REG, mask); else REG_WRITE(GPIO_OUT_W1TS_REG, mask); }')
BACKSTOP = {
    r'void onTimer\(void\*\)': BACKSTOP_FIRE,
    r'bool ensureTimer\(\)': (
        '{ if (timer != nullptr) return true; esp_timer_create_args_t args = {}; '
        'args.callback = &onTimer; args.dispatch_method = ESP_TIMER_TASK; args.name = '
        '"deadline"; return esp_timer_create(&args, &timer) == ESP_OK; }'),
    r'void armAt\(uint32_t releaseAtMs\)': (
        '{ const int32_t untilMs = static_cast<int32_t>(releaseAtMs - millis()); const '
        'int64_t delayUs = (static_cast<int64_t>(untilMs > 0 ? untilMs : 0) + '
        'kGraceMs) * 1000; portENTER_CRITICAL(&mux); armed = true; firedFlag = false; '
        'targetUs = esp_timer_get_time() + delayUs; portEXIT_CRITICAL(&mux); if '
        '(!ensureTimer()) { ++armFailures; return; } esp_timer_stop(timer); if '
        '(esp_timer_start_once(timer, static_cast<uint64_t>(delayUs)) != ESP_OK) { '
        '++armFailures; } }'),
    r'void cancel\(\)': (
        '{ portENTER_CRITICAL(&mux); armed = false; firedFlag = false; '
        'portEXIT_CRITICAL(&mux); if (timer != nullptr) esp_timer_stop(timer); }'),
    r'bool fired\(\)': '{ return firedFlag; }',
}

# The legacy HTTP routes call TimerController directly; VirtualTimer::legacy()
# makes the same calls (scenarioLegacyRoutes). Whole handler bodies, and no
# other WebApi.cpp code may call a changing controller method.
LEGACY_ROUTES = {
    '/setMagnetLock': (
        '{ if (!allowRequest(true)) { return; } const bool close = '
        'requestValue("t_state") == "1"; const uint32_t duration = '
        'parseUnsigned(requestValue("i_state")); if (close && '
        'timer_.emergencyInputActive()) { server_.send(409, "text/plain", '
        '"emergency input active"); return; } const TimerSnapshot before = '
        'timer_.snapshot(millis()); const bool legacyZeroAdjustment = close && '
        'duration == 0 && before.state != TimerState::Open && !before.sealed; const'
        ' bool success = close ? (legacyZeroAdjustment || '
        'timer_.setRemaining(duration, millis())) : timer_.stop(false, millis()); '
        'if (!success) { server_.send(409, "text/plain", '
        'timer_.snapshot(millis()).sealed ? "sealed" : "invalid"); return; } '
        'server_.send(200, "text/plain", close ? "closed" : "open"); }'),
    '/pause': (
        '{ if (allowRequest(true)) { const bool success = timer_.pause(millis()); '
        'const String response = success ? '
        'String(timer_.snapshot(millis()).remainingMs) + ";closed" : "failed"; '
        'server_.send(success ? 200 : 409, "text/plain", response); } }'),
    '/resume': (
        '{ if (allowRequest(true)) { const bool success = timer_.resume(millis()); '
        'const String response = success ? '
        'String(timer_.snapshot(millis()).remainingMs) + ";closed" : "failed"; '
        'server_.send(success ? 200 : 409, "text/plain", response); } }'),
    '/setLockMode': (
        '{ if (allowRequest(true)) { String value = requestValue("l_state"); if '
        '(value.length() == 0) { value = requestValue("lock_mode"); } const bool '
        'success = (value == "1" || value == "true") && timer_.setSealed(true, '
        'millis()); server_.send(success ? 200 : 409, "text/plain", success ? "OK" '
        ': "failed"); } }'),
}
LEGACY_HARNESS = ['c.setRemaining(ms, now)', 'c.stop(false, now)', 'c.pause(now)',
                  'c.resume(now)', 'c.setSealed(true, now)']
CHANGING_CALL = re.compile(r'timer_\.(?:setRemaining|stop|pause|resume|setSealed|adjust|start)\(')

# Order the harness reproduces: (what, function header, normalised fragment).
ORDER = [
    ('interrupt on the edge into the active level', r'void installEmergencyLatch\(\)',
     'attachInterrupt(digitalPinToInterrupt(Hardware::kEmergencyPin), '
     'emergencyEdgeIsr, Hardware::kInputActiveHigh ? RISING : FALLING);'),
    ('setup order: controller, then the interrupt', r'void setup\(\)',
     '{ timerController.begin(); installEmergencyLatch();'),
    ('saved switches applied at boot', r'void setup\(\)',
     'timerController.setControlPolicy(deviceConfig.pauseAllowed(), '
     'deviceConfig.controlLockAllowed());'),
    ('saved maximum timer length applied at boot', r'void setup\(\)',
     'timerController.setMaximumDurationMs(deviceConfig.maxDurationMs());'),
    ('loop order: inputs, then tick', r'void loop\(\)',
     'handlePhysicalInputs(nowMs); ResetTrace::mark(ResetTrace::kTimer); '
     'timerController.tick(nowMs);'),
]

# Anything in main.cpp, outside the pinned interrupt, that could drive a lock
# output. Deliberately broad: reads and volatile are banned too. Inputs are
# configured in Hardware.h; main.cpp has no pinMode.
GPIO_MESSAGE = (
    'Lock outputs are driven only by Hardware::writeLock(false) and the stored interrupt '
    'copy; put pin setup and reads in Hardware.h/.cpp, or if this is not a lock output, '
    'narrow GPIO_WRITES with a comment for review.')
GPIO_WRITES = (
    r'\bdigitalWrite\s*\(', r'\banalogWrite\s*\(', r'\bledc\w*', r'\bpinMode\s*\(',
    r'\bgpio_\w+\s*\(', r'\bGPIO\.', r'\bREG_\w+\s*\(', r'\w*PERI_REG\w*',
    r'\bGPO[SC]\b', r'\bGPIO_OUT\w*', r'\bW1T[SC]\b', r'\bvolatile\b',
    r'\breinterpret_cast\s*<[^>]*\*\s*>', r'\(\s*\w+\s*\*\s*\)\s*\(?\s*0x',
    r'\busing\s+(?:namespace\s+)?(?:::)?Hardware\b',
    r'\bnamespace\s+\w+\s*=\s*(?:::)?Hardware\b',
)

UPDATE = 'tests/host/virtual_timer/VirtualTimer.cpp and this test'


def bluetooth_clock_problem(source):
    """Why processControlCommand() does not run at the current millis(), or None."""
    body = normalize(block(clean(source), r'void BluetoothApplication::processControlCommand\('))
    fresh = body.find('nowMs = millis();')
    execute = body.find('controlProtocol_.execute( frame, authorized, nowMs,')
    if fresh == -1 or execute == -1 or fresh > execute:
        return f'processControlCommand() no longer reads millis() before execute(); update {UPDATE}'
    if len(re.findall(r'\bnowMs\s*[-+*/|&^]?=(?!=)', body)) != 1:
        return 'nowMs is reassigned again before use'
    return None


class VirtualTimerMirror(unittest.TestCase):
    FILES = ('src/main.cpp', 'src/DeadlineBackstop.cpp', 'src/BluetoothApplication.cpp',
             'src/WebApi.cpp')

    def setUp(self):
        self.raw = {name: (ROOT / name).read_text(encoding='utf-8') for name in self.FILES}
        self.main = clean(self.raw['src/main.cpp'])
        self.backstop = clean(self.raw['src/DeadlineBackstop.cpp'])

    def assertSame(self, actual, stored, what):
        self.assertEqual(actual, stored, f'{what} changed; update {UPDATE}')

    def test_no_hidden_code(self):
        # The comparisons read the code the compiler sees; refuse the
        # constructs that make that differ from what a reviewer sees.
        for name, text in self.raw.items():
            with self.subTest(name):
                self.assertIsNone(DEAD_IF.search(text), f'{name} has #if 0 or #if false')
                self.assertIsNone(SPLICED_COMMENT.search(text),
                                  f'{name} has a // comment continued by a backslash')

    def test_emergency_interrupt(self):
        self.assertSame(normalize(block(self.main, r'void IRAM_ATTR emergencyEdgeIsr\(\)')),
                        ISR, 'emergencyEdgeIsr()')

    def test_debounce(self):
        self.assertSame(normalize(block(self.main, r'struct DebouncedInput')),
                        DEBOUNCER, 'DebouncedInput')

    def test_emergency_part_of_physical_inputs(self):
        body = normalize(block(self.main, r'void handlePhysicalInputs\(uint32_t nowMs\)'))
        self.assertSame(body[:len(EMERGENCY_INPUT)], EMERGENCY_INPUT,
                        'the emergency part of handlePhysicalInputs()')

    def test_setup_and_loop_order(self):
        for what, header, fragment in ORDER:
            with self.subTest(what):
                self.assertTrue(fragment in normalize(block(self.main, header)),
                                f'{what} changed; update {UPDATE}')
        self.assertTrue(normalize(block(self.main, r'void setup\(\)')).startswith(ORDER[1][2]),
                        f'setup() no longer starts with the controller; update {UPDATE}')
        self.assertTrue('constexpr uint32_t kLoopWatchdogTimeoutMs = 20000;'
                        in normalize(self.main), 'V2 loop watchdog timeout changed')

    def test_setup_enables_the_loop_watchdog(self):
        setup = normalize(block(self.main, r'void setup\(\)'))
        self.assertTrue('#if defined(SMART_TIMER_HARDWARE_V2) enableLoopWatchdog(); #endif'
                        in setup, 'setup() no longer enables the V2 loop watchdog')

    def test_main_never_drives_a_lock_output(self):
        # Outside the interrupt (pinned above), main.cpp releases the lock
        # only through Hardware::writeLock(false) and writes no GPIO itself.
        # A textual scan of main.cpp only; other files are not covered.
        isr = block(self.main, r'void IRAM_ATTR emergencyEdgeIsr\(\)')
        rest = self.main.replace(isr, '{}')
        self.assertEqual(len(re.findall(r'\bwriteLock\b', rest)),
                         len(re.findall(r'\bHardware::writeLock\s*\(\s*false\s*\)', rest)),
                         f'src/main.cpp uses writeLock other than as Hardware::writeLock(false). '
                         f'{GPIO_MESSAGE}')
        for pattern in GPIO_WRITES:
            with self.subTest(pattern):
                match = re.search(pattern, rest)
                line = '' if match is None else rest[
                    rest.rfind('\n', 0, match.start()) + 1:rest.find('\n', match.start())].strip()
                self.assertFalse(match, f'src/main.cpp: {line!r} matches {pattern}. {GPIO_MESSAGE}')

    def test_deadline_backstop(self):
        for header, stored in BACKSTOP.items():
            with self.subTest(header):
                self.assertSame(normalize(block(self.backstop, header)), stored,
                                f'DeadlineBackstop {header}')

    def test_legacy_routes(self):
        source = clean(self.raw['src/WebApi.cpp'])
        spans = []
        for route, stored in LEGACY_ROUTES.items():
            with self.subTest(route):
                body = block(source, r'server_\.on\("' + re.escape(route) + '"')
                self.assertSame(normalize(body), stored, f'legacy route {route}')
                start = source.index(body)
                spans.append((start, start + len(body)))
        for match in CHANGING_CALL.finditer(source):
            line = source[source.rfind('\n', 0, match.start()) + 1:source.find('\n', match.start())]
            self.assertTrue(any(start <= match.start() < end for start, end in spans),
                            f'src/WebApi.cpp changes the timer outside the legacy routes and '
                            f'the authority: {line.strip()!r}; update {UPDATE}')
        harness = (ROOT / 'tests/host/virtual_timer_test.cpp').read_text(encoding='utf-8')
        scenario = normalize(block(clean(harness), r'void scenarioLegacyRoutes\(\)'))
        for call in LEGACY_HARNESS:
            with self.subTest(call):
                self.assertIn(call, scenario)

    def test_bluetooth_commands_use_the_current_time(self):
        # loop()'s nowMs predates the web loop; a Bluetooth command must run
        # at the current millis(), as VirtualTimer::ble() does, or settleDue()
        # cannot see a deadline that passed meanwhile.
        self.assertIsNone(bluetooth_clock_problem(self.raw['src/BluetoothApplication.cpp']))

    def test_bluetooth_clock_check_ignores_dead_code(self):
        source = self.raw['src/BluetoothApplication.cpp']
        line = '  nowMs = millis();\n'
        self.assertEqual(source.count(line), 1)
        for hidden in ('#if 0\n' + line + '#endif\n', '  // nowMs = millis();\n',
                       '  /* nowMs = millis(); */\n'):
            with self.subTest(hidden):
                self.assertIsNotNone(bluetooth_clock_problem(source.replace(line, hidden)))

    def test_harness_uses_the_same_constants(self):
        harness = (ROOT / 'tests/host/virtual_timer/VirtualTimer.h').read_text(encoding='utf-8')
        self.assertIn('kLoopWatchdogMs = 20000;', harness)
        self.assertIn('kDebounceMs = 35;', harness)


if __name__ == '__main__':
    unittest.main()
