import Foundation

/// The one phase the Voice Operator is in.
///
/// The screen used to decide what it was doing from several unrelated flags —
/// `isSending` on the view, `isThinking` on the conversation service, and a
/// parked approval in a third place. Each was reasonable alone; together they
/// could say two things at once, and "a send is in flight" and "a plan is
/// waiting for the person" could both read true. Every control then consulted
/// whichever subset of the flags it happened to know about.
///
/// This type makes exactly one phase current. The phase is *derived*, not
/// stored: `resolve(_:)` maps the facts the screen can actually observe onto
/// one case, so a contradictory pair of facts collapses to one answer instead
/// of being drawn twice.
///
/// Not every case is reachable from the transport that exists today. A
/// `/command` turn and a `/missions/desktop/{id}/run` are each one HTTP round
/// trip: the backend reports no intermediate progress. But the mission the
/// backend records is readable afterwards, and its `state` and `verdict` are
/// structured fields, so the finished-mission cases are fed from that record
/// rather than guessed from reply text:
///
/// - `listening`, `transcribing`, `ready`, `awaitingApproval` and `failed` come
///   straight from local facts;
/// - `submitting`, `planning` and `executing` are the three in-flight waits the
///   screen has facts for; `executing` is set only while a plan this screen
///   approved is being resumed, never inferred;
/// - `verified` (verdict "verified"), `unknown` (verdict "unknown"/"partial",
///   or the backend's own `unknown` flag on a deduplicated command) and
///   `cancelled` (state "cancelled") come from the mission record;
/// - `verifying` still has no fact. The mission does pass through a
///   `verifying` state, but only *while the backend is checking its
///   conditions*: every route that starts a run returns after the state has
///   settled, so a read made after the turn cannot observe it. A fact set from
///   such a read could never be refreshed, and `verifying` is busy — it would
///   refuse Send forever. Producing it needs a mid-turn signal (a `verifying`
///   frame on `/command/stream`, or a mission id delivered before the run
///   begins), which is a backend change.
enum VoiceOperatorState: String, Equatable, CaseIterable {
    case idle = "IDLE"
    case listening = "LISTENING"
    case transcribing = "TRANSCRIBING"
    case ready = "READY"
    case submitting = "SUBMITTING"
    case planning = "PLANNING"
    case awaitingApproval = "AWAITING_APPROVAL"
    case executing = "EXECUTING"
    case verifying = "VERIFYING"
    case verified = "VERIFIED"
    case failed = "FAILED"
    case unknown = "UNKNOWN"
    case cancelled = "CANCELLED"

    /// What the screen can observe about itself and its two services.
    ///
    /// These are inputs, not UI conditions: the view no longer gates a control
    /// on any of them directly, it gates on the resolved state. Several may be
    /// true at once (a send in flight while the microphone is still recording);
    /// `resolve` decides which one describes the phase.
    struct Facts: Equatable {
        /// The microphone is capturing.
        var isRecording: Bool = false
        /// Listening stopped and the recogniser's final transcript has not
        /// arrived. `VoiceService` clears `isRecording` before the final
        /// result is delivered, so this gap is a distinct phase.
        var isTranscribing: Bool = false
        /// A Send this screen initiated has not returned.
        var isSending: Bool = false
        /// The conversation service reports a turn in flight.
        var isThinking: Bool = false
        /// This screen resumed a parked plan and is waiting for the run.
        var isResumingApprovedPlan: Bool = false
        /// A plan is parked, waiting for the person's decision.
        var hasPendingApproval: Bool = false
        /// The composer holds text to send.
        var hasText: Bool = false
        /// The last turn failed.
        var hasError: Bool = false
        /// The verdict the backend recorded for the mission this turn belongs
        /// to, when the turn produced one.
        ///
        /// Read from the mission record (`GET /missions/{id}`), never parsed
        /// from the reply: `verdict` is the backend's own answer to "did this
        /// mission do what it promised", so the screen repeats it instead of
        /// deciding what "Done" meant. `nil` means "this turn made no
        /// mission" — a question answered from the model is exactly that —
        /// which is not the same as a mission whose verdict is unknown.
        ///
        /// One of: verified | partial | failed | unknown.
        var missionVerdict: String? = nil
        /// The state the backend recorded for that same mission, when known.
        ///
        /// One of: draft | planned | awaiting_approval | running | verifying |
        /// paused | blocked | recovering | completed | failed | cancelled |
        /// partially_completed. `cancelled` is the one outcome the verdict
        /// does not express, which is why the state is carried too.
        var missionState: String? = nil
        /// Which mission that was, so the line can open *that* mission.
        ///
        /// The verdict says how it went; this says which one it is. Without it a
        /// person reading "verified" had to go to Mission Control and find the
        /// work by its title.
        var missionID: String? = nil
    }

