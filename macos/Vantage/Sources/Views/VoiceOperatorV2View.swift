import SwiftUI

/// Voice Operator V2 — the optional voice surface.
///
/// This is a *client* of the paths that already exist. It owns no execution:
/// every command goes through `ConversationService.send`, which posts to the
/// backend's `/command`, which runs the planner, the permission engine and the
/// mission runner. Speech in comes from `VoiceService` (the signed app, because
/// macOS attributes microphone and Speech consent to the bundle); speech out
/// uses the same `AVSpeechSynthesizer` every other surface already uses.
///
/// The one thing this screen adds that the Command Center does not is a
/// deliberate *review* step: a transcript is shown, editable, and only sent when
/// the person presses Send. The Command Center submits a finished transcript
/// immediately, which is right for a keyboard-driven screen and wrong for a
/// microphone, where recognition is a guess until a human reads it.
///
/// Nothing here is decorative. Every control either calls a real method or is
/// visibly disabled with the reason it cannot run.
struct VoiceOperatorV2View: View {

    @ObservedObject private var voice = VoiceService.shared
    /// Owned here, not shared with the Command Center.
    ///
    /// The conversation service carries the session id that makes a follow-up
    /// resolve, so two screens sharing one instance would interleave two
    /// people-facing conversations into a single memory. A separate instance
    /// per surface is the correct isolation; it was also required, since the
    /// type has no singleton.
    @StateObject private var chat = ConversationService()
    @ObservedObject private var backend = BackendManager.shared

    /// Preview/demo fixtures, injected only by the offscreen renderer.
    ///
    /// The real app constructs this view with no arguments, so both stay nil and
    /// every branch below reads live service state. The renderer passes fixtures
    /// so a populated conversation and a parked approval card can be *seen*
    /// rather than assumed to lay out correctly. Nothing here can make the app
    /// act: the fixtures are display data, and every button still calls the
    /// real service, which is not running in a render pass.
    private let previewMessages: [ChatMessage]?
    private let previewApproval: PendingDesktopApproval?

    init(previewMessages: [ChatMessage]? = nil,
         previewApproval: PendingDesktopApproval? = nil) {
        self.previewMessages = previewMessages
        self.previewApproval = previewApproval
    }

    /// What the microphone produced, before the person commits to it.
    @State private var draftTranscript = ""
    /// A typed command, for the same path when no microphone is available.
    @State private var typedCommand = ""
    /// Hands-free operator mode, persisted.
    ///
    /// Off by default, and it stays a deliberate choice: with it off the
    /// transcript only fills the field for review, which is the safe assisted
    /// dictation everyone gets. Turning it on lets a finished utterance be
    /// submitted without a second click, which is what "Jarvis, open Safari"
    /// has to mean if the product is hands-free at all.
    ///
    /// It does not weaken approval. This only decides whether the sentence is
    /// *sent*; a consequential action it resolves to still comes back as a
    /// confirmation to answer on a trusted surface.
    @AppStorage(VoiceOperatorV2View.handsFreeKey)
    private var handsFreeOperator = false

    static let handsFreeKey = "VantageHandsFreeOperator"
    /// Set while a turn is in flight, so the Send button cannot double-submit.
    @State private var isSending = false
    /// Listening has stopped and the recogniser's final result has not landed.
    ///
    /// `VoiceService.stopRecording()` clears `isRecording` immediately and the
    /// final transcript arrives on a later callback, so there is a real window
    /// in which neither "recording" nor "ready" is true. The flag is set when
    /// this view asks to stop and cleared when the transcript (or a failure)
    /// arrives; it is the fact behind `.transcribing`.
    @State private var awaitingFinalTranscript = false
    /// True while a press-and-hold recording is active, so release stops it.
    @State private var heldToTalk = false
    /// One hands-free submission per recording, so a repeated final callback
    /// cannot run the same sentence twice.
    @State private var handsFreeSubmitted = false
    /// Ends the transcribing phase if no final result ever arrives.
    ///
    /// Stopping with silence produces neither a transcript nor an error, so a
    /// phase that waited only for one of those would never end. The guard is a
    /// bounded wait, not a claim: if it fires, the screen returns to idle and
    /// whatever the recogniser eventually delivers still lands in the field.
    @State private var transcribeGuard: Task<Void, Never>?
    /// Whether the transcript field should be focused after recording stops.
    @FocusState private var transcriptFocused: Bool

