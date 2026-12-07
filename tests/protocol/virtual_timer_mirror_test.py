#!/usr/bin/env python3
"""Fail when src/main.cpp changes a part the virtual timer reproduces.

src/main.cpp cannot be built on the host, so tests/host/virtual_timer copies
its emergency interrupt, input debounce, setup and loop order. If one of these
lines changes, update tests/host/virtual_timer/VirtualTimer.cpp to match and
then this list.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]

# Each entry: what the harness relies on, and the exact source text.
MIRRORED = [
    ('interrupt drives lock A and the indicator (V2) off',
     'const uint32_t mask = (1UL << Hardware::kLockPinA) | (1UL << Hardware::kLockIndicatorPin);'),
    ('interrupt drives lock A and B (V1) off',
     'const uint32_t mask = (1UL << Hardware::kLockPinA) | (1UL << Hardware::kLockPinB);'),
    ('interrupt latches the edge', 'Hardware::emergencyLatched = true;\n}'),
    ('interrupt on the edge into the active level',
     'Hardware::kInputActiveHigh ? RISING : FALLING);'),
    ('35 ms debounce', 'if (stable != raw && nowMs - changedAtMs >= 35) {'),
    ('debouncer starts inactive', 'bool raw = false;\n  bool stable = false;\n  uint32_t changedAtMs = 0;'),
    ('emergency combine',
     'const bool latchedEdge = Hardware::consumeEmergencyLatch();\n'
     '  timerController.setEmergencyInputActive(\n'
     '      latchedEdge || emergencyInput.stable || Hardware::emergencyInputActive(),\n'
     '      nowMs);'),
    ('setup order', 'timerController.begin();\n  installEmergencyLatch();'),
    ('saved switches applied at boot',
     'timerController.setControlPolicy(deviceConfig.pauseAllowed(),\n'
     '                                   deviceConfig.controlLockAllowed());'),
    ('loop order',
     'handlePhysicalInputs(nowMs);\n  ResetTrace::mark(ResetTrace::kTimer);\n'
     '  timerController.tick(nowMs);'),
    ('V2 loop watchdog', 'constexpr uint32_t kLoopWatchdogTimeoutMs = 20000;'),
]


class VirtualTimerMirror(unittest.TestCase):
    def test_main_cpp_still_matches_the_harness(self):
        source = (ROOT / 'src/main.cpp').read_text(encoding='utf-8')
        for what, text in MIRRORED:
            with self.subTest(what):
                self.assertIn(text, source, f'{what}: src/main.cpp changed; update '
                              'tests/host/virtual_timer/VirtualTimer.cpp and this test')
        # main.cpp never energizes the lock itself; its one writeLock call
        # (factory reset) releases it. The harness models no other writer.
        self.assertEqual(re.findall(r'Hardware::writeLock\((\w+)\)', source), ['false'])

    def test_harness_uses_the_same_constants(self):
        harness = (ROOT / 'tests/host/virtual_timer/VirtualTimer.h').read_text(encoding='utf-8')
        self.assertIn('kLoopWatchdogMs = 20000;', harness)
        self.assertIn('kDebounceMs = 35;', harness)


if __name__ == '__main__':
    unittest.main()
