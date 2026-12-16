import Foundation
import OSTKitFixtures
import Testing
@testable import OSTProtocol

/// The 1.1.0 owner-limit and settings vectors in tests/vectors/ost_ble_v1.json,
/// asserted field by field.
///
/// Expected values come from the file's own decoded field (`owner_maximum_ms`)
/// or from the byte layouts and code tables in docs/BLUETOOTH.md, never from
/// the decoders under test: result codes 6 invalid_duration,
/// 9 maximum_duration_reached and 13 control_disabled; event types 30
/// ("Update without pressing Reset" changed, value 1 on, 0 off) and 31
/// (maximum timer length changed, value the new limit); status flags 0x08
/// pause switched off and 0x10 control locking switched off; Wi-Fi state 5
/// temporarily disabled (Bluetooth only).
@Suite struct OwnerLimitVectorTests {
    let vectors: [String: Any]

    init() throws {
        vectors = try Fixtures.object(at: Fixtures.vectorURL("ost_ble_v1.json"))
    }

    func hex(_ key: String) throws -> Data {
        guard let text = vectors[key] as? String else { throw FixtureError("missing \(key)") }
        return try Fixtures.hex(text)
    }

    var bootID: UInt32 { UInt32(vectors["boot_id"] as! Int) }
    var ownerMaximumMS: UInt32 { UInt32(vectors["owner_maximum_ms"] as! Int) }

    /// Every 1.1.0 key. Each one is asserted by a test below.
    static let keys: Set<String> = [
        "owner_maximum_ms", "owner_maximum_capabilities_frame_hex", "max_duration_changed_event_frame_hex",
        "over_maximum_start_command_frame_hex", "over_maximum_start_result_frame_hex",
        "owner_limits_start_command_frame_hex", "owner_limits_start_result_frame_hex",
        "controls_disabled_status_frame_hex", "control_disabled_pause_command_frame_hex",
        "control_disabled_pause_result_frame_hex", "over_maximum_adjust_command_frame_hex",
        "over_maximum_adjust_result_frame_hex", "ota_without_press_changed_event_frame_hex",
        "bluetooth_only_system_info_frame_hex",
    ]

    @Test func everyKeyIsPresent() {
        let missing = Self.keys.filter { vectors[$0] == nil }
        #expect(missing.isEmpty, "1.1.0 vectors missing: \(missing.sorted())")
    }

    /// Little-endian `uint32` at a documented offset, read without the decoders.
    func rawUInt32(_ frame: Data, at offset: Int) -> UInt32 {
        (0..<4).reduce(UInt32(0)) { $0 | UInt32(frame[frame.startIndex + offset + $1]) << (8 * UInt32($1)) }
    }

    @Test func ownerMaximumCapabilities() throws {
        let frame = try hex("owner_maximum_capabilities_frame_hex")
        #expect(rawUInt32(frame, at: 4) == ownerMaximumMS)  // capabilities offset 4
        let capabilities = try BLECapabilities(frame: frame)
        #expect(capabilities.maximumDurationMS == ownerMaximumMS)
        #expect(capabilities.inboundConnectionLimit == 1)
        #expect(capabilities.statusIntervalMS == 15_000 && capabilities.pairingWindowMS == 120_000)
        #expect(capabilities.eventHistoryCapacity == 16)
    }

    @Test func maximumDurationChangedEvent() throws {
        let frame = try hex("max_duration_changed_event_frame_hex")
        #expect(frame[frame.startIndex + 1] == 31)
        let event = try BLEEvent(frame: frame)
        #expect(event.code == 31 && event.kind == .maxDurationChanged)
        #expect(event.valueMS == Int32(ownerMaximumMS))
        #expect(event.state == .open && event.flags == 0)
        #expect(event.eventID == 2 && event.uptimeMS == 1000 && event.sessionSequence == 0)
    }

    @Test func updateWithoutPressChangedEvent() throws {
        let frame = try hex("ota_without_press_changed_event_frame_hex")
        #expect(frame[frame.startIndex + 1] == 30)
        let event = try BLEEvent(frame: frame)
        #expect(event.code == 30 && event.kind == .otaWithoutPressChanged)
        #expect(event.valueMS == 1)  // switched on
        #expect(event.state == .running && event.flags == 0)
        #expect(event.eventID == 4 && event.uptimeMS == 6000 && event.sessionSequence == 1)
    }

    /// Rebuilds a command from its documented fields and the session key,
    /// compares every byte with the vector, then parses the vector back.
    func expectCommand(_ key: String, opcode: BLECommandOpcode, requestID: UInt16, sessionSequence: UInt32,
                       valueA: Int32, counter: UInt32) throws {
        let expected = try hex(key)
        let sessionKey = try hex("session_key_hex")
        let rebuilt = try BLECommand(opcode: opcode, requestID: requestID, bootID: bootID,
                                     sessionSequence: sessionSequence, valueA: valueA)
            .frame(sessionKey: sessionKey, counter: counter)
        #expect(rebuilt.hexString == expected.hexString, "\(key)")
        let (command, parsedCounter) = try BLECommand.parse(frame: expected, sessionKey: sessionKey)
        #expect(command.opcode == opcode && command.requestID == requestID && command.bootID == bootID, "\(key)")
        #expect(command.sessionSequence == sessionSequence && command.valueA == valueA && command.valueB == 0)
        #expect(parsedCounter == counter, "\(key)")
    }

