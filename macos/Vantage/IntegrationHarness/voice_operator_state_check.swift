import Foundation

// Executable assertions for VoiceOperatorState.
//
// `swift test` cannot run on this machine: the Swift test target imports XCTest
// and only the Command Line Tools are installed, with no XCTest framework and no
// Xcode. That is pre-existing -- the pristine checkout fails identically. So the
// phase model behind the Voice Operator is checked here instead, in the same
// `check()` style the other IntegrationHarness scripts use.
//
// Compile this file as `main.swift` next to VoiceOperatorState.swift and
// VoiceOperatorComposer.swift (top-level expressions are only allowed in
// main.swift). It needs no AppKit, no backend, and no GUI.

var failures = 0
func check(_ name: String, _ ok: Bool, _ detail: @autoclosure () -> String = "") {
    print("\(ok ? "PASS" : "FAIL")  \(name)\(ok || detail().isEmpty ? "" : "  [\(detail())]")")
    if !ok { failures += 1 }
}

func facts(_ mutate: (inout VoiceOperatorState.Facts) -> Void) -> VoiceOperatorState.Facts {
    var f = VoiceOperatorState.Facts()
    mutate(&f)
    return f
}

func state(_ mutate: (inout VoiceOperatorState.Facts) -> Void) -> VoiceOperatorState {
    VoiceOperatorState.resolve(facts(mutate))
}

// MARK: - The vocabulary

// The campaign named thirteen phases. All of them must exist, spelled exactly,
// because a missing one is a phase the screen would have to invent ad hoc.
let required: [(VoiceOperatorState, String)] = [
    (.idle, "IDLE"), (.listening, "LISTENING"), (.transcribing, "TRANSCRIBING"),
    (.ready, "READY"), (.submitting, "SUBMITTING"), (.planning, "PLANNING"),
    (.awaitingApproval, "AWAITING_APPROVAL"), (.executing, "EXECUTING"),
    (.verifying, "VERIFYING"), (.verified, "VERIFIED"), (.failed, "FAILED"),
    (.unknown, "UNKNOWN"), (.cancelled, "CANCELLED"),
]
for (value, raw) in required {
    check("case \(raw) exists with that spelling", value.rawValue == raw, "got \(value.rawValue)")
}
check("exactly thirteen phases", VoiceOperatorState.allCases.count == 13,
      "got \(VoiceOperatorState.allCases.count)")

// MARK: - Each fact resolves to its own phase

check("nothing at all is IDLE", state { _ in } == .idle)
check("the microphone is LISTENING", state { $0.isRecording = true } == .listening)
check("stopped with a final transcript owed is TRANSCRIBING",
      state { $0.isTranscribing = true } == .transcribing)
check("text but no work is READY", state { $0.hasText = true } == .ready)
check("this screen's send in flight is SUBMITTING",
      state { $0.isSending = true } == .submitting)
check("a service turn in flight is PLANNING",
      state { $0.isThinking = true } == .planning)
check("an approved plan being resumed is EXECUTING",
      state { $0.isResumingApprovedPlan = true } == .executing)
check("a parked plan is AWAITING_APPROVAL",
      state { $0.hasPendingApproval = true } == .awaitingApproval)
check("a failure with nothing else is FAILED",
      state { $0.hasError = true } == .failed)

// MARK: - Contradictory fact pairs collapse to one phase

// This is the defect the enum exists to remove. Before it, the view drew the
// Send button's "Sending..." label from `isSending` while drawing the approval
// card from `pendingDesktopApproval`: both facts could hold at once and the
// screen claimed two things. Each pair below is representable in the old flags;
// each must now resolve to exactly one phase.

check("sending + parked approval is SUBMITTING, not also approval",
      state { $0.isSending = true; $0.hasPendingApproval = true } == .submitting)
check("sending + microphone is SUBMITTING, not also listening",
      state { $0.isSending = true; $0.isRecording = true } == .submitting)
check("thinking + parked approval is PLANNING (the plan is not the phase yet)",
      state { $0.isThinking = true; $0.hasPendingApproval = true } == .planning)
check("thinking + microphone is PLANNING (a turn outranks dictation)",
      state { $0.isThinking = true; $0.isRecording = true } == .planning)
check("resuming approval + thinking is EXECUTING (the more specific wait wins)",
      state { $0.isResumingApprovedPlan = true; $0.isThinking = true } == .executing)
check("recording + transcribing is LISTENING (still capturing)",
      state { $0.isRecording = true; $0.isTranscribing = true } == .listening)
check("a parked plan outranks ready text",
      state { $0.hasPendingApproval = true; $0.hasText = true } == .awaitingApproval)
check("typing after a failure is READY (the error stays in the transcript)",
      state { $0.hasText = true; $0.hasError = true } == .ready)
check("sending + thinking (both old flags) is SUBMITTING",
      state { $0.isSending = true; $0.isThinking = true } == .submitting)

// A phase is a single value; the pair that used to be drawn together cannot be
// two answers. Demonstrate the old predicate and the new one side by side.
let oldSendingLabel = true      // isSending == true drew "Sending..."
let oldApprovalCard = true      // pendingDesktopApproval != nil drew the card
let oldContradiction = oldSendingLabel && oldApprovalCard
let newState = state { $0.isSending = true; $0.hasPendingApproval = true }
check("the old flags could say Sending and Awaiting at once", oldContradiction)
check("the new phase cannot: it is one case",
      newState == .submitting && newState != .awaitingApproval,
      "got \(newState.rawValue)")

// MARK: - Busy: what disables Send

let busy: [VoiceOperatorState] = [.submitting, .planning, .executing, .verifying, .transcribing]
for s in VoiceOperatorState.allCases {
    check("isBusy(\(s.rawValue)) == \(busy.contains(s))", s.isBusy == busy.contains(s))
}
for s in VoiceOperatorState.allCases {
    check("acceptsSubmission(\(s.rawValue)) is the inverse of busy",
          s.acceptsSubmission == !s.isBusy)
}

// The composer must refuse a submit in every busy phase, and allow one in READY.
// This is the compatibility check that keeps VoiceOperatorComposer's rule intact
// while the view feeds it one fact instead of two.
for s in busy {
    check("composer refuses a submit in \(s.rawValue)",
          !VoiceOperatorComposer.canSend(draftTranscript: "open Calculator", typedCommand: "",
                                         isSending: s.isBusy, isThinking: s.isBusy))
}
check("composer allows a submit in READY",
      VoiceOperatorComposer.canSend(draftTranscript: "open Calculator", typedCommand: "",
                                    isSending: VoiceOperatorState.ready.isBusy,
                                    isThinking: VoiceOperatorState.ready.isBusy))

// MARK: - Terminal phases

let terminal: [VoiceOperatorState] = [.verified, .failed, .unknown, .cancelled]
for s in VoiceOperatorState.allCases {
    check("isTerminal(\(s.rawValue)) == \(terminal.contains(s))", s.isTerminal == terminal.contains(s))
}

// An approval cannot be spent by a busy phase: the card is shown only when the
// phase is AWAITING_APPROVAL, never while a send is in flight.
check("AWAITING_APPROVAL is the only phase that shows the card",
      VoiceOperatorState.allCases.filter { $0.isAwaitingApproval } == [.awaitingApproval])

// MARK: - Result

print(failures == 0 ? "all state checks passed" : "\(failures) state check(s) failed")
exit(failures == 0 ? 0 : 1)