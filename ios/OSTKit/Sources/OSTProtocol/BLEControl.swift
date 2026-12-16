import CryptoKit
import Foundation

// Authentication, Pairing Commit and the command frame of `ost-ble/1`
// (docs/BLUETOOTH.md:334-433). Ported from the previous app's BLECodec, which
// matches tests/vectors/ost_ble_v1.json. The fixed 24-hour duration check is
// gone: the owner's maximum is the timer's to enforce (S9).

/// Command opcodes (docs/BLUETOOTH.md:417-426).
public enum BLECommandOpcode: UInt8, Sendable, CaseIterable {
    case start = 0x10
    case release = 0x11
    case pause = 0x12
    case resume = 0x13
    case adjust = 0x14
    case lockControls = 0x15
    case identify = 0x16
}

public enum BLEControl {
    public static let appKeyBytes = 16
    public static let sessionKeyBytes = 32
    public static let clientNonceBytes = 4
    public static let challengeNonceBytes = 12
    public static let authenticationOpcode: UInt8 = 0x01
    public static let pairingCommitOpcode: UInt8 = 0x02

    /// The 20-byte authentication frame and the connection's 32-byte session key.
    ///
    /// ```text
    /// context = LE32(boot_id) || challenge_nonce[12] || client_nonce[4]
    /// auth_tag = HMAC-SHA256(app_key, "OST-AUTH-v1" || context)[0:14]
    /// session_key = HMAC-SHA256(app_key, "OST-SESSION-v1" || context)
    /// ```
    public static func authenticate(appKey: Data, bootID: UInt32, challengeNonce: Data,
                                    clientNonce: Data) throws -> (frame: Data, sessionKey: Data) {
        guard appKey.count == appKeyBytes else {
            throw ProtocolError(.invalidArgument, "app key must be \(appKeyBytes) bytes")
        }
        guard challengeNonce.count == challengeNonceBytes, clientNonce.count == clientNonceBytes else {
            throw ProtocolError(.invalidArgument, "challenge nonce must be 12 bytes and client nonce 4")
        }
        let context = Data.le(bootID) + challengeNonce + clientNonce
        let tag = hmac(key: appKey, Data("OST-AUTH-v1".utf8) + context)
        let session = hmac(key: appKey, Data("OST-SESSION-v1".utf8) + context)
        let frame = Data([1, authenticationOpcode]) + clientNonce + tag.prefix(14)
        return (frame, session)
    }

    /// The 20-byte Pairing Commit frame (docs/BLUETOOTH.md:369-384).
    public static func pairingCommit(pendingKey: Data, bootID: UInt32, clientNonce: Data) throws -> Data {
        guard pendingKey.count == appKeyBytes, clientNonce.count == clientNonceBytes else {
            throw ProtocolError(.invalidArgument, "pending key must be 16 bytes and client nonce 4")
        }
        let tag = hmac(key: pendingKey, Data("OST-PAIR-COMMIT-v1".utf8) + Data.le(bootID) + clientNonce)
        return Data([1, pairingCommitOpcode]) + clientNonce + tag.prefix(14)
    }

    static func hmac(key: Data, _ message: Data) -> Data {
        Data(HMAC<SHA256>.authenticationCode(for: message, using: SymmetricKey(data: key)))
    }
}

/// The semantic fields of a 32-byte command frame (docs/BLUETOOTH.md:395-411).
public struct BLECommand: Sendable, Equatable {
    public static let frameBytes = 32
    public static let macBytes = 8

    public let opcode: BLECommandOpcode
    public let requestID: UInt16
    public let bootID: UInt32
    /// Exact session sequence; Start uses 0.
    public let sessionSequence: UInt32
    public let valueA: Int32
    public let valueB: Int32

    public init(opcode: BLECommandOpcode, requestID: UInt16, bootID: UInt32,
                sessionSequence: UInt32, valueA: Int32 = 0, valueB: Int32 = 0) {
        self.opcode = opcode
        self.requestID = requestID
        self.bootID = bootID
        self.sessionSequence = sessionSequence
        self.valueA = valueA
        self.valueB = valueB
    }

    /// The signed frame. The same command with the same counter yields the
    /// same 32 bytes, which is the one retry the protocol allows on one
    /// authenticated connection.
    public func frame(sessionKey: Data, counter: UInt32) throws -> Data {
        guard requestID != 0 else { throw ProtocolError(.invalidArgument, "request ID must be nonzero") }
        guard counter != 0 else { throw ProtocolError(.invalidArgument, "command counter must be nonzero") }
        guard sessionKey.count == BLEControl.sessionKeyBytes else {
            throw ProtocolError(.invalidArgument, "session key must be 32 bytes")
        }
        if opcode == .start, sessionSequence != 0 {
            throw ProtocolError(.invalidArgument, "Start must target session 0")
        }
        var bytes = Data([1, opcode.rawValue])
        bytes.appendLE(requestID)
        bytes.appendLE(bootID)
        bytes.appendLE(sessionSequence)
        bytes.appendLE(UInt32(bitPattern: valueA))
        bytes.appendLE(UInt32(bitPattern: valueB))
        bytes.appendLE(counter)
        bytes += Self.mac(sessionKey: sessionKey, signed: bytes)
        return bytes
    }

