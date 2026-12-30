import Foundation

// Decoders for the fixed-size frames of `ost-ble/1` (docs/BLUETOOTH.md).
//
// Each decoder checks only the frame's length and protocol-major byte, plus
// the schema bytes the reference client checks for capabilities. Every value
// field decodes as received: unknown states, flags, reasons, result codes,
// event types and Wi-Fi states become `unknown(raw)` and never throw, so
// newer firmware cannot disable this app's Unlock (S10). Whether a decoded
// value is plausible for a command is decided by the session layer, not here.

/// Capabilities frame, 24 bytes (docs/BLUETOOTH.md:281-304).
public struct BLECapabilities: Sendable, Equatable {
    public static let frameBytes = 24

    public let operations: UInt8
    public let security: UInt8
    public let inboundConnectionLimit: UInt8
    /// The owner's Maximum timer length. Changes while connected (byte 4-7).
    public let maximumDurationMS: UInt32
    public let statusIntervalMS: UInt32
    public let pairingWindowMS: UInt32
    public let eventHistoryCapacity: UInt8

    /// Validates the frame the way the reference does
    /// (`bluetooth-app/app.js:2016-2025`): bytes 1, 2, 16-18 and 20-23 must
    /// match, because they declare sizes both sides must agree on. Bytes 3,
    /// 4-15 and 19 are values and are only reported.
    public init(frame data: Data) throws {
        let b = try ByteReader.frame(data, length: Self.frameBytes, label: "capabilities")
        let expected: [(Int, UInt8)] = [(1, 0xff), (2, 0xff), (16, 32), (17, 20), (18, 20),
                                         (20, 20), (21, 44), (22, 8), (23, 14)]
        for (offset, value) in expected where b[offset] != value {
            throw ProtocolError(.incompatible,
                                "capabilities byte \(offset) is \(b[offset]), expected \(value)")
        }
        operations = b[1]
        security = b[2]
        inboundConnectionLimit = b[3]
        maximumDurationMS = b.u32(4)
        statusIntervalMS = b.u32(8)
        pairingWindowMS = b.u32(12)
        eventHistoryCapacity = b[19]
    }
}

/// Control challenge, 20 bytes (docs/BLUETOOTH.md:336-345).
public struct BLEChallenge: Sendable, Equatable {
    public static let frameBytes = 20

    public let flags: UInt8
    public let failedAttempts: UInt8
    public let failureLimit: UInt8
    public let bootID: UInt32
    public let nonce: Data

    public init(frame data: Data) throws {
        let b = try ByteReader.frame(data, length: Self.frameBytes, label: "challenge")
        flags = b[1]
        failedAttempts = b[2]
        failureLimit = b[3]
        bootID = b.u32(4)
        nonce = b.slice(8..<20)
    }

    public init(flags: UInt8, failedAttempts: UInt8 = 0, failureLimit: UInt8 = 5, bootID: UInt32, nonce: Data) {
        self.flags = flags
        self.failedAttempts = failedAttempts
        self.failureLimit = failureLimit
        self.bootID = bootID
        self.nonce = nonce
    }

    /// Bit 0: a paired key is loaded.
    public var keyLoaded: Bool { flags & 0x01 != 0 }
    /// Bit 1: this connection is authenticated.
    public var authenticated: Bool { flags & 0x02 != 0 }
    /// Bit 2: a Pairing Commit was durably accepted on this connection.
    public var commitAccepted: Bool { flags & 0x04 != 0 }
    /// Bits this app does not know, kept for diagnostics.
    public var unknownFlags: UInt8 { flags & ~0x07 }
}

/// Live status, 20 bytes (docs/BLUETOOTH.md:492-500; layout as decoded by
/// `bluetooth-app/app.js:596-614`).
public struct BLELiveStatus: Sendable, Equatable {
    public static let frameBytes = 20

    public let state: BLETimerState
    public let flags: UInt8
    public let releaseReason: BLEReleaseReason
    public let remainingMS: UInt32
    public let sessionDurationMS: UInt32
    public let eventRevision: UInt32
    public let sessionSequence: UInt32

    public init(frame data: Data) throws {
        let b = try ByteReader.frame(data, length: Self.frameBytes, label: "live status")
        state = BLETimerState(byte: b[1])
        flags = b[2]
        releaseReason = BLEReleaseReason(byte: b[3])
        remainingMS = b.u32(4)
        sessionDurationMS = b.u32(8)
        eventRevision = b.u32(12)
        sessionSequence = b.u32(16)
    }

    public var controlsLocked: Bool { flags & 0x01 != 0 }
    public var emergencyActive: Bool { flags & 0x02 != 0 }
    /// The timer's command to its output. Not evidence about the lock (SAFETY.md:56).
    public var outputEnergized: Bool { flags & 0x04 != 0 }
    /// A clear bit means allowed, which is also what older firmware reports.
    public var pauseAllowed: Bool { flags & 0x08 == 0 }
    public var controlLockAllowed: Bool { flags & 0x10 == 0 }
    public var unknownFlags: UInt8 { flags & ~0x1f }
}

/// Control result, 20 bytes (docs/BLUETOOTH.md:435-459).
public struct BLEResult: Sendable, Equatable {
    public static let frameBytes = 20

    public let opcode: UInt8
    public let requestID: UInt16
    public let code: BLEResultCode
    public let flags: UInt8
    public let state: BLETimerState
    public let releaseReason: BLEReleaseReason
    public let bootID: UInt32
    public let sessionSequence: UInt32
    public let remainingMS: UInt32

