import CryptoKit
import Foundation

// The `ost-ble/1` management extension (docs/BLUETOOTH_MANAGEMENT.md).
// Ported from the previous app's BLEManagementCodec, which matches
// tests/vectors/ost_ble_mgmt_v1.json, with the 1.1.0 opcodes added and
// response reassembly checked here rather than in the transport.

/// A management opcode. Echoed opcodes are kept as raw bytes, so an unknown
/// echo never throws; requests are built only from the named constants.
public struct ManagementOpcode: RawRepresentable, Hashable, Sendable, CustomStringConvertible {
    public let rawValue: UInt8
    public init(rawValue: UInt8) { self.rawValue = rawValue }

    // Reads (docs/BLUETOOTH_MANAGEMENT.md:189-201).
    public static let continueResponse = ManagementOpcode(rawValue: 0x3f)
    public static let wifiStatus = ManagementOpcode(rawValue: 0x40)
    public static let accessPoint = ManagementOpcode(rawValue: 0x41)
    public static let deviceName = ManagementOpcode(rawValue: 0x42)
    public static let bluetooth = ManagementOpcode(rawValue: 0x43)
    public static let diagnostics = ManagementOpcode(rawValue: 0x44)
    public static let events = ManagementOpcode(rawValue: 0x45)
    public static let capabilities = ManagementOpcode(rawValue: 0x46)
    public static let status = ManagementOpcode(rawValue: 0x47)
    // Changes (:203-220).
    public static let wifiConfigure = ManagementOpcode(rawValue: 0x50)
    public static let wifiForget = ManagementOpcode(rawValue: 0x51)
    public static let accessPointSet = ManagementOpcode(rawValue: 0x52)
    public static let deviceNameSet = ManagementOpcode(rawValue: 0x53)
    public static let restart = ManagementOpcode(rawValue: 0x54)
    public static let appLabel = ManagementOpcode(rawValue: 0x55)
    public static let appRevoke = ManagementOpcode(rawValue: 0x56)
    public static let pairingStart = ManagementOpcode(rawValue: 0x57)
    public static let pairingCancel = ManagementOpcode(rawValue: 0x58)
    public static let pairingRevoke = ManagementOpcode(rawValue: 0x59)
    public static let bluetoothOff = ManagementOpcode(rawValue: 0x5a)
    public static let wifiSuspend = ManagementOpcode(rawValue: 0x5b)
    public static let wifiRestore = ManagementOpcode(rawValue: 0x5c)
    public static let timerLimits = ManagementOpcode(rawValue: 0x5d)
    // Wi-Fi scan (:268-278).
    public static let wifiScanStart = ManagementOpcode(rawValue: 0x60)
    public static let wifiScanResults = ManagementOpcode(rawValue: 0x61)
    // Download on the timer (:298), phase 8. The firmware upload opcodes
    // 0x70-0x73 are deliberately absent: the phone never carries an image.
    public static let otaDownload = ManagementOpcode(rawValue: 0x74)

    public static let known: [ManagementOpcode] = [
        .continueResponse, .wifiStatus, .accessPoint, .deviceName, .bluetooth, .diagnostics,
        .events, .capabilities, .status, .wifiConfigure, .wifiForget, .accessPointSet,
        .deviceNameSet, .restart, .appLabel, .appRevoke, .pairingStart, .pairingCancel,
        .pairingRevoke, .bluetoothOff, .wifiSuspend, .wifiRestore, .timerLimits,
        .wifiScanStart, .wifiScanResults, .otaDownload,
    ]

    public var isKnown: Bool { Self.known.contains(self) }

    /// Only these carry a password, and only in the encrypted secret.
    public var carriesSecret: Bool { self == .wifiConfigure || self == .accessPointSet }

    /// Reads and Continue; the rest are mutations whose results the timer remembers.
    public var isRead: Bool {
        (0x3f...0x47).contains(rawValue) || self == .wifiScanResults
    }

    public var description: String { String(format: "0x%02x", rawValue) }
}

public enum BLEManagement {
    public static let version: UInt8 = 1
    public static let maxFrameBytes = 512
    public static let requestHeaderBytes = 15
    public static let macBytes = 16
    public static let maxSecretBytes = 64
    public static let responseHeaderBytes = 12
    public static let maxSegmentBytes = maxFrameBytes - responseHeaderBytes - macBytes
    public static let readyFrameBytes = 8
    public static let maxResponseBodyBytes = 8192
    public static let maxFragments = 32

    static let requestLabel = Data("OST-MGMT-v1".utf8)
    static let responseLabel = Data("OST-MGMT-RSP-v1".utf8)
    static let encryptionLabel = Data("OST-MGMT-ENC-v1".utf8)