    /// What the transcript area shows: fixtures in a render pass, live otherwise.
    private var displayedMessages: [ChatMessage] {
        previewMessages ?? chat.conversation.messages
    }

    /// The parked plan to show: the fixture if one was injected, else the real one.
    private var displayedApproval: PendingDesktopApproval? {
        previewApproval ?? chat.pendingDesktopApproval
    }

    private var composerText: String {
        VoiceOperatorComposer.text(draftTranscript: draftTranscript,
                                   typedCommand: typedCommand)
    }

    /// The one phase the screen is in.
    ///
    /// Every control below derives from this instead of reading the individual
    /// flags, so "sending" and "awaiting approval" cannot both drive the UI.
    /// The facts are the only place those flags are read.
    private var operatorState: VoiceOperatorState {
        VoiceOperatorState.resolve(VoiceOperatorState.Facts(
            isRecording: voice.isRecording,
            isTranscribing: awaitingFinalTranscript,
            isSending: isSending,
            isThinking: chat.isThinking,
            isResumingApprovedPlan: chat.isExecutingApproval,
            hasPendingApproval: displayedApproval != nil,
            hasText: !composerText.isEmpty,
            hasError: !(chat.lastError ?? "").isEmpty,
            missionVerdict: chat.lastMissionVerdict,
            missionState: chat.lastMissionState,
            missionID: chat.lastMissionID))
    }

    /// What the backend said about the mission this turn ran, if the phase is
    /// a finished one.
    ///
    /// Only terminal phases get a line. A mid-flight phase has no verdict yet,
    /// and printing an old one beside "Working…" would say two things at once
    /// — the contradiction the phase model exists to remove.
    ///
    /// The wording claims only what the record supports. `unknown` does not
    /// mean "it did not work": the command's tools may have read their own
    /// results back, and the reply says so. It means the *acceptance conditions*
    /// were never independently checked, which is exactly what the backend
    /// records for an action that ran on the inline path — so the line must not
    /// contradict the transcript above it.
    private var missionOutcomeLine: String? {
        switch operatorState {
        case .verified: return "Verified — the result was read back, not assumed."
        case .unknown: return "Ran, but the outcome was not independently verified."
        case .cancelled: return "Cancelled before it finished."
        default: return nil
        }
    }

    private var canSend: Bool {
        // The composer still owns the rule; it is handed the one derived busy
        // fact instead of two independent flags. Both of its parameters are
        // the same phase here because a submission in flight and the service
        // thinking are both "busy" and neither may start a second turn.
        let busy = operatorState.isBusy
        return VoiceOperatorComposer.canSend(draftTranscript: draftTranscript,
                                             typedCommand: typedCommand,
                                             isSending: busy,
                                             isThinking: busy)
    }

