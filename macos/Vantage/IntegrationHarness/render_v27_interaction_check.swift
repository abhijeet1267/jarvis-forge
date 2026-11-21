import Foundation

// V27 native-interaction check: prove a button's action reaches a service and
// the service reaches the backend, not just that the button is drawn.
//
// This is the closest honest interaction boundary this process can reach.
// AXUIElementPerformAction returns -25200 (kAXErrorAPIDisabled) and synthetic
// CGEvent clicks do not land on another app, because the process has no
// Accessibility or Screen Recording grant and must not take one on the user's
// behalf. So instead of clicking a pixel, this instantiates the REAL
// `ConversationService` and `APIClient` objects a view uses and invokes the
// exact call each button's closure invokes:
//
//   * Send      -> `ConversationService.send` -> `POST /command`
//   * Approve   -> `APIClient.resolveConfirmation` -> `POST /confirm/{id}`
//   * "I've seen this" -> `APIClient.post("/attention/ack")` -> `POST /attention/ack`
//
// and asserts on the REAL backend effect of each. It proves the wiring
// action -> service -> backend, which is the part that can break. It is NOT a
// GUI click and is not reported as one.
//
// It can never touch production: it refuses to run unless JARVIS_BACKEND_PORT
// is set to an explicit non-8765 port. The token is read from JARVIS_HOME,
// exactly as the app does; the runner script points both at a throwaway
// backend it starts and then kills.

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

// MARK: - Local decode shapes
//
// The attention list is decoded with the SAME `AttentionCenterResponse` /
// `AttentionCenterItem` types `AttentionCenterView` uses, so the shapes under
// test are the screen's own. Only the ack request/reply are private to that
// file, so they are mirrored here exactly as the view sends them.

private struct HarnessCreatedTask: Decodable {
    let task_ref: String?
    let overdue: Bool?
}

/// Mirrors `AttentionCenterView`'s private `AttentionCenterAckBody`.
private struct HarnessAckBody: Encodable {
    let key: String
    let note: String?
}

/// Mirrors `AttentionCenterView`'s private `AttentionCenterAckReply`.
private struct HarnessAckReply: Decodable {
    let acknowledged: Bool?
    let key: String?
    let at: String?
}

let api = APIClient.shared

func readAttention() async -> AttentionCenterResponse? {
    try? await api.get("/attention?include_acknowledged=true",
                       as: AttentionCenterResponse.self)
}

// A per-run marker keeps this run's file and task distinct from any other, so
// the assertions cannot be satisfied by leftover state.
let marker = "v27ix_\(getpid())_\(Int.random(in: 100_000...999_999))"

print("=== V27 NATIVE-INTERACTION CHECK ===")
print("backend port: \(backendPort!)   home: \(home.isEmpty ? "(unset — token read from default)" : home)")
print("boundary: real view-model/service + APIClient objects; NOT a GUI click\n")

// MARK: - 1. Send a command through ConversationService
//
// This is what CommandCenterView's Send button does: it calls
// `ConversationService.send(text)`, which POSTs /command. A "create a file"
// sentence is chosen because the backend parks it on a real confirmation, so
// this same turn also seeds the approval check below.

let svc = ConversationService(timeout: 45)
let command = "Create a file called \(marker).txt containing: interaction harness proof"
let reply = await svc.send(command)
let sessionID = svc.conversation.sessionID ?? ""

check("send: a reply was returned", reply != nil,
      "reply=\(reply?.text.prefix(60) ?? "nil")")
check("send: a real session id was adopted from the backend",
      sessionID.hasPrefix("SESS-"), "session_id=\(sessionID.isEmpty ? "(none)" : sessionID)")
check("send: the turn parked awaiting approval",
      reply?.meta.awaitingApproval == true,
      "awaitingApproval=\(String(describing: reply?.meta.awaitingApproval))")
check("send: no error recorded", svc.lastError == nil,
      "lastError=\(svc.lastError ?? "nil")")

// MARK: - 2. Resolve the real pending confirmation through APIClient
//
// This is what ApprovalsView's Approve button does:
// `APIClient.resolveConfirmation(id, approve: true, sessionId: "native")`.
// The confirmation must be one the backend actually minted, and approving it
// must run the action, so the check also reads the written file back.

var pending: [APIModels.Confirmation] = []
do {
    pending = try await api.pendingConfirmations()
} catch {
    check("confirmation: the pending list is readable", false, "error=\(error)")
}
let target = pending.first { ($0.preview ?? "").contains(marker) }
check("confirmation: the backend minted a real pending confirmation for this turn",
      target != nil,
      "pending=\(pending.count) ids=[\(pending.map { $0.confirmation_id }.joined(separator: ", "))]")

