import Foundation
import Combine

/// Sends a turn to the backend and brings back the answer.
///
/// This is the boundary between the conversation and the network. The view
/// asks for a reply; this decides what to send, how long to wait, and how to
/// turn a failure into something the person can read. The backend is the only
/// thing that knows how a turn is executed — this service never interprets a
/// sentence and never runs a tool.
@MainActor
final class ConversationService: ObservableObject {

    /// The conversation in progress.
    @Published private(set) var conversation = Conversation()

    /// A request is in flight.
    @Published private(set) var isThinking = false

    /// The last failure, in words a person can act on.
    @Published private(set) var lastError: String?

    /// The last thing the person said, kept so a failed turn can be retried
    /// without them retyping it.
    @Published private(set) var lastPrompt: String = ""

    /// The desktop plan that is holding for the person's decision, if any.
    ///
    /// A desktop step that acts — click, type, key press — is gated as level 3,
    /// so a mission stops at the first one. The turn has to stop with it: the
    /// backend accepts a supplied confirmation id as the approval, so sending
    /// that id back on our own would be approving a plan nobody was shown. This
    /// value is the only thing that carries a parked plan to the two methods
    /// that can answer it, and both of those are called by the person.
    @Published private(set) var pendingDesktopApproval: PendingDesktopApproval?

    /// A standard `/command` action waiting for confirmation (email, files,
    /// calendar, shell, etc.) so Voice Operator can approve or deny ANY gated
    /// command directly on screen or by speaking "yes" / "no".
    @Published private(set) var pendingConfirmation: PendingCommandConfirmation?

    /// Measured timing metrics from the most recent full-duplex voice turn (M2).
    @Published private(set) var lastDuplexMetrics: APIModels.DuplexTurnMetrics?

    /// A parked plan is being resumed because the person approved it.
    ///
    /// The turn path already sets `isThinking`; what it cannot say is *why*.
    /// This flag is the difference between a fresh plan being drawn and a plan
    /// the person already saw being run, so the screen can report `executing`
    /// rather than `planning`. It is set only around the resume, so a plain
    /// `isThinking` turn never claims a plan is executing.
    @Published private(set) var isExecutingApproval = false

    /// The verdict the backend recorded for the mission the last turn belongs
    /// to, when that turn produced one.
    ///
    /// `/command` answers with a mission *id* and no verdict — the record it
    /// names is the thing that can say "verified", because the backend's own
    /// Mission.verdict() reads the acceptance conditions. So the id is turned
    /// into the record here, once, after the turn, and the verdict is kept.
    ///
    /// It is cleared at the start of every new turn and on a new conversation.
    /// A verdict left standing would describe work the person has already
    /// moved past. When the fetch fails, the value stays nil: the turn still
    /// answered, and "the record could not be read" is not "the mission
    /// failed".
    @Published private(set) var lastMissionVerdict: String?

    /// The state the same record carried (`completed`, `cancelled`, …).
    ///
    /// Kept beside the verdict rather than folded into it: a cancelled mission
    /// can still carry a verdict computed from whatever conditions it had, and
    /// "stopped" is the more specific thing to report.
    @Published private(set) var lastMissionState: String?

    /// The mission this conversation last produced.
    ///
    /// The verdict and state above say how it went; this says *which* mission,
    /// which is what a link needs. Without it the app could report "verified"
    /// and still have no way to open the mission that verified -- the person had
    /// to go to Mission Control and find it by its title.
    @Published private(set) var lastMissionID: String?

    /// Which turn the latest mission read belongs to.
    ///
    /// Bumped at the start of every turn. A read issued for an older turn
    /// compares against this before writing, so a slow response cannot land a
    /// finished mission's verdict under a question that is still being
    /// answered.
    private var missionReadSerial = 0

    /// Whether the backend can answer conversationally at all.
    ///
    /// This is not decoration. With no provider configured, the backend falls
    /// back to a Wikipedia lookup, and for a question like "explain how solar
    /// panels generate electricity" that lookup returns the **Solar power**
    /// article — a set of UK generation statistics, which is a different
    /// subject from the one that was asked about. The answer would look like
    /// an answer. The app has to know the difference, and say so.
    @Published private(set) var aiAvailable: Bool = true

    /// Whether the capability check has actually answered at least once.
    ///
    /// `aiAvailable` starts optimistic (`true`) so a configured provider is not
    /// announced as missing for the first second of the screen's life. But if
    /// the check has *never* succeeded, the default is a guess and the empty
    /// state must not present it as a fact -- it said "using your configured AI
    /// provider" on a screen that had not managed to read anything.
    @Published private(set) var capabilityKnown: Bool = false

    /// Which provider is answering, when one is. Shown so the person can see
    /// who is talking rather than assuming.
    @Published private(set) var providerName: String = ""

    /// Why the AI path is unavailable, in words a person can act on. Empty
    /// when it is available.
    @Published private(set) var aiUnavailableReason: String = ""

    private let api: APIClient

    /// The key bound to the last `/command` submission that has not completed.
    ///
    /// A retry of *that* submission reuses this key, so the backend can tell
    /// the retry from new work and refuse to run the side effect twice. It is
    /// cleared on success and on a new conversation, and a new Send never
    /// reuses it — see `CommandIdempotency.submission`.
    private var pendingSubmission: CommandSubmission?

    /// The conversation currently being read from the backend, if any. Guards
    /// against two identical reads when a sidebar click and a search handoff
    /// name the same conversation in the same moment.
    private var loadingConversationID: String?

    /// How long a turn may take before it is called a timeout.
    ///
    /// The server's own budget for a conversation turn is 30 seconds, and the
    /// client's request timeout is 8 — long enough for a cold route but short
    /// enough that a person is not left staring at a spinner. The backend
    /// threads conversation history to the model, so the request itself is a
    /// single round trip: no streaming to wait for.
    private let timeout: TimeInterval

    init(api: APIClient = .shared, timeout: TimeInterval = 60) {
        self.api = api
        self.timeout = timeout
    }

