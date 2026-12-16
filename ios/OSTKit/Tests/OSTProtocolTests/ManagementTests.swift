import Foundation
import OSTKitFixtures
import Testing
@testable import OSTProtocol

/// tests/vectors/ost_ble_mgmt_v1.json and the response rules of
/// docs/BLUETOOTH_MANAGEMENT.md.
@Suite struct ManagementTests {
    let vectors: [String: Any]
    let configure: [String: Any]
    let wifiStatus: [String: Any]

    init() throws {
        vectors = try Fixtures.object(at: Fixtures.vectorURL("ost_ble_mgmt_v1.json"))
        configure = vectors["wifi_configure"] as? [String: Any] ?? [:]
        wifiStatus = vectors["wifi_status"] as? [String: Any] ?? [:]
    }

    func hex(_ object: [String: Any], _ key: String) throws -> Data {
        guard let text = object[key] as? String else { throw FixtureError("missing \(key)") }
        return try Fixtures.hex(text)
    }

    func int(_ object: [String: Any], _ key: String) throws -> Int {
        guard let value = object[key] as? Int else { throw FixtureError("missing \(key)") }
        return value
    }

    var sessionKey: Data { get throws { try hex(vectors, "session_key_hex") } }
    var bootID: UInt32 { get throws { UInt32(try int(vectors, "boot_id")) } }

    func request(_ object: [String: Any], body: String, secret: Data = Data()) throws -> ManagementRequest {
        ManagementRequest(opcode: ManagementOpcode(rawValue: UInt8(try int(object, "opcode"))),
                          requestID: UInt16(try int(object, "request_id")), bootID: try bootID,
                          counter: UInt32(try int(object, "counter")), body: Data(body.utf8), secret: secret)
    }

    /// Hex keys checked below; `everyVectorIsClaimed` fails on any other.
    static let claimed: Set<String> = [
        "session_key_hex", "encryption_key_hex",
        "wifi_configure.iv_hex", "wifi_configure.secret_ciphertext_hex", "wifi_configure.frame_hex",
        "wifi_configure.fragments_mtu23_hex", "wifi_configure.fragments_mtu247_hex",
        "wifi_status.frame_hex", "wifi_status.ready_hex", "wifi_status.segment0_hex",
        "wifi_status.continue_frame_hex", "wifi_status.segment1_hex",
    ]

    @Test func everyVectorIsClaimed() throws {
        let unclaimed = try VectorWalker.hexEntries(in: vectors)
            .map { $0.path.split(separator: "[").first.map(String.init) ?? $0.path }
            .filter { !Self.claimed.contains($0) }
        #expect(unclaimed.isEmpty, "management vectors no check claims: \(unclaimed)")
    }

