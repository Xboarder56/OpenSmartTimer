import Foundation
import OSTKitFixtures
import Testing
@testable import OSTProtocol

/// The four 1.1.0 cases of design spec 5.3 and the unknown-value rule S10,
/// on the synthetic frames in Tests/Fixtures/ost_ble_v1_synthetic.json. Those
/// frames are built from the tables in docs/BLUETOOTH.md; they are not
/// protocol truth, which is tests/vectors/.
@Suite struct LeniencyTests {
    let fixtures: [String: Any]

    init() throws {
        fixtures = try Fixtures.object(at: Fixtures.syntheticURL("ost_ble_v1_synthetic.json"))
    }

    func frame(_ name: String) throws -> Data {
        guard let text = fixtures["\(name)_frame_hex"] as? String else { throw FixtureError("missing \(name)") }
        return try Fixtures.hex(text)
    }

    // 5.3 case 1: a lowered maximum in capabilities.
    @Test func capabilitiesWithLoweredMaximum() throws {
        let capabilities = try BLECapabilities(frame: frame("capabilities_lowered_maximum"))
        #expect(capabilities.maximumDurationMS == 3_600_000)
    }

    /// Bytes 3-15 and 19 are values, not the schema; only the schema bytes
    /// make a frame incompatible.
    @Test func capabilitiesValueBytesMayChange() throws {
        let capabilities = try BLECapabilities(frame: frame("capabilities_changed_value_bytes"))
        #expect(capabilities.inboundConnectionLimit == 2)
        #expect(capabilities.maximumDurationMS == 60_000)
        #expect(capabilities.eventHistoryCapacity == 32)
    }

    @Test(arguments: [1, 2, 16, 17, 18, 20, 21, 22, 23])
    func capabilitiesWithAnotherSchemaAreIncompatible(byte: Int) throws {
        var data = try frame("capabilities_lowered_maximum")
        data[byte] ^= 0x01
        let error = #expect(throws: ProtocolError.self) { try BLECapabilities(frame: data) }
        #expect(error?.kind == .incompatible)
    }

    // 5.3 case 2: status flags 0x08 and 0x10.
    @Test func statusPauseSwitchedOff() throws {
        let status = try BLELiveStatus(frame: frame("status_pause_off"))
        #expect(!status.pauseAllowed)
        #expect(status.controlLockAllowed)
        #expect(status.unknownFlags == 0)
    }

    @Test func statusControlLockSwitchedOff() throws {
        let status = try BLELiveStatus(frame: frame("status_control_lock_off"))
        #expect(status.pauseAllowed)
        #expect(!status.controlLockAllowed)
        #expect(status.unknownFlags == 0)
    }

    // 5.3 case 3: result code 13.
    @Test func resultControlDisabled() throws {
        let result = try BLEResult(frame: frame("result_control_disabled"))
        #expect(result.code == .controlDisabled)
        #expect(result.opcode == BLECommandOpcode.pause.rawValue)
        #expect(!result.changed)
    }

    // 5.3 case 4: Wi-Fi state 5.
    @Test func systemInformationBluetoothOnly() throws {
        let info = try BLESystemInformation(frame: frame("system_information_bluetooth_only"))
        #expect(info.wifiState == .temporarilyDisabled)
        #expect(info.bluetoothConnected && info.appAuthenticated)
        #expect(info.stationAddress == nil)
        #expect(info.bluetoothRSSI == nil)
        #expect(info.bluetoothMTU == 247)
    }

    // S10: every unknown value decodes, as `unknown`, and nothing throws.
    @Test func unknownStatusFlagsAreKeptAndIgnored() throws {
        let status = try BLELiveStatus(frame: frame("status_unknown_flags"))
        #expect(status.unknownFlags == 0xe0)
        #expect(status.state == .running && status.pauseAllowed && status.controlLockAllowed)
    }

    @Test func unknownStateAndReleaseReason() throws {
        #expect(try BLELiveStatus(frame: frame("status_unknown_state")).state == .unknown(7))
        #expect(try BLELiveStatus(frame: frame("status_unknown_release_reason")).releaseReason == .unknown(9))
    }

    /// Inconsistent flags are reported as sent; judging them is OSTCore's job.
    @Test func inconsistentStatusIsReportedNotRefused() throws {
        let status = try BLELiveStatus(frame: frame("status_inconsistent_flags"))
        #expect(status.state == .open && status.controlsLocked && status.outputEnergized)
    }

    @Test func unknownResultCodeAndFlags() throws {
        let code = try BLEResult(frame: frame("result_unknown_code")).code
        #expect(code == .unknown(200))
        #expect(code.byte == 200)
        let flagged = try BLEResult(frame: frame("result_unknown_flags"))
        #expect(flagged.changed && flagged.unknownFlags == 0xfc)
    }

