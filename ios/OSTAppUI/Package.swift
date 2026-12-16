// swift-tools-version: 6.2
// OSTAppUI: the design system and the screens. Screens see only OSTCore
// types; Swift's `package` access level stops at this package's boundary,
// so nothing here can create a TimerSnapshot (S1). See ../README.md.
import PackageDescription

let strict: [SwiftSetting] = [.treatAllWarnings(as: .error)]

let package = Package(
    name: "OSTAppUI",
    platforms: [.iOS(.v26), .macOS(.v26)],
    products: [
        .library(name: "OSTDesign", targets: ["OSTDesign"]),
        .library(name: "OSTAppUI", targets: ["OSTAppUI"]),
    ],
    dependencies: [
        .package(path: "../OSTKit"),
    ],
    targets: [
        .target(name: "OSTDesign", swiftSettings: strict),
        .target(
            name: "OSTAppUI",
            dependencies: ["OSTDesign", .product(name: "OSTCore", package: "OSTKit")],
            swiftSettings: strict
        ),
        .testTarget(name: "OSTAppUITests", dependencies: ["OSTAppUI", "OSTDesign"], swiftSettings: strict),
    ]
)
