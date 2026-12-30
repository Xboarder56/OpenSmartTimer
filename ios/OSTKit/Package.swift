// swift-tools-version: 6.2
// OSTKit: protocols, session engine, transports and persistence. No UI.
// Everything here is tested with `swift test` on a Mac; see ../README.md.
import PackageDescription

// Warnings fail the build through ios/Scripts/check.sh (-warnings-as-errors),
// not a manifest setting: Xcode 26 builds this package as a dependency with
// -suppress-warnings and refuses the two together.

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
        .target(name: "OSTProtocol"),
        .target(name: "OSTCore", dependencies: ["OSTProtocol"]),
        .target(name: "OSTBluetooth", dependencies: ["OSTCore", "OSTProtocol"]),
        .target(name: "OSTNetwork", dependencies: ["OSTCore", "OSTProtocol"]),
        .target(name: "OSTRelay", dependencies: ["OSTCore", "OSTProtocol"]),
        .target(name: "OSTPersistence", dependencies: ["OSTCore"]),

        // Locates the repository's shared vectors (tests/vectors/) in place.
        .target(name: "OSTKitFixtures", path: "Tests/OSTKitFixtures"),

        .testTarget(name: "OSTProtocolTests", dependencies: ["OSTProtocol", "OSTKitFixtures"]),
        .testTarget(name: "OSTCoreTests", dependencies: ["OSTCore"]),
        .testTarget(name: "OSTBluetoothTests", dependencies: ["OSTBluetooth"]),
        .testTarget(name: "OSTNetworkTests", dependencies: ["OSTNetwork"]),
        .testTarget(name: "OSTRelayTests", dependencies: ["OSTRelay"]),
        .testTarget(name: "OSTPersistenceTests", dependencies: ["OSTPersistence"]),
    ]
)