    /// Send a turn and record the answer.
    ///
    /// The person's own words are added to the transcript *before* the request
    /// goes out, so a slow or failing turn still shows what was asked.
    ///
    /// `source` travels to the backend, where it is the gate on one thing: only
    /// a spoken turn may resolve a parked confirmation by saying "yes". Typed
    /// chat stays `"native"` so a typed "yes" cannot fire an approval that was
    /// never looked at.
    @discardableResult
    func send(_ text: String, source: String = "native") async -> ChatMessage? {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }

        // Mac control is executed by the native app, not the backend, so it is
        // tried first: "open Safari" must actually open Safari, and the phone
        // surface must not be the thing that does it. `handleCommandCenter`
        // returns nil for anything that is not a Mac request (including a
        // question — "how do I open Safari" is answered, not executed), and
        // only a `verified`/`unverified`/`failed` result is shown as a tool
        // result. A refusal is shown too, because "I won't do that" is an
        // answer the person needs to see.
        if let result = await MacControlCoordinator.shared.handleCommandCenter(trimmed) {
            return recordLocalResult(text: trimmed, result: result)
        }
        return await turn(trimmed, appendUserTurn: true, source: source)
    }

    /// Record a Mac-control outcome as this conversation's turn.
    ///
    /// Factored out of `send` because the view now tries Mac control first (so a
    /// Mac sentence is not sent to the streaming endpoint, which would plan it
    /// as a tool turn and run it server-side). Two call sites doing this by
    /// hand would eventually record the verdict differently.
    @discardableResult
    func recordLocalResult(text: String,
                           result: MacActionResult) -> ChatMessage {
        conversation.appendUser(text)
        conversation.append(result.message, role: .tool,
                            meta: ChatMessage.MessageMeta(model: "mac-control"))
        // Mac control reports a typed verification status rather than a
        // mission: a launch read back from the process table is
        // `verified`, and one that went out but could not be observed is
        // `unverified` — the same distinction the mission verdict draws,
        // so it maps onto the same vocabulary instead of being flattened
        // into "the tool message said something".
        missionReadSerial += 1
        lastMissionState = nil
        switch result.status {
        case .verified:
            lastMissionVerdict = "verified"
        case .unverified:
            lastMissionVerdict = "unknown"
        case .failed:
            lastMissionVerdict = "failed"
        case .cancelled:
            lastMissionVerdict = nil
            lastMissionState = "cancelled"
        case .refused:
            // A refusal is not a mission outcome: nothing ran and the
            // person was told why. It stays an ordinary turn.
            lastMissionVerdict = nil
        }
        return conversation.messages.last!
    }

    /// Re-send the last thing the person said.
    ///
    /// The failed turn stays in the transcript, so a retry does not hide that
    /// something went wrong; it adds the answer next to it.
    ///
    /// The question itself is **not** appended a second time: `send` already
    /// recorded it before the request failed. The previous version called
    /// `send(lastPrompt)` here, which appended the same user turn again — a
    /// retry left two copies of the question in the transcript.
    func retry() async {
        guard !lastPrompt.isEmpty else { return }
        // Drop the failed answer so the retry does not duplicate the failure.
        conversation.removeLastIfError()
        await turn(lastPrompt, appendUserTurn: false)
    }

    // MARK: - Streaming a turn

    /// Send a turn over `/command/stream` and grow the answer as it arrives.
    ///
    /// Why this exists next to `turn`: `/command/stream` plans first and only
    /// streams a turn the planner classified as conversational, so a tool-backed
    /// sentence still arrives as one authoritative `final` frame. Using it for
    /// every send means the composer can show a real answer appearing while the
    /// provider is still writing, and a battery reading still arrives whole —
    /// because that is what the server actually does, not because the client
    /// guessed.
    ///
    /// The `final` frame is the only thing persisted; deltas are display only.
    /// If the stream breaks before `final`, the answer is marked failed rather
    /// than left as a half sentence that looks complete.
    @discardableResult
    func sendStreaming(_ text: String, source: String = "stream") async -> ChatMessage? {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        conversation.appendUser(trimmed)
        lastPrompt = trimmed
        lastError = nil
        missionReadSerial += 1
        lastMissionVerdict = nil
        lastMissionState = nil
        isThinking = true
        defer { isThinking = false }

        let session = conversation.outgoingSessionID ?? ""
        let query = "text=\(Self.percentEncode(trimmed))"
            + "&device_id=laptop_main"
            + "&session_id=\(Self.percentEncode(session))"
            + "&source=\(Self.percentEncode(source))"

        let streamedID = conversation.beginStreaming(meta: .init())
        var sawFinal = false
        var failure: String?

        do {
            try await api.streamEvents(path: "/command/stream?\(query)") { event in
                switch event.event {
                case "token":
                    if let delta = event.data["text"] as? String, !delta.isEmpty {
                        self.conversation.appendStreamDelta(delta, to: streamedID)
                    }
                case "done":
                    // The server's authoritative reply. Replace, never append:
                    // the final text already contains every delta.
                    let reply = (event.data["reply"] as? String) ?? ""
                    let model = (event.data["model_used"] as? String) ?? ""
                    let duration = event.data["duration_ms"] as? Int
                    let finalSession = event.data["session_id"] as? String
                    self.conversation.adoptSession(finalSession)
                    let meta = ChatMessage.MessageMeta(
                        model: model,
                        durationMS: duration,
                        sessionID: finalSession ?? "")
                    self.conversation.finishStream(reply, to: streamedID, meta: meta)
                    sawFinal = true
                case "error":
                    failure = (event.data["detail"] as? String) ?? "the turn failed"
                default:
                    // "status" frames describe the pipeline; the transcript
                    // does not show them because they are not the answer.
                    break
                }
            }
        } catch is CancellationError {
            failure = "cancelled"
        } catch {
            failure = describe(error)
        }

        if let failure {
            lastError = failure
            // The partial turn is removed rather than left behind: half an
            // answer with no marker is indistinguishable from a complete one.
            conversation.finishStream("", to: streamedID, meta: .init())
            conversation.appendError(failure == "cancelled"
                                     ? "Cancelled." : failure)
            return nil
        }
        if !sawFinal {
            let reason = "The answer stream ended before it finished."
            lastError = reason
            conversation.finishStream("", to: streamedID, meta: .init())
            conversation.appendError(reason)
            return nil
        }
        return conversation.messages.last
    }

    /// Full-duplex streaming voice turn (`POST /voice/duplex/stream`).
    ///
    /// Streams live tokens into the transcript and fires `onSentence` as each
    /// complete spoken sentence arrives so native `AVSpeechSynthesizer` starts
    /// speaking on sentence 1 while the model is still generating.
    @discardableResult
    func sendVoiceDuplex(
        _ text: String,
        onSentence: @escaping (String) -> Void
    ) async -> ChatMessage? {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }

        if let result = await MacControlCoordinator.shared.handleCommandCenter(trimmed) {
            let msg = recordLocalResult(text: trimmed, result: result)
            if !msg.text.isEmpty { onSentence(VoiceService.spokenSummary(from: msg.text)) }
            return msg
        }

        conversation.appendUser(trimmed)
        lastPrompt = trimmed
        lastError = nil
        lastDuplexMetrics = nil
        missionReadSerial += 1
        lastMissionVerdict = nil
        lastMissionState = nil
        isThinking = true
        defer { isThinking = false }

        let streamedID = conversation.beginStreaming(meta: .init())
        var sawFinal = false
        var wasInterrupted = false
        var failure: String?

        do {
            try await api.voiceDuplexStream(text: trimmed, speak: false) { event in
                switch event.event {
                case "token":
                    if let delta = event.data["text"] as? String, !delta.isEmpty {
                        self.conversation.appendStreamDelta(delta, to: streamedID)
                    }
                case "sentence":
                    if let sentence = event.data["text"] as? String, !sentence.isEmpty {
                        onSentence(sentence)
                    }
                case "interrupted":
                    wasInterrupted = true
                case "done":
                    let reply = (event.data["reply"] as? String) ?? ""
                    let model = (event.data["model_used"] as? String) ?? ""
                    let duration = event.data["duration_ms"] as? Int
                    let finalSession = event.data["session_id"] as? String
                    let needsConf = (event.data["needs_confirmation"] as? Bool) == true
                    let confId = event.data["confirmation_id"] as? String
                    if let mDict = event.data["duplex_metrics"] as? [String: Any] {
                        self.lastDuplexMetrics = APIModels.DuplexTurnMetrics(from: mDict)
                    }
                    self.conversation.adoptSession(finalSession)
                    if needsConf, let confId, !confId.isEmpty {
                        self.pendingConfirmation = PendingCommandConfirmation(
                            confirmationId: confId,
                            prompt: reply.isEmpty ? "This action requires your approval." : reply,
                            sessionId: finalSession ?? self.conversation.outgoingSessionID ?? ""
                        )
                    } else {
                        self.pendingConfirmation = nil
                    }
                    let meta = ChatMessage.MessageMeta(
                        model: model,
                        durationMS: duration,
                        awaitingApproval: needsConf,
                        sessionID: finalSession ?? ""
                    )
                    let existingText = self.conversation.messages.first(where: { $0.id == streamedID })?.text ?? ""
                    let resolved = reply.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? existingText : reply
                    self.conversation.finishStream(resolved, to: streamedID, meta: meta)
                    sawFinal = true
                case "error":
                    failure = (event.data["detail"] as? String) ?? "the duplex voice turn failed"
                default:
                    break
                }
            }
        } catch is CancellationError {
            wasInterrupted = true
        } catch {
            failure = describe(error)
        }

        if wasInterrupted {
            let partial = conversation.messages.first(where: { $0.id == streamedID })?.text ?? ""
            conversation.finishStream(partial.isEmpty ? "(Interrupted)" : partial, to: streamedID, meta: .init())
            return conversation.messages.last
        }
        if let failure {
            lastError = failure
            conversation.finishStream("", to: streamedID, meta: .init())
            conversation.appendError(failure)
            return nil
        }
        if !sawFinal {
            let partial = conversation.messages.first(where: { $0.id == streamedID })?.text ?? ""
            conversation.finishStream(partial, to: streamedID, meta: .init())
            return conversation.messages.last
        }
        return conversation.messages.last
    }

    /// Percent-encode a query value without the `+`-for-space behaviour that
    /// `.urlQueryAllowed` permits, which a server reading a literal string would
    /// take as part of the text.
    static func percentEncode(_ value: String) -> String {
        var allowed = CharacterSet.urlQueryAllowed
        allowed.remove(charactersIn: "&=?+#")
        return value.addingPercentEncoding(withAllowedCharacters: allowed) ?? value
    }

    // MARK: - Desktop missions

    /// Plan and run a desktop instruction, or nil when this is not one.
    ///
    /// Three outcomes, all shown to the person:
    /// - `planned`: the mission ran (or parked) -- report the real step results.
    /// - `clarification`: nothing was planned; say what the planner needs.
    /// - 422: not a desktop instruction, so the caller falls through to /command.
    private func desktopMissionTurn(_ text: String) async -> ChatMessage? {
        struct Created: Decodable {
            let status: String
            let mission: APIModels.Mission?
            let clarification: String?
        }
        guard let created: Created = try? await api.post(
            "/missions/desktop",
            body: ["request": text],
            as: Created.self) else {
            return nil          // 422 or transport: let the chat path handle it
        }
        if created.status == "clarification" {
            conversation.appendUser(text)
            conversation.append(created.clarification ?? "That instruction needs more detail.",
                                role: .tool, meta: ChatMessage.MessageMeta(model: "desktop-planner"))
            return conversation.messages.last
        }
        guard let mission = created.mission else { return nil }

        conversation.appendUser(text)
        guard let summary = await runDesktopMission(mission) else {
            // The run failed and the reason is already the last turn.
            return conversation.messages.last
        }
        conversation.append(summary, role: .tool, meta: ChatMessage.MessageMeta(model: "desktop-mission"))
        return conversation.messages.last
    }

    /// Plan and run a desktop mission. Stops at the first step that needs a person.
    ///
    /// It runs the mission **once**. If the backend parks it at
    /// `awaiting_approval`, the plan is recorded in `pendingDesktopApproval`
    /// and the turn ends there: the person is shown what would run and answers
    /// through `approvePendingDesktop()` or `denyPendingDesktop()`.
    ///
    /// The previous version looped and resubmitted the confirmation id the
    /// backend had just issued. The backend checks that the id matches the one
    /// it minted, so it accepted it — but "the client fetched the id and sent
    /// it back" is not a person approving a level-3 action, and it meant every
    /// click and keystroke ran with nobody having seen the plan.
    private func runDesktopMission(_ mission: APIModels.Mission) async -> String? {
        guard let current = await runMissionOnce(mission.mission_id) else {
            return nil          // runMissionOnce already recorded the failure
        }
        if current.state == "awaiting_approval" {
            pendingDesktopApproval = Self.park(current)
            let parked = Self.pendingSteps(of: current)
            return Self.parkedNotice(parked) + "\n" + Self.describeSteps(parked)
        }
        recordMission(current)
        return Self.describe(current)
    }

    /// Record the mission the desktop path already holds.
    ///
    /// Unlike `/command`, `/missions/{id}/run` answers with the whole mission,
    /// so no second read is needed: the verdict and state on this value are
    /// the record's own.
    private func recordMission(_ mission: APIModels.Mission) {
        missionReadSerial += 1
        lastMissionVerdict = mission.verdict
        lastMissionState = mission.state
    }

    /// Say a plan is parked without overstating how far it got.
    ///
    /// A plan can run its ungated steps (moving the pointer, for instance)
    /// before it reaches one that needs a person. "Nothing has run yet" is only
    /// true when no step finished, and the transcript must not claim either way
    /// without checking.
    private static func parkedNotice(_ steps: [PendingDesktopApproval.Step]) -> String {
        let ran = steps.contains { $0.status == "done" || $0.status == "skipped" }
        return ran
            ? "This plan is waiting for your approval. The steps marked done have "
              + "already run; nothing further will run until you approve."
            : "This plan is waiting for your approval and nothing has run yet."
    }

    /// Approve the plan that is waiting, then run it on from the step it parked on.
    ///
    /// The run continues until it finishes or parks again. A later park is a
    /// different step with a different confirmation, so it is handed back as a
    /// new pending approval instead of being answered — a 5-step mission may
    /// need the person's decision five times, and each one has to be theirs.
    ///
    /// A no-op when nothing is pending.
    func approvePendingDesktop() async {
        guard let pending = pendingDesktopApproval else { return }
        pendingDesktopApproval = nil
        lastError = nil
        // The resume produces a new mission outcome; the parked one is gone.
        lastMissionVerdict = nil
        lastMissionState = nil
        isThinking = true
        isExecutingApproval = true
        defer {
            isThinking = false
            isExecutingApproval = false
        }

        // The id can only come from what the person was shown. When the backend
        // did not record one, there is nothing to approve *with*, and guessing
        // or re-fetching would be exactly the auto-approval this replaces.
        guard let confirmation = pending.confirmationId else {
            let reason = "This plan did not record a confirmation id, so it cannot "
                + "be approved from here. Open Mission Control to review it."
            lastError = reason
            conversation.appendError(reason)
            return
        }

        guard let resumed = await runMissionOnce(
            pending.missionId,
            approval: APIModels.MissionApproval(
                confirmation_id: confirmation, lease_id: "")) else {
            return          // runMissionOnce already recorded the failure
        }
        if resumed.state == "awaiting_approval" {
            pendingDesktopApproval = Self.park(resumed)
            conversation.append(
                "Approved one step. The plan is waiting again:\n"
                    + Self.describeSteps(Self.pendingSteps(of: resumed)),
                role: .tool, meta: ChatMessage.MessageMeta(model: "desktop-mission"))
            return
        }
        recordMission(resumed)
        conversation.append(Self.describe(resumed), role: .tool,
                            meta: ChatMessage.MessageMeta(model: "desktop-mission"))
    }

    /// Deny the plan that is waiting.
    ///
    /// The backend needs a decision for the *parked step*, so the step id is
    /// sent with it; denying marks that step failed and blocks the mission. A
    /// no-op when nothing is pending.
    func denyPendingDesktop() async {
        guard let pending = pendingDesktopApproval else { return }
        pendingDesktopApproval = nil
        lastError = nil
        isThinking = true
        defer { isThinking = false }

        guard let stepId = pending.parkedStepId else {
            // The decide route answers per step, and it refused nothing here:
            // there is no step for the backend to deny. Saying "denied" would
            // claim a state change that did not happen.
            let reason = "This plan has no step awaiting a decision, so the deny "
                + "could not be sent. The mission is unchanged."
            lastError = reason
            conversation.appendError(reason)
            return
        }

        do {
            let _: APIModels.Mission = try await api.post(
                "/missions/\(pending.missionId)/steps/\(stepId)/decide",
                body: APIModels.StepDecisionRequest(decision: "deny", lease_id: nil),
                as: APIModels.Mission.self)
            conversation.append(
                "Denied. Nothing was run.",
                role: .tool, meta: ChatMessage.MessageMeta(model: "desktop-mission"))
        } catch {
            let reason = describe(error)
            lastError = reason
            conversation.appendError(reason)
        }
    }

    /// Abandon the plan that is waiting, rather than approving or denying it.
    ///
    /// Deny decides the parked step; cancel ends the whole mission. They are
    /// different acts, and the Voice Operator screen could only offer the
    /// first, so a person who changed their mind about a multi-step desktop
    /// plan had no way to say "stop" — the mission stayed open with a step
    /// awaiting a decision. Cancelling is the backend's own verb
    /// (`POST /missions/{id}/cancel`), so nothing here invents a state.
    func cancelPendingDesktop() async {
        guard let pending = pendingDesktopApproval else { return }
        pendingDesktopApproval = nil
        lastError = nil
        isThinking = true
        defer { isThinking = false }
        do {
            let _: APIModels.Mission = try await api.post(
                "/missions/\(pending.missionId)/cancel",
                as: APIModels.Mission.self)
            conversation.append(
                "Cancelled. The plan was abandoned and nothing more will run.",
                role: .tool, meta: ChatMessage.MessageMeta(model: "desktop-mission"))
        } catch {
            let reason = describe(error)
            lastError = reason
            conversation.appendError(reason)
        }
    }

    /// Run a mission once and return the mission as the backend left it.
    ///
    /// A failure is recorded as an error turn rather than returned as a
    /// mission, so a caller cannot mistake "the request failed" for "the
    /// mission finished".
    private func runMissionOnce(_ missionId: String,
                                approval: APIModels.MissionApproval? = nil) async -> APIModels.Mission? {
        do {
            return try await api.post(
                "/missions/\(missionId)/run",
                body: APIModels.MissionRunRequest(approval: approval),
                as: APIModels.Mission.self)
        } catch {
            let reason = describe(error)
            lastError = reason
            conversation.appendError(reason)
            return nil
        }
    }

    static func parkedConfirmation(_ mission: APIModels.Mission) -> String? {
        for step in mission.steps ?? [] {
            guard let detail = step.detail, let range = detail.range(of: "confirmation ") else { continue }
            let id = detail[range.upperBound...].prefix { !$0.isWhitespace }
            if !id.isEmpty && id != "unspecified" { return String(id) }
        }
        return nil
    }

    /// The steps of a parked mission, as the person needs to read them.
    ///
    /// Every step is carried, not only the parked one: a plan is approved as a
    /// plan, and the steps that already ran say how much has happened.
    static func pendingSteps(of mission: APIModels.Mission) -> [PendingDesktopApproval.Step] {
        (mission.steps ?? []).map { step in
            PendingDesktopApproval.Step(
                id: step.step_id,
                title: step.title,
                status: step.status,
                tool: step.tool ?? "",
                detail: step.detail ?? "",
                paramsSummary: (step.params ?? [:])
                    .sorted { $0.key < $1.key }
                    .map { "\($0.key): \($0.value.text)" }
                    .joined(separator: ", "))
        }
    }

    /// Record a parked mission as the pending decision.
    ///
    /// The steps and summary are captured here, once, so the view renders what
    /// was parked rather than re-reading a mission that may have moved on.
    static func park(_ mission: APIModels.Mission) -> PendingDesktopApproval {
        PendingDesktopApproval(
            mission: mission,
            missionId: mission.mission_id,
            confirmationId: parkedConfirmation(mission),
            steps: pendingSteps(of: mission),
            summary: summary(of: mission))
    }

    /// What approving would do, in one sentence.
    static func summary(of mission: APIModels.Mission) -> String {
        let names = (mission.steps ?? [])
            .filter { $0.status == "pending" }
            .compactMap { $0.tool }
            .filter { !$0.isEmpty }
        if names.isEmpty { return "Run the desktop plan." }
        return "Run \(names.joined(separator: ", ")) on this Mac."
    }

    private static func describeSteps(_ steps: [PendingDesktopApproval.Step]) -> String {
        guard !steps.isEmpty else { return "The plan has no steps to show." }
        return steps
            .map { step in
                let what = step.paramsSummary.isEmpty ? step.detail : step.paramsSummary
                let label = step.tool.isEmpty ? step.title : step.tool
                return "\(step.id) [\(step.status)] \(label)"
                    + (what.isEmpty ? "" : ": \(what)")
            }
            .joined(separator: "\n")
    }

    /// The mission as it ended, step by step.
    static func describe(_ mission: APIModels.Mission) -> String {
        let lines = (mission.steps ?? []).map { step -> String in
            let detail = step.detail ?? ""
            return "\(step.step_id) \(step.status): \(detail.isEmpty ? (step.tool ?? "") : detail)"
        }
        if lines.isEmpty { return "The desktop mission finished with no steps to report." }
        return "Desktop mission \(mission.state):\n" + lines.joined(separator: "\n")
    }

    /// One network turn. `appendUserTurn` is false only for a retry, whose
    /// question is already in the transcript.
    @discardableResult
    private func turn(_ trimmed: String, appendUserTurn: Bool,
                      source: String = "native") async -> ChatMessage? {
        if appendUserTurn {
            conversation.appendUser(trimmed)
        }
        lastPrompt = trimmed
        lastError = nil
        // The verdict describes the turn before this one. Clearing it here
        // means a new question never sits under a finished mission's result,
        // and bumping the serial invalidates any read still in flight.
        missionReadSerial += 1
        lastMissionVerdict = nil
        lastMissionState = nil
        isThinking = true
        defer { isThinking = false }

        // A desktop instruction belongs to the desktop planner, not to the chat
        // planner. Measured before this branch existed: "move the cursor to
        // 400 300" came back from /command as `move_file` with source="the cursor"
        // -- a rename of a file that does not exist -- and the pointer never moved.
        //
        // /missions/desktop owns the question of what is a desktop instruction:
        // it answers 422 for anything else, so this branch falls through rather
        // than duplicating the verb list here where the two would drift.
        if let desktopTurn = await desktopMissionTurn(trimmed) {
            return desktopTurn
        }

        // The session id is what makes this a conversation rather than a
        // series of unrelated questions.
        let request = APIModels.CommandRequest(
            text: trimmed,
            sessionId: conversation.outgoingSessionID,
            // The project the person selected app-wide. The backend resolves it
            // against its own registry and ignores an id that is not open, so a
            // stale selection cannot attribute work to a project that is gone.
            workspaceId: AppNavigation.shared.selectedProjectID,
            source: source
        )

        // One key per logical submission. `send` is a new submission and always
        // mints a new key; `retry` reuses the key of the submission it is
        // retrying, so a request that may already have reached the backend is
        // deduplicated there instead of running its side effect twice.
        let submission = appendUserTurn
            ? CommandIdempotency.newSubmission(trimmed)
            : CommandIdempotency.retry(of: trimmed, pending: pendingSubmission)
        pendingSubmission = submission

        do {
            let response: APIModels.CommandResponse = try await withTimeout(timeout) {
                // The turn gets its own transport timeout. The client's default
                // 8s request timeout is tuned for cheap reads and would cut a
                // model turn off mid-answer -- the backend's own chat budget is
                // 30s, so anything above that is the provider being slow, which
                // the timeout path below reports in words.
                try await self.api.post("/command", body: request,
                                        timeout: self.timeout,
                                        idempotencyKey: submission.key)
            }
            // This submission completed; a later retry or re-send is new work
            // and must not reuse its key.
            pendingSubmission = nil
            // Adopt the session the server used, so the next turn joins this
            // conversation. The server mints one when the request did not
            // carry a session, which is the first turn of a new conversation.
            conversation.adoptSession(response.session_id)

            let meta = ChatMessage.MessageMeta(
                model: response.model_used ?? "",
                durationMS: response.duration_ms,
                awaitingApproval: response.needs_confirmation == true,
                blocked: response.decision == "BLOCK",
                sessionID: response.session_id ?? "",
                // What the turn actually ran. A risk number cannot answer "was
                // this read-only": 57 LOW-risk tools mutate. Tool names can.
                tools: Self.toolNames(in: response.actions),
                maxActionRisk: Self.maxRisk(in: response.actions),
                memory: response.memory_context
            )
            let answer = response.reply?.trimmingCharacters(in: .whitespacesAndNewlines)
            var text = (answer?.isEmpty == false ? answer! : fallbackText(for: response))
            if response.needs_confirmation == true,
               let cid = response.confirmation_id, !cid.isEmpty {
                pendingConfirmation = PendingCommandConfirmation(
                    confirmationId: cid,
                    prompt: text,
                    sessionId: response.session_id ?? conversation.outgoingSessionID ?? ""
                )
            } else {
                pendingConfirmation = nil
            }
            // A lookup answer is not a model answer, and the difference matters:
            // the Wikipedia fallback can return an article about a *different*
            // subject from the one that was asked about. Saying so is the
            // difference between an answer and something that looks like one.
            let isFallbackLookup = meta.tools.isEmpty || meta.tools == ["ask_question"]
            if !meta.isModelAnswer && !aiAvailable && isFallbackLookup && !text.isEmpty {
                text += "\n\n(That came from a lookup, not the AI model — no provider "
                    + "is configured, so this is the closest reference I have.)"
            }
            conversation.appendAssistant(text, meta: meta)
            // After the answer is on screen: the extra mission read must not
            // sit between the person's Send and what the backend said.
            recordMissionOutcome(of: response, serial: missionReadSerial)
            return conversation.messages.last
        } catch {
            let reason = describe(error)
            lastError = reason
            conversation.appendError(reason)
            return nil
        }
    }

    /// The tool names a turn ran, in order.
    static func toolNames(in actions: [AnyCodable]?) -> [String] {
        (actions ?? []).compactMap { action in
            guard let dict = action.value as? [String: Any],
                  let name = dict["tool"] as? String, !name.isEmpty
            else { return nil }
            return name
        }
    }

    /// The highest risk tier the turn's actions declared.
    ///
    /// Read from each action's own `output.risk`, which the tool reports — this
    /// does not re-derive risk on the client. Tiers are the backend's:
    /// READ 0, LOW 1, EXTERNAL 2, DESTRUCTIVE 3, PHYSICAL 4.
    static func maxRisk(in actions: [AnyCodable]?) -> Int {
        var highest = 0
        for action in actions ?? [] {
            guard let dict = action.value as? [String: Any] else { continue }
            let output = dict["output"] as? [String: Any]
            let raw = (output?["risk"] as? NSNumber)?.intValue
                ?? (dict["risk"] as? NSNumber)?.intValue
                ?? 0
            highest = max(highest, raw)
        }
        return highest
    }

    /// Read the mission a `/command` response named and record its verdict.
    ///
    /// The reply is prose; the mission record is the structured answer. The id
    /// is the only thing `/command` gives, so this is one extra read per turn
    /// that produced a mission — issued after the answer is on screen, so it
    /// never sits between the person's Send and what the backend said.
    ///
    /// `serial` is the turn this read belongs to. A read that completes after
    /// the person has sent again is discarded: the newer turn already cleared
    /// the verdict, and an older result landing on it would show a finished
    /// mission's phase under a question that is still being answered.
    ///
    /// A read failure is not a turn failure: the answer already arrived, and
    /// the record being unreachable says nothing about what the mission did.
    /// Nothing is recorded then, which resolves to no terminal phase rather
    /// than to a verdict nobody produced.
    private func recordMissionOutcome(of response: APIModels.CommandResponse,
                                      serial: Int) {
        // The backend's own "I cannot say what happened" flag. It is more
        // specific than any record: the mission may still read `running` from
        // a process that is gone, and reporting that as work in progress is
        // exactly the defect the flag exists to stop. It is known now, so it
        // does not need the read.
        if response.unknown == true {
            lastMissionVerdict = "unknown"
            lastMissionState = nil
            return
        }
        guard let id = response.mission_id, !id.isEmpty else { return }
        Task { @MainActor [weak self] in
            guard let self else { return }
            // Recorded before the read: the id is known from the response, and a
            // failed `/missions/{id}` read must not lose it.
            self.lastMissionID = id
            guard let mission: APIModels.Mission = try? await self.api.get("/missions/\(id)")
            else { return }
            guard serial == self.missionReadSerial else { return }
            self.lastMissionVerdict = mission.verdict
            self.lastMissionState = mission.state
        }
    }

    /// Read the backend's health and record whether the AI path is available.
    ///
    /// The backend reports `llm_enabled`, `ai_provider` and `llm_source` on
    /// `/health`. This reads them so the app can say, before a question is
    /// answered, that the answer will come from a lookup rather than a model.
    ///
    /// A failure here is NOT an error state: the health endpoint being
    /// unreachable says nothing about whether a provider is configured, and the
    /// request itself will report the real problem. The previous value is kept.
    func refreshCapability() async {
        do {
            let health: APIModels.HealthResponse = try await api.get("/health")
            capabilityKnown = true
            aiAvailable = health.llm_enabled ?? true
            providerName = health.ai_provider ?? ""
            if aiAvailable {
                aiUnavailableReason = ""
            } else {
                aiUnavailableReason = health.llm_source == "none"
                    ? "No AI provider is configured. Add a key in Settings → AI "
                      + "Providers to get conversational answers."
                    : "The AI provider (\(health.ai_provider ?? "unknown")) is not "
                      + "available right now."
            }
        } catch {
            // Leave the last known state alone: an unreachable health endpoint
            // is a connection problem, not a statement about the provider.
        }
    }

    /// Begin a new conversation.
    func startNewConversation() {
        conversation.startNewConversation()
        lastError = nil
        lastPrompt = ""
        // A verdict belongs to the conversation it was produced in.
        lastMissionVerdict = nil
        lastMissionState = nil
        // A submission left un-answered belongs to the old conversation. A
        // later send with the same words is new work, not a retry of it.
        pendingSubmission = nil
        // A plan parked in the old conversation belongs to it. Carrying it into
        // a fresh transcript would offer an approval with no visible plan above
        // it; the mission itself stays parked in Mission Control either way.
        pendingDesktopApproval = nil
        pendingConfirmation = nil
    }

    /// Approve or deny a pending `/command` confirmation (e.g. email, files, calendar).
    func resolvePendingConfirmation(approve: Bool) async {
        guard let pending = pendingConfirmation else { return }
        pendingConfirmation = nil
        lastError = nil
        isThinking = true
        isExecutingApproval = approve
        defer {
            isThinking = false
            isExecutingApproval = false
        }
        do {
            let sid = Self.percentEncode(pending.sessionId)
            let path = "/confirm/\(pending.confirmationId)?approve=\(approve ? "true" : "false")&session_id=\(sid)"
            let response: APIModels.CommandResponse = try await api.post(
                path,
                body: ["approve": approve],
                as: APIModels.CommandResponse.self
            )
            let reply = response.reply?.trimmingCharacters(in: .whitespacesAndNewlines)
            let text = (reply?.isEmpty == false) ? reply! : (approve ? "Approved and executed." : "Cancelled.")
            conversation.appendAssistant(text, meta: ChatMessage.MessageMeta(
                model: response.model_used ?? "",
                durationMS: response.duration_ms,
                sessionID: response.session_id ?? pending.sessionId
            ))
            recordMissionOutcome(of: response, serial: missionReadSerial)
        } catch {
            let reason = describe(error)
            lastError = reason
            conversation.appendError(reason)
        }
    }

    // MARK: - Reopening a retained conversation

    /// Load a conversation the backend already holds and continue it.
    ///
    /// This was the missing half of conversation history: the sidebar could
    /// list retained conversations, but selecting one only set a variable
    /// nothing read, so the transcript never changed and the next message
    /// started a *new* conversation. The same session id is adopted here, which
    /// is what makes the follow-up thread onto the old conversation.
    ///
    /// Failure is reported, not swallowed: if the conversation cannot be read,
    /// the previous transcript is left alone and `lastError` says why. Clearing
    /// it would look like the conversation was empty, which is a false
    /// statement about retained history.
    func openConversation(id: String) async {
        let trimmed = id.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        // Already showing it. Two paths can ask for the same conversation (a
        // sidebar selection and a search handoff), and a rapid double-click can
        // fire twice; both would otherwise mean two identical reads and a
        // transcript rebuilt under the reader.
        guard conversation.sessionID != trimmed else { return }
        // A read already in flight for this conversation is not started again.
        guard loadingConversationID != trimmed else { return }
        loadingConversationID = trimmed
        isThinking = true
        lastError = nil
        defer {
            isThinking = false
            loadingConversationID = nil
        }

        do {
            // The limit is generous because this is an explicit open, not a
            // launch: the person asked for this conversation and expects to see
            // it. The backend pages beyond this with `before`, which the
            // transcript does not yet use.
            let stored: Conversation.StoredConversation = try await api.get(
                "/conversations/\(trimmed)?limit=500",
                as: Conversation.StoredConversation.self)
            conversation.restore(stored)
            // A parked approval and an in-flight submission belong to whatever
            // was open before, not to the conversation just opened.
            pendingSubmission = nil
            pendingDesktopApproval = nil
            pendingConfirmation = nil
            lastMissionVerdict = nil
            lastMissionState = nil
        } catch {
            lastError = describe(error)
        }
    }

    /// Add a turn that is not a chat reply — an attachment's result or an
    /// approval's outcome.
    ///
    /// It belongs in the same transcript because it happened in the same
    /// conversation, and a result the person cannot see is a result they
    /// cannot trust. It does not touch the session id: an attachment is
    /// attached to the chat conversation, which is a different thing from the
    /// command session.
    ///
    /// A successful result is a `.tool` turn, not an `.assistant` one, so the
    /// transcript can show it as what it is instead of drawing "file read" in
    /// the same shape as a model answer.
    func appendResult(_ text: String, isError: Bool,
                       meta: ChatMessage.MessageMeta = .init()) {
        conversation.append(
            text,
            role: isError ? .error : .tool,
            meta: meta
        )
    }

    /// The text to show when the server answered but with no readable body.
    private func fallbackText(for response: APIModels.CommandResponse) -> String {
        if response.needs_confirmation == true {
            return "This needs your confirmation before I run it."
        }
        if response.blocked_reason?.isEmpty == false {
            return "I did not do that: \(response.blocked_reason!)"
        }
        if let intent = response.intent, intent != "unknown" {
            return "Done (\(intent))."
        }
        // Not "(no response)": that is a developer's token, and it used to be
        // drawn in a chat bubble as though it were the answer.
        return "I ran that, but the server did not say what it did. Check the "
            + "activity log for this turn before assuming it worked."
    }

    /// Turn a failure into a sentence a person can act on.
    ///
    /// The three cases a person can actually do something about are called out
    /// by name: the backend is not running, the credential is not accepted,
    /// and the provider refused or was slow. Everything else is reported
    /// plainly.
    private func describe(_ error: Error) -> String {
        if error is TurnTimeout {
            return "The answer did not arrive within \(Int(timeout))s. The AI provider "
                + "is slow or not responding — try again, or pick another provider in "
                + "Settings → AI Providers."
        }
        if let apiError = error as? APIError {
            switch apiError {
            case .unauthorized:
                // The hint built by APIClient names the token file actually in
                // use (honoring JARVIS_HOME) and where that stops being the
                // real problem, so it is shown rather than re-derived here.
                return apiError.localizedDescription
            case .rateLimited:
                return "The provider is rate-limiting. Wait a moment and try again."
            case .transport(let msg):
                return "Cannot reach the backend (\(msg)). "
                    + "Is Vantage's service running?"
            case .httpError(let code, let detail):
                if code == 503 {
                    return "The AI provider is not configured or not available "
                        + "(\(detail)). Add one in Settings → AI Providers."
                }
                if code == 401 {
                    return "The AI provider rejected its key (\(detail))."
                }
                return "The backend returned \(code): \(detail)"
            case .invalidURL, .decodeError:
                return error.localizedDescription
            }
        }
        if error is CancellationError {
            return "The request was cancelled."
        }
        // A transport-level timeout (URLSession's own, or the system's) means
        // the same thing as our budget expiring: the provider did not answer.
        // Reporting it as "cannot reach the backend" would send a person to
        // debug a service that is running fine.
        if let urlError = error as? URLError, urlError.code == .timedOut {
            return "The answer did not arrive in time. The AI provider is slow or "
                + "not responding — try again, or pick another provider in "
                + "Settings → AI Providers."
        }
        return error.localizedDescription
    }

    /// Fail a task that has not finished in time.
    ///
    /// `URLSession` has its own request timeout, but the app should not depend
    /// on that alone: a reply that never arrives must not leave the composer
    /// disabled forever.
    private func withTimeout<T>(_ seconds: TimeInterval,
                                _ operation: @escaping () async throws -> T) async throws -> T {
        try await withThrowingTaskGroup(of: T.self) { group in
            group.addTask { try await operation() }
            group.addTask {
                try await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
                throw TurnTimeout()
            }
            guard let result = try await group.next() else {
                throw APIError.transport("no answer")
            }
            group.cancelAll()
            return result
        }
    }
}

