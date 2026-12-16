import Foundation
import OSTKitFixtures
import Testing
@testable import OSTProtocol

/// The local HTTP JSON types against the examples in docs/API.md, read in
/// place, and tests/vectors/local-api/regressions.json.
@Suite struct LocalAPITests {
    /// The first ```json block after `heading` in docs/API.md.
    static func apiExample(after heading: String, occurrence: Int = 0) throws -> Data {
        let text = try String(contentsOf: Fixtures.repositoryRoot.appendingPathComponent("docs/API.md"), encoding: .utf8)
        guard let start = text.range(of: heading) else { throw FixtureError("docs/API.md has no \(heading)") }
        var rest = text[start.upperBound...]
        for _ in 0...occurrence {
            guard let open = rest.range(of: "```json\n") else { throw FixtureError("no example after \(heading)") }
            rest = rest[open.upperBound...]
        }
        guard let close = rest.range(of: "\n```") else { throw FixtureError("unterminated example") }
        return Data(rest[..<close.lowerBound].utf8)
    }

    static func json(_ text: String) -> Data { Data(text.utf8) }

    @Test func apiStatusExampleDecodes() throws {
        let status = try LocalAPI.decode(LocalStatus.self, from: Self.apiExample(after: "### `GET /api/v1/status`"))
        #expect(status.state == .running)
        #expect(status.remainingMS == 897_412)
        #expect(status.sessionDurationMS == 900_000)
        #expect(!status.sealed && !status.emergencyInputActive)
        #expect(status.maxDurationMS == 86_400_000)
        #expect(status.bootID == "7ca9f21b" && status.sessionID == "7ca9f21b-3")
        #expect(status.stateRevision == 42 && status.latestEventID == 18)
        #expect(status.lastReleaseReason == .boot)
        #expect(status.networkMode == .wifi && status.wifiState == .connected)
        #expect(status.stationIP == "192.168.1.42")
    }

    @Test func oneOneZeroFieldsDefaultWhenAbsent() throws {
        let status = try LocalAPI.decode(LocalStatus.self, from: Self.json(
            #"{"state":"open","remaining_ms":0,"boot_id":"1234abcd","session_id":null}"#))
        #expect(status.pauseAllowed)
        #expect(status.controlLockAllowed)
        #expect(status.maxDurationMS == 86_400_000)
        #expect(!status.sealed && !status.emergencyInputActive)
        #expect(status.sessionID == nil && status.otaDownload == nil)
    }

    @Test func oneOneZeroFieldsAreRead() throws {
        let status = try LocalAPI.decode(LocalStatus.self, from: Self.json(#"""
            {"state":"paused","remaining_ms":5,"boot_id":"b","pause_allowed":false,"control_lock_allowed":false,
             "max_duration_ms":3600000,"ota_download":{"state":"downloading","received_bytes":10,"total_bytes":20}}
            """#))
        #expect(!status.pauseAllowed && !status.controlLockAllowed)
        #expect(status.maxDurationMS == 3_600_000)
        #expect(status.otaDownload?.state == .downloading && status.otaDownload?.receivedBytes == 10)
    }

    @Test func unknownFieldsAndValuesAreTolerated() throws {
        let status = try LocalAPI.decode(LocalStatus.self, from: Self.json(#"""
            {"state":"hibernating","remaining_ms":1,"boot_id":"b","last_release_reason":"meteor",
             "network_mode":"thread","wifi_state":"dreaming","future_object":{"a":[1,2]},"future_flag":true,
             "ota_download":{"state":"verifying","extra":1}}
            """#))
        #expect(status.state == .unknown("hibernating"))
        #expect(status.lastReleaseReason == .unknown("meteor"))
        #expect(status.networkMode == .unknown("thread"))
        #expect(status.wifiState == .unknown("dreaming"))
        #expect(status.otaDownload?.state == .unknown("verifying"))
    }

    @Test(arguments: [
        #"{"remaining_ms":0,"boot_id":"b"}"#,
        #"{"state":"open","boot_id":"b"}"#,
        #"{"state":"open","remaining_ms":0}"#,
        #"{"state":"open","remaining_ms":"0","boot_id":"b"}"#,
        #"{"state":1,"remaining_ms":0,"boot_id":"b"}"#,
        #"[]"#, "", "{",
    ])
    func malformedStatusThrows(text: String) {
        #expect(throws: ProtocolError.self) { try LocalAPI.decode(LocalStatus.self, from: Self.json(text)) }
    }

    @Test func errorExamplesDecode() throws {
        let busy = try LocalAPI.decode(LocalErrorResponse.self,
                                       from: Self.apiExample(after: "## Request and response conventions"))
        #expect(busy.code == "timer_active" && busy.state == .running && busy.maxDurationMS == nil)
        let emergency = try LocalAPI.decode(LocalErrorResponse.self,
                                            from: Self.apiExample(after: "### Start a fixed duration"))
        #expect(emergency.code == "emergency_input_active")
        let limit = try LocalAPI.decode(LocalErrorResponse.self, from: Self.json(
            #"{"error":"maximum changed","code":"max_duration_changed","state":"running","max_duration_ms":3600000}"#))
        #expect(limit.maxDurationMS == 3_600_000)
    }

    @Test func controlsAndLimitsExamplesDecode() throws {
        let controls = try LocalAPI.decode(LocalTimerControls.self, from: Self.apiExample(after: "### Session controls"))
        #expect(!controls.allowPause && !controls.allowControlLock && !controls.recovered)
        let limits = try LocalAPI.decode(LocalTimerLimits.self, from: Self.apiExample(after: "### Maximum timer length"))
        #expect(limits.maxDurationMS == 7_200_000 && limits.minLimitMS == 60_000)
        #expect(limits.ceilingMS == 86_400_000 && !limits.recovered)
    }

    @Test func scanExamplesDecode() throws {
        let scanning = try LocalAPI.decode(LocalWiFiScan.self, from: Self.apiExample(after: "### Scan networks"))
        #expect(scanning.state == .scanning && scanning.retryInMS == 500 && scanning.networks.isEmpty)
        let ready = try LocalAPI.decode(LocalWiFiScan.self,
                                        from: Self.apiExample(after: "### Scan networks", occurrence: 1))
        #expect(ready.state == .ready && !ready.networks.isEmpty)
        #expect(ready.networks.first?.ssid == "Workshop-IoT")
    }

    @Test func wifiStatusExampleDecodes() throws {
        let status = try LocalAPI.decode(LocalWiFiStatus.self, from: Self.apiExample(after: "### Read Wi-Fi status"))
        #expect(status.state == .failed && status.networkMode == .wifi)
        #expect(status.savedSSID == "Workshop-IoT")
    }

    @Test func eventsExampleDecodes() throws {
        let list = try LocalAPI.decode(LocalEventList.self, from: Self.apiExample(after: "### Recent events"))
        #expect(list.bootID == "7ca9f21b" && list.latestEventID == 18)
        #expect(!list.events.isEmpty)
        #expect(list.events.allSatisfy { !$0.kind.isUnknown })
    }

    @Test func eventNamesFromNewerFirmwareAreUnknown() throws {
        let list = try LocalAPI.decode(LocalEventList.self, from: Self.json(#"""
            {"boot_id":"b","oldest_event_id":null,"latest_event_id":2,"next_after":2,"cursor_reset":false,
             "truncated":false,"events":[
              {"id":1,"type":"max_duration_changed","at_ms":5,"value_ms":3600000,"state":"open","sealed":false,
               "emergency_input_active":false,"session_sequence":0,"client":"EOM plugin"},
              {"id":2,"type":"teleported","at_ms":6,"value_ms":-1,"state":"open","sealed":false,
               "emergency_input_active":false,"session_sequence":0,"bluetooth_app_id":2}]}
            """#))
        #expect(list.oldestEventID == nil)
        #expect(list.events[0].kind == .maxDurationChanged && list.events[0].client == "EOM plugin")
        #expect(list.events[1].kind == .unknownName("teleported") && list.events[1].bluetoothAppID == 2)
    }

    @Test func capabilitiesExampleDecodes() throws {
        let capabilities = try LocalAPI.decode(LocalCapabilities.self, from: Self.apiExample(after: "### Capabilities"))
        #expect(capabilities.apiVersion == "v1" && capabilities.maxDurationMS == 86_400_000)
        #expect(!capabilities.features.isEmpty)
        #expect(!capabilities.supports("a_feature_no_firmware_has"))
    }

    @Test func bluetoothExamplesDecode() throws {
        let status = try LocalAPI.decode(LocalBluetoothStatus.self,
                                         from: Self.apiExample(after: "### `GET /api/v1/bluetooth` (V2 only)"))
        #expect(status.supported == true)
        let pairing = try LocalAPI.decode(LocalBluetoothStatus.self, from: Self.json(
            #"{"paired":false,"pairing_active":true,"pairing_state":"waiting_for_connection","control_enabled":false}"#))
        #expect(pairing.pairingState == .waitingForConnection && pairing.approvedApps.isEmpty)
        let apps = try LocalAPI.decode(LocalBluetoothStatus.self, from: Self.json(#"""
            {"supported":true,"approved_app_limit":3,"approved_app_count":1,"active_app_id":0,
             "pairing_state":"some_new_step",
             "approved_apps":[{"app_id":1,"label":"Phone","connected":false,"last_seen_at_ms":null}]}
            """#))
        #expect(apps.pairingState == .unknown("some_new_step"))
        #expect(apps.approvedApps == [LocalApprovedApp(appID: 1, label: "Phone", connected: false, lastSeenAtMS: nil)])
        let receipt = try LocalAPI.decode(LocalApprovalRemovedReceipt.self, from: Self.json(
            #"{"approval_removed":true,"disconnecting":true}"#))
        #expect(receipt.approvalRemoved && receipt.disconnecting)
    }

    /// tests/vectors/local-api/regressions.json: every payload whose schema
    /// this package models decodes.
    @Test func localAPIRegressionVectors() throws {
        guard let cases = try Fixtures.json(at: Fixtures.vectorURL("local-api/regressions.json")) as? [[String: Any]] else {
            throw FixtureError("regressions.json is not a list")
        }
        var decoded = 0
        for entry in cases {
            let payload = try JSONSerialization.data(withJSONObject: entry["payload"] ?? [:])
            switch entry["schema"] as? String {
            case "wifi-status":
                let status = try LocalAPI.decode(LocalWiFiStatus.self, from: payload)
                #expect(status.state == .disabled && status.networkMode == .bluetooth && status.wifiSuspendSupported)
                decoded += 1
            case "timer-mutation-response":
                let response = try LocalAPI.decode(LocalMutationResponse.self, from: payload)
                #expect(response.mutation.action == .release && response.mutation.operationID == nil)
                #expect(response.status.sessionID == nil)
                decoded += 1
            case "status":
                _ = try LocalAPI.decode(LocalStatus.self, from: payload)
                decoded += 1
            default:
                continue  // An endpoint the app does not use, such as the OTA reservation.
            }
        }
        #expect(decoded >= 2)
    }
}
