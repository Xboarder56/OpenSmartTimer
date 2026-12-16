// swift-tools-version: 6.2
// OSTKit: protocols, session engine, transports and persistence. No UI.
// Everything here is tested with `swift test` on a Mac; see ../README.md.
import PackageDescription

let strict: [SwiftSetting] = [.treatAllWarnings(as: .error)]

let package = Package(
    name: "OSTKit",
    platforms: [.iOS(.v26), .macOS(.v26)],
    products: [
        .library(name: "OSTProtocol", targets: ["OSTProtocol"]),
        .library(name: "OSTCore", targets: ["OSTCore"]),
        .library(name: "OSTBluetooth", targets: ["OSTBluetooth"]),
        .library(name: "OSTNetwork", targets: ["OSTNetwork"]),
        .library(name: "OSTRelay", targets: ["OSTRelay"]),
        .library(name: "OSTPersistence", targets: ["OSTPersistence"]),
    ],
    targets: [
        .target(name: "OSTProtocol", swiftSettings: strict),
        .target(name: "OSTCore", dependencies: ["OSTProtocol"], swiftSettings: strict),
        .target(name: "OSTBluetooth", dependencies: ["OSTCore", "OSTProtocol"], swiftSettings: strict),
        .target(name: "OSTNetwork", dependencies: ["OSTCore", "OSTProtocol"], swiftSettings: strict),
        .target(name: "OSTRelay", dependencies: ["OSTCore", "OSTProtocol"], swiftSettings: strict),
        .target(name: "OSTPersistence", dependencies: ["OSTCore"], swiftSettings: strict),

        // Locates the repository's shared vectors (tests/vectors/) in place.
        .target(name: "OSTKitFixtures", path: "Tests/OSTKitFixtures", swiftSettings: strict),

        .testTarget(name: "OSTProtocolTests", dependencies: ["OSTProtocol", "OSTKitFixtures"], swiftSettings: strict),
        .testTarget(name: "OSTCoreTests", dependencies: ["OSTCore"], swiftSettings: strict),
        .testTarget(name: "OSTBluetoothTests", dependencies: ["OSTBluetooth"], swiftSettings: strict),
        .testTarget(name: "OSTNetworkTests", dependencies: ["OSTNetwork"], swiftSettings: strict),
        .testTarget(name: "OSTRelayTests", dependencies: ["OSTRelay"], swiftSettings: strict),
        .testTarget(name: "OSTPersistenceTests", dependencies: ["OSTPersistence"], swiftSettings: strict),
    ]
)