    /// Parses a command frame and verifies its MAC. Used by tests and the
    /// simulated timer; the app never receives command frames from a timer.
    public static func parse(frame data: Data, sessionKey: Data) throws -> (command: BLECommand, counter: UInt32) {
        let b = try ByteReader.frame(data, length: frameBytes, label: "command")
        let signed = b.slice(0..<24)
        guard constantTimeEqual(mac(sessionKey: sessionKey, signed: signed), b.slice(24..<32)) else {
            throw ProtocolError(.authentication, "command MAC does not verify")
        }
        guard let opcode = BLECommandOpcode(rawValue: b[1]) else {
            throw ProtocolError(.malformed, "unknown command opcode \(b[1])")
        }
        let command = BLECommand(opcode: opcode, requestID: b.u16(2), bootID: b.u32(4),
                                 sessionSequence: b.u32(8), valueA: b.i32(12), valueB: b.i32(16))
        return (command, b.u32(20))
    }

    static func mac(sessionKey: Data, signed: Data) -> Data {
        BLEControl.hmac(key: sessionKey, Data("OST-CMD-v1".utf8) + signed).prefix(macBytes)
    }
}

/// Pairing nickname record (docs/BLUETOOTH.md:237-255).
public struct BLENicknameRecord: Sendable, Equatable {
    public static let maximumNameBytes = 24

    public let flags: UInt8
    /// The nickname, or `nil` when the bytes are not valid UTF-8.
    public let name: String?

    public init(record data: Data) throws {
        guard data.count >= 2, data.count <= 2 + Self.maximumNameBytes else {
            throw ProtocolError(.length, "nickname record must be 2-26 bytes, got \(data.count)")
        }
        let b = ByteReader(data)
        guard b[0] == 1 else { throw ProtocolError(.version, "nickname record version \(b[0])") }
        flags = b[1]
        name = String(bytes: b.bytes[2...], encoding: .utf8)
    }

    /// Flag 0x01: the local owner supplied the nickname; the client keeps it.
    public var ownerSupplied: Bool { flags & 0x01 != 0 }
    /// Flag 0x02: the physically approved pairing window is open.
    public var approvedWindowOpen: Bool { flags & 0x02 != 0 }

    /// The bytes to write: 1-24 UTF-8 bytes, no NUL or control characters.
    public static func encode(_ nickname: String) throws -> Data {
        let bytes = Data(nickname.utf8)
        guard (1...maximumNameBytes).contains(bytes.count),
              !nickname.unicodeScalars.contains(where: { $0.properties.generalCategory == .control }) else {
            throw ProtocolError(.invalidArgument, "nickname must be 1-24 UTF-8 bytes without control characters")
        }
        return bytes
    }
}

/// Protocol information JSON (docs/BLUETOOTH.md:267-279). Only `protocol` is
/// required to be `ost-ble/1`, as in the reference (`bluetooth-app/app.js:1992`).
public struct BLEProtocolInformation: Sendable, Equatable, Decodable {
    public static let maximumBytes = 4096

    public let protocolName: String
    public let firmware: String?
    public let model: String?
    public let deviceID: String?
    public let deviceName: String?
    public let hostname: String?
    public let accessPointSSID: String?
    public let networkMode: String?
    /// Hex boot ID, parsed; `nil` if absent or not hex.
    public let bootID: UInt32?
    public let buildID: String?
    public let control: String?
    public let approvedAppLimit: Int?
    public let pairingNickname: Bool
    public let requiredMTU: Int?
    /// Management extension version; 0 when absent (docs/BLUETOOTH_MANAGEMENT.md:24-33).
    public let management: Int
    public let managementMaxFrame: Int?

    enum CodingKeys: String, CodingKey {
        case protocolName = "protocol", firmware, model, deviceID = "device_id"
        case deviceName = "device_name", hostname, accessPointSSID = "ap_ssid"
        case networkMode = "network_mode", bootID = "boot_id", buildID = "build_id", control
        case approvedAppLimit = "approved_app_limit", pairingNickname = "pairing_nickname"
        case requiredMTU = "required_mtu", management, managementMaxFrame = "management_max_frame"
    }

    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        protocolName = try c.decode(String.self, forKey: .protocolName)
        guard protocolName == "ost-ble/1" else {
            throw ProtocolError(.incompatible, "unsupported Bluetooth protocol \(protocolName.prefix(32))")
        }
        func text(_ key: CodingKeys) -> String? {
            (try? c.decodeIfPresent(String.self, forKey: key))?.map { String($0.prefix(128)) }
        }
        firmware = text(.firmware)
        model = text(.model)
        deviceID = text(.deviceID)
        deviceName = text(.deviceName)
        hostname = text(.hostname)
        accessPointSSID = text(.accessPointSSID)
        networkMode = text(.networkMode)
        bootID = text(.bootID).flatMap { UInt32($0, radix: 16) }
        buildID = text(.buildID)
        control = text(.control)
        approvedAppLimit = try? c.decodeIfPresent(Int.self, forKey: .approvedAppLimit)
        pairingNickname = (try? c.decodeIfPresent(Bool.self, forKey: .pairingNickname)) ?? false
        requiredMTU = try? c.decodeIfPresent(Int.self, forKey: .requiredMTU)
        management = (try? c.decodeIfPresent(Int.self, forKey: .management)) ?? 0
        managementMaxFrame = try? c.decodeIfPresent(Int.self, forKey: .managementMaxFrame)
    }

    public static func decode(_ data: Data) throws -> BLEProtocolInformation {
        guard data.count <= maximumBytes else {
            throw ProtocolError(.length, "protocol information exceeds \(maximumBytes) bytes")
        }
        do {
            return try JSONDecoder().decode(BLEProtocolInformation.self, from: data)
        } catch let error as ProtocolError {
            throw error
        } catch {
            throw ProtocolError(.malformed, "protocol information is not the expected JSON object")
        }
    }
}
