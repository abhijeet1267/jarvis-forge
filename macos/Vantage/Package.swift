// swift-tools-version:5.9
import PackageDescription
import Foundation

// Absolute: `-sectcreate` resolves relative paths against the
// linker's working directory, which dropped a 7-byte stub instead.
let packageDir = URL(fileURLWithPath: #filePath).deletingLastPathComponent().path

let package = Package(
    name: "Vantage",
    platforms: [.macOS(.v13)],
    products: [
        .executable(name: "Vantage", targets: ["Vantage"])
    ],
    dependencies: [
        // A maintained CommonMark parser. The brief forbids hand-rolling a
        // Markdown parser with regular expressions, and that is right: nested
        // lists, fenced code with embedded fences, tables and emphasis are a
        // specification, not a pattern. apple/swift-markdown is the reference
        // implementation for Swift and is pinned by version.
        .package(url: "https://github.com/apple/swift-markdown.git", from: "0.4.0"),
    ],
    targets: [
        .executableTarget(
            name: "Vantage",
            dependencies: [
                .product(name: "Markdown", package: "swift-markdown"),
            ],
            path: "Sources",
            // `Info.plist` is consumed by the linker below, not by SwiftPM as a
            // resource. Declaring it excluded is what stops SwiftPM reporting it
            // as an unhandled file on every build -- a warning that would train
            // a reader to ignore build output.
            exclude: ["Info.plist"],
            // TCC reads the usage descriptions from the executable's own
            // `__TEXT,__info_plist` section, not from `Vantage.app/Contents/Info.plist`.
            //
            // Measured 2026-11-24: the release binary carried no embedded plist, so
            // `SFSpeechRecognizer.requestAuthorization` died in `tccd` with
            // "attempted to access privacy-sensitive data without a usage
            // description" (SIGABRT, namespace TCC). The bundle plist had both keys
            // and was not the one being read. Nothing had ever pressed the mic
            // button, so the crash had never happened.
            linkerSettings: [
                .unsafeFlags([
                    "-Xlinker", "-sectcreate",
                    "-Xlinker", "__TEXT",
                    "-Xlinker", "__info_plist",
                    "-Xlinker", "\(packageDir)/Sources/Info.plist",
                ], .when(platforms: [.macOS])),
            ]
        ),
        .testTarget(
            name: "VantageTests",
            dependencies: ["Vantage"],
            path: "Tests/VantageTests"
        )
    ]
)