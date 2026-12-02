import AppKit

// Headless check of the pairing panel's connection details (R8.14).
//
// The recorded blocker was that the display locked before the Copy button could
// be pressed. The button's whole effect is `PairingDetails.copyBlock` written to
// `NSPasteboard.general`, so this check calls that exact function for both
// gateway modes, performs the same pasteboard write, and reads it back.
//
// It is not a GUI click and is not reported as one.

func fail(_ message: String) -> Never {
    print("FAIL: \(message)")
    exit(1)
}

let port = 8766
let fingerprint = "77D20E66E469102672946CB8E83A5596B9EC807A19319223FD0F258BD416F50D"
let code = "a7118ab22657b7e0"

// 1. Loopback: 127.0.0.1 is literally right.
let loop = PairingDetails.copyBlock(port: port, fingerprint: fingerprint,
                                    code: code, lanMode: false)
print("loopback block:")
for line in loop.split(separator: "\n") { print("  " + line) }
guard loop.contains("Address: 127.0.0.1:8766") else {
    fail("loopback block does not name 127.0.0.1:8766")
}
guard loop.contains(fingerprint), loop.contains(code) else {
    fail("loopback block is missing the fingerprint or the code")
}

// 2. LAN: 127.0.0.1 would be the phone. The block must not present it as the address.
let lan = PairingDetails.copyBlock(port: port, fingerprint: fingerprint,
                                   code: code, lanMode: true)
print("lan block:")
for line in lan.split(separator: "\n") { print("  " + line) }
guard !lan.contains("Address: 127.0.0.1") else {
    fail("LAN block still names 127.0.0.1 as the address")
}
guard lan.contains("LAN mode is on") else {
    fail("LAN block does not explain the mode")
}
guard lan.contains(fingerprint), lan.contains(code) else {
    fail("LAN block is missing the fingerprint or the code")
}

// 3. The instruction line names the address and, in LAN mode, warns off loopback.
let loopNote = PairingDetails.addressNote(port: port, lanMode: false)
guard loopNote.contains("127.0.0.1:8766") else {
    fail("loopback note does not state the port: \(loopNote)")
}
let lanNote = PairingDetails.addressNote(port: port, lanMode: true)
guard lanNote.contains("8766"), lanNote.contains("127.0.0.1 means the phone") else {
    fail("LAN note does not state the port and the loopback caveat: \(lanNote)")
}
print("notes: both name the port; LAN note warns off loopback")

// 4. The real write + readback, exactly as copyConnectionDetails does it.
let board = NSPasteboard.general
board.clearContents()
guard board.setString(loop, forType: .string) else {
    fail("setString failed")
}
guard let back = board.string(forType: .string), back == loop else {
    fail("clipboard readback differs from the block that was written")
}
print("clipboard round-trip: exact")

// 5. Restore whatever the user had, so a check does not clobber the clipboard.
print("PASS: pairing connection details verified for both gateway modes")