    /// `HMAC-SHA256(session_key, "OST-MGMT-ENC-v1")[0:16]`.
    public static func encryptionKey(sessionKey: Data) -> Data {
        BLEControl.hmac(key: sessionKey, encryptionLabel).prefix(16)
    }

    /// `LE32(counter) || LE16(request_id) || 0x00 x 10`.
    public static func iv(counter: UInt32, requestID: UInt16) -> Data {
        var block = Data()
        block.appendLE(counter)
        block.appendLE(requestID)
        return block + Data(count: 10)
    }

    /// AES-128-CTR of a secret; the same call decrypts.
    public static func crypt(_ input: Data, sessionKey: Data, counter: UInt32, requestID: UInt16) throws -> Data {
        try ManagementCipher.aes128CTR(key: encryptionKey(sessionKey: sessionKey),
                                       iv: iv(counter: counter, requestID: requestID), input: input)
    }

    static func mac(_ key: Data, _ parts: [Data]) -> Data {
        var hmac = HMAC<SHA256>(key: SymmetricKey(data: key))
        for part in parts { hmac.update(data: part) }
        return Data(hmac.finalize()).prefix(macBytes)
    }

    /// Splits a frame into Management request writes of at most `maxWrite`
    /// bytes (ATT MTU - 3): a 2-byte header (index, last flag) and the next bytes.
    public static func fragments(_ frame: Data, maxWrite: Int) throws -> [Data] {
        guard maxWrite >= 3 else { throw ProtocolError(.invalidArgument, "write size too small") }
        let payload = maxWrite - 2
        let bytes = [UInt8](frame)
        var pieces: [[UInt8]] = []
        var offset = 0
        while offset < bytes.count {
            let end = min(offset + payload, bytes.count)
            pieces.append(Array(bytes[offset..<end]))
            offset = end
        }
        guard !pieces.isEmpty, pieces.count <= maxFragments else {
            throw ProtocolError(.invalidArgument, "a request must fit in 1-\(maxFragments) fragments")
        }
        return pieces.enumerated().map { index, piece in
            Data([UInt8(index), index == pieces.count - 1 ? 1 : 0] + piece)
        }
    }

    /// The JSON body of Continue: `{"request_id":N,"offset":K}`, in that order.
    public static func continueBody(requestID: UInt16, offset: Int) -> Data {
        Data("{\"request_id\":\(requestID),\"offset\":\(offset)}".utf8)
    }
}

/// A management request frame (docs/BLUETOOTH_MANAGEMENT.md:89-115).
public struct ManagementRequest: Sendable, Equatable {
    public let opcode: ManagementOpcode
    public let requestID: UInt16
    public let bootID: UInt32
    public let counter: UInt32
    public let body: Data
    public let secret: Data

    public init(opcode: ManagementOpcode, requestID: UInt16, bootID: UInt32, counter: UInt32,
                body: Data, secret: Data = Data()) {
        self.opcode = opcode
        self.requestID = requestID
        self.bootID = bootID
        self.counter = counter
        self.body = body
        self.secret = secret
    }

    /// Header, body, AES-128-CTR secret ciphertext and a 16-byte MAC over all of them.
    public func frame(sessionKey: Data) throws -> Data {
        guard opcode.isKnown else { throw ProtocolError(.invalidArgument, "opcode \(opcode) is not offered") }
        guard requestID != 0, counter != 0 else {
            throw ProtocolError(.invalidArgument, "request ID and counter must be nonzero")
        }
        guard sessionKey.count == BLEControl.sessionKeyBytes else {
            throw ProtocolError(.invalidArgument, "session key must be 32 bytes")
        }
        guard secret.count <= BLEManagement.maxSecretBytes, secret.isEmpty || opcode.carriesSecret else {
            throw ProtocolError(.invalidArgument, "only Wi-Fi and access point settings carry a secret of up to 64 bytes")
        }
        guard BLEManagement.requestHeaderBytes + body.count + secret.count + BLEManagement.macBytes
                <= BLEManagement.maxFrameBytes else {
            throw ProtocolError(.invalidArgument, "the request does not fit in 512 bytes")
        }
        let ciphertext = try BLEManagement.crypt(secret, sessionKey: sessionKey, counter: counter, requestID: requestID)
        var frame = Data([BLEManagement.version, opcode.rawValue])
        frame.appendLE(requestID)
        frame.appendLE(bootID)
        frame.appendLE(counter)
        frame.appendLE(UInt16(body.count))
        frame.append(UInt8(ciphertext.count))
        frame.append(body)
        frame.append(ciphertext)
        frame.append(BLEManagement.mac(sessionKey, [BLEManagement.requestLabel, frame]))
        return frame
    }
}