    @Test func eventsAddedSinceOneZero() throws {
        #expect(try BLEEvent(frame: frame("event_share_link_expired")).kind == .shareLinkExpired)
        #expect(try BLEEvent(frame: frame("event_ota_without_press_changed")).kind == .otaWithoutPressChanged)
        let limit = try BLEEvent(frame: frame("event_max_duration_changed"))
        #expect(limit.kind == .maxDurationChanged && limit.valueMS == 3_600_000)
    }

    @Test func unknownEventType() throws {
        let event = try BLEEvent(frame: frame("event_unknown_type"))
        #expect(event.kind == .unknownCode(99))
        #expect(event.kind.isUnknown)
        #expect(event.valueMS == -5)
        #expect(!event.controlsLocked && !event.emergencyActive)
    }

    @Test func unknownWiFiStateAndResetReason() throws {
        let info = try BLESystemInformation(frame: frame("system_information_unknown_wifi_state"))
        #expect(info.wifiState == .unknown(9))
        #expect(info.resetReason == .unknown(42))
        #expect(info.stationAddress == "192.168.1.42")
    }

    @Test func unknownChallengeFlags() throws {
        let challenge = try BLEChallenge(frame: frame("challenge_unknown_flags"))
        #expect(challenge.keyLoaded && !challenge.authenticated && !challenge.commitAccepted)
        #expect(challenge.unknownFlags == 0xf8)
        #expect(challenge.failureLimit == 9)
    }

    /// Every synthetic frame decodes through the same by-name dispatch the
    /// shared vectors use.
    @Test func everySyntheticFrameDecodes() throws {
        var unclaimed: [String] = []
        for entry in try VectorWalker.hexEntries(in: fixtures)
        where try VectorWalker.decodeControlFrame(named: entry.path, entry.data, sessionKey: nil) == nil {
            unclaimed.append(entry.path)
        }
        #expect(unclaimed.isEmpty, "synthetic frames no decoder claims: \(unclaimed)")
    }

    @Test func everyEventCodeMapsToItsLocalName() {
        for (code, (kind, name)) in TimerEventKind.table.enumerated() {
            #expect(TimerEventKind(code: UInt8(code)) == kind)
            #expect(TimerEventKind(name: name) == kind)
        }
        #expect(TimerEventKind.table.count == 32)
        #expect(TimerEventKind(name: "wifi_standalone") == .standaloneMode)
        #expect(TimerEventKind(name: "wifi_dhcp_timeout") == .dhcpTimeout)
        #expect(TimerEventKind(code: 32) == .unknownCode(32))
        #expect(TimerEventKind(name: "future_event") == .unknownName("future_event"))
    }

    @Test(arguments: Array(UInt8(14)...UInt8(255)))
    func everyUnassignedResultCodeIsUnknown(byte: UInt8) {
        #expect(BLEResultCode(byte: byte) == .unknown(byte))
    }

    @Test func wrongLengthAndVersionThrow() throws {
        let status = try frame("status_pause_off")
        #expect(throws: ProtocolError.self) { try BLELiveStatus(frame: status.dropLast()) }
        var version = status
        version[0] = 2
        #expect(throws: ProtocolError.self) { try BLELiveStatus(frame: version) }
    }

    @Test func protocolInformationIsLenient() throws {
        let json = Data(#"{"protocol":"ost-ble/1","firmware":"1.1.0","boot_id":"7856341a","management":1,"future":[1,2]}"#.utf8)
        let info = try BLEProtocolInformation.decode(json)
        #expect(info.protocolName == "ost-ble/1")
        #expect(info.firmware == "1.1.0")
        #expect(info.bootID == 0x7856_341a)
        #expect(info.management == 1)
        let minimal = try BLEProtocolInformation.decode(Data(#"{"protocol":"ost-ble/1"}"#.utf8))
        #expect(minimal.management == 0 && minimal.bootID == nil && !minimal.pairingNickname)
        #expect(throws: ProtocolError.self) {
            try BLEProtocolInformation.decode(Data(#"{"protocol":"ost-ble/2"}"#.utf8))
        }
    }

    @Test func nicknameRecord() throws {
        let record = try BLENicknameRecord(record: Data([1, 0x03]) + Data("Kitchen".utf8))
        #expect(record.ownerSupplied && record.approvedWindowOpen && record.name == "Kitchen")
        let invalid = try BLENicknameRecord(record: Data([1, 0x80, 0xff, 0xfe]))
        #expect(invalid.name == nil)
        #expect(try BLENicknameRecord.encode("Phone") == Data("Phone".utf8))
        #expect(throws: ProtocolError.self) { try BLENicknameRecord.encode("") }
        #expect(throws: ProtocolError.self) { try BLENicknameRecord.encode("tab\tname") }
        #expect(throws: ProtocolError.self) { try BLENicknameRecord.encode(String(repeating: "x", count: 25)) }
    }
}