    var body: some View {
        VStack(spacing: 0) {
            header
            Rectangle().fill(V.divider).frame(height: 1)
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        if displayedMessages.isEmpty {
                            emptyState
                        } else {
                            ForEach(displayedMessages) { message in
                                messageRow(message)
                            }
                        }
                        if let approval = displayedApproval {
                            approvalCard(approval)
                        }
                        if let error = chat.lastError, !error.isEmpty {
                            errorRow(error)
                        }
                    }
                    .frame(maxWidth: 760, alignment: .leading)
                    .padding(22)
                    .frame(maxWidth: .infinity)
                }
            }
            Rectangle().fill(V.divider).frame(height: 1)
            composer
        }
        .background(V.background)
        .navigationTitle("Voice Operator")
        .onAppear {
            // The live transcript streams while recording; it lands in the
            // editable field so the person can fix a misheard word before it
            // becomes an action. It is never submitted on our initiative.
            voice.onFinalTranscript = { text in
                draftTranscript = text
                voice.lastComposerWasSpeech = !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                endTranscribing()
                // Hands-free submits exactly once per finished utterance. The
                // recogniser can deliver a final result more than once for one
                // recording; `handsFreeSubmitted` is what makes a repeated call
                // a no-op rather than a second action, and it is reset when a
                // new recording starts.
                if handsFreeOperator, !handsFreeSubmitted,
                   !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    handsFreeSubmitted = true
                    send()
                } else {
                    transcriptFocused = true
                }
            }
            Task { await chat.refreshCapability() }
            // The person may have just come back from System Settings after
            // turning a permission on. Reading the status is free, so re-read
            // it whenever this screen appears rather than showing a stale
            // verdict from launch.
            voice.refreshPermissionState()
        }
        .onChange(of: voice.liveTranscript) { live in
            // Mirror the in-progress transcript so a long sentence is visible
            // as it is heard, not only at the end.
            if voice.isRecording, !live.isEmpty {
                draftTranscript = live
            }
        }
        .onChange(of: voice.errorMessage) { message in
            // A transcription error is a final outcome too: without this the
            // screen would sit in Transcribing with nothing left to wait for.
            if message != nil, !voice.isRecording { endTranscribing() }
        }
        .onDisappear {
            // The phase does not outlive the screen; a guard that fired later
            // would mutate state of a view nobody is looking at.
            transcribeGuard?.cancel()
            transcribeGuard = nil
        }
    }

    // MARK: - Header

    private var header: some View {
        HStack(spacing: 10) {
            VStack(alignment: .leading, spacing: 2) {
                Text("Voice Operator")
                    .font(.system(size: 17, weight: .semibold))
                    .foregroundStyle(V.text)
                Text(subtitle)
                    .font(.system(size: 12))
                    .foregroundStyle(V.textSecondary)
                if let outcome = missionOutcomeLine {
                    HStack(spacing: 8) {
                        Text(outcome)
                            .font(.system(size: 11, weight: .medium))
                            .foregroundStyle(operatorState == .verified ? V.success : V.warning)
                            .accessibilityLabel("Mission outcome: \(outcome)")
                        // The line says how it went; this opens the mission it
                        // describes. Without it the person had to find the work
                        // again in Mission Control by its title.
                        if let missionID = chat.lastMissionID {
                            Button("Open mission") {
                                AppNavigation.shared.openMission(missionID)
                            }
                            .buttonStyle(.plain)
                            .font(.system(size: 11))
                            .foregroundStyle(V.accent)
                            .help("Open \(missionID) in Mission Control.")
                        }
                    }
                }
            }
            Spacer()
            if !displayedMessages.isEmpty {
                Button("New session") { chat.startNewConversation(); draftTranscript = "" }
                    .buttonStyle(.plain)
                    .font(.system(size: 12))
                    .foregroundStyle(V.textSecondary)
                    .help("Clear this conversation. The next command starts with no context.")
            }
        }
        .padding(.horizontal, 22)
        .padding(.vertical, 14)
    }

    private var subtitle: String {
        guard chat.capabilityKnown else { return "Checking which AI provider is answering…" }
        if !chat.aiAvailable { return "No AI provider — typed commands and tool actions still run." }
        return chat.providerName.isEmpty
            ? "Speak or type. Every action still goes through the permission gate."
            : "Answers via \(chat.providerName). Actions still go through the permission gate."
    }

    // MARK: - Empty state

    private var emptyState: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Say what you want done.")
                .font(.system(size: 14, weight: .medium))
                .foregroundStyle(V.text)
            Text("Press the microphone, read your words back, then send. "
                 + "A command that changes something will still ask for approval "
                 + "before it runs.")
                .font(.system(size: 12))
                .foregroundStyle(V.textSecondary)
            if let line = permissionLine {
                Text(line)
                    .font(.system(size: 12))
                    .foregroundStyle(V.textSecondary)
            }
        }
        .padding(.vertical, 18)
    }

    /// Name the actual permission state.
    ///
    /// This used to be one sentence — "the microphone is not available yet" —
    /// shown whenever `microphoneGranted` was false, which it always was until
    /// the mic button had already been pressed. That told a person whose access
    /// was already granted that the microphone did not work, and told a person
    /// who had denied it nothing they could act on. Each state now says what is
    /// true and what the next press will do.
    private var permissionLine: String? {
        switch (voice.microphoneStatus, voice.speechStatus) {
        case (.authorized, .authorized):
            return nil
        case (.notDetermined, _), (_, .notDetermined):
            return "Pressing the microphone will ask macOS for Microphone and "
                + "Speech Recognition access. Typing works without either."
        case (.restricted, _), (_, .restricted):
            return "Microphone or Speech Recognition is restricted by a device "
                + "policy on this Mac, so it cannot be enabled here. Typing still works."
        case (.denied, _):
            return "Microphone access is off for Vantage. Turn it on in System "
                + "Settings → Privacy & Security → Microphone. Typing still works."
        case (_, .denied):
            return "Speech Recognition is off for Vantage. Turn it on in System "
                + "Settings → Privacy & Security → Speech Recognition. Typing still works."
        default:
            return "Microphone access could not be read. Typing still works."
        }
    }

    // MARK: - Messages

    private func messageRow(_ message: ChatMessage) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(message.role == .user ? "You" : "Vantage")
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(V.textSecondary)
            Text(message.text)
                .font(.system(size: 13))
                .foregroundStyle(V.text)
                .textSelection(.enabled)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
        .background(message.role == .user ? V.surfaceAlt : V.surface)
        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
    }

    private func errorRow(_ error: String) -> some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: "exclamationmark.triangle.fill")
                .foregroundStyle(V.danger)
            Text(error)
                .font(.system(size: 12))
                .foregroundStyle(V.text)
                .textSelection(.enabled)
        }
        .padding(12)
        .background(V.dangerSoft)
        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
    }

    // MARK: - Approval

    /// The parked plan, answered only by a press.
    ///
    /// The backend accepts a supplied confirmation id as the approval, which is
    /// why nothing here is automatic: a screen that answered on its own would be
    /// approving a plan nobody read.
    private func approvalCard(_ approval: PendingDesktopApproval) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Waiting for your approval")
                .font(.system(size: 13, weight: .semibold))
                .foregroundStyle(V.text)
            Text(approval.summary)
                .font(.system(size: 12))
                .foregroundStyle(V.textSecondary)

            ForEach(approval.steps) { step in
                HStack(alignment: .top, spacing: 8) {
                    Text(step.status == "pending" ? "○" : "●")
                        .foregroundStyle(step.status == "pending" ? V.textSecondary : V.success)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(step.title).font(.system(size: 12))
                            .foregroundStyle(V.text)
                        if !step.paramsSummary.isEmpty {
                            Text(step.paramsSummary)
                                .font(.system(size: 11, design: .monospaced))
                                .foregroundStyle(V.textSecondary)
                                .textSelection(.enabled)
                        }
                    }
                }
            }

            HStack(spacing: 8) {
                Button("Approve and run") {
                    Task { await chat.approvePendingDesktop(); await speakLast() }
                }
                .buttonStyle(VPrimaryButtonStyle())
                .tint(V.accent)

                Button("Deny") {
                    Task { await chat.denyPendingDesktop() }
                }
                .buttonStyle(.bordered)

                // Deny decides the parked step; cancel abandons the whole plan.
                // Without this a person who changed their mind about a
                // multi-step desktop plan could only deny one step, leaving the
                // mission open.
                Button("Cancel plan") {
                    Task { await chat.cancelPendingDesktop() }
                }
                .buttonStyle(.bordered)
                .help("Abandon the whole plan. Nothing else will run.")
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(V.surface)
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .stroke(V.accent.opacity(0.4), lineWidth: 1)
        )
        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
    }

    // MARK: - Composer

    private var composer: some View {
        VStack(alignment: .leading, spacing: 10) {
            if voice.isRecording {
                recordingRow
            }

            // The editable transcript. A microphone result is a guess until a
            // person reads it; this field is where that guess becomes a command.
            TextEditor(text: draftTranscript.isEmpty ? $typedCommand : $draftTranscript)
                .focused($transcriptFocused)
                .font(.system(size: 13))
                .frame(minHeight: 54, maxHeight: 110)
                .padding(6)
                .background(V.surface)
                .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 8, style: .continuous)
                        .stroke(V.divider, lineWidth: 1)
                )
                .overlay(alignment: .topLeading) {
                    if composerText.isEmpty {
                        Text(voice.isRecording ? "Listening…" : "Say or type a command")
                            .font(.system(size: 13))
                            .foregroundStyle(V.textSecondary)
                            .padding(.horizontal, 11)
                            .padding(.vertical, 10)
                            .allowsHitTesting(false)
                    }
                }

            HStack(spacing: 10) {
                micButtonWithHold
                handsFreeToggle
                speakToggle
                if voice.isSpeaking {
                    Button {
                        voice.stopSpeaking()
                    } label: {
                        Label("Stop speaking", systemImage: "speaker.slash.fill")
                            .font(.system(size: 12))
                    }
                    .buttonStyle(.plain)
                    .foregroundStyle(V.textSecondary)
                }
                Spacer()
                if !draftTranscript.isEmpty {
                    Button("Clear") { draftTranscript = ""; typedCommand = "" }
                        .buttonStyle(.plain)
                        .font(.system(size: 12))
                        .foregroundStyle(V.textSecondary)
                }
                Button(sendLabel) { send() }
                    .buttonStyle(VPrimaryButtonStyle())
                    .tint(V.accent)
                    .disabled(!canSend)
                    .keyboardShortcut(.return, modifiers: .command)
            }
        }
        .padding(.horizontal, 22)
        .padding(.vertical, 14)
    }

    /// The Send button in words, from the phase rather than a separate flag.
    private var sendLabel: String {
        switch operatorState {
        case .submitting: return "Sending…"
        case .planning, .executing: return "Working…"
        case .verifying: return "Verifying…"
        case .transcribing: return "Transcribing…"
        default: return "Send"
        }
    }

    private var recordingRow: some View {
        HStack(spacing: 8) {
            Circle().fill(V.danger).frame(width: 8, height: 8)
            Text("Listening — press Stop when you are done.")
                .font(.system(size: 12))
                .foregroundStyle(V.textSecondary)
            Spacer()
            Button("Stop") { stopListening() }
                .buttonStyle(.plain)
                .font(.system(size: 12))
                .foregroundStyle(V.danger)
        }
        .accessibilityLabel("Recording")
    }

    private var micButton: some View {
        Button {
            Task { await toggleRecording() }
        } label: {
            Label(voice.isRecording ? "Stop listening" : "Speak",
                  systemImage: voice.isRecording ? "mic.fill" : "mic")
                .font(.system(size: 12))
        }
        .buttonStyle(.plain)
        .foregroundStyle(voice.isRecording ? V.danger : V.textSecondary)
        // Start is refused while a request is in flight; stop never is. A
        // recording that could not be stopped would leave the microphone on.
        // A parked approval does not block dictation: the person may want to
        // say "no, do this instead" without pressing Deny.
        .disabled(operatorState.isBusy && !voice.isRecording)
        .help(voice.isRecording
              ? "Stop listening"
              : "Click to start/stop, or press and hold to talk")
    }

    /// Push-to-talk: press-and-hold on the microphone records while held and
    /// stops on release, without changing the click-to-toggle behaviour the
    /// button already has. A quick click still toggles; a press longer than the
    /// threshold is treated as hold-to-talk and its release stops the mic.
    private var micButtonWithHold: some View {
        micButton
            .onLongPressGesture(minimumDuration: 0.15, maximumDistance: 40,
                                pressing: { pressing in
                if pressing {
                    guard !voice.isRecording, !operatorState.isBusy else { return }
                    Task { await beginHold() }
                } else {
                    if heldToTalk { stopListening(); heldToTalk = false }
                }
            }, perform: {})
    }

    private func beginHold() async {
        guard await voice.requestPermissions() else { return }
        guard !voice.isRecording else { return }
        heldToTalk = true
        draftTranscript = ""
        handsFreeSubmitted = false
        voice.startRecording()
        transcribeGuard?.cancel()
        transcribeGuard = nil
        awaitingFinalTranscript = false
    }

    /// Hands-free is a visible choice next to the microphone, not a hidden
    /// default. Its label states what it will do, so turning it on is informed.
    private var handsFreeToggle: some View {
        Toggle(isOn: $handsFreeOperator) {
            Text("Hands-free")
                .font(.system(size: 12))
        }
        .toggleStyle(.switch)
        .controlSize(.mini)
        .foregroundStyle(V.textSecondary)
        .help(handsFreeOperator
              ? "A finished sentence is sent automatically. Risky actions still ask for approval."
              : "Off: the transcript waits in the field for you to send it.")
    }

    private var speakToggle: some View {
        Button {
            voice.speakReplies.toggle()
        } label: {
            Label(voice.speakReplies ? "Replies spoken" : "Replies silent",
                  systemImage: voice.speakReplies ? "speaker.wave.2.fill" : "speaker.slash")
                .font(.system(size: 12))
        }
        .buttonStyle(.plain)
        .foregroundStyle(voice.speakReplies ? V.accent : V.textSecondary)
        .help(voice.speakReplies
              ? "Vantage reads replies aloud. Press to make it silent."
              : "Vantage stays silent. Press to have replies read aloud.")
    }

    // MARK: - Actions

    private func toggleRecording() async {
        if voice.isRecording {
            stopListening()
            return
        }
        guard await voice.requestPermissions() else { return }
        draftTranscript = ""
        handsFreeSubmitted = false
        voice.startRecording()
        // A previous phase's guard must not cut the new recording short.
        transcribeGuard?.cancel()
        transcribeGuard = nil
        awaitingFinalTranscript = false
    }

    /// Stop the microphone and enter the transcribing phase.
    ///
    /// Clearing `isRecording` happens inside `VoiceService`; this records that
    /// the final transcript is still owed, so the screen says "Transcribing…"
    /// rather than "ready" with a half-heard sentence in the field.
    private func stopListening() {
        voice.stopRecording()
        awaitingFinalTranscript = true
        transcribeGuard?.cancel()
        transcribeGuard = Task { @MainActor in
            try? await Task.sleep(nanoseconds: 10_000_000_000)
            if !Task.isCancelled { endTranscribing() }
        }
    }

    /// The final transcript arrived, failed, or never came.
    private func endTranscribing() {
        transcribeGuard?.cancel()
        transcribeGuard = nil
        awaitingFinalTranscript = false
    }

    private func send() {
        // One decision, from the resolved phase: no second submit while busy.
        guard operatorState.acceptsSubmission else { return }
        let text = composerText
        guard !text.isEmpty else { return }
        isSending = true
        // Cleared before awaiting so a second Return cannot resend the same
        // words. The rule lives in VoiceOperatorComposer so it is testable.
        let cleared = VoiceOperatorComposer.afterSend()
        draftTranscript = cleared.draftTranscript
        typedCommand = cleared.typedCommand
        let turnSource = voice.lastComposerWasSpeech ? "voice" : "native"
        voice.lastComposerWasSpeech = false
        Task {
            defer { isSending = false }
            if await chat.send(text, source: turnSource) != nil {
                await speakLast()
            }
        }
    }

    /// Speak the last assistant message, if speech is on.
    ///
    /// `VoiceService.speak` already honours the preference, so this cannot make
    /// noise the person turned off. It is separate from `send` because the
    /// approval path produces a new message too.
    private func speakLast() async {
        guard let last = chat.conversation.messages.last,
              last.role == .assistant, !last.text.isEmpty else { return }
        voice.speak(last.text)
    }
}