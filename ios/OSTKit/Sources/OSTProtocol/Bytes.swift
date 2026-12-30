import Foundation

/// A structural problem with bytes or JSON received from a timer: the wrong
/// length, the wrong protocol version, an incompatible schema, or a malformed
/// body. Value-level novelty (an unknown state, flag, result code, event type
/// or Wi-Fi state) is never an error; it decodes to an `unknown` case (S10).
public struct ProtocolError: Error, Equatable, Sendable, CustomStringConvertible {
    public enum Kind: String, Sendable {
        case length, version, incompatible, malformed, invalidArgument, authentication
    }

    public let kind: Kind
    public let message: String

    public init(_ kind: Kind, _ message: String) {
        self.kind = kind
        self.message = message
    }

    public var description: String { "\(kind.rawValue): \(message)" }
}

/// Little-endian reads over a byte array that always starts at index 0, so a
/// `Data` slice with a nonzero start index cannot misplace a field.
struct ByteReader {
    let bytes: [UInt8]

    init(_ data: Data) { bytes = Array(data) }

    var count: Int { bytes.count }

    subscript(_ offset: Int) -> UInt8 { bytes[offset] }

    func u16(_ offset: Int) -> UInt16 {
        UInt16(bytes[offset]) | UInt16(bytes[offset + 1]) << 8
    }

    func u32(_ offset: Int) -> UInt32 {
        UInt32(bytes[offset])
            | UInt32(bytes[offset + 1]) << 8
            | UInt32(bytes[offset + 2]) << 16
            | UInt32(bytes[offset + 3]) << 24
    }

    func i32(_ offset: Int) -> Int32 { Int32(bitPattern: u32(offset)) }

    func slice(_ range: Range<Int>) -> Data { Data(bytes[range]) }

    /// Checks the fixed length and the protocol-major byte of an `ost-ble/1` frame.
    static func frame(_ data: Data, length: Int, label: String) throws -> ByteReader {
        guard data.count == length else {
            throw ProtocolError(.length, "\(label) frame must be \(length) bytes, got \(data.count)")
        }
        let reader = ByteReader(data)
        guard reader[0] == 1 else {
            throw ProtocolError(.version, "\(label) frame has protocol major \(reader[0]), expected 1")
        }
        return reader
    }
}

extension Data {
    mutating func appendLE(_ value: UInt16) {
        append(UInt8(truncatingIfNeeded: value))
        append(UInt8(truncatingIfNeeded: value >> 8))
    }

    mutating func appendLE(_ value: UInt32) {
        for shift in stride(from: 0, to: 32, by: 8) {
            append(UInt8(truncatingIfNeeded: value >> UInt32(shift)))
        }
    }

    static func le(_ value: UInt32) -> Data {
        var data = Data()
        data.appendLE(value)
        return data
    }
}

/// Constant-time comparison for MACs.
func constantTimeEqual(_ left: Data, _ right: Data) -> Bool {
    guard left.count == right.count else { return false }
    var difference: UInt8 = 0
    for (a, b) in zip(left, right) { difference |= a ^ b }
    return difference == 0
}
