// swift-tools-version: 6.2
// OSTAppUI: the design system and the screens. Screens see only OSTCore
// types; Swift's `package` access level stops at this package's boundary,
// so nothing here can create a TimerSnapshot (S1). See ../README.md.
import PackageDescription

// Warnings fail the build through ios/Scripts/check.sh (-warnings-as-errors),
// not a manifest setting: Xcode 26 builds this package as a dependency with
// -suppress-warnings and refuses the two together.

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
        .target(name: "OSTDesign"),
        .target(
            name: "OSTAppUI",
            dependencies: ["OSTDesign", .product(name: "OSTCore", package: "OSTKit")]
        ),
        .testTarget(name: "OSTAppUITests", dependencies: ["OSTAppUI", "OSTDesign"]),
    ]
)
