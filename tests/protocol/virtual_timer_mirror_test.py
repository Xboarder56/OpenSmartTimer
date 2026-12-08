#!/usr/bin/env python3
"""Fail when firmware the virtual timer reproduces changes.

src/main.cpp and src/DeadlineBackstop.cpp cannot be built on the host, so
tests/host/virtual_timer copies their emergency interrupt, input debounce,
setup and loop order, and the deadline backstop's timing and pin writes. This
test pins those parts: whole function bodies, compared after removing comments
and normalising whitespace, plus rules that no other code in main.cpp drives
a lock output. If one of them changes, update
tests/host/virtual_timer/VirtualTimer.cpp to match and then the stored copy
here.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]


TOKENS = re.compile(r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|/\*.*?\*/|//[^\n]*', re.S)


def strip_comments(text):
    """Remove C++ comments, leaving string and character literals intact."""
    return TOKENS.sub(lambda m: m.group(0) if m.group(0)[0] in '"\'' else ' ', text)


def normalize(text):
    return ' '.join(strip_comments(text).split())


def block(source, header):
    """The brace-balanced block after the first match of the header regex."""
    match = re.search(header, source)
    if match is None:
        raise AssertionError(f'not found: {header}')
    start = source.index('{', match.end())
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
BACKSTOP_DELAY = (
    'const int32_t untilMs = static_cast<int32_t>(releaseAtMs - millis()); const '
    'int64_t delayUs = (static_cast<int64_t>(untilMs > 0 ? untilMs : 0) + '
    'kGraceMs) * 1000;')

# Order the harness reproduces, as normalised fragments.
ORDER = [
    ('interrupt on the edge into the active level',
     'attachInterrupt(digitalPinToInterrupt(Hardware::kEmergencyPin), '
     'emergencyEdgeIsr, Hardware::kInputActiveHigh ? RISING : FALLING);'),
    ('setup order: controller, then the interrupt',
     'void setup() { timerController.begin(); installEmergencyLatch();'),
    ('saved switches applied at boot',
     'timerController.setControlPolicy(deviceConfig.pauseAllowed(), '
     'deviceConfig.controlLockAllowed());'),
    ('loop order: inputs, then tick',
     'handlePhysicalInputs(nowMs); ResetTrace::mark(ResetTrace::kTimer); '
     'timerController.tick(nowMs);'),
    ('V2 loop watchdog', 'constexpr uint32_t kLoopWatchdogTimeoutMs = 20000;'),
]

UPDATE = 'tests/host/virtual_timer/VirtualTimer.cpp and this test'


class VirtualTimerMirror(unittest.TestCase):
    def setUp(self):
        self.main = (ROOT / 'src/main.cpp').read_text(encoding='utf-8')
        self.backstop = (ROOT / 'src/DeadlineBackstop.cpp').read_text(encoding='utf-8')

    def assertSame(self, actual, stored, what):
        self.assertEqual(actual, stored, f'{what} changed; update {UPDATE}')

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
        source = normalize(self.main)
        for what, fragment in ORDER:
            with self.subTest(what):
                self.assertTrue(fragment in source, f'{what} changed; update {UPDATE}')

    def test_setup_enables_the_loop_watchdog(self):
        setup = normalize(block(self.main, r'void setup\(\)'))
        self.assertTrue('#if defined(SMART_TIMER_HARDWARE_V2) enableLoopWatchdog(); #endif'
                        in setup, 'setup() no longer enables the V2 loop watchdog')

    def test_main_never_drives_a_lock_output(self):
        # Outside the interrupt (pinned above), main.cpp releases the lock
        # only through Hardware::writeLock(false) and writes no GPIO itself.
        isr = block(self.main, r'void IRAM_ATTR emergencyEdgeIsr\(\)')
        rest = strip_comments(self.main.replace(isr, '{}'))
        self.assertEqual(re.findall(r'Hardware::writeLock\(([^)]*)\)', rest), ['false'])
        for pattern in (r'\bdigitalWrite\s*\(', r'\bgpio_set_level\s*\(', r'\bREG_WRITE\s*\(',
                        r'\bREG_SET_BIT\s*\(', r'\bGPO[SC]\b', r'\bGPIO_OUT\w*',
                        r'\bW1T[SC]\b', r'\bgpio_ll_\w+', r'\bGPIO\.out'):
            with self.subTest(pattern):
                self.assertIsNone(re.search(pattern, rest),
                                  f'src/main.cpp writes GPIO outside emergencyEdgeIsr(): {pattern}')

    def test_deadline_backstop(self):
        self.assertSame(normalize(block(self.backstop, r'void onTimer\(void\*\)')),
                        BACKSTOP_FIRE, 'DeadlineBackstop onTimer()')
        arm = normalize(block(self.backstop, r'void armAt\(uint32_t releaseAtMs\)'))
        self.assertTrue(BACKSTOP_DELAY in arm, f'DeadlineBackstop::armAt() delay changed; update {UPDATE}')

    def test_bluetooth_commands_use_the_current_time(self):
        # loop()'s nowMs predates the web loop; a Bluetooth command must run
        # at the current millis(), as VirtualTimer::ble() does, or settleDue()
        # cannot see a deadline that passed meanwhile.
        source = (ROOT / 'src/BluetoothApplication.cpp').read_text(encoding='utf-8')
        body = normalize(block(source, r'void BluetoothApplication::processControlCommand\('))
        fresh = body.find('nowMs = millis();')
        execute = body.find('controlProtocol_.execute( frame, authorized, nowMs,')
        self.assertTrue(fresh != -1 and execute != -1 and fresh < execute,
                        'processControlCommand() no longer reads millis() before execute(); '
                        f'update {UPDATE}')
        self.assertEqual(body.count('nowMs ='), 1, 'nowMs is reassigned again before use')

    def test_harness_uses_the_same_constants(self):
        harness = (ROOT / 'tests/host/virtual_timer/VirtualTimer.h').read_text(encoding='utf-8')
        self.assertIn('kLoopWatchdogMs = 20000;', harness)
        self.assertIn('kDebounceMs = 35;', harness)


if __name__ == '__main__':
    unittest.main()