    /// The single phase these facts describe.
    ///
    /// Precedence is deliberate and is what removes the contradictions:
    ///
    /// 1. A request this screen started outranks everything — while it is in
    ///    flight, Send must stay refused even if the microphone is also on.
    /// 2. A parked plan being resumed is the next most specific wait.
    /// 3. Any other service turn is `planning`; the service cannot say whether
    ///    it is planning or executing a party other than ours.
    /// 4. The microphone and its final transcript are phases in their own
    ///    right, but cannot be the answer while the screen is blocked on a
    ///    request.
    /// 5. A parked plan outranks composing: it is an outstanding decision.
    /// 6. Text outranks a past failure: after a failure, typing a new command
    ///    makes the screen ready again while the error stays in the transcript.
    /// 7. A finished mission's verdict is the answer only when nothing newer
    ///    is happening and there is nothing to type. It sits below a local
    ///    failure on purpose: a turn that never reached the backend has no
    ///    mission to report, and its error is the thing to act on.
    static func resolve(_ facts: Facts) -> VoiceOperatorState {
        if facts.isSending { return .submitting }
        if facts.isResumingApprovedPlan { return .executing }
        if facts.isThinking { return .planning }
        if facts.isRecording { return .listening }
        if facts.isTranscribing { return .transcribing }
        if facts.hasPendingApproval { return .awaitingApproval }
        if facts.hasText { return .ready }
        if facts.hasError { return .failed }
        if let terminal = terminalPhase(verdict: facts.missionVerdict,
                                        state: facts.missionState) {
            return terminal
        }
        return .idle
    }

    /// The phase a finished mission's own record supports, or nil when the
    /// record says nothing this vocabulary can report.
    ///
    /// A mission that has not finished — `draft`, `planned`, `running`,
    /// `verifying`, `awaiting_approval`, `paused`, `blocked`, `recovering` —
    /// gets no terminal phase at all. Measured against the live backend's own
    /// records, the earlier form reported a `draft` mission as `unknown`, and
    /// the screen would then have said "Ran, but the outcome was not verified"
    /// about work that had not started. The reply in the transcript is the
    /// authority for those states; this line is not entitled to summarise
    /// them.
    ///
    /// `state` is consulted before `verdict` because a cancelled mission still
    /// carries a verdict computed from whatever conditions it had, and "the
    /// person stopped it" is the more specific truth. A `failed` state is
    /// similarly more specific than a verdict of `unknown`: the mission knows
    /// it failed, even when nobody checked its conditions.
    ///
    /// `verifying` is deliberately not produced: a record read after a run has
    /// already settled, so a state of `verifying` at this point describes a run
    /// this screen did not observe — see the type's docstring.
    static func terminalPhase(verdict: String?, state: String?) -> VoiceOperatorState? {
        switch (state ?? "").lowercased() {
        case "cancelled": return .cancelled
        case "failed": return .failed
        // Finished; the verdict is what says how well.
        case "completed", "partially_completed": break
        // No state recorded (the backend's own `unknown` flag): the verdict
        // is the only fact, and it stands on its own.
        case "": break
        default: return nil
        }
        switch (verdict ?? "").lowercased() {
        case "verified":
            return .verified
        case "failed":
            return .failed
        // "partial" and "unknown" both mean the backend could not stand behind
        // the outcome, and the vocabulary's own word for that is unknown.
        case "partial", "unknown":
            return .unknown
        default:
            return nil
        }
    }

    /// A request the person started has not come back yet, or the words they
    /// will send are not final.
    ///
    /// This is the single condition the composer is disabled by.
    ///
    /// `transcribing` is included: the recogniser's final transcript arrives on
    /// a callback that writes the field, so allowing a Send in that window
    /// would let a late final result repopulate a composer that Send had just
    /// cleared. The window is bounded by the view's transcribe guard.
    var isBusy: Bool {
        switch self {
        case .submitting, .planning, .executing, .verifying, .transcribing: return true
        case .idle, .listening, .ready, .awaitingApproval,
             .verified, .failed, .unknown, .cancelled: return false
        }
    }

    /// A plan is the phase — not merely parked behind another phase.
    var isAwaitingApproval: Bool { self == .awaitingApproval }

    /// The phase ends a turn and waits for the person's next action.
    var isTerminal: Bool {
        switch self {
        case .verified, .failed, .unknown, .cancelled: return true
        default: return false
        }
    }

    /// Whether the composer may submit while in this phase.
    var acceptsSubmission: Bool { !isBusy }
}