// swift-tools-version: 6.0
// [POS] SwiftPM package manifest linking generated UniFFI bindings with the Rust static library.

import Foundation
import PackageDescription

let packageDirectory = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
let coreLibraryDirectory = packageDirectory
    .appendingPathComponent("../build/current")
    .standardizedFileURL.path

let package = Package(
    name: "MyrmMobileKit",
    platforms: [.iOS(.v17), .macOS(.v14)],
    products: [
        .library(name: "MyrmMobileKit", targets: ["MyrmMobileKit"]),
    ],
    targets: [
        .target(
            name: "myrm_mobile_coreFFI",
            path: "Sources/myrm_mobile_coreFFI",
            exclude: ["_ARCH.md", ".gitkeep"],
            publicHeadersPath: "."
        ),
        .target(
            name: "MyrmMobileKit",
            dependencies: ["myrm_mobile_coreFFI"],
            path: "Sources/MyrmMobileKit",
            exclude: [
                "_ARCH.md",
                "Core/_ARCH.md",
                "Credentials/_ARCH.md",
                "Transport/_ARCH.md",
                "E2EE/_ARCH.md",
                "Approvals/_ARCH.md",
                "Notifications/_ARCH.md",
                "Generated/_ARCH.md",
                "Generated/.gitkeep",
            ],
            linkerSettings: [
                .unsafeFlags(["-L\(coreLibraryDirectory)", "-lmyrm_mobile_core"]),
                .linkedFramework("Security"),
            ]
        ),
        .testTarget(
            name: "MyrmMobileKitTests",
            dependencies: ["MyrmMobileKit"],
            path: "Tests/MyrmMobileKitTests",
            exclude: [
                "_ARCH.md",
                "Support/_ARCH.md",
            ]
        ),
    ],
    swiftLanguageModes: [.v5]
)
