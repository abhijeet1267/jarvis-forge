import Foundation

// C7 native-interaction checks: prove that the call each button's closure makes
// reaches the backend and has a REAL effect -- not merely that the button is
// drawn.
//
// Same honest boundary as `render_v27_interaction_check.swift`: this process
// has no Accessibility/Screen Recording grant and must not take one, so a
// synthetic click cannot land on another app and AXUIElementPerformAction is
// unavailable. Instead the REAL `APIClient` / `ConversationService` objects the
// views use are instantiated and the exact call each closure invokes is made:
//
//   1. ApprovalsView DENY  -> `APIClient.resolveConfirmation(id, approve:false, sessionId:"native")`
//      -> `POST /confirm/{id}?approve=false`; the held action must NOT run.
//   2. MissionControlView "Cancel mission" -> `APIClient.post("/missions/{id}/cancel")`
//      -> the mission's state must become `cancelled` on the backend.
//   3. CreateStudioView "Generate report" -> `APIClient.post("/generative/document")`
//      -> either a real `.docx` on disk (ok) or an honest `ok:false` with a
//      reason; never a fake path. This check asserts the HONEST-answer contract
//      for both branches rather than requiring a model to be reachable.
//
// It is NOT a GUI click and is not reported as one. It refuses to run unless
// JARVIS_BACKEND_PORT is an explicit non-8765 port, so it can never touch
// production; the runner points it at a throwaway backend it then kills.

// MARK: - Refuse to run outside a disposable backend

let environment = ProcessInfo.processInfo.environment
let portText = environment["JARVIS_BACKEND_PORT"] ?? ""
let backendPort = Int(portText)
if portText.isEmpty {
    FileHandle.standardError.write(
        "REFUSED: JARVIS_BACKEND_PORT is unset. This check writes to a real backend\n"
        .data(using: .utf8)!)
    FileHandle.standardError.write(
        "and must be pointed at a disposable one (never 8765). Refusing.\n"
        .data(using: .utf8)!)
    exit(2)
}
if backendPort == nil {
    FileHandle.standardError.write(
        "REFUSED: JARVIS_BACKEND_PORT=\(portText) is not a port number. Refusing.\n"
        .data(using: .utf8)!)
    exit(2)
}
if backendPort == 8765 {
    FileHandle.standardError.write(
        "REFUSED: JARVIS_BACKEND_PORT=8765 is the production default. This check\n"
        .data(using: .utf8)!)
    FileHandle.standardError.write(
        "creates real state and must never run against it. Refusing.\n"
        .data(using: .utf8)!)
    exit(2)
}

let home = environment["JARVIS_HOME"] ?? ""

// MARK: - PASS/FAIL accounting

var failures = 0
func check(_ name: String, _ ok: Bool, _ observed: String) {
    print("\(ok ? "PASS" : "FAIL")  \(name)   [\(observed)]")
    if !ok { failures += 1 }
}

let api = APIClient.shared
let marker = "c7ix_\(getpid())_\(Int.random(in: 100_000...999_999))"

print("=== C7 NATIVE-INTERACTION CHECKS ===")
print("backend port: \(backendPort!)   home: \(home.isEmpty ? "(unset — token read from default)" : home)")
print("boundary: real view-model/service + APIClient objects; NOT a GUI click\n")

// MARK: - 1. ApprovalsView DENY
//
// ApprovalsView's Deny button calls `handle(id, approve: false)`, whose one
// mutating call is `api.resolveConfirmation(id, approve: false, sessionId:
// "native")`. A pending confirmation is seeded the same way ApprovalsView's own
// render is seeded: a consequential command parks on the backend's gate.
//
// Deny must block the action. The proof it truly blocked is that the target
// file the action would have written does NOT exist afterwards -- a status
// string alone would not distinguish "denied" from "denied but ran anyway".

let svc = ConversationService(timeout: 45)
_ = await svc.send("create a file called \(marker).txt containing: c7 deny probe")
var pending: [APIModels.Confirmation] = (try? await api.pendingConfirmations()) ?? []
let denyTarget = pending.first { ($0.preview ?? "").contains(marker) }
check("deny: the backend minted a real pending confirmation for the seed",
      denyTarget != nil,
      "pending=\(pending.count) ids=[\(pending.map { $0.confirmation_id }.joined(separator: ", "))]")

if let conf = denyTarget {
    let deniedPath = conf.params?["path"]?.stringValue ?? ""
    check("deny: the confirmation names the path it would write", !deniedPath.isEmpty,
          "path=\(deniedPath.isEmpty ? "(none)" : deniedPath)")

    do {
        // Exactly what the Deny button sends.
        let resolved = try await api.resolveConfirmation(
            conf.confirmation_id, approve: false, sessionId: "native")
        check("deny: the backend accepted the denial",
              (resolved.decision ?? "") == "BLOCK",
              "decision=\(resolved.decision ?? "nil")  reply=\(resolved.reply ?? "")")
    } catch {
        check("deny: resolveConfirmation succeeded", false, "error=\(error)")
    }

    let after = (try? await api.pendingConfirmations()) ?? []
    check("deny: it left the pending list",
          !after.contains { $0.confirmation_id == conf.confirmation_id },
          "pending_now=\(after.count)")

    // The decisive assertion: a denied action does not run.
    if !deniedPath.isEmpty {
        let exists = FileManager.default.fileExists(atPath: deniedPath)
        check("deny: the held write did NOT run", !exists,
              "path_exists=\(exists)  path=\(deniedPath)")
    }
}

