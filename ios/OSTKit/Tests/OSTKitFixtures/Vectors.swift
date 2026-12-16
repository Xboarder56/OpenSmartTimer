import Foundation

/// Locates the repository's shared test vectors and this package's own
/// synthetic fixtures in place, by a path relative to this source file.
/// There are no copies under ios/, so the iOS tests cannot drift from what
/// the firmware and the web app are checked against (design spec 10.3).
public enum Fixtures {
    /// `ios/OSTKit/Tests/OSTKitFixtures/Vectors.swift` -> repository root.
    public static let repositoryRoot: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent()   // OSTKitFixtures
        .deletingLastPathComponent()   // Tests
        .deletingLastPathComponent()   // OSTKit
        .deletingLastPathComponent()   // ios
        .deletingLastPathComponent()   // repository root

    /// `tests/vectors/<name>`: protocol truth shared with firmware and web.
    public static func vectorURL(_ name: String) -> URL {
        repositoryRoot.appendingPathComponent("tests/vectors").appendingPathComponent(name)
    }

    /// `ios/OSTKit/Tests/Fixtures/<name>`: inputs that are not protocol truth.
    public static func syntheticURL(_ name: String) -> URL {
        repositoryRoot.appendingPathComponent("ios/OSTKit/Tests/Fixtures").appendingPathComponent(name)
    }

    public static func json(at url: URL) throws -> Any {
        try JSONSerialization.jsonObject(with: Data(contentsOf: url))
    }

    public static func object(at url: URL) throws -> [String: Any] {
        guard let object = try json(at: url) as? [String: Any] else {
            throw FixtureError("\(url.lastPathComponent) is not a JSON object")
        }
        return object
    }

    public static func hex(_ text: String) throws -> Data {
        let characters = Array(text.utf8)
        guard characters.count.isMultiple(of: 2) else { throw FixtureError("odd-length hex") }
        var data = Data(capacity: characters.count / 2)
        var index = 0
        while index < characters.count {
            guard let byte = UInt8(String(decoding: characters[index..<index + 2], as: UTF8.self), radix: 16) else {
                throw FixtureError("invalid hex")
            }
            data.append(byte)
            index += 2
        }
        return data
    }
}

public struct FixtureError: Error, CustomStringConvertible {
    public let description: String
    public init(_ description: String) { self.description = description }
}

extension Data {
    public var hexString: String { map { String(format: "%02x", $0) }.joined() }
}
