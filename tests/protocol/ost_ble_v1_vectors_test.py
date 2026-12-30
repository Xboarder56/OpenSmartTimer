#!/usr/bin/env python3
"""Verify the published ost-ble/1 crypto and binary golden vectors.

The crypto vectors are recomputed here from the published key material. The
1.1.0 frames (owner maximum, status bits 0x08/0x10, result codes above 12,
Wi-Fi state 5, events 30 and 31) are produced by the firmware's encoders in
tests/host/ble_control_protocol_test.cpp, which compares its output with this
file byte for byte (OST_PRINT_BLE_VECTORS=1 prints it). Result frames come from
the real BleControlProtocol; capabilities, status, event and system information
frames come from copies of the BluetoothApplication encoders, which do not
build on the host. check_encoder_copies() below fails unless those copies are
identical to src/BluetoothApplication.cpp, and every frame is also decoded
here against the layout in docs/BLUETOOTH.md.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import struct
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
VECTORS = json.loads(
    (ROOT / "tests" / "vectors" / "ost_ble_v1.json").read_text(encoding="utf-8")
)
FIRMWARE = ROOT / "src" / "BluetoothApplication.cpp"
FIRMWARE_HEADER = ROOT / "include" / "BluetoothApplication.h"
HOST_COPY = ROOT / "tests" / "host" / "ble_control_protocol_test.cpp"

sys.path.insert(0, str(Path(__file__).resolve().parent))
from virtual_timer_mirror_test import block, clean, normalize  # noqa: E402

# (firmware definition, host copy definition); one definition of each.
COPIED_FUNCTIONS = [
    (r"uint8_t stateCode\(TimerState state\)",) * 2,
    (r"uint8_t releaseReasonCode\(ReleaseReason reason\)",) * 2,
    (r"uint8_t eventCode\(TimerEventType type\)",) * 2,
    (r"uint8_t BluetoothApplication::connectionLimit\(\) const",
     r"uint8_t FrameMirror::connectionLimit\(\) const"),
    (r"void BluetoothApplication::updateStatusFrame\(uint32_t nowMs\)",
     r"void FrameMirror::updateStatusFrame\(uint32_t nowMs\)"),
    (r"void BluetoothApplication::updateEventFrame\(const TimerEvent& event,\s*bool truncated\)",
     r"void FrameMirror::updateEventFrame\(const TimerEvent& event,\s*bool truncated\)"),
    (r"void BluetoothApplication::updateSystemInfoFrame\(uint32_t nowMs\)",
     r"void FrameMirror::updateSystemInfoFrame\(uint32_t nowMs\)"),
    (r"void BluetoothApplication::writeUint32Le\(uint8_t\* destination,\s*uint32_t value\)",
     r"void FrameMirror::writeUint32Le\(uint8_t\* destination,\s*uint32_t value\)"),
]
COPIED_CONSTANTS = [
    "kStatusFrameSize", "kSystemInfoFrameSize", "kCapabilitiesFrameSize", "kEventFrameSize",
    "kNotificationRefreshMs", "kAuthenticationFrameSize", "kAuthenticationMacSize",
    "kControlFrameSize", "kControlResultFrameSize", "kControlMacSize", "kPairingWindowMs",
    "kOperationCapabilities", "kSecurityCapabilities",
]
CAPABILITIES = re.compile(
    r"memset\(capabilitiesFrame_, 0, sizeof\(capabilitiesFrame_\)\);.*?"
    r"capabilitiesFrame_\[23\] = kAuthenticationMacSize;", re.S)


def v2_source(text: str) -> str:
    """The SMART_TIMER_HARDWARE_V2 branch of BluetoothApplication.cpp."""
    source = clean(text)
    head, separator, _ = source.rpartition("\n#else")
    assert separator and "#if defined(SMART_TIMER_HARDWARE_V2)" in head
    return head


def only(pattern: re.Pattern[str] | str, text: str, what: str) -> str:
    found = re.findall(pattern, text)
    assert len(found) == 1, f"{len(found)} matches for {what}, expected 1"
    return normalize(found[0])


def check_encoder_copies() -> None:
    firmware = v2_source(FIRMWARE.read_text(encoding="utf-8"))
    copy = clean(HOST_COPY.read_text(encoding="utf-8"))
    for original, copied in COPIED_FUNCTIONS:
        assert normalize(block(firmware, original)) == normalize(block(copy, copied)), (
            f"{HOST_COPY.name} no longer matches {original} in {FIRMWARE.name}")
    header = clean(FIRMWARE_HEADER.read_text(encoding="utf-8"))
    for name in COPIED_CONSTANTS:
        pattern = rf"static constexpr \w+ {name} =[^;]*;"
        assert only(pattern, header, name) == only(pattern, copy, name), name
    assert only(CAPABILITIES, firmware, "capabilities") == only(CAPABILITIES, copy, "capabilities")
    check_top_level_in_begin(firmware)
    # loop() rewrites the owner maximum into the frame begin() wrote; the
    # owner-maximum vector comes from FrameMirror::refreshMaximum().
    loop = normalize(block(firmware, r"void BluetoothApplication::loop\(uint32_t nowMs, bool mutationsAllowed\)"))
    refresh = normalize(block(copy, r"void FrameMirror::refreshMaximum\(\)"))
    assert refresh.startswith("{ ") and refresh.endswith(" }")
    refresh_statements = refresh[2:-2]
    assert loop.count(refresh_statements) == 1, (
        f"{HOST_COPY.name} refreshMaximum() no longer matches the start of loop() in {FIRMWARE.name}")
    # Unconditional: the second statement of loop(), right after
    # serviceNetworkRecovery(), not inside any branch.
    assert loop.startswith("{ serviceNetworkRecovery(); " + refresh_statements + " "), (
        f"the owner-maximum rewrite is no longer the second statement of loop() in {FIRMWARE.name}")
    check_capabilities_writers(firmware, refresh_statements)


LITERALS = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'')


def check_top_level_in_begin(firmware: str) -> None:
    """The capabilities block runs unconditionally in begin().

    It must sit at brace depth 1 of begin()'s body (so not inside any braced
    if/else/for/while/switch or lambda) and start a statement, not follow a
    braceless if (...), else, for (...) or while (...).
    """
    body = LITERALS.sub('""', normalize(block(
        firmware, r"bool BluetoothApplication::begin\(uint32_t bootId\)")))
    found = list(CAPABILITIES.finditer(body))
    assert len(found) == 1, f"{len(found)} capabilities blocks in begin(), expected 1"
    before = body[:found[0].start()]
    depth = before.count("{") - before.count("}")
    assert depth == 1, f"capabilities block in begin() is at brace depth {depth}, expected 1"
    previous = before.rstrip()
    assert previous.endswith((";", "{", "}")) and not re.search(r"\belse$", previous), (
        "capabilities block in begin() follows a braceless control statement")


# The only other uses of capabilitiesFrame_ in the V2 firmware: reads.
CAPABILITIES_READS = [
    "uint8_t capabilities[sizeof(capabilitiesFrame_)];",
    "memcpy(capabilities, capabilitiesFrame_, sizeof(capabilities));",
]


def check_capabilities_writers(firmware: str, refresh_statements: str) -> None:
    """capabilitiesFrame_ is written only by the two pinned blocks.

    Removes the begin() capabilities block and the loop() rewrite (each exactly
    once), then the known reads; any mention left, whether a memcpy/memset,
    index, assignment, pointer arithmetic or alias, fails.
    """
    remaining = normalize(firmware)
    capabilities = only(CAPABILITIES, remaining, "capabilities")
    for pinned in (capabilities, refresh_statements):
        assert remaining.count(pinned) == 1, pinned[:60]
        remaining = remaining.replace(pinned, " ", 1)
    for read in CAPABILITIES_READS:
        assert remaining.count(read) == 1, read
        remaining = remaining.replace(read, " ", 1)
    leftover = [remaining[max(0, match.start() - 40):match.end() + 40]
                for match in re.finditer(r"\bcapabilitiesFrame_\b", remaining)]
    assert not leftover, f"unpinned use of capabilitiesFrame_ in {FIRMWARE.name}: {leftover}"
    for other in sorted((ROOT / "src").rglob("*.cpp")) + sorted((ROOT / "include").rglob("*.h")):
        if other not in (FIRMWARE, FIRMWARE_HEADER):
            assert "capabilitiesFrame_" not in other.read_text(encoding="utf-8"), other


def frame(key: str, size: int) -> bytes:
    value = bytes.fromhex(VECTORS[key])
    assert len(value) == size, key
    assert value[0] == 1, key
    return value


def u32(value: bytes, offset: int) -> int:
    return struct.unpack_from("<I", value, offset)[0]


def check_command(key: str, opcode: int, session_key: bytes, boot: int,
                  session: int, value_a: int) -> bytes:
    command = frame(key, 32)
    assert command[1] == opcode
    assert u32(command, 4) == boot
    assert u32(command, 8) == session
    assert struct.unpack_from("<i", command, 12)[0] == value_a
    assert u32(command, 16) == 0
    expected_mac = hmac.new(
        session_key, b"OST-CMD-v1" + command[:24], hashlib.sha256
    ).digest()[:8]
    assert hmac.compare_digest(expected_mac, command[24:]), key
    return command


def check_result(key: str, command: bytes, code: int, changed: int, state: int,
                 boot: int, session: int, remaining: int) -> None:
    result = frame(key, 20)
    assert result[1:4] == command[1:4], key  # opcode and request ID echoed
    assert result[4] == code, key
    assert result[5] == changed, key
    assert result[6] == state, key
    assert u32(result, 8) == boot, key
    assert u32(result, 12) == session, key
    assert u32(result, 16) == remaining, key


def check_owner_limit_vectors(session_key: bytes, boot: int) -> None:
    maximum = VECTORS["owner_maximum_ms"]
    assert 60_000 <= maximum < 86_400_000

    # Capabilities: only offset 4 differs from the factory default.
    default = frame("capabilities_frame_hex", 24)
    lowered = frame("owner_maximum_capabilities_frame_hex", 24)
    assert u32(lowered, 4) == maximum
    assert lowered[:4] == default[:4] and lowered[8:] == default[8:]

    # Event 31 max_duration_changed carries the new limit; the timer is open.
    event = frame("max_duration_changed_event_frame_hex", 20)
    assert event[1] == 31 and event[2] == 0 and event[3] == 0
    assert u32(event, 12) == maximum and u32(event, 16) == 0

    # A start above the owner's maximum is a value error, code 6.
    over = check_command("over_maximum_start_command_frame_hex", 0x10, session_key, boot, 0,
                         2 * maximum)
    check_result("over_maximum_start_result_frame_hex", over, 6, 0, 0, boot, 0, 0)
    start = check_command("owner_limits_start_command_frame_hex", 0x10, session_key, boot, 0,
                          600_000)
    check_result("owner_limits_start_result_frame_hex", start, 0, 1, 1, boot, 1, 600_000)

    # Status flags above 0x07: 0x08 pause switched off, 0x10 control locking
    # switched off, alongside 0x04 output energized.
    status = frame("controls_disabled_status_frame_hex", 20)
    assert status[1] == 1 and status[2] == 0x1C and status[3] == 0
    assert u32(status, 8) == 600_000 and u32(status, 16) == 1
    assert 0 < u32(status, 4) < 600_000

    # Result code 13 control_disabled: Pause refused, session unchanged.
    pause = check_command("control_disabled_pause_command_frame_hex", 0x12, session_key, boot,
                          1, 0)
    check_result("control_disabled_pause_result_frame_hex", pause, 13, 0, 1, boot, 1,
                 u32(frame("control_disabled_pause_result_frame_hex", 20), 16))
    # Adding time past the owner's maximum: code 9, nothing changed.
    adjust = check_command("over_maximum_adjust_command_frame_hex", 0x14, session_key, boot, 1,
                           maximum - 300_000)
    adjusted = frame("over_maximum_adjust_result_frame_hex", 20)
    check_result("over_maximum_adjust_result_frame_hex", adjust, 9, 0, 1, boot, 1,
                 u32(adjusted, 16))
    assert u32(adjusted, 16) + maximum - 300_000 > maximum

    # Event 30: "Update without pressing Reset" turned on (value 1).
    event = frame("ota_without_press_changed_event_frame_hex", 20)
    assert event[1] == 30 and event[2] == 1 and u32(event, 12) == 1 and u32(event, 16) == 1

    # System information: Wi-Fi state 5, temporarily disabled (Bluetooth only).
    info = frame("bluetooth_only_system_info_frame_hex", 44)
    assert info[2] == 5
    assert info[3] & 0x01 == 0 and info[3] & 0x30 == 0x30
    assert info[32:36] == bytes(4) and info[36] == 0 and info[43] == 0
    assert struct.unpack_from("<H", info, 40)[0] == 247


def main() -> int:
    key = bytes.fromhex(VECTORS["app_key_hex"])
    boot = VECTORS["boot_id"]
    challenge = bytes.fromhex(VECTORS["challenge_hex"])
    nonce = bytes.fromhex(VECTORS["authentication_client_nonce_hex"])
    payload = struct.pack("<I", boot) + challenge + nonce

    authentication = bytes([1, 1]) + nonce + hmac.new(
        key, b"OST-AUTH-v1" + payload, hashlib.sha256
    ).digest()[:14]
    assert authentication.hex() == VECTORS["authentication_frame_hex"]

    session_key = hmac.new(
        key, b"OST-SESSION-v1" + payload, hashlib.sha256
    ).digest()
    assert session_key.hex() == VECTORS["session_key_hex"]

    command = bytearray.fromhex(VECTORS["start_command_frame_hex"])
    assert len(command) == 32
    assert command[:2] == bytes([1, 0x10])
    assert struct.unpack_from("<H", command, 2)[0] == 0x1234
    assert struct.unpack_from("<I", command, 4)[0] == boot
    expected_mac = hmac.new(
        session_key, b"OST-CMD-v1" + command[:24], hashlib.sha256
    ).digest()[:8]
    assert hmac.compare_digest(expected_mac, command[24:])

    pending_key = bytes.fromhex(VECTORS["pending_pairing_key_hex"])
    pairing_nonce = bytes.fromhex(VECTORS["pairing_commit_client_nonce_hex"])
    pairing_commit = bytes([1, 2]) + pairing_nonce + hmac.new(
        pending_key,
        b"OST-PAIR-COMMIT-v1" + struct.pack("<I", boot) + pairing_nonce,
        hashlib.sha256,
    ).digest()[:14]
    assert pairing_commit.hex() == VECTORS["pairing_commit_frame_hex"]

    capabilities = bytes.fromhex(VECTORS["capabilities_frame_hex"])
    assert len(capabilities) == 24
    assert capabilities[:4] == bytes([1, 0xFF, 0xFF, 1])
    assert struct.unpack_from("<I", capabilities, 4)[0] == 86_400_000
    assert capabilities[16:] == bytes([32, 20, 20, 16, 20, 44, 8, 14])

    event = bytes.fromhex(VECTORS["truncated_emergency_event_frame_hex"])
    assert event[1] == 10
    assert event[3] & 0x04

    check_owner_limit_vectors(session_key, boot)
    check_encoder_copies()

    print("ost-ble/1 golden vectors passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