/// A turn exceeded this app's own budget.
///
/// It is its own type, not an `APIError`, because it is not a statement about
/// the transport: the connection may be perfectly healthy while the model
/// behind it is slow. The person reading the transcript needs to be pointed at
/// the provider, not at the backend.
struct TurnTimeout: Error {}

/// One logical `/command` submission, and the key that identifies it.
///
/// The backend deduplicates on `Idempotency-Key` (see `jarvis/core/idempotency.py`):
/// a repeat of the same key with the same content is answered from the first
/// attempt's record instead of running again, and the same key with *different*
/// content is a 409. That constrains the client to exactly one correct shape:
///
/// - a key is minted **once per user Send**, so a new submission is new work;
/// - the key travels with the submission, so a retry of that same submission
///   (a timeout, a dropped connection) reuses it and is deduplicated;
/// - a *different* text never reuses a key — the backend would answer 409 for
///   a stale id, which would be a user-visible error for no reason.
///
/// This lives here, as plain values, because it is the rule that decides
/// whether a duplicate runs twice; the service calls these functions rather
/// than restating them, and `IntegrationHarness/idempotency_key_check.swift`
/// executes them without a GUI.
struct CommandSubmission: Equatable {
    /// The text this key was minted for. A retry of different text must not
    /// reuse the key.
    let text: String
    /// The value sent as `Idempotency-Key`.
    let key: String
}

