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
/// trip: the backend reports no intermediate progress, and a mission's verdict
/// arrives as prose inside a tool message, not as a field this view parses. So:
///
/// - `listening`, `transcribing`, `ready`, `awaitingApproval` and `failed` come
///   straight from local facts;
/// - `submitting`, `planning` and `executing` are the three in-flight waits the
///   screen has facts for; `executing` is set only while a plan this screen
///   approved is being resumed, never inferred;
/// - `verifying`, `verified`, `unknown` and `cancelled` are part of the
///   vocabulary, with `isTerminal` giving them meaning, but no fact feeds them
///   yet. They are listed so a structured mission verdict has a place to land
///   later instead of being guessed from message text.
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
    static func resolve(_ facts: Facts) -> VoiceOperatorState {
        if facts.isSending { return .submitting }
        if facts.isResumingApprovedPlan { return .executing }
        if facts.isThinking { return .planning }
        if facts.isRecording { return .listening }
        if facts.isTranscribing { return .transcribing }
        if facts.hasPendingApproval { return .awaitingApproval }
        if facts.hasText { return .ready }
        if facts.hasError { return .failed }
        return .idle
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