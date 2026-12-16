import Foundation
import OSTKitFixtures
import Testing
@testable import OSTProtocol

/// Random and mutated input never traps a decoder (S10): every decoder
/// either returns a value or throws `ProtocolError`. A trap would end the
/// test process, so reaching the end is the assertion. The generator is
/// seeded, so a failure reproduces.
@Suite struct FuzzTests {
    /// SplitMix64.
    struct SeededGenerator: RandomNumberGenerator {
        var state: UInt64
        mutating func next() -> UInt64 {
            state &+= 0x9e37_79b9_7f4a_7c15
            var z = state
            z = (z ^ (z >> 30)) &* 0xbf58_476d_1ce4_e5b9
            z = (z ^ (z >> 27)) &* 0x94d1_049b_b133_111e
            return z ^ (z >> 31)
        }
    }

    static let iterations = 4000
    static let sessionKey = Data(repeating: 0x5a, count: 32)

    /// Runs every byte decoder on `data`, which may be a slice whose
    /// `startIndex` is not 0.
    static func decodeEverything(_ data: Data) {
        func attempt(_ body: () throws -> Void) {
            do { try body() } catch is ProtocolError {} catch {
                Issue.record("a decoder threw \(type(of: error)) instead of ProtocolError")
            }
        }
        attempt { _ = try BLECapabilities(frame: data) }
        attempt { _ = try BLEChallenge(frame: data) }
        attempt { _ = try BLELiveStatus(frame: data) }
        attempt { _ = try BLEResult(frame: data) }
        attempt { _ = try BLEEvent(frame: data) }
        attempt { _ = try BLESystemInformation(frame: data) }
        attempt { _ = try BLENicknameRecord(record: data) }
        attempt { _ = try BLECommand.parse(frame: data, sessionKey: sessionKey) }
        attempt { _ = try BLEProtocolInformation.decode(data) }
        attempt { _ = try ManagementReady(frame: data) }
        attempt {
            let segment = try ManagementSegment(frame: data, sessionKey: sessionKey, counter: 1)
            var assembler = ManagementResponseAssembler(opcode: segment.opcode, requestID: segment.requestID)
            try assembler.append(segment)
        }
        attempt { _ = try LocalAPI.decode(LocalStatus.self, from: data) }
        attempt { _ = try LocalAPI.decode(LocalMutationResponse.self, from: data) }
        attempt { _ = try LocalAPI.decode(LocalEventList.self, from: data) }
        attempt { _ = try LocalAPI.decode(LocalWiFiStatus.self, from: data) }
        attempt { _ = try LocalAPI.decode(LocalBluetoothStatus.self, from: data) }
        _ = TimerEndpoint.validate(hostHeader: String(decoding: data, as: UTF8.self))
        _ = TimerEndpoint.parse(String(decoding: data, as: UTF8.self))
    }

    /// Random bytes of every length up to 600, often of a frame's exact length
    /// with a valid version byte, and offset inside a larger buffer.
    @Test func randomBytes() {
        var random = SeededGenerator(state: 0x0057_5354_0001)
        let lengths = [0, 1, 8, 20, 24, 28, 32, 44, 512, 600]
        for iteration in 0..<Self.iterations {
            let length = iteration.isMultiple(of: 2) ? lengths.randomElement(using: &random)!
                                                     : Int.random(in: 0...600, using: &random)
            var bytes = (0..<length).map { _ in UInt8.random(in: 0...255, using: &random) }
            if !bytes.isEmpty, Bool.random(using: &random) { bytes[0] = 1 }
            let padding = Int.random(in: 0...7, using: &random)
            let buffer = Data(repeating: 0xee, count: padding) + Data(bytes) + Data(repeating: 0xee, count: 3)
            let slice = buffer[padding..<(padding + length)]
            Self.decodeEverything(slice)
        }
    }

    /// Every valid frame from the shared and synthetic vectors, with random
    /// bytes changed, truncated or extended, as non-zero-based slices.
    @Test func mutatedVectors() throws {
        var seeds: [Data] = []
        for url in [Fixtures.vectorURL("ost_ble_v1.json"), Fixtures.vectorURL("ost_ble_mgmt_v1.json"),
                    Fixtures.syntheticURL("ost_ble_v1_synthetic.json")] {
            seeds += try VectorWalker.hexEntries(in: Fixtures.json(at: url)).map(\.data)
        }
        seeds.append(Data(#"{"state":"open","remaining_ms":0,"boot_id":"b","ota_download":{"state":"idle"}}"#.utf8))
        seeds.append(Data(#"{"protocol":"ost-ble/1","boot_id":"7856341a","management":1}"#.utf8))
        var random = SeededGenerator(state: 0x0057_5354_0002)
        for _ in 0..<Self.iterations {
            var bytes = [UInt8](seeds.randomElement(using: &random)!)
            switch Int.random(in: 0..<4, using: &random) {
            case 0 where !bytes.isEmpty:
                for _ in 0..<Int.random(in: 1...4, using: &random) {
                    bytes[Int.random(in: 0..<bytes.count, using: &random)] = UInt8.random(in: 0...255, using: &random)
                }
            case 1 where !bytes.isEmpty:
                bytes.removeLast(Int.random(in: 1...bytes.count, using: &random))
            case 2:
                bytes += (0..<Int.random(in: 1...40, using: &random)).map { _ in UInt8.random(in: 0...255, using: &random) }
            default:
                // Lengths that disagree with the bytes: management length fields.
                if bytes.count > 12 {
                    bytes[10] = UInt8.random(in: 0...255, using: &random)
                    bytes[11] = UInt8.random(in: 0...3, using: &random)
                }
            }
            let buffer = Data([0xaa, 0xbb]) + Data(bytes)
            Self.decodeEverything(buffer[2...])
        }
    }

    @Test func fragmentationOfRandomFrames() throws {
        var random = SeededGenerator(state: 0x0057_5354_0003)
        for _ in 0..<500 {
            let length = Int.random(in: 1...BLEManagement.maxFrameBytes, using: &random)
            let frame = Data((0..<length).map { _ in UInt8.random(in: 0...255, using: &random) })
            let maxWrite = Int.random(in: 3...244, using: &random)
            do {
                let pieces = try BLEManagement.fragments(frame, maxWrite: maxWrite)
                #expect(pieces.allSatisfy { $0.count <= maxWrite })
                #expect(Data(pieces.flatMap { $0.dropFirst(2) }) == frame)
                #expect(pieces.last?[1] == 1)
            } catch {
                // More than 32 fragments is refused, never split wrongly.
                #expect(length > 32 * (maxWrite - 2))
            }
        }
    }
}