enum CommandIdempotency {

    /// A key for a submission the person has just made.
    ///
    /// A fresh UUID every time: two identical Sends are two submissions, and
    /// it is the *retry* path — not this one — that must be deduplicated.
    static func newSubmission(_ text: String,
                              makeKey: () -> String = { UUID().uuidString }) -> CommandSubmission {
        CommandSubmission(text: text, key: makeKey())
    }

    /// The submission to send when retrying `text`.
    ///
    /// Reuses `pending`'s key only when it belongs to the same text; otherwise
    /// mints a new one. The mismatch case is real: `retry()` re-sends
    /// `lastPrompt`, which `turn` overwrites on every send, so a stale pending
    /// submission can only appear if that invariant is broken — and then a 409
    /// from the backend would be a worse outcome than a fresh key.
    static func retry(of text: String, pending: CommandSubmission?,
                      makeKey: () -> String = { UUID().uuidString }) -> CommandSubmission {
        if let pending, pending.text == text {
            return pending
        }
        return newSubmission(text, makeKey: makeKey)
    }
}

/// A desktop plan that is parked, waiting for the person to answer it.
///
/// It carries the mission it belongs to as well as the flattened parts to
/// show: the mission is what `approvePendingDesktop()` resumes, and the steps
/// and summary are what a view renders. `confirmationId` may be nil when the
/// backend recorded no id — approving then is refused rather than invented,
/// because a confirmation this app made up is not an answer from anyone.
///
/// Not `Equatable`: it holds an `APIModels.Mission`, which is not, and nothing
/// needs to compare two whole plans — the view reads the parts it shows.
/// A standard `/command` confirmation waiting for the user to approve or deny.
struct PendingCommandConfirmation: Identifiable, Equatable {
    var id: String { confirmationId }
    let confirmationId: String
    let prompt: String
    let sessionId: String
}

struct PendingDesktopApproval {

    /// One proposed step, as the person reads it.
    struct Step: Equatable, Identifiable {
        let id: String
        let title: String
        let status: String
        let tool: String
        let detail: String
        /// The step's parameters in one readable line, e.g. `text: hello`.
        let paramsSummary: String
    }

    /// The mission as the backend left it when it parked.
    let mission: APIModels.Mission
    let missionId: String
    let confirmationId: String?
    /// Every step of the plan, in order, with the status it had at the park.
    let steps: [Step]
    /// One sentence on what approving would do.
    let summary: String

    /// The step whose approval is being asked for: the first one still pending.
    var parkedStepId: String? {
        steps.first { $0.status == "pending" }?.id
    }
}