    func expectResult(_ key: String, opcode: BLECommandOpcode, requestID: UInt16, code: UInt8, changed: Bool,
                      state: BLETimerState, sessionSequence: UInt32, remainingMS: UInt32) throws {
        let frame = try hex(key)
        #expect(frame[frame.startIndex + 4] == code, "\(key)")  // result offset 4
        let result = try BLEResult(frame: frame)
        #expect(result.opcode == opcode.rawValue && result.requestID == requestID, "\(key)")
        #expect(result.code.byte == code, "\(key)")
        #expect(result.changed == changed && !result.duplicate, "\(key)")
        #expect(result.state == state && result.releaseReason == .boot && result.bootID == bootID, "\(key)")
        #expect(result.sessionSequence == sessionSequence && result.remainingMS == remainingMS, "\(key)")
    }

    @Test func overMaximumStartIsRefused() throws {
        // Two hours, above the owner's maximum.
        #expect(7_200_000 > ownerMaximumMS)
        try expectCommand("over_maximum_start_command_frame_hex", opcode: .start, requestID: 0x2001,
                          sessionSequence: 0, valueA: 7_200_000, counter: 2)
        try expectResult("over_maximum_start_result_frame_hex", opcode: .start, requestID: 0x2001, code: 6,
                         changed: false, state: .open, sessionSequence: 0, remainingMS: 0)
        #expect(try BLEResult(frame: hex("over_maximum_start_result_frame_hex")).code == .invalidDuration)
    }

    @Test func startWithinOwnerLimits() throws {
        try expectCommand("owner_limits_start_command_frame_hex", opcode: .start, requestID: 0x2002,
                          sessionSequence: 0, valueA: 600_000, counter: 3)
        try expectResult("owner_limits_start_result_frame_hex", opcode: .start, requestID: 0x2002, code: 0,
                         changed: true, state: .running, sessionSequence: 1, remainingMS: 600_000)
    }

    @Test func controlsDisabledStatus() throws {
        let frame = try hex("controls_disabled_status_frame_hex")
        #expect(frame[frame.startIndex + 2] == 0x1c)  // energized 0x04 | pause off 0x08 | locking off 0x10
        let status = try BLELiveStatus(frame: frame)
        #expect(!status.pauseAllowed && !status.controlLockAllowed)
        #expect(status.outputEnergized && !status.controlsLocked && !status.emergencyActive)
        #expect(status.unknownFlags == 0)
        #expect(status.state == .running && status.releaseReason == .boot)
        #expect(status.remainingMS == 599_000 && status.sessionDurationMS == 600_000)
        #expect(status.eventRevision == 3 && status.sessionSequence == 1)
    }

    @Test func eachOwnerSwitchOnItsOwn() throws {
        var frame = try hex("controls_disabled_status_frame_hex")
        frame[frame.startIndex + 2] = 0x08
        var status = try BLELiveStatus(frame: frame)
        #expect(!status.pauseAllowed && status.controlLockAllowed && !status.outputEnergized)
        frame[frame.startIndex + 2] = 0x10
        status = try BLELiveStatus(frame: frame)
        #expect(status.pauseAllowed && !status.controlLockAllowed)
    }

    @Test func pauseSwitchedOffIsRefused() throws {
        try expectCommand("control_disabled_pause_command_frame_hex", opcode: .pause, requestID: 0x2003,
                          sessionSequence: 1, valueA: 0, counter: 4)
        try expectResult("control_disabled_pause_result_frame_hex", opcode: .pause, requestID: 0x2003, code: 13,
                         changed: false, state: .running, sessionSequence: 1, remainingMS: 598_000)
        #expect(try BLEResult(frame: hex("control_disabled_pause_result_frame_hex")).code == .controlDisabled)
    }

    @Test func overMaximumAdjustIsRefused() throws {
        try expectCommand("over_maximum_adjust_command_frame_hex", opcode: .adjust, requestID: 0x2004,
                          sessionSequence: 1, valueA: 3_300_000, counter: 5)
        try expectResult("over_maximum_adjust_result_frame_hex", opcode: .adjust, requestID: 0x2004, code: 9,
                         changed: false, state: .running, sessionSequence: 1, remainingMS: 597_500)
        #expect(try BLEResult(frame: hex("over_maximum_adjust_result_frame_hex")).code == .maximumDurationReached)
    }

    @Test func bluetoothOnlySystemInformation() throws {
        let frame = try hex("bluetooth_only_system_info_frame_hex")
        #expect(frame[frame.startIndex + 2] == 5)  // Wi-Fi state offset 2
        let info = try BLESystemInformation(frame: frame)
        #expect(info.wifiState == .temporarilyDisabled)
        #expect(info.resetReason == .powerOn)
        #expect(info.flags == 0x38)  // station retry paused, BLE connected, app authenticated
        #expect(info.uptimeMS == 7000 && info.freeHeapBytes == 61_440 && info.largestFreeBlockBytes == 40_960)
        #expect(info.minimumFreeHeapBytes == 51_200 && info.applicationBytes == 1_572_864)
        #expect(info.updateCapacityBytes == 1_966_080 && info.flashBytes == 4_194_304)
        #expect(info.stationIPv4 == [0, 0, 0, 0] && info.stationRSSI == 0)
        #expect(info.accessPointClients == 0 && info.accessPointClientLimit == 0)
        #expect(info.heapFragmentationPercent == 33 && info.bluetoothMTU == 247 && info.bluetoothRSSI == -60)
    }
}