/// The 8-byte ready notification (docs/BLUETOOTH_MANAGEMENT.md:132-143). It
/// carries no MAC; the authenticated response is read for everything.
public struct ManagementReady: Sendable, Equatable {
    public let opcode: ManagementOpcode
    public let requestID: UInt16
    public let status: Int
    public let totalLength: Int

    public init(frame data: Data) throws {
        guard data.count == BLEManagement.readyFrameBytes else {
            throw ProtocolError(.length, "ready frame must be 8 bytes, got \(data.count)")
        }
        let b = ByteReader(data)
        guard b[0] == BLEManagement.version else { throw ProtocolError(.version, "management version \(b[0])") }
        opcode = ManagementOpcode(rawValue: b[1])
        requestID = b.u16(2)
        status = Int(b.u16(4))
        totalLength = Int(b.u16(6))
    }
}

/// One verified response segment (docs/BLUETOOTH_MANAGEMENT.md:145-169).
public struct ManagementSegment: Sendable, Equatable {
    public let opcode: ManagementOpcode
    public let requestID: UInt16
    public let status: Int
    public let totalLength: Int
    public let offset: Int
    public let body: Data

    /// Verifies the timer's MAC, bound to `counter`: the counter of the
    /// request being answered, or of the Continue that fetched this segment.
    public init(frame data: Data, sessionKey: Data, counter: UInt32) throws {
        let b = ByteReader(data)
        guard b.count >= BLEManagement.responseHeaderBytes + BLEManagement.macBytes,
              b.count <= BLEManagement.maxFrameBytes else {
            throw ProtocolError(.length, "response segment length \(b.count)")
        }
        guard b[0] == BLEManagement.version else { throw ProtocolError(.version, "management version \(b[0])") }
        let length = Int(b.u16(10))
        guard b.count == BLEManagement.responseHeaderBytes + length + BLEManagement.macBytes else {
            throw ProtocolError(.length, "response segment declares \(length) body bytes")
        }
        let signedEnd = BLEManagement.responseHeaderBytes + length
        let expected = BLEManagement.mac(sessionKey, [BLEManagement.responseLabel, Data.le(counter), b.slice(0..<signedEnd)])
        guard constantTimeEqual(expected, b.slice(signedEnd..<b.count)) else {
            throw ProtocolError(.authentication, "response segment MAC does not verify")
        }
        opcode = ManagementOpcode(rawValue: b[1])
        requestID = b.u16(2)
        status = Int(b.u16(4))
        totalLength = Int(b.u16(6))
        offset = Int(b.u16(8))
        body = b.slice(BLEManagement.responseHeaderBytes..<signedEnd)
    }
}

/// Reassembles one response from verified segments, in order, for one request.
public struct ManagementResponseAssembler: Sendable {
    public let opcode: ManagementOpcode
    public let requestID: UInt16
    public private(set) var status: Int?
    public private(set) var totalLength: Int?
    public private(set) var body = Data()

    public init(opcode: ManagementOpcode, requestID: UInt16) {
        self.opcode = opcode
        self.requestID = requestID
    }

    public var isComplete: Bool { totalLength.map { body.count == $0 } ?? false }

    /// The offset the next Continue asks for, or `nil` once complete.
    public var nextOffset: Int? { isComplete ? nil : body.count }

    /// Adds the next segment. Refuses a segment for another request, out of
    /// order, or inconsistent with the earlier ones.
    public mutating func append(_ segment: ManagementSegment) throws {
        guard segment.opcode == opcode, segment.requestID == requestID else {
            throw ProtocolError(.malformed, "segment answers opcode \(segment.opcode) request \(segment.requestID)")
        }
        guard !isComplete else { throw ProtocolError(.malformed, "response is already complete") }
        guard segment.totalLength <= BLEManagement.maxResponseBodyBytes else {
            throw ProtocolError(.length, "response body of \(segment.totalLength) bytes exceeds 8192")
        }
        if let totalLength, let status {
            guard segment.totalLength == totalLength, segment.status == status else {
                throw ProtocolError(.malformed, "segment disagrees with the earlier status or length")
            }
        }
        guard segment.offset == body.count else {
            throw ProtocolError(.malformed, "segment offset \(segment.offset), expected \(body.count)")
        }
        guard segment.offset + segment.body.count <= segment.totalLength,
              !segment.body.isEmpty || segment.totalLength == 0 else {
            throw ProtocolError(.malformed, "segment overruns the declared length")
        }
        status = segment.status
        totalLength = segment.totalLength
        body.append(segment.body)
    }
}
