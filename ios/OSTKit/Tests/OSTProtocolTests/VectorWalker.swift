import Foundation
import OSTKitFixtures
@testable import OSTProtocol

/// Every hex value in a vector file, with its dotted path
/// (`wifi_status.segment0_hex`, `wifi_configure.fragments_mtu23_hex[2]`).
struct HexEntry {
    let path: String
    let data: Data

    /// The last path component without an array index.
    var key: String {
        let last = path.split(separator: ".").last.map(String.init) ?? path
        return last.split(separator: "[").first.map(String.init) ?? last
    }
}

enum VectorWalker {
    static func hexEntries(in value: Any, path: String = "") throws -> [HexEntry] {
        var entries: [HexEntry] = []
        if let object = value as? [String: Any] {
            for key in object.keys.sorted() {
                let child = path.isEmpty ? key : "\(path).\(key)"
                if key.hasSuffix("_hex"), let text = object[key] as? String {
                    entries.append(HexEntry(path: child, data: try Fixtures.hex(text)))
                } else if key.hasSuffix("_hex"), let list = object[key] as? [Any] {
                    for (index, item) in list.enumerated() {
                        guard let text = item as? String else { throw FixtureError("\(child)[\(index)] is not hex") }
                        entries.append(HexEntry(path: "\(child)[\(index)]", data: try Fixtures.hex(text)))
                    }
                } else {
                    entries += try hexEntries(in: object[key] as Any, path: child)
                }
            }
        } else if let list = value as? [Any] {
            for (index, item) in list.enumerated() {
                entries += try hexEntries(in: item, path: "\(path)[\(index)]")
            }
        }
        return entries
    }

    /// Decodes a Bluetooth frame chosen by the name of its vector, so frames
    /// added to tests/vectors/ost_ble_v1.json later are decoded without a
    /// change here. Returns `nil` when the name names no decodable frame.
    static func decodeControlFrame(named path: String, _ data: Data, sessionKey: Data?) throws -> Any? {
        let name = path.lowercased()
        guard name.hasSuffix("frame_hex") || name.contains("frame_hex[") else { return nil }
        // Status, result and event frames are all 20 bytes, so a name that
        // matches two families could decode "successfully" as the wrong one.
        let families = ["capabilities", "system_info", "status", "result", "event", "challenge", "nickname", "command"]
        let matched = families.filter { name.contains($0) }
        guard matched.count <= 1 else { throw FixtureError("\(path) names more than one frame type: \(matched)") }
        if name.contains("capabilities") { return try BLECapabilities(frame: data) }
        if name.contains("system_information") || name.contains("system_info") {
            return try BLESystemInformation(frame: data)
        }
        if name.contains("status") { return try BLELiveStatus(frame: data) }
        if name.contains("result") { return try BLEResult(frame: data) }
        if name.contains("event") { return try BLEEvent(frame: data) }
        if name.contains("challenge") { return try BLEChallenge(frame: data) }
        if name.contains("nickname") { return try BLENicknameRecord(record: data) }
        if name.contains("command"), let sessionKey { return try BLECommand.parse(frame: data, sessionKey: sessionKey) }
        return nil
    }
}