if let conf = target {
    check("confirmation: it is in state pending", (conf.state ?? "") == "pending",
          "state=\(conf.state ?? "nil")  id=\(conf.confirmation_id)")
    do {
        let resolved = try await api.resolveConfirmation(
            conf.confirmation_id, approve: true, sessionId: "native")
        check("approval: the backend accepted the resolution",
              (resolved.decision ?? "") != "BLOCK",
              "decision=\(resolved.decision ?? "nil")  reply=\(resolved.reply ?? "")")

        let after = (try? await api.pendingConfirmations()) ?? []
        check("approval: it left the pending list",
              !after.contains { $0.confirmation_id == conf.confirmation_id },
              "still_pending=\(after.contains { $0.confirmation_id == conf.confirmation_id })  pending_now=\(after.count)")

        // The strongest proof this is an interaction, not a drawing: the
        // approved action ran and its effect is on disk, at the path the
        // backend itself named.
        if let path = conf.params?["path"]?.stringValue, !path.isEmpty {
            let exists = FileManager.default.fileExists(atPath: path)
            check("approval: the approved write landed on disk", exists, "path=\(path)")
            let body = (try? String(contentsOfFile: path, encoding: .utf8)) ?? ""
            check("approval: the file holds the approved content",
                  body.contains("interaction harness proof"),
                  "content=\(body.trimmingCharacters(in: .whitespacesAndNewlines))")
        } else {
            check("approval: the confirmation named a target path", false,
                  "no 'path' param on \(conf.confirmation_id)")
        }
    } catch {
        check("approval: resolveConfirmation succeeded", false, "error=\(error)")
    }
}

// MARK: - 3. Acknowledge an attention item through the real route
//
// AttentionCenterView's "I've seen this" button records an acknowledgement via
// `api.post("/attention/ack", ...)`. There must be a real item to acknowledge,
// so this seeds one the backend itself reports as attention-worthy: an
// overdue planner task, created through the real `POST /planner/tasks` route.
// Nothing is invented — /attention reads the overdue task from live state.

var taskRef = ""
do {
    let created: HarnessCreatedTask = try await api.post(
        "/planner/tasks",
        body: ["title": "v27 harness overdue \(marker)",
               "due_at": "2020-01-01T00:00:00+00:00"],
        as: HarnessCreatedTask.self)
    taskRef = created.task_ref ?? ""
} catch {
    check("attention: an overdue task could be seeded", false, "error=\(error)")
}

let beforeList = await readAttention()
let item = beforeList?.items?.first { ($0.ref ?? "") == taskRef }
check("attention: the backend reports the seeded item",
      item != nil,
      "items=\(beforeList?.items?.count ?? -1)  ref=\(taskRef)")
check("attention: the item carries an ack_key",
      !(item?.ack_key ?? "").isEmpty,
      "ack_key=\(item?.ack_key ?? "(none)")")
check("attention: it starts unacknowledged", item?.acknowledged == false,
      "acknowledged=\(String(describing: item?.acknowledged))")

if let key = item?.ack_key, !key.isEmpty {
    do {
        // The exact call AttentionCenterView.acknowledge makes.
        let ack: HarnessAckReply = try await api.post(
            "/attention/ack",
            body: HarnessAckBody(key: key, note: nil),
            as: HarnessAckReply.self)
        check("attention ack: the backend accepted the acknowledgement",
              ack.acknowledged == true,
              "acknowledged=\(String(describing: ack.acknowledged))  at=\(ack.at ?? "nil")")
    } catch {
        check("attention ack: the backend accepted the acknowledgement", false,
              "error=\(error)")
    }

    let afterList = await readAttention()
    let acked = afterList?.items?.first { ($0.ack_key ?? "") == key }
    check("attention ack: the item now reports acknowledged",
          acked?.acknowledged == true,
          "acknowledged=\(String(describing: acked?.acknowledged))  ack_at=\(acked?.ack_at ?? "nil")")
    check("attention ack: the backend counted it",
          (afterList?.acknowledged_count ?? 0) >= 1,
          "acknowledged_count=\(afterList?.acknowledged_count ?? -1)  count=\(afterList?.count ?? -1)")
}

// MARK: - Verdict

print("")
if failures == 0 {
    print("===== ALL INTERACTION CHECKS PASSED =====")
    exit(0)
} else {
    print("===== \(failures) INTERACTION CHECK(S) FAILED =====")
    exit(1)
}