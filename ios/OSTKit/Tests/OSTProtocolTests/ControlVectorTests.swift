import Foundation
import OSTKitFixtures
import Testing
@testable import OSTProtocol

/// tests/vectors/ost_ble_v1.json, the reference for the Bluetooth control
/// protocol. Every `*_hex` key must be claimed by a check here, so a vector
/// added to the file is either decoded by name or fails the run until a
/// check is added for it.
@Suite struct ControlVectorTests {
    let vectors: [String: Any]

    init() throws {
        vectors = try Fixtures.object(at: Fixtures.vectorURL("ost_ble_v1.json"))
    }

    func hex(_ key: String) throws -> Data {
        guard let text = vectors[key] as? String else { throw FixtureError("missing \(key)") }
        return try Fixtures.hex(text)
    }

    var bootID: UInt32 { UInt32(vectors["boot_id"] as! Int) }

    /// Keys checked by recomputing them from the inputs.
    static let recomputed: Set<String> = [
        "authentication_frame_hex", "session_key_hex", "start_command_frame_hex", "pairing_commit_frame_hex",
        // 1.1.0, rebuilt byte for byte in OwnerLimitVectorTests.swift.
        "over_maximum_start_command_frame_hex", "owner_limits_start_command_frame_hex",
        "control_disabled_pause_command_frame_hex", "over_maximum_adjust_command_frame_hex",
    ]
    /// Inputs to the recomputation.
    static let inputs: Set<String> = [
        "app_key_hex", "challenge_hex", "authentication_client_nonce_hex",
        "pending_pairing_key_hex", "pairing_commit_client_nonce_hex",
    ]

    @Test func protocolHeader() {
        #expect(vectors["protocol"] as? String == "ost-ble/1")
        #expect(vectors["byte_order"] as? String == "little-endian")
    }

    @Test func authenticationAndSessionKey() throws {
        let (frame, sessionKey) = try BLEControl.authenticate(
            appKey: hex("app_key_hex"), bootID: bootID, challengeNonce: hex("challenge_hex"),
            clientNonce: hex("authentication_client_nonce_hex"))
        #expect(frame.hexString == (try hex("authentication_frame_hex")).hexString)
        #expect(sessionKey.hexString == (try hex("session_key_hex")).hexString)
    }

    @Test func startCommandFrame() throws {
        let expected = try hex("start_command_frame_hex")
        let sessionKey = try hex("session_key_hex")
        let (command, counter) = try BLECommand.parse(frame: expected, sessionKey: sessionKey)
        #expect(command.opcode == .start)
        #expect(command.requestID == 0x1234)
        #expect(command.bootID == bootID)
        #expect(command.sessionSequence == 0)
        #expect(command.valueA == 600_000)
        #expect(counter == 1)
        // Rebuilding the same command reproduces every byte.
        let rebuilt = try BLECommand(opcode: .start, requestID: 0x1234, bootID: bootID, sessionSequence: 0,
                                     valueA: 600_000).frame(sessionKey: sessionKey, counter: 1)
        #expect(rebuilt.hexString == expected.hexString)
    }

    @Test func startCommandWithWrongKeyIsRefused() throws {
        var key = try hex("session_key_hex")
        key[key.startIndex] ^= 0x01
        #expect(throws: ProtocolError.self) {
            try BLECommand.parse(frame: try hex("start_command_frame_hex"), sessionKey: key)
        }
    }

    @Test func startResult() throws {
        let result = try BLEResult(frame: hex("start_result_frame_hex"))
        #expect(result.opcode == BLECommandOpcode.start.rawValue)
        #expect(result.requestID == 0x1234)
        #expect(result.code == .applied)
        #expect(result.changed && !result.duplicate)
        #expect(result.state == .running)
        #expect(result.releaseReason == .boot)
        #expect(result.bootID == bootID)
        #expect(result.sessionSequence == 1)
        #expect(result.remainingMS == 600_000)
    }

    @Test func pairingCommit() throws {
        let frame = try BLEControl.pairingCommit(pendingKey: hex("pending_pairing_key_hex"), bootID: bootID,
                                                 clientNonce: hex("pairing_commit_client_nonce_hex"))
        #expect(frame.hexString == (try hex("pairing_commit_frame_hex")).hexString)
    }

    @Test func capabilities() throws {
        let capabilities = try BLECapabilities(frame: hex("capabilities_frame_hex"))
        #expect(capabilities.inboundConnectionLimit == 1)
        #expect(capabilities.maximumDurationMS == 86_400_000)
        #expect(capabilities.statusIntervalMS == 15_000)
        #expect(capabilities.pairingWindowMS == 120_000)
        #expect(capabilities.eventHistoryCapacity == 16)
    }

    @Test func liveStatus() throws {
        let status = try BLELiveStatus(frame: hex("status_frame_hex"))
        #expect(status.state == .running)
        #expect(status.outputEnergized && !status.controlsLocked && !status.emergencyActive)
        #expect(status.pauseAllowed && status.controlLockAllowed && status.unknownFlags == 0)
        #expect(status.releaseReason == .boot)
        #expect(status.remainingMS == 600_000 && status.sessionDurationMS == 600_000)
        #expect(status.eventRevision == 5 && status.sessionSequence == 1)
    }

    @Test func truncatedEmergencyEvent() throws {
        let event = try BLEEvent(frame: hex("truncated_emergency_event_frame_hex"))
        #expect(event.kind == .emergencyInputActivated)
        #expect(event.state == .open)
        #expect(event.emergencyActive && event.historyTruncated && !event.controlsLocked)
        #expect(event.eventID == 7 && event.uptimeMS == 1234 && event.valueMS == 0)
        #expect(event.sessionSequence == 1)
    }

    /// Claims every hex value in the file. A frame added later and named for
    /// its type (`*status*_frame_hex`, `*event*_frame_hex`, ...) is decoded
    /// here without a code change; anything else fails until it is checked.
    @Test func everyVectorIsClaimed() throws {
        let sessionKey = try hex("session_key_hex")
        var unclaimed: [String] = []
        for entry in try VectorWalker.hexEntries(in: vectors) {
            if Self.recomputed.contains(entry.key) || Self.inputs.contains(entry.key) { continue }
            if try VectorWalker.decodeControlFrame(named: entry.path, entry.data, sessionKey: sessionKey) == nil {
                unclaimed.append(entry.path)
            }
        }
        #expect(unclaimed.isEmpty, "vectors no check claims: \(unclaimed)")
    }
}