    public init(frame data: Data) throws {
        let b = try ByteReader.frame(data, length: Self.frameBytes, label: "result")
        opcode = b[1]
        requestID = b.u16(2)
        code = BLEResultCode(byte: b[4])
        flags = b[5]
        state = BLETimerState(byte: b[6])
        releaseReason = BLEReleaseReason(byte: b[7])
        bootID = b.u32(8)
        sessionSequence = b.u32(12)
        remainingMS = b.u32(16)
    }

    public var changed: Bool { flags & 0x01 != 0 }
    /// The result describes the original application, not now (docs/BLUETOOTH.md:487-490).
    public var duplicate: Bool { flags & 0x02 != 0 }
    public var unknownFlags: UInt8 { flags & ~0x03 }
}

/// Event detail, 20 bytes (docs/BLUETOOTH.md:502-526).
public struct BLEEvent: Sendable, Equatable {
    public static let frameBytes = 20

    public let kind: TimerEventKind
    public let code: UInt8
    public let state: BLETimerState
    public let flags: UInt8
    public let eventID: UInt32
    public let uptimeMS: UInt32
    public let valueMS: Int32
    public let sessionSequence: UInt32

    public init(frame data: Data) throws {
        let b = try ByteReader.frame(data, length: Self.frameBytes, label: "event")
        code = b[1]
        kind = TimerEventKind(code: b[1])
        state = BLETimerState(byte: b[2])
        flags = b[3]
        eventID = b.u32(4)
        uptimeMS = b.u32(8)
        valueMS = b.i32(12)
        sessionSequence = b.u32(16)
    }

    public var controlsLocked: Bool { flags & 0x01 != 0 }
    public var emergencyActive: Bool { flags & 0x02 != 0 }
    public var historyTruncated: Bool { flags & 0x04 != 0 }
}

/// System information, 44 bytes (docs/BLUETOOTH.md:306-332).
public struct BLESystemInformation: Sendable, Equatable {
    public static let frameBytes = 44

    public enum WiFiState: Sendable, Equatable, Hashable {
        case accessPointMode, connecting, connected, failed, disconnected
        /// 1.1.0 Bluetooth-only mode.
        case temporarilyDisabled
        case unknown(UInt8)

        public init(byte: UInt8) {
            switch byte {
            case 0: self = .accessPointMode
            case 1: self = .connecting
            case 2: self = .connected
            case 3: self = .failed
            case 4: self = .disconnected
            case 5: self = .temporarilyDisabled
            default: self = .unknown(byte)
            }
        }
    }

    public enum ResetReason: Sendable, Equatable, Hashable {
        case unknownReason, powerOn, external, software, panic, interruptWatchdog
        case taskWatchdog, otherWatchdog, deepSleep, brownout, sdio
        case unknown(UInt8)

        public init(byte: UInt8) {
            let known: [ResetReason] = [.unknownReason, .powerOn, .external, .software, .panic,
                                        .interruptWatchdog, .taskWatchdog, .otherWatchdog,
                                        .deepSleep, .brownout, .sdio]
            self = Int(byte) < known.count ? known[Int(byte)] : .unknown(byte)
        }
    }

    public let resetReason: ResetReason
    public let wifiState: WiFiState
    public let flags: UInt8
    public let uptimeMS: UInt32
    public let freeHeapBytes: UInt32
    public let largestFreeBlockBytes: UInt32
    public let minimumFreeHeapBytes: UInt32
    public let applicationBytes: UInt32
    public let updateCapacityBytes: UInt32
    public let flashBytes: UInt32
    public let stationIPv4: [UInt8]
    public let stationRSSI: Int8
    public let accessPointClients: UInt8
    public let accessPointClientLimit: UInt8
    public let heapFragmentationPercent: UInt8
    public let bluetoothMTU: UInt16
    /// `nil` when the timer reports 127, "unavailable".
    public let bluetoothRSSI: Int8?

    public init(frame data: Data) throws {
        let b = try ByteReader.frame(data, length: Self.frameBytes, label: "system information")
        resetReason = ResetReason(byte: b[1])
        wifiState = WiFiState(byte: b[2])
        flags = b[3]
        uptimeMS = b.u32(4)
        freeHeapBytes = b.u32(8)
        largestFreeBlockBytes = b.u32(12)
        minimumFreeHeapBytes = b.u32(16)
        applicationBytes = b.u32(20)
        updateCapacityBytes = b.u32(24)
        flashBytes = b.u32(28)
        stationIPv4 = Array(b.bytes[32..<36])
        stationRSSI = Int8(bitPattern: b[36])
        accessPointClients = b[37]
        accessPointClientLimit = b[38]
        heapFragmentationPercent = b[39]
        bluetoothMTU = b.u16(40)
        bluetoothRSSI = b[42] == 127 ? nil : Int8(bitPattern: b[42])
        // Byte 43 is reserved; a nonzero value from newer firmware is ignored.
    }

    public var stationConnected: Bool { flags & 0x01 != 0 }
    public var accessPointRunning: Bool { flags & 0x02 != 0 }
    public var configuredAccessPointMode: Bool { flags & 0x04 != 0 }
    public var stationRetryPaused: Bool { flags & 0x08 != 0 }
    public var bluetoothConnected: Bool { flags & 0x10 != 0 }
    public var appAuthenticated: Bool { flags & 0x20 != 0 }

    /// Dotted IPv4 address when the station is connected and the octets are not all zero.
    public var stationAddress: String? {
        guard stationConnected, stationIPv4.contains(where: { $0 != 0 }) else { return nil }
        return stationIPv4.map(String.init).joined(separator: ".")
    }
}