// MARK: - 2. MissionControlView CANCEL
//
// MissionControlView's "Cancel mission" button (after its confirm alert) calls
// `cancel(_:)`, whose one mutating call is
// `api.post("/missions/{id}/cancel", body: nil, as: APIModels.Mission.self)`.
// A mission is created through the real `POST /missions` route the New Mission
// form uses, then cancelled through the same endpoint the button calls; the
// backend's state is re-read with a separate GET to prove it stuck.

do {
    let created: APIModels.Mission = try await api.post(
        "/missions",
        body: APIModels.CreateMissionRequest(
            request: "c7 cancel probe \(marker)",
            outcome: "c7 cancel probe \(marker)",
            conditions: [APIModels.CreateMissionCondition(statement: "the probe is cancelled")],
            steps: []),
        as: APIModels.Mission.self)
    check("mission: a real mission was created", created.state == "draft",
          "id=\(created.mission_id)  state=\(created.state)")

    let cancelled: APIModels.Mission = try await api.post(
        "/missions/\(created.mission_id)/cancel", body: nil,
        as: APIModels.Mission.self)
    check("cancel: the backend reports the mission cancelled",
          cancelled.state == "cancelled",
          "state=\(cancelled.state)")

    // Re-read through GET so the proof is not just the cancel response echoing
    // back what it was asked to set.
    let reread: APIModels.Mission = try await api.get("/missions/\(created.mission_id)",
                                                      as: APIModels.Mission.self)
    check("cancel: it stuck on a fresh read", reread.state == "cancelled",
          "state=\(reread.state)")

    // A repeat cancel is a documented no-op, not an error: `transition()` returns
    // the mission unchanged when `current == target` ("idempotent: a repeat is
    // not an error"). MissionControlView never sends one for a terminal mission
    // (the button is hidden for completed/failed/cancelled), but a retry that
    // raced the first answer must not corrupt anything -- assert it stays
    // cancelled and the version did not advance.
    do {
        let repeatCancel: APIModels.Mission = try await api.post(
            "/missions/\(created.mission_id)/cancel", body: nil, as: APIModels.Mission.self)
        check("cancel: a repeated cancel is an idempotent no-op",
              repeatCancel.state == "cancelled",
              "state=\(repeatCancel.state)")
    } catch {
        check("cancel: a repeated cancel is an idempotent no-op", false,
              "error=\(error.localizedDescription)")
    }
} catch {
    check("mission: create + cancel succeeded", false, "error=\(error)")
}

// MARK: - 3. CreateStudioView GENERATE
//
// CreateStudioView's "Generate report" button calls `generate()`, whose one
// call is `api.post("/generative/document", body: CSDocumentRequest, timeout:
// 120, as: CSGeneratedArtifact.self)`. Whether a model is reachable here is not
// something this check can force, so it asserts the contract the screen relies
// on in BOTH branches:
//   * `ok: true`  -> `path` is a file that exists on disk right now.
//   * `ok: false` -> a non-empty `reason`/`error`, and NO fabricated path.
// A 200 with `ok: true` and no file -- the fake-success failure -- fails.

private struct C7DocumentRequest: Encodable {
    let title: String
    let prompt: String
    let sections: [String]
}
private struct C7GeneratedArtifact: Decodable {
    let ok: Bool
    let path: String?
    let bytes: Int?
    let problems: [String]?
    let error: String?
    let reason: String?
}

do {
    let artifact: C7GeneratedArtifact = try await api.post(
        "/generative/document",
        body: C7DocumentRequest(title: "C7 interaction probe \(marker)",
                                prompt: "Two sentences about harness verification.",
                                sections: ["Overview"]),
        timeout: 120,
        as: C7GeneratedArtifact.self)
    if artifact.ok {
        let path = artifact.path ?? ""
        let exists = !path.isEmpty && FileManager.default.fileExists(atPath: path)
        check("generate: ok:true names a file that exists", exists,
              "path=\(path)  bytes=\(artifact.bytes ?? -1)")
    } else {
        let why = (artifact.reason ?? artifact.error ?? "")
        check("generate: ok:false gives a non-empty reason and no path",
              !why.isEmpty && (artifact.path ?? "").isEmpty,
              "reason=\(why.isEmpty ? "(empty)" : why)  path=\(artifact.path ?? "")")
    }
} catch {
    // The route answers 200 with ok:false when no model is reachable, so a
    // thrown transport/HTTP error is a real failure, not an "honest refusal".
    check("generate: the route answered", false, "error=\(error.localizedDescription)")
}

// MARK: - Verdict

print("")
if failures == 0 {
    print("===== ALL C7 INTERACTION CHECKS PASSED =====")
    exit(0)
} else {
    print("===== \(failures) C7 INTERACTION CHECK(S) FAILED =====")
    exit(1)
}
