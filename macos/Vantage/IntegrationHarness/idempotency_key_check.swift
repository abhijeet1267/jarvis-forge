import Foundation

// Idempotency-key harness for the native `/command` transport.
//
// Two layers, because either alone would be a weaker claim than it looks:
//
//  1. The key-lifecycle RULES (`CommandIdempotency`), executed directly: a new
//     send is a new key, a retry of the same text is the same key, a different
//     text is a different key.
//  2. The REAL ConversationService + APIClient against a local stub server that
//     records every `Idempotency-Key` it receives. This is what proves the
//     header is actually on the wire and that the retry path reuses it -- the
//     rules being correct in isolation would not.
//
// It does NOT prove a button press. `swift test` cannot run on this machine
// (Command Line Tools only, no XCTest); this is the same execute-and-assert
// path the other IntegrationHarness scripts use.

let BASE = "/tmp/idem_harness"
let MODEF = BASE + "/mode"
let PORTF = BASE + "/port"
let KEYSF = BASE + "/keys"

func readFile(_ p: String) -> String {
    (try? String(contentsOfFile: p, encoding: .utf8))?
        .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
}
func setMode(_ m: String) {
    try? m.write(toFile: MODEF, atomically: true, encoding: .utf8)
}
/// Every Idempotency-Key the stub has received, in order. Empty string = the
/// header was absent, which is recorded too: "no header" is a result.
func receivedKeys() -> [String] {
    readFile(KEYSF).split(separator: "\n", omittingEmptySubsequences: false)
        .map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
}

var failures = 0
func check(_ name: String, _ ok: Bool, _ detail: @autoclosure () -> String = "") {
    print("\(ok ? "PASS" : "FAIL")  \(name)\(ok || detail().isEmpty ? "" : "  [\(detail())]")")
    if !ok { failures += 1 }
}

// MARK: - 1. The key-lifecycle rules

let a = CommandIdempotency.newSubmission("open Calculator")
let b = CommandIdempotency.newSubmission("open Calculator")
check("a new send mints a non-empty key", !a.key.isEmpty)
check("two identical sends get DIFFERENT keys (they are two submissions)",
      a.key != b.key, "both \(a.key)")

let retried = CommandIdempotency.retry(of: "open Calculator", pending: a)
check("a retry of the same submission REUSES its key", retried.key == a.key,
      "\(a.key) -> \(retried.key)")

let different = CommandIdempotency.retry(of: "open TextEdit", pending: a)
check("a retry of different text does NOT reuse the key (no backend 409)",
      different.key != a.key, "reused \(a.key)")
check("a retry with nothing pending mints a key", !CommandIdempotency.retry(
    of: "open Calculator", pending: nil).key.isEmpty)

// A key must never be reused across texts even when the two texts differ only
// in whitespace -- the backend fingerprints the text, so it would refuse.
let spaced = CommandIdempotency.retry(of: "open Calculator ", pending: a)
check("near-identical text still gets a fresh key", spaced.key != a.key)

// MARK: - 2. The header on the wire, through the real service

var port = 0
for _ in 0..<40 {
    if let v = Int(readFile(PORTF)), v > 0 { port = v; break }
    Thread.sleep(forTimeInterval: 0.1)
}
if port == 0 { print("FAIL: stub backend did not start"); exit(1) }

let scratch = NSTemporaryDirectory() + "/idem_home_" + String(Int.random(in: 0..<999999))
try? FileManager.default.createDirectory(atPath: scratch, withIntermediateDirectories: true)
try? "harness-token".write(toFile: scratch + "/api_token", atomically: true, encoding: .utf8)
setenv("JARVIS_BACKEND_PORT", String(port), 1)
setenv("JARVIS_HOME", scratch, 1)

let svc = ConversationService(timeout: 20)

// A plain question reaches /command (Mac control and the desktop planner do
// not intercept it: it names no Mac action, so it falls through).
setMode("success")
_ = await svc.send("What is the sun?")

var keys = receivedKeys()
check("the /command POST carried an Idempotency-Key header",
      keys.count == 1 && !keys[0].isEmpty && keys[0] != "NONE", "\(keys)")
let firstKey = keys.first ?? ""

// A second, genuinely new Send must not reuse the first key.
_ = await svc.send("What is the moon?")
keys = receivedKeys()
check("a second new send used a DIFFERENT key", keys.count == 2 && keys[1] != firstKey,
      "\(keys)")

// The retry path: the turn fails, then `retry()` re-sends the same text. The
// second attempt must carry the SAME key as the failed first attempt, or the
// backend cannot tell the retry from new work.
setMode("provider_fail")
_ = await svc.send("A question that fails once")
let failedKey = receivedKeys().last ?? ""
setMode("success")
await svc.retry()
let retryKey = receivedKeys().last ?? ""
check("retry reused the failed attempt's key", retryKey == failedKey && !failedKey.isEmpty,
      "failed \(failedKey) -> retry \(retryKey)")

// After a successful send, a retry is a NEW submission (the last one completed)
// -- reusing a completed key would make the backend answer from the old record.
setMode("success")
_ = await svc.send("A question that succeeds")
let completedKey = receivedKeys().last ?? ""
await svc.retry()
let afterCompleteKey = receivedKeys().last ?? ""
check("a retry after a completed send gets a fresh key",
      afterCompleteKey != completedKey && !afterCompleteKey.isEmpty,
      "completed \(completedKey) -> retry \(afterCompleteKey)")

// A new send after a failure is new work, not a retry of the failed one.
setMode("provider_fail")
_ = await svc.send("A question that fails again")
let failedAgainKey = receivedKeys().last ?? ""
setMode("success")
_ = await svc.send("A different question entirely")
let newSendKey = receivedKeys().last ?? ""
check("a new send after a failure gets a fresh key", newSendKey != failedAgainKey,
      "\(failedAgainKey) -> \(newSendKey)")

// A new conversation must not carry a pending submission across.
setMode("provider_fail")
_ = await svc.send("A question abandoned by a new conversation")
let abandonedKey = receivedKeys().last ?? ""
svc.startNewConversation()
setMode("success")
_ = await svc.send("A question abandoned by a new conversation")
let freshKey = receivedKeys().last ?? ""
check("starting a new conversation drops the pending key", freshKey != abandonedKey,
      "\(abandonedKey) -> \(freshKey)")

// Unrelated routes must NOT carry the header: the change is scoped to /command.
// The stub records an absent header as "NONE", so this asserts on what arrived.
setMode("success")
_ = try? await APIClient.shared.get("/health", as: [String: String].self)
let lastKey = receivedKeys().last ?? ""
check("a GET carried no Idempotency-Key", lastKey == "NONE", "got \(lastKey)")

print("\n===== IDEMPOTENCY-KEY RESULTS =====")
print(failures == 0 ? "all idempotency-key checks passed"
                    : "\(failures) idempotency-key check(s) failed")
try? FileManager.default.removeItem(atPath: scratch)
exit(failures == 0 ? 0 : 1)