    @Test func encryptionKeyAndIV() throws {
        #expect(BLEManagement.encryptionKey(sessionKey: try sessionKey).hexString
                == (try hex(vectors, "encryption_key_hex")).hexString)
        let iv = BLEManagement.iv(counter: UInt32(try int(configure, "counter")),
                                  requestID: UInt16(try int(configure, "request_id")))
        #expect(iv.hexString == (try hex(configure, "iv_hex")).hexString)
    }

    @Test func secretCiphertextRoundTrips() throws {
        let password = Data((configure["password"] as? String ?? "").utf8)
        let counter = UInt32(try int(configure, "counter"))
        let requestID = UInt16(try int(configure, "request_id"))
        let ciphertext = try BLEManagement.crypt(password, sessionKey: sessionKey, counter: counter, requestID: requestID)
        #expect(ciphertext.hexString == (try hex(configure, "secret_ciphertext_hex")).hexString)
        let plaintext = try BLEManagement.crypt(ciphertext, sessionKey: sessionKey, counter: counter, requestID: requestID)
        #expect(plaintext == password)
    }

    @Test func wifiConfigureFrameAndFragments() throws {
        let password = Data((configure["password"] as? String ?? "").utf8)
        let frame = try request(configure, body: configure["body"] as? String ?? "", secret: password).frame(sessionKey: sessionKey)
        #expect(frame.hexString == (try hex(configure, "frame_hex")).hexString)
        for (key, maxWrite) in [("fragments_mtu23_hex", 20), ("fragments_mtu247_hex", 244)] {
            let expected = try (configure[key] as? [String] ?? []).map(Fixtures.hex)
            #expect(!expected.isEmpty)
            #expect(try BLEManagement.fragments(frame, maxWrite: maxWrite) == expected, "\(key)")
        }
    }

    /// A read sends `{}`; the vector's `body` is the response.
    @Test func wifiStatusRequestFrame() throws {
        let frame = try request(wifiStatus, body: "{}").frame(sessionKey: sessionKey)
        #expect(frame.hexString == (try hex(wifiStatus, "frame_hex")).hexString)
    }

    @Test func readyFrame() throws {
        let ready = try ManagementReady(frame: hex(wifiStatus, "ready_hex"))
        #expect(ready.opcode == .wifiStatus)
        #expect(ready.requestID == UInt16(try int(wifiStatus, "request_id")))
        #expect(ready.status == (try int(wifiStatus, "status")))
        #expect(ready.totalLength == (wifiStatus["body"] as? String ?? "").utf8.count)
    }

    /// Two segments: the first bound to the request's counter, the second to
    /// the Continue's, which carries its own request ID.
    @Test func wifiStatusResponseReassembles() throws {
        let key = try sessionKey
        let requestID = UInt16(try int(wifiStatus, "request_id"))
        let counter = UInt32(try int(wifiStatus, "counter"))
        let continueCounter = UInt32(try int(wifiStatus, "continue_counter"))
        var assembler = ManagementResponseAssembler(opcode: .wifiStatus, requestID: requestID)

        try assembler.append(ManagementSegment(frame: hex(wifiStatus, "segment0_hex"), sessionKey: key, counter: counter))
        let offset = try #require(assembler.nextOffset)
        #expect(offset == 484)

        let continueRequest = ManagementRequest(opcode: .continueResponse, requestID: requestID &+ 1,
                                                bootID: try bootID, counter: continueCounter,
                                                body: BLEManagement.continueBody(requestID: requestID, offset: offset))
        #expect(try continueRequest.frame(sessionKey: key).hexString
                == (try hex(wifiStatus, "continue_frame_hex")).hexString)

        try assembler.append(ManagementSegment(frame: hex(wifiStatus, "segment1_hex"), sessionKey: key,
                                               counter: continueCounter))
        #expect(assembler.isComplete && assembler.nextOffset == nil)
        #expect(assembler.status == (try int(wifiStatus, "status")))
        #expect(String(decoding: assembler.body, as: UTF8.self) == wifiStatus["body"] as? String)
        // The body is a Wi-Fi status object with an extra field, which is ignored.
        let decoded = try LocalAPI.decode(LocalWiFiStatus.self, from: assembler.body)
        #expect(decoded.state == .connected && decoded.networkMode == .wifi)
    }

    @Test func segmentBoundToAnotherCounterIsRefused() throws {
        let error = #expect(throws: ProtocolError.self) {
            try ManagementSegment(frame: hex(wifiStatus, "segment0_hex"), sessionKey: sessionKey,
                                  counter: UInt32(try int(wifiStatus, "continue_counter")))
        }
        #expect(error?.kind == .authentication)
    }

    @Test(arguments: [0, 5, 12, 100, -1])
    func segmentWithAnyChangedByteIsRefused(position: Int) throws {
        var frame = try hex(wifiStatus, "segment0_hex")
        let index = position >= 0 ? position : frame.count - 1
        frame[index] ^= 0x40
        #expect(throws: ProtocolError.self) {
            try ManagementSegment(frame: frame, sessionKey: sessionKey,
                                  counter: UInt32(try int(wifiStatus, "counter")))
        }
    }

    /// A synthetic three-segment response: the timer's segments are built
    /// here with the documented response MAC, since the vector file has two.
    @Test func threeSegmentResponseReassembles() throws {
        let key = try sessionKey
        let body = Data((0..<1200).map { UInt8(0x61 + $0 % 26) })
        let counters: [UInt32] = [70, 71, 72]
        var assembler = ManagementResponseAssembler(opcode: .events, requestID: 900)
        var offset = 0
        for counter in counters {
            let chunk = body[offset..<min(offset + BLEManagement.maxSegmentBytes, body.count)]
            let segment = Self.segment(opcode: 0x45, requestID: 900, status: 200, total: body.count,
                                       offset: offset, body: Data(chunk), counter: counter, key: key)
            #expect(segment.count <= BLEManagement.maxFrameBytes)
            try assembler.append(ManagementSegment(frame: segment, sessionKey: key, counter: counter))
            offset += chunk.count
        }
        #expect(assembler.isComplete)
        #expect(assembler.body == body)
    }

    @Test func assemblerRefusesOutOfOrderAndForeignSegments() throws {
        let key = try sessionKey
        let body = Data(repeating: 0x41, count: 600)
        let first = try ManagementSegment(
            frame: Self.segment(opcode: 0x45, requestID: 9, status: 200, total: 600, offset: 0,
                                body: body.prefix(484), counter: 5, key: key),
            sessionKey: key, counter: 5)
        let skipped = try ManagementSegment(
            frame: Self.segment(opcode: 0x45, requestID: 9, status: 200, total: 600, offset: 500,
                                body: body.suffix(100), counter: 6, key: key),
            sessionKey: key, counter: 6)
        let foreign = try ManagementSegment(
            frame: Self.segment(opcode: 0x45, requestID: 10, status: 200, total: 600, offset: 0,
                                body: body.prefix(484), counter: 7, key: key),
            sessionKey: key, counter: 7)
        let changedTotal = try ManagementSegment(
            frame: Self.segment(opcode: 0x45, requestID: 9, status: 200, total: 700, offset: 484,
                                body: body.suffix(116), counter: 8, key: key),
            sessionKey: key, counter: 8)
        var assembler = ManagementResponseAssembler(opcode: .events, requestID: 9)
        #expect(throws: ProtocolError.self) { try assembler.append(foreign) }
        #expect(throws: ProtocolError.self) { try assembler.append(skipped) }
        try assembler.append(first)
        #expect(throws: ProtocolError.self) { try assembler.append(skipped) }
        #expect(throws: ProtocolError.self) { try assembler.append(changedTotal) }
        #expect(assembler.nextOffset == 484)
    }

    @Test func emptyResponseCompletesAtOnce() throws {
        let key = try sessionKey
        var assembler = ManagementResponseAssembler(opcode: .restart, requestID: 3)
        try assembler.append(ManagementSegment(
            frame: Self.segment(opcode: 0x54, requestID: 3, status: 200, total: 0, offset: 0, body: Data(),
                                counter: 9, key: key),
            sessionKey: key, counter: 9))
        #expect(assembler.isComplete && assembler.body.isEmpty)
    }

    @Test func opcodeTableIncludesOneOneZeroAdditions() {
        #expect(ManagementOpcode.wifiSuspend.rawValue == 0x5b)
        #expect(ManagementOpcode.wifiRestore.rawValue == 0x5c)
        #expect(ManagementOpcode.timerLimits.rawValue == 0x5d)
        #expect(ManagementOpcode.known.count == Set(ManagementOpcode.known).count)
        for upload in UInt8(0x70)...UInt8(0x73) {
            #expect(!ManagementOpcode(rawValue: upload).isKnown, "firmware upload is never sent by the app")
        }
        #expect(ManagementOpcode.wifiConfigure.carriesSecret && ManagementOpcode.accessPointSet.carriesSecret)
        #expect(!ManagementOpcode.timerLimits.carriesSecret)
    }

    @Test func requestLimitsAreEnforced() throws {
        let key = try sessionKey
        let boot = try bootID
        #expect(throws: ProtocolError.self) {
            try ManagementRequest(opcode: .wifiStatus, requestID: 1, bootID: boot, counter: 1, body: Data(),
                                  secret: Data("x".utf8)).frame(sessionKey: key)
        }
        #expect(throws: ProtocolError.self) {
            try ManagementRequest(opcode: .wifiConfigure, requestID: 1, bootID: boot, counter: 1, body: Data(),
                                  secret: Data(count: 65)).frame(sessionKey: key)
        }
        #expect(throws: ProtocolError.self) {
            try ManagementRequest(opcode: .wifiStatus, requestID: 1, bootID: boot, counter: 1,
                                  body: Data(count: 482)).frame(sessionKey: key)
        }
        #expect(throws: ProtocolError.self) {
            try ManagementRequest(opcode: .wifiStatus, requestID: 0, bootID: boot, counter: 1,
                                  body: Data()).frame(sessionKey: key)
        }
        #expect(throws: ProtocolError.self) {
            try ManagementRequest(opcode: ManagementOpcode(rawValue: 0x70), requestID: 1, bootID: boot, counter: 1,
                                  body: Data()).frame(sessionKey: key)
        }
        let largest = try ManagementRequest(opcode: .wifiStatus, requestID: 1, bootID: boot, counter: 1,
                                            body: Data(count: 481)).frame(sessionKey: key)
        #expect(largest.count == 512)
        #expect(try BLEManagement.fragments(largest, maxWrite: 20).count == 29)
    }

    /// The documented response MAC:
    /// `HMAC-SHA256(session_key, "OST-MGMT-RSP-v1" || LE32(counter) || value[0:12+L])[0:16]`.
    static func segment(opcode: UInt8, requestID: UInt16, status: Int, total: Int, offset: Int, body: Data,
                        counter: UInt32, key: Data) -> Data {
        var frame = Data([1, opcode])
        frame.appendLE(requestID)
        frame.appendLE(UInt16(status))
        frame.appendLE(UInt16(total))
        frame.appendLE(UInt16(offset))
        frame.appendLE(UInt16(body.count))
        frame.append(body)
        return frame + BLEManagement.mac(key, [BLEManagement.responseLabel, Data.le(counter), frame])
    }
}
