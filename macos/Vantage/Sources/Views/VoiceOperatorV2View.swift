import SwiftUI
import AVFoundation
import AppKit

/// User-defined voice shortcut: click the chip or speak its trigger phrase aloud
/// to expand and run the full command automatically.
struct CustomVoiceShortcut: Identifiable, Codable, Equatable {
    var id: UUID = UUID()
    var title: String
    var triggerPhrase: String
    var command: String
    var colorKey: String

    var tint: Color {
        switch colorKey {
        case "azure": return V.azure
        case "violet": return V.violet
        case "emerald": return V.emerald
        case "rose": return V.rose
        case "amber": return V.amber
        default: return V.jade
        }
    }
}

private enum CustomVoiceShortcutStore {
    static let storageKey = "VantageCustomVoiceShortcuts"

    static func load() -> [CustomVoiceShortcut] {
        guard let data = UserDefaults.standard.data(forKey: storageKey),
              let decoded = try? JSONDecoder().decode([CustomVoiceShortcut].self, from: data) else {
            return []
        }
        return decoded
    }

    static func save(_ items: [CustomVoiceShortcut]) {
        if let data = try? JSONEncoder().encode(items) {
            UserDefaults.standard.set(data, forKey: storageKey)
        }
    }
}

/// Voice Operator V2 — the live hands-free voice command studio.
///
/// Every command flows through `ConversationService.send` -> `/command` ->
/// planner, permission gate, and mission runner. Speech-in comes from native
/// macOS Speech Recognition (`VoiceService`), passive summoning comes from
/// `WakeWordService` ("Hey Vantage"), and speech-out uses `AVSpeechSynthesizer`
/// with user-selectable macOS Enhanced/Premium voices.
struct VoiceOperatorV2View: View {

    @ObservedObject private var voice = VoiceService.shared
    @ObservedObject private var wake = WakeWordService.shared
    @StateObject private var chat = ConversationService()
    @ObservedObject private var backend = BackendManager.shared

    private let previewMessages: [ChatMessage]?
    private let previewApproval: PendingDesktopApproval?

    init(previewMessages: [ChatMessage]? = nil,
         previewApproval: PendingDesktopApproval? = nil) {
        self.previewMessages = previewMessages
        self.previewApproval = previewApproval
    }

    @State private var draftTranscript = ""
    @State private var typedCommand = ""
    @AppStorage(VoiceOperatorV2View.handsFreeKey)
    private var handsFreeOperator = true
    @AppStorage(VoiceOperatorV2View.liveLoopKey)
    private var continuousConversation = false
    @AppStorage(VoiceOperatorV2View.fullDuplexKey)
    private var fullDuplexStream = true

    static let handsFreeKey = "VantageHandsFreeOperator"
    static let liveLoopKey = "VantageLiveConversationLoop"
    static let fullDuplexKey = "VantageFullDuplexStream"

    @State private var isSending = false
    @State private var activeDuplexTask: Task<Void, Never>?
    @State private var awaitingFinalTranscript = false
    @State private var handsFreeSubmitted = false
    @State private var transcribeGuard: Task<Void, Never>?
    @State private var silenceWatcher: Task<Void, Never>?
    @State private var loopReopenTask: Task<Void, Never>?
    @State private var isViewActive = false
    @State private var userEndedLoopThisTurn = false
    @State private var previousTranscriptHandler: ((String) -> Void)?
    @State private var previousFinishedSpeakingHandler: (() -> Void)?
    @State private var showVoiceSettings = false
    @State private var showAddShortcut = false
    @State private var customShortcuts: [CustomVoiceShortcut] = CustomVoiceShortcutStore.load()
    @State private var newShortcutTitle = ""
    @State private var newShortcutTrigger = ""
    @State private var newShortcutCommand = ""
    @State private var newShortcutColor = "violet"
    @State private var copiedMessageID: UUID?
    @FocusState private var transcriptFocused: Bool

    private static let stopLoopPhrases: Set<String> = [
        "stop", "stop listening", "goodbye", "bye", "bye vantage",
        "thank you", "thanks", "thanks vantage", "that's all",
        "thats all", "end conversation", "done", "cancel",
    ]

    private var displayedMessages: [ChatMessage] {
        previewMessages ?? chat.conversation.messages
    }

    private var displayedApproval: PendingDesktopApproval? {
        previewApproval ?? chat.pendingDesktopApproval
    }

    private var composerText: String {
        VoiceOperatorComposer.text(draftTranscript: draftTranscript,
                                   typedCommand: typedCommand)
    }

    private var operatorState: VoiceOperatorState {
        VoiceOperatorState.resolve(VoiceOperatorState.Facts(
            isRecording: voice.isRecording,
            isTranscribing: awaitingFinalTranscript,
            isSending: isSending,
            isThinking: chat.isThinking,
            isResumingApprovedPlan: chat.isExecutingApproval,
            hasPendingApproval: displayedApproval != nil || chat.pendingConfirmation != nil,
            hasText: !composerText.isEmpty,
            hasError: !(chat.lastError ?? "").isEmpty,
            missionVerdict: chat.lastMissionVerdict,
            missionState: chat.lastMissionState,
            missionID: chat.lastMissionID))
    }

    private var missionOutcomeLine: String? {
        switch operatorState {
        case .verified: return "Verified — the result was read back, not assumed."
        case .unknown: return "Ran, but the outcome was not independently verified."
        case .cancelled: return "Cancelled before it finished."
        default: return nil
        }
    }

    private var canSend: Bool {
        let busy = operatorState.isBusy
        return VoiceOperatorComposer.canSend(draftTranscript: draftTranscript,
                                             typedCommand: typedCommand,
                                             isSending: busy,
                                             isThinking: busy)
    }

    /// 0 = Ready, 1 = Listening, 2 = Transcribing, 3 = Planning/Executing, 4 = Speaking/Verified
    private var activePipelineStage: Int {
        if voice.isRecording { return 1 }
        if awaitingFinalTranscript { return 2 }
        if isSending || chat.isThinking || chat.isExecutingApproval { return 3 }
        if voice.isSpeaking || operatorState == .verified { return 4 }
        return 0
    }

    var body: some View {
        VStack(spacing: 0) {
            header
            Rectangle().fill(V.divider).frame(height: 1)
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        voicePipelineBar

                        if displayedMessages.isEmpty {
                            emptyState
                        } else {
                            compactLiveStage
                            ForEach(displayedMessages) { message in
                                messageRow(message)
                                    .id(message.id)
                            }
                        }
                        if let approval = displayedApproval {
                            approvalCard(approval)
                        }
                        if let confirmation = chat.pendingConfirmation {
                            commandConfirmationCard(confirmation)
                        }
                        if let voiceErr = voice.errorMessage, !voiceErr.isEmpty {
                            voiceErrorRow(voiceErr)
                        }
                        if let error = chat.lastError, !error.isEmpty {
                            errorRow(error)
                        }
                        Color.clear.frame(height: 1).id("voice-bottom-anchor")
                    }
                    .frame(maxWidth: 780, alignment: .leading)
                    .padding(22)
                    .frame(maxWidth: .infinity)
                }
                .onChange(of: displayedMessages.count) { _ in
                    V.animate {
                        proxy.scrollTo("voice-bottom-anchor", anchor: .bottom)
                    }
                }
            }
            Rectangle().fill(V.divider).frame(height: 1)
            composer
        }
        .background(Color.clear)
        .navigationTitle("Voice Operator")
        .onAppear {
            isViewActive = true
            previousTranscriptHandler = voice.onFinalTranscript
            previousFinishedSpeakingHandler = voice.onFinishedSpeaking

            voice.onFinalTranscript = { text in
                silenceWatcher?.cancel()
                silenceWatcher = nil
                let cleaned = text.trimmingCharacters(in: .whitespacesAndNewlines)
                if !cleaned.isEmpty {
                    draftTranscript = cleaned
                    voice.lastComposerWasSpeech = true
                }
                endTranscribing()

                // If the user spoke a stop phrase during continuous conversation, end the loop gracefully.
                if continuousConversation && isStopLoopPhrase(cleaned) {
                    userEndedLoopThisTurn = true
                    continuousConversation = false
                    draftTranscript = ""
                    return
                }

                if (handsFreeOperator || continuousConversation), !handsFreeSubmitted, !cleaned.isEmpty {
                    handsFreeSubmitted = true
                    send()
                } else if !cleaned.isEmpty {
                    transcriptFocused = true
                }
            }

            voice.onFinishedSpeaking = {
                scheduleLiveLoopReopenIfNeeded()
            }

            if UserDefaults.standard.object(forKey: VoiceService.speakRepliesKey) == nil {
                voice.speakReplies = true
            }
            Task { await chat.refreshCapability() }
            voice.refreshPermissionState()
        }
        .onChange(of: voice.liveTranscript) { live in
            if voice.isRecording, !isSending, !live.isEmpty {
                draftTranscript = live
            }
        }
        .onChange(of: voice.errorMessage) { message in
            if message != nil, !voice.isRecording { endTranscribing() }
        }
        .onDisappear {
            isViewActive = false
            loopReopenTask?.cancel()
            loopReopenTask = nil
            if voice.isRecording {
                voice.stopRecording()
            }
            silenceWatcher?.cancel()
            silenceWatcher = nil
            transcribeGuard?.cancel()
            transcribeGuard = nil
            awaitingFinalTranscript = false
            voice.onFinalTranscript = previousTranscriptHandler
            voice.onFinishedSpeaking = previousFinishedSpeakingHandler
        }
        .sheet(isPresented: $showAddShortcut) {
            addShortcutSheet
        }
    }

    // MARK: - Header

    private var header: some View {
        HStack(spacing: 10) {
            ZStack {
                if voice.isRecording && V.motionAllowed {
                    Circle()
                        .stroke(V.danger.opacity(0.45), lineWidth: 2)
                        .frame(width: 42, height: 42)
                        .scaleEffect(1.0 + CGFloat(voice.audioLevel) * 0.30)
                        .animation(.easeOut(duration: 0.12), value: voice.audioLevel)
                }
                VIconBadge(
                    symbol: voice.isRecording ? "waveform" : "waveform.circle.fill",
                    color: voice.isRecording ? V.danger : (continuousConversation ? V.jade : V.violet),
                    size: 38,
                    iconSize: 18
                )
            }
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 7) {
                    Text("Voice Operator")
                        .font(.system(size: 19, weight: .bold, design: .rounded))
                        .foregroundStyle(V.text)
                    if voice.isRecording {
                        statusPill("LIVE", color: V.danger)
                    } else if voice.isSpeaking {
                        statusPill("SPEAKING", color: V.accent)
                    } else if continuousConversation {
                        statusPill("LIVE LOOP", color: V.jade)
                    } else if wake.isEnabled {
                        statusPill("HEY VANTAGE", color: V.violet)
                    }
                }
                Text(subtitle)
                    .font(V.Font.caption)
                    .foregroundStyle(V.textSecondary)
                if let outcome = missionOutcomeLine {
                    HStack(spacing: 8) {
                        Text(outcome)
                            .font(V.Font.caption.weight(.semibold))
                            .foregroundStyle(operatorState == .verified ? V.success : V.warning)
                            .accessibilityLabel("Mission outcome: \(outcome)")
                        if let missionID = chat.lastMissionID {
                            Button("Open mission") {
                                AppNavigation.shared.openMission(missionID)
                            }
                            .buttonStyle(.plain)
                            .font(V.Font.caption.weight(.semibold))
                            .foregroundStyle(V.accent)
                        }
                    }
                }
            }
            Spacer()

            // Live Back-and-Forth Conversation toggle
            Button {
                toggleContinuousConversation()
            } label: {
                HStack(spacing: 5) {
                    Image(systemName: continuousConversation ? "infinity.circle.fill" : "infinity.circle")
                        .font(.system(size: 11.5, weight: .semibold))
                    Text(continuousConversation ? "Live Loop: On" : "Live Loop")
                        .font(.system(size: 11.5, weight: .semibold))
                }
                .foregroundStyle(continuousConversation ? V.jade : V.textSecondary)
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .background(continuousConversation ? V.jade.opacity(0.14) : V.surfaceAlt, in: Capsule())
                .overlay(Capsule().strokeBorder(continuousConversation ? V.jade.opacity(0.45) : V.border, lineWidth: 1))
            }
            .buttonStyle(.plain)
            .help("Continuous back-and-forth voice mode: automatically re-opens the mic after Vantage finishes speaking. Say \"stop\" or \"goodbye\" to end.")

            // Wake-word quick switch right in Voice Operator
            Button {
                wake.toggle()
            } label: {
                HStack(spacing: 5) {
                    Image(systemName: wake.isEnabled ? "ear.fill" : "ear")
                        .font(.system(size: 11, weight: .semibold))
                    Text(wake.isEnabled ? "Wake On" : "Wake Off")
                        .font(.system(size: 11.5, weight: .semibold))
                }
                .foregroundStyle(wake.isEnabled ? V.violet : V.textSecondary)
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .background(wake.isEnabled ? V.violetSoft : V.surfaceAlt, in: Capsule())
                .overlay(Capsule().strokeBorder(wake.isEnabled ? V.violet.opacity(0.4) : V.border, lineWidth: 1))
            }
            .buttonStyle(.plain)
            .help("Listen passively for \"Hey Vantage\" anywhere on your Mac")

            // Voice settings popover (voice picker, speed, preview)
            Button {
                showVoiceSettings.toggle()
            } label: {
                HStack(spacing: 5) {
                    Image(systemName: "slider.horizontal.3")
                        .font(.system(size: 11.5, weight: .semibold))
                    Text("Voice")
                        .font(.system(size: 11.5, weight: .semibold))
                }
                .foregroundStyle(V.textSecondary)
                .padding(.horizontal, 10)
                .padding(.vertical, 6)
                .background(V.surfaceAlt, in: Capsule())
                .overlay(Capsule().strokeBorder(V.border, lineWidth: 1))
            }
            .buttonStyle(.plain)
            .popover(isPresented: $showVoiceSettings, arrowEdge: .bottom) {
                voiceSettingsPopover
            }

            if !displayedMessages.isEmpty {
                Button("New Session") {
                    loopReopenTask?.cancel()
                    chat.startNewConversation()
                    draftTranscript = ""
                }
                .buttonStyle(VSecondaryButtonStyle())
                .help("Clear this voice session and start fresh.")
            }
        }
        .padding(.horizontal, 22)
        .padding(.vertical, 14)
        .background(V.surface.opacity(0.92))
    }

    private func statusPill(_ label: String, color: Color) -> some View {
        HStack(spacing: 4) {
            Circle().fill(color).frame(width: 6, height: 6)
            Text(label)
                .font(.system(size: 9.5, weight: .bold))
                .tracking(0.5)
                .foregroundStyle(color)
        }
        .padding(.horizontal, 7)
        .padding(.vertical, 2.5)
        .background(color.opacity(0.12), in: Capsule())
    }

    private var voiceSettingsPopover: some View {
        let voices = VoiceService.availableEnglishVoices()
        return VStack(alignment: .leading, spacing: 12) {
            HStack {
                Label("Voice Settings", systemImage: "waveform.and.mic")
                    .font(.system(size: 13.5, weight: .bold, design: .rounded))
                    .foregroundStyle(V.text)
                Spacer()
                Button("Test Voice") {
                    voice.previewVoice()
                }
                .buttonStyle(VSecondaryButtonStyle())
            }

            Toggle("Read replies aloud", isOn: $voice.speakReplies)
                .toggleStyle(.switch)
                .font(V.Font.caption)

            Toggle("Echo cancellation (VoiceProcessingIO)", isOn: $voice.echoCancellationEnabled)
                .toggleStyle(.switch)
                .font(V.Font.caption)

            Toggle("Hands-free auto-send (stops on silence)", isOn: $handsFreeOperator)
                .toggleStyle(.switch)
                .font(V.Font.caption)

            Toggle("Full-duplex streaming (sentence-by-sentence TTS)", isOn: $fullDuplexStream)
                .toggleStyle(.switch)
                .font(V.Font.caption)

            Toggle("Live Loop (auto-reopen mic after reply)", isOn: Binding(
                get: { continuousConversation },
                set: { enable in
                    if enable != continuousConversation {
                        toggleContinuousConversation()
                    }
                }
            ))
            .toggleStyle(.switch)
            .font(V.Font.caption)

            VStack(alignment: .leading, spacing: 4) {
                Text("Speaker Voice")
                    .font(V.Font.caption.weight(.semibold))
                    .foregroundStyle(V.textSecondary)
                Picker("Voice", selection: $voice.selectedVoiceIdentifier) {
                    Text("Automatic (Best English)").tag("")
                    ForEach(voices.prefix(18), id: \.identifier) { v in
                        let quality = v.quality == .enhanced ? " · Enhanced" : (v.quality == .premium ? " · Premium" : "")
                        Text("\(v.name) (\(v.language))\(quality)").tag(v.identifier)
                    }
                }
                .labelsHidden()
                .frame(maxWidth: .infinity)
            }

            VStack(alignment: .leading, spacing: 4) {
                HStack {
                    Text("Speaking Pace")
                        .font(V.Font.caption.weight(.semibold))
                        .foregroundStyle(V.textSecondary)
                    Spacer()
                    Text("\(Int((voice.speechRate / AVSpeechUtteranceDefaultSpeechRate) * 100))%")
                        .font(.system(size: 11, weight: .semibold, design: .monospaced))
                        .foregroundStyle(V.accent)
                }
                Slider(value: $voice.speechRate, in: 0.38...0.62, step: 0.02)
                    .tint(V.accent)
            }
        }
        .padding(16)
        .frame(width: 310)
    }

    private var addShortcutSheet: some View {
        let colorChoices: [(key: String, color: Color)] = [
            ("violet", V.violet), ("azure", V.azure), ("emerald", V.emerald),
            ("rose", V.rose), ("amber", V.amber), ("jade", V.jade),
        ]
        return VStack(alignment: .leading, spacing: 14) {
            HStack {
                VIconBadge(symbol: "mic.badge.plus", color: V.violet, size: 32, iconSize: 14)
                VStack(alignment: .leading, spacing: 2) {
                    Text("New Voice Shortcut")
                        .font(.system(size: 16, weight: .bold, design: .rounded))
                        .foregroundStyle(V.text)
                    Text("Click the chip or say the trigger phrase aloud to run the full command.")
                        .font(V.Font.caption)
                        .foregroundStyle(V.textSecondary)
                }
                Spacer()
            }

            VStack(alignment: .leading, spacing: 5) {
                Text("Shortcut Label")
                    .font(V.Font.caption.weight(.semibold))
                    .foregroundStyle(V.textSecondary)
                TextField("e.g. Morning Standup", text: $newShortcutTitle)
                    .textFieldStyle(.roundedBorder)
            }

            VStack(alignment: .leading, spacing: 5) {
                Text("Spoken Trigger Phrase (optional)")
                    .font(V.Font.caption.weight(.semibold))
                    .foregroundStyle(V.textSecondary)
                TextField("e.g. morning standup", text: $newShortcutTrigger)
                    .textFieldStyle(.roundedBorder)
            }

            VStack(alignment: .leading, spacing: 5) {
                Text("Full Command to Run")
                    .font(V.Font.caption.weight(.semibold))
                    .foregroundStyle(V.textSecondary)
                TextField("e.g. Check my calendar today, unread emails, and overdue tasks", text: $newShortcutCommand)
                    .textFieldStyle(.roundedBorder)
            }

            HStack(spacing: 8) {
                Text("Badge Color")
                    .font(V.Font.caption.weight(.semibold))
                    .foregroundStyle(V.textSecondary)
                ForEach(colorChoices, id: \.key) { choice in
                    Button {
                        newShortcutColor = choice.key
                    } label: {
                        Circle()
                            .fill(choice.color)
                            .frame(width: 20, height: 20)
                            .overlay(
                                Circle()
                                    .strokeBorder(newShortcutColor == choice.key ? V.text : Color.clear, lineWidth: 2)
                            )
                    }
                    .buttonStyle(.plain)
                }
            }

            HStack {
                Spacer()
                Button("Cancel") {
                    showAddShortcut = false
                }
                .buttonStyle(VSecondaryButtonStyle())

                Button("Save Shortcut") {
                    saveNewShortcut()
                }
                .buttonStyle(VPrimaryButtonStyle())
                .disabled(newShortcutTitle.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                          || newShortcutCommand.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
        .padding(20)
        .frame(width: 420)
    }

    private var subtitle: String {
        if !chat.capabilityKnown {
            if let prov = backend.health?.ai_provider, !prov.isEmpty {
                return "Powered by \(prov) · Real-time speech, tool execution, and safety approvals."
            }
            return "Speak or type. Every consequential action still asks for approval."
        }
        if !chat.aiAvailable { return "No AI provider — typed commands and tool actions still run." }
        return chat.providerName.isEmpty
            ? "Speak or type. Every consequential action still asks for approval."
            : "Powered by \(chat.providerName) · Real-time speech, tool execution, and safety approvals."
    }

    // MARK: - Live Voice Pipeline Bar

    private var voicePipelineBar: some View {
        let stages: [(title: String, symbol: String, tint: Color)] = [
            ("Mic Ready", "mic.fill", V.azure),
            ("Listening", "waveform", V.danger),
            ("Transcribing", "text.bubble.fill", V.violet),
            ("AI Planning", "cpu", V.amber),
            ("Answered", "checkmark.seal.fill", V.jade),
        ]
        return HStack(spacing: 6) {
            ForEach(Array(stages.enumerated()), id: \.offset) { idx, stage in
                let isCurrent = idx == activePipelineStage
                let isDone = idx < activePipelineStage
                HStack(spacing: 5) {
                    Image(systemName: stage.symbol)
                        .font(.system(size: 10.5, weight: .semibold))
                        .foregroundStyle(isCurrent ? Color.white : (isDone ? stage.tint : V.textTertiary))
                    Text(stage.title)
                        .font(.system(size: 11, weight: isCurrent ? .bold : .medium))
                        .foregroundStyle(isCurrent ? Color.white : (isDone ? V.text : V.textTertiary))
                        .lineLimit(1)
                }
                .padding(.horizontal, 9)
                .padding(.vertical, 5)
                .background(
                    Capsule().fill(isCurrent ? stage.tint : (isDone ? stage.tint.opacity(0.10) : V.elevated.opacity(0.75)))
                )
                .overlay(
                    Capsule().strokeBorder(isCurrent ? stage.tint : V.border, lineWidth: 1)
                )
                .animation(V.motionAllowed ? V.spring : nil, value: activePipelineStage)

                if idx < stages.count - 1 {
                    Image(systemName: "chevron.right")
                        .font(.system(size: 8.5, weight: .bold))
                        .foregroundStyle(V.textTertiary.opacity(0.55))
                }
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .background(V.elevated.opacity(0.85), in: RoundedRectangle(cornerRadius: V.Radius.card, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: V.Radius.card, style: .continuous)
                .strokeBorder(V.border, lineWidth: 1)
        )
    }

    // MARK: - Compact Live Stage (when conversation is active)

    private var compactLiveStage: some View {
        HStack(spacing: 12) {
            Button {
                Task { await toggleRecording() }
            } label: {
                VantageBotAvatar(
                    size: 40,
                    isListening: voice.isRecording,
                    audioLevel: voice.audioLevel,
                    statusColor: voice.isRecording ? V.danger : (voice.isSpeaking ? V.accent : (continuousConversation ? V.jade : V.violet))
                )
            }
            .buttonStyle(.plain)
            .help(voice.isRecording ? "Stop listening (⌘⇧V)" : "Tap to speak (⌘⇧V)")

            VStack(alignment: .leading, spacing: 2) {
                Text(voice.isRecording
                     ? ((handsFreeOperator || continuousConversation) ? "Listening (auto-sends on silence)…" : "Listening… tap orb or Stop when done")
                     : (voice.isSpeaking
                        ? (continuousConversation ? "Speaking reply · mic will reopen automatically" : "Speaking reply aloud…")
                        : (continuousConversation ? "Live Loop ready · tap orb to start talking" : "Tap the orb or press ⌘⇧V to speak")))
                    .font(.system(size: 12.5, weight: .semibold))
                    .foregroundStyle(voice.isRecording ? V.danger : V.text)
                if voice.isRecording && !voice.liveTranscript.isEmpty {
                    Text(voice.liveTranscript)
                        .font(V.Font.caption)
                        .foregroundStyle(V.textSecondary)
                        .lineLimit(1)
                }
            }
            Spacer()
            LiveVoiceSpectrum(level: voice.isRecording ? voice.audioLevel : (voice.isSpeaking ? 0.35 : 0.04),
                              active: voice.isRecording || voice.isSpeaking,
                              tint: voice.isRecording ? V.danger : (continuousConversation ? V.jade : V.violet))
                .frame(width: 96, height: 22)
        }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .background(
            ZStack {
                V.elevated.opacity(0.92)
                if voice.isRecording { V.dangerSoft.opacity(0.45) } else { V.heroGlow.opacity(0.5) }
            }
            .clipShape(RoundedRectangle(cornerRadius: V.Radius.card, style: .continuous))
        )
        .overlay(
            RoundedRectangle(cornerRadius: V.Radius.card, style: .continuous)
                .strokeBorder(voice.isRecording ? V.danger.opacity(0.45) : (continuousConversation ? V.jade.opacity(0.35) : V.violet.opacity(0.22)), lineWidth: 1)
        )
    }

    // MARK: - Empty state (Full Voice Command Stage)

    private static var quickVoiceActions: [(title: String, symbol: String, command: String, tint: Color)] {
        [
            ("System Status", "cpu", "Check system status and battery", V.azure),
            ("Today's Plan", "calendar.day.timeline.left", "What is my plan for today?", V.violet),
            ("Next Meeting", "calendar", "What is on my calendar today?", V.emerald),
            ("Recent Emails", "envelope.fill", "Check my recent emails", V.rose),
            ("Running Apps", "macwindow", "What apps are running?", V.amber),
            ("Weekly Summary", "chart.bar.fill", "Give me my weekly report", V.jade),
            ("Pending Approvals", "checkmark.shield.fill", "Show my pending approvals", V.warning),
            ("Open Safari", "safari.fill", "Open Safari", V.azure),
            ("Daily Briefing", "sun.max.fill", "Give me my daily briefing", V.accent),
        ]
    }

    private var emptyState: some View {
        VStack(alignment: .leading, spacing: 16) {
            // Interactive Tap-to-Speak Aurora Voice Hero
            VStack(spacing: 14) {
                HStack(spacing: 18) {
                    Button {
                        Task { await toggleRecording() }
                    } label: {
                        ZStack {
                            if voice.isRecording && V.motionAllowed {
                                Circle()
                                    .fill(V.danger.opacity(0.14))
                                    .frame(width: 92, height: 92)
                                    .scaleEffect(1.0 + CGFloat(voice.audioLevel) * 0.25)
                                    .animation(.easeOut(duration: 0.1), value: voice.audioLevel)
                            }
                            VantageBotAvatar(
                                size: 68,
                                isListening: voice.isRecording,
                                audioLevel: voice.audioLevel,
                                statusColor: voice.isRecording ? V.danger : (continuousConversation ? V.jade : (wake.isEnabled ? V.violet : V.jade))
                            )
                        }
                    }
                    .buttonStyle(.plain)
                    .help(voice.isRecording ? "Stop listening (⌘⇧V)" : "Tap orb to start speaking (⌘⇧V)")

                    VStack(alignment: .leading, spacing: 6) {
                        Text(voice.isRecording ? "Listening to You…" : (continuousConversation ? "Live Voice Conversation Ready" : "Ready for Any Voice Command"))
                            .font(.system(size: 19, weight: .bold, design: .rounded))
                            .foregroundStyle(V.text)
                        Text(voice.isRecording
                             ? ((handsFreeOperator || continuousConversation)
                                ? "Speak naturally — Vantage will auto-send when you pause."
                                : "Speak naturally, then tap the orb or press Stop (⌘⇧V).")
                             : (continuousConversation
                                ? "Live Loop is active: talk back-and-forth hands-free. Say \"stop\" or \"goodbye\" anytime to end."
                                : "Tap the orb, press ⌘⇧V, or start Live Loop for continuous hands-free conversation."))
                            .font(V.Font.body)
                            .foregroundStyle(V.textSecondary)
                            .lineSpacing(2)

                        HStack(spacing: 10) {
                            Button {
                                Task { await toggleRecording() }
                            } label: {
                                Label(voice.isRecording ? "Stop Listening" : "Start Speaking",
                                      systemImage: voice.isRecording ? "stop.fill" : "mic.fill")
                            }
                            .buttonStyle(VGlowActionButtonStyle())

                            Button {
                                if !continuousConversation {
                                    toggleContinuousConversation()
                                }
                                if !voice.isRecording {
                                    Task { await toggleRecording() }
                                }
                            } label: {
                                Label(continuousConversation ? "Live Loop Active" : "Start Live Loop",
                                      systemImage: "infinity.circle.fill")
                            }
                            .buttonStyle(VSecondaryButtonStyle())
                        }
                        .padding(.top, 2)
                    }
                    Spacer(minLength: 0)
                }

                // Live 15-bar symmetric voice spectrum
                LiveVoiceSpectrum(
                    level: voice.isRecording ? voice.audioLevel : (voice.isSpeaking ? 0.35 : 0.05),
                    active: voice.isRecording || voice.isSpeaking,
                    tint: voice.isRecording ? V.danger : (continuousConversation ? V.jade : V.violet)
                )
                .frame(height: 26)
                .frame(maxWidth: .infinity)
            }
            .padding(V.Space.xl)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                ZStack {
                    V.elevated.opacity(0.95)
                    V.heroGlow
                }
                .clipShape(RoundedRectangle(cornerRadius: V.Radius.card, style: .continuous))
            )
            .overlay(
                RoundedRectangle(cornerRadius: V.Radius.card, style: .continuous)
                    .strokeBorder(voice.isRecording ? V.danger.opacity(0.45) : (continuousConversation ? V.jade.opacity(0.38) : V.violet.opacity(0.28)), lineWidth: 1.2)
            )
            .shadow(color: V.Shadow.card, radius: 10, x: 0, y: 4)

            // Custom Voice Shortcuts section
            VStack(alignment: .leading, spacing: 8) {
                HStack {
                    Text("MY VOICE SHORTCUTS")
                        .font(.system(size: 10, weight: .bold))
                        .tracking(0.8)
                        .foregroundStyle(V.textTertiary)
                    Spacer()
                    Button {
                        showAddShortcut = true
                    } label: {
                        Label("Add Shortcut", systemImage: "plus.circle.fill")
                            .font(.system(size: 11.5, weight: .semibold))
                            .foregroundStyle(V.violet)
                    }
                    .buttonStyle(.plain)
                }

                if customShortcuts.isEmpty {
                    HStack(spacing: 10) {
                        Image(systemName: "sparkles")
                            .foregroundStyle(V.violet)
                        Text("Create custom voice shortcuts — say a short trigger phrase aloud or tap to run multi-step commands.")
                            .font(V.Font.caption)
                            .foregroundStyle(V.textSecondary)
                        Spacer()
                        Button("Create First Shortcut") {
                            showAddShortcut = true
                        }
                        .buttonStyle(VSecondaryButtonStyle())
                    }
                    .padding(12)
                    .background(V.elevated.opacity(0.82), in: RoundedRectangle(cornerRadius: V.Radius.button, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: V.Radius.button, style: .continuous)
                            .strokeBorder(V.border, lineWidth: 1)
                    )
                } else {
                    LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 10), count: 3), spacing: 10) {
                        ForEach(customShortcuts) { shortcut in
                            CustomShortcutChip(
                                shortcut: shortcut,
                                disabled: operatorState.isBusy,
                                onRun: { runQuickCommand(shortcut.command) },
                                onDelete: { deleteShortcut(shortcut) }
                            )
                        }
                    }
                }
            }

            // Quick voice command grid (3x3)
            VStack(alignment: .leading, spacing: 8) {
                Text("QUICK VOICE COMMANDS")
                    .font(.system(size: 10, weight: .bold))
                    .tracking(0.8)
                    .foregroundStyle(V.textTertiary)
                LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 10), count: 3), spacing: 10) {
                    ForEach(Self.quickVoiceActions, id: \.title) { item in
                        QuickVoiceChip(
                            title: item.title,
                            symbol: item.symbol,
                            tint: item.tint,
                            disabled: operatorState.isBusy
                        ) {
                            runQuickCommand(item.command)
                        }
                    }
                }
            }

            if let line = permissionLine {
                HStack(spacing: 8) {
                    Image(systemName: "mic.slash.fill")
                        .foregroundStyle(V.warning)
                    Text(line)
                        .font(.system(size: 12))
                        .foregroundStyle(V.textSecondary)
                    Spacer(minLength: 8)
                    if voice.microphoneStatus == .denied || voice.speechStatus == .denied {
                        Button("Open Privacy Settings") {
                            openPrivacySettings()
                        }
                        .buttonStyle(VSecondaryButtonStyle())
                    }
                }
                .padding(10)
                .background(V.warningSoft, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
            }
        }
        .padding(.vertical, 6)
    }

    private var permissionLine: String? {
        switch (voice.microphoneStatus, voice.speechStatus) {
        case (.authorized, .authorized):
            return nil
        case (.notDetermined, _), (_, .notDetermined):
            return "Pressing Speak will ask macOS for Microphone and Speech Recognition access. Typing works without either."
        case (.restricted, _), (_, .restricted):
            return "Microphone or Speech Recognition is restricted by a device policy on this Mac. Typing still works."
        case (.denied, _):
            return "Microphone access is off for Vantage. Turn it on in System Settings → Privacy & Security → Microphone."
        case (_, .denied):
            return "Speech Recognition is off for Vantage. Turn it on in System Settings → Privacy & Security → Speech Recognition."
        default:
            return "Microphone access could not be read. Typing still works."
        }
    }

    // MARK: - Messages

    private func messageRow(_ message: ChatMessage) -> some View {
        let isUser = message.role == .user
        let tint = isUser ? V.azure : V.accent
        return HStack(alignment: .top, spacing: 10) {
            VIconBadge(
                symbol: isUser ? "person.fill" : "sparkle",
                color: tint,
                size: 28,
                iconSize: 12
            )
            VStack(alignment: .leading, spacing: 5) {
                HStack {
                    Text(isUser ? "You" : "Vantage")
                        .font(V.Font.caption.weight(.semibold))
                        .foregroundStyle(tint)
                    Spacer()
                    if !isUser && !message.text.isEmpty {
                        HStack(spacing: 8) {
                            Button {
                                if !voice.speakReplies { voice.speakReplies = true }
                                voice.speak(VoiceService.spokenSummary(from: message.text))
                            } label: {
                                Label("Read aloud", systemImage: "speaker.wave.2")
                                    .font(.system(size: 10.5, weight: .medium))
                                    .foregroundStyle(V.textTertiary)
                            }
                            .buttonStyle(.plain)
                            .help("Read this reply aloud")

                            Button {
                                NSPasteboard.general.clearContents()
                                NSPasteboard.general.setString(message.text, forType: .string)
                                copiedMessageID = message.id
                                Task {
                                    try? await Task.sleep(nanoseconds: 1_400_000_000)
                                    if copiedMessageID == message.id { copiedMessageID = nil }
                                }
                            } label: {
                                Label(copiedMessageID == message.id ? "Copied" : "Copy",
                                      systemImage: copiedMessageID == message.id ? "checkmark" : "doc.on.doc")
                                    .font(.system(size: 10.5, weight: .medium))
                                    .foregroundStyle(copiedMessageID == message.id ? V.success : V.textTertiary)
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
                Text(message.text)
                    .font(V.Font.message)
                    .foregroundStyle(V.text)
                    .lineSpacing(3)
                    .textSelection(.enabled)
            }
            Spacer(minLength: 0)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(13)
        .background(isUser ? V.surfaceAlt.opacity(0.92) : V.elevated.opacity(0.95),
                    in: RoundedRectangle(cornerRadius: V.Radius.card, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: V.Radius.card, style: .continuous)
                .strokeBorder(isUser ? V.border : tint.opacity(0.24), lineWidth: 1)
        )
        .transition(.asymmetric(insertion: .move(edge: .bottom).combined(with: .opacity), removal: .opacity))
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

    private func voiceErrorRow(_ error: String) -> some View {
        HStack(alignment: .center, spacing: 8) {
            Image(systemName: "mic.slash.fill")
                .foregroundStyle(V.warning)
            Text(error)
                .font(.system(size: 12))
                .foregroundStyle(V.text)
                .textSelection(.enabled)
            Spacer(minLength: 8)
            if voice.microphoneStatus == .denied || voice.speechStatus == .denied {
                Button("Open Privacy Settings") { openPrivacySettings() }
                    .buttonStyle(VSecondaryButtonStyle())
            }
            Button("Dismiss") { voice.errorMessage = nil }
                .buttonStyle(VQuietButtonStyle())
        }
        .padding(12)
        .background(V.warningSoft)
        .clipShape(RoundedRectangle(cornerRadius: 8, style: .continuous))
    }

    private func commandConfirmationCard(_ confirmation: PendingCommandConfirmation) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 6) {
                Image(systemName: "checkmark.shield.fill")
                    .foregroundStyle(V.accent)
                Text("Approval required")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(V.text)
                Spacer()
                Text("Or say \"yes\" / \"no\"")
                    .font(.system(size: 11))
                    .foregroundStyle(V.textTertiary)
            }
            Text(confirmation.prompt)
                .font(.system(size: 12))
                .foregroundStyle(V.textSecondary)
                .textSelection(.enabled)
            HStack(spacing: 8) {
                Button("Approve and run") {
                    Task {
                        await chat.resolvePendingConfirmation(approve: true)
                        await speakLast()
                    }
                }
                .buttonStyle(VPrimaryButtonStyle())
                .disabled(operatorState.isBusy)

                Button("Deny") {
                    Task {
                        await chat.resolvePendingConfirmation(approve: false)
                        await speakLast()
                    }
                }
                .buttonStyle(VSecondaryButtonStyle())
                .disabled(operatorState.isBusy)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(V.elevated)
        .overlay(
            RoundedRectangle(cornerRadius: 10, style: .continuous)
                .stroke(V.accent.opacity(0.45), lineWidth: 1.5)
        )
        .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
    }

    // MARK: - Approval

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

                Button("Cancel plan") {
                    Task { await chat.cancelPendingDesktop() }
                }
                .buttonStyle(.bordered)
                .help("Abandon the whole plan. Nothing else will run.")
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(V.elevated)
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

            TextEditor(text: draftTranscript.isEmpty ? $typedCommand : $draftTranscript)
                .focused($transcriptFocused)
                .font(.system(size: 13))
                .frame(minHeight: 54, maxHeight: 110)
                .padding(6)
                .background(V.surface)
                .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: 10, style: .continuous)
                        .stroke(voice.isRecording ? V.danger.opacity(0.5) : V.divider, lineWidth: 1)
                )
                .overlay(alignment: .topLeading) {
                    if composerText.isEmpty {
                        Text(voice.isRecording ? "Listening… speak naturally" : "Say or type a command (⌘↵ to send)")
                            .font(.system(size: 13))
                            .foregroundStyle(V.textSecondary)
                            .padding(.horizontal, 11)
                            .padding(.vertical, 10)
                            .allowsHitTesting(false)
                    }
                }

            HStack(spacing: 10) {
                micButton
                handsFreeToggle
                speakToggle
                if voice.isSpeaking || activeDuplexTask != nil {
                    Button {
                        bargeInInterrupt()
                    } label: {
                        Label(activeDuplexTask != nil ? "Barge-in / Stop" : "Stop speaking", systemImage: "speaker.slash.fill")
                            .font(.system(size: 12, weight: .medium))
                    }
                    .buttonStyle(.plain)
                    .foregroundStyle(V.danger)
                }
                if let metrics = chat.lastDuplexMetrics,
                   let ttft = metrics.time_to_first_token_ms {
                    let sent = metrics.time_to_first_sentence_ms.map { " · 1st sent \($0)ms" } ?? ""
                    Text("Duplex TTFT \(ttft)ms\(sent)")
                        .font(.system(size: 10.5, design: .monospaced))
                        .foregroundStyle(V.textTertiary)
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
        .background(V.surface.opacity(0.92))
    }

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
        HStack(spacing: 10) {
            LiveVoiceSpectrum(level: voice.audioLevel, active: true, tint: V.danger)
                .frame(width: 64, height: 18)
            Text((handsFreeOperator || continuousConversation)
                 ? "Hands-free listening… pause for ~1.25s to auto-send, or click Stop (⌘⇧V)."
                 : "Listening… speak naturally, then click Stop (⌘⇧V).")
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(V.text)
            Spacer()
            Button("Stop") {
                loopReopenTask?.cancel()
                stopListening()
            }
            .buttonStyle(VDestructiveButtonStyle())
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 7)
        .background(V.dangerSoft, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .strokeBorder(V.danger.opacity(0.35), lineWidth: 1)
        )
        .accessibilityLabel("Recording")
    }

    private var micButton: some View {
        Button {
            Task { await toggleRecording() }
        } label: {
            HStack(spacing: 6) {
                Image(systemName: voice.isRecording ? "stop.circle.fill" : "mic.fill")
                    .font(.system(size: 12.5, weight: .semibold))
                Text(voice.isRecording ? "Stop listening" : "Speak")
                    .font(.system(size: 12, weight: .semibold))
            }
            .foregroundStyle(voice.isRecording ? Color.white : V.accent)
            .padding(.horizontal, 12)
            .padding(.vertical, 6)
            .background(
                Capsule().fill(voice.isRecording ? V.danger : V.accentSoft)
            )
            .overlay(
                Capsule().strokeBorder(voice.isRecording ? V.danger : V.accent.opacity(0.45), lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
        .keyboardShortcut("v", modifiers: [.command, .shift])
        .disabled(operatorState.isBusy && !voice.isRecording)
        .help(voice.isRecording ? "Stop listening (⌘⇧V)" : "Start listening (⌘⇧V)")
    }

    private func runQuickCommand(_ command: String) {
        guard operatorState.acceptsSubmission else { return }
        typedCommand = command
        draftTranscript = ""
        voice.lastComposerWasSpeech = false
        send()
    }

    private func openPrivacySettings() {
        let target = voice.microphoneStatus == .denied
            ? "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone"
            : "x-apple.systempreferences:com.apple.preference.security?Privacy_SpeechRecognition"
        if let url = URL(string: target) {
            NSWorkspace.shared.open(url)
        }
    }

    private var handsFreeToggle: some View {
        Toggle(isOn: $handsFreeOperator) {
            Text("Hands-free")
                .font(.system(size: 12))
        }
        .toggleStyle(.switch)
        .controlSize(.mini)
        .foregroundStyle(V.textSecondary)
        .help(handsFreeOperator
              ? "Auto-stops after silence and sends your command automatically."
              : "Off: transcript waits in the field for you to review and send.")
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
              ? "Vantage reads replies aloud. Click to mute."
              : "Vantage stays silent. Click to hear replies aloud.")
    }

    // MARK: - Custom Shortcuts & Continuous Conversation Helpers

    private func toggleContinuousConversation() {
        continuousConversation.toggle()
        userEndedLoopThisTurn = false
        if continuousConversation {
            handsFreeOperator = true
            voice.speakReplies = true
        } else {
            loopReopenTask?.cancel()
            loopReopenTask = nil
        }
    }

    private func isStopLoopPhrase(_ text: String) -> Bool {
        let normalized = text
            .lowercased()
            .trimmingCharacters(in: CharacterSet.whitespacesAndNewlines.union(.punctuationCharacters))
        return Self.stopLoopPhrases.contains(normalized)
    }

    /// Expands a spoken or typed shortcut trigger into its full saved command.
    private func expandCustomShortcut(for rawText: String) -> String {
        let normalized = rawText
            .lowercased()
            .trimmingCharacters(in: CharacterSet.whitespacesAndNewlines.union(.punctuationCharacters))
        for shortcut in customShortcuts {
            let trigger = (shortcut.triggerPhrase.isEmpty ? shortcut.title : shortcut.triggerPhrase)
                .lowercased()
                .trimmingCharacters(in: CharacterSet.whitespacesAndNewlines.union(.punctuationCharacters))
            guard !trigger.isEmpty else { continue }
            if normalized == trigger || normalized == "run \(trigger)" || normalized == "hey vantage \(trigger)" {
                return shortcut.command
            }
        }
        return rawText
    }

    private func saveNewShortcut() {
        let title = newShortcutTitle.trimmingCharacters(in: .whitespacesAndNewlines)
        let command = newShortcutCommand.trimmingCharacters(in: .whitespacesAndNewlines)
        let trigger = newShortcutTrigger.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !title.isEmpty, !command.isEmpty else { return }
        let item = CustomVoiceShortcut(
            title: title,
            triggerPhrase: trigger.isEmpty ? title : trigger,
            command: command,
            colorKey: newShortcutColor
        )
        customShortcuts.append(item)
        CustomVoiceShortcutStore.save(customShortcuts)
        newShortcutTitle = ""
        newShortcutTrigger = ""
        newShortcutCommand = ""
        showAddShortcut = false
    }

    private func deleteShortcut(_ shortcut: CustomVoiceShortcut) {
        customShortcuts.removeAll { $0.id == shortcut.id }
        CustomVoiceShortcutStore.save(customShortcuts)
    }

    private func scheduleLiveLoopReopenIfNeeded() {
        guard isViewActive,
              continuousConversation,
              !userEndedLoopThisTurn,
              !voice.isRecording,
              !operatorState.isBusy,
              displayedApproval == nil,
              chat.pendingConfirmation == nil else { return }

        loopReopenTask?.cancel()
        loopReopenTask = Task { @MainActor in
            try? await Task.sleep(nanoseconds: 550_000_000)
            guard !Task.isCancelled,
                  isViewActive,
                  continuousConversation,
                  !userEndedLoopThisTurn,
                  !voice.isRecording,
                  !voice.isSpeaking,
                  !operatorState.isBusy else { return }
            await startListeningInternal()
        }
    }

    // MARK: - Actions

    private func toggleRecording() async {
        loopReopenTask?.cancel()
        loopReopenTask = nil
        if voice.isRecording {
            stopListening()
            return
        }
        userEndedLoopThisTurn = false
        await startListeningInternal()
    }

    private func bargeInInterrupt() {
        loopReopenTask?.cancel()
        loopReopenTask = nil
        activeDuplexTask?.cancel()
        activeDuplexTask = nil
        voice.stopSpeaking()
        Task { _ = try? await APIClient.shared.voiceInterrupt() }
    }

    private func startListeningInternal() async {
        guard await voice.requestPermissions() else { return }
        if voice.isSpeaking || activeDuplexTask != nil {
            activeDuplexTask?.cancel()
            activeDuplexTask = nil
            Task { _ = try? await APIClient.shared.voiceInterrupt() }
        }
        draftTranscript = ""
        handsFreeSubmitted = false
        voice.bargeInAndListen()
        transcribeGuard?.cancel()
        transcribeGuard = nil
        awaitingFinalTranscript = false
        if handsFreeOperator || continuousConversation {
            armHandsFreeSilenceWatcher()
        }
    }

    /// In hands-free / live loop mode, automatically stop recording after ~1.25s of silence
    /// once speech has been captured, so the user never has to click Stop or Send.
    private func armHandsFreeSilenceWatcher() {
        silenceWatcher?.cancel()
        silenceWatcher = Task { @MainActor in
            var lastSeen = ""
            var quietTicks = 0
            for _ in 0..<60 { // up to 15 seconds max
                try? await Task.sleep(nanoseconds: 250_000_000)
                guard !Task.isCancelled, voice.isRecording, (handsFreeOperator || continuousConversation) else { return }
                let current = voice.liveTranscript.trimmingCharacters(in: .whitespacesAndNewlines)
                if !current.isEmpty {
                    if current == lastSeen {
                        quietTicks += 1
                        if quietTicks >= 5 { // ~1.25s silence after speech
                            stopListening()
                            return
                        }
                    } else {
                        lastSeen = current
                        quietTicks = 0
                    }
                }
            }
            if voice.isRecording && (handsFreeOperator || continuousConversation) {
                stopListening()
            }
        }
    }

    private func stopListening() {
        silenceWatcher?.cancel()
        silenceWatcher = nil
        let capturedSoFar = voice.liveTranscript.trimmingCharacters(in: .whitespacesAndNewlines)
        voice.stopRecording()
        awaitingFinalTranscript = true
        transcribeGuard?.cancel()
        transcribeGuard = Task { @MainActor in
            try? await Task.sleep(nanoseconds: 2_500_000_000)
            if !Task.isCancelled {
                let fallback = draftTranscript.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                    ? capturedSoFar : draftTranscript
                if !fallback.isEmpty {
                    draftTranscript = fallback
                    voice.lastComposerWasSpeech = true
                }
                endTranscribing()
                if (handsFreeOperator || continuousConversation), !handsFreeSubmitted, !fallback.isEmpty {
                    if continuousConversation && isStopLoopPhrase(fallback) {
                        userEndedLoopThisTurn = true
                        continuousConversation = false
                        draftTranscript = ""
                        return
                    }
                    handsFreeSubmitted = true
                    send()
                }
            }
        }
    }

    private func endTranscribing() {
        transcribeGuard?.cancel()
        transcribeGuard = nil
        awaitingFinalTranscript = false
    }

    private func send() {
        guard operatorState.acceptsSubmission else { return }
        let rawText = composerText
        guard !rawText.isEmpty else { return }
        let text = expandCustomShortcut(for: rawText)
        isSending = true
        let cleared = VoiceOperatorComposer.afterSend()
        draftTranscript = cleared.draftTranscript
        typedCommand = cleared.typedCommand
        voice.clearLiveTranscript()
        let turnSource = voice.lastComposerWasSpeech ? "voice" : "native"
        voice.lastComposerWasSpeech = false

        if fullDuplexStream {
            activeDuplexTask?.cancel()
            activeDuplexTask = Task {
                defer {
                    isSending = false
                    activeDuplexTask = nil
                }
                var spokeAnySentence = false
                let msg = await chat.sendVoiceDuplex(text) { sentence in
                    spokeAnySentence = true
                    voice.enqueueSentence(sentence)
                }
                if msg != nil && !spokeAnySentence {
                    await speakLast()
                } else if !voice.speakReplies && continuousConversation {
                    scheduleLiveLoopReopenIfNeeded()
                }
            }
            return
        }

        Task {
            defer { isSending = false }
            if await chat.send(text, source: turnSource) != nil {
                await speakLast()
            }
        }
    }

    private func speakLast() async {
        guard let last = chat.conversation.messages.last,
              (last.role == .assistant || last.role == .tool),
              !last.text.isEmpty else { return }
        if voice.speakReplies {
            voice.speak(VoiceService.spokenSummary(from: last.text))
        } else if continuousConversation {
            scheduleLiveLoopReopenIfNeeded()
        }
    }
}

/// Custom user-created voice shortcut card with hover delete control.
private struct CustomShortcutChip: View {
    let shortcut: CustomVoiceShortcut
    let disabled: Bool
    let onRun: () -> Void
    let onDelete: () -> Void
    @State private var hovering = false

    var body: some View {
        ZStack(alignment: .topTrailing) {
            Button(action: onRun) {
                HStack(spacing: 9) {
                    VIconBadge(symbol: "mic.badge.plus", color: shortcut.tint, size: 26, iconSize: 11.5)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(shortcut.title)
                            .font(V.Font.label)
                            .foregroundStyle(V.text)
                            .lineLimit(1)
                        Text("\"\(shortcut.triggerPhrase)\"")
                            .font(.system(size: 10))
                            .foregroundStyle(V.textTertiary)
                            .lineLimit(1)
                    }
                    Spacer(minLength: 0)
                }
                .padding(.horizontal, 11)
                .padding(.vertical, 8)
                .background(hovering ? shortcut.tint.opacity(0.07) : V.elevated,
                            in: RoundedRectangle(cornerRadius: V.Radius.button, style: .continuous))
                .overlay(
                    RoundedRectangle(cornerRadius: V.Radius.button, style: .continuous)
                        .strokeBorder(hovering ? shortcut.tint.opacity(0.45) : V.border, lineWidth: 1)
                )
            }
            .buttonStyle(.plain)
            .disabled(disabled)

            if hovering {
                Button(action: onDelete) {
                    Image(systemName: "xmark.circle.fill")
                        .font(.system(size: 13))
                        .foregroundStyle(V.textTertiary)
                }
                .buttonStyle(.plain)
                .padding(4)
                .help("Remove shortcut")
            }
        }
        .onHover { hovering = $0 }
    }
}

/// Symmetric live audio-reactive equalizer bars for Voice Operator.
private struct LiveVoiceSpectrum: View {
    let level: Float
    let active: Bool
    let tint: Color

    private let barCount = 15

    var body: some View {
        HStack(spacing: 3.5) {
            ForEach(0..<barCount, id: \.self) { idx in
                let center = CGFloat(barCount - 1) / 2.0
                let dist = abs(CGFloat(idx) - center) / max(1, center)
                let envelope = max(0.25, 1.0 - dist * 0.72)
                let jitter = CGFloat(((idx * 37) % 10)) / 30.0
                let normalized = active ? min(1.0, CGFloat(level) * envelope + jitter * CGFloat(level)) : 0.14 * envelope
                Capsule()
                    .fill(
                        LinearGradient(
                            colors: [tint, tint.opacity(0.45)],
                            startPoint: .top,
                            endPoint: .bottom
                        )
                    )
                    .frame(width: 3.5, height: max(4, 24 * normalized))
                    .animation(V.motionAllowed ? .easeOut(duration: 0.09) : nil, value: level)
            }
        }
    }
}

private struct QuickVoiceChip: View {
    let title: String
    let symbol: String
    let tint: Color
    let disabled: Bool
    let action: () -> Void
    @State private var hovering = false

    var body: some View {
        Button(action: action) {
            HStack(spacing: 9) {
                VIconBadge(symbol: symbol, color: tint, size: 26, iconSize: 11.5)
                Text(title)
                    .font(V.Font.label)
                    .foregroundStyle(V.text)
                    .lineLimit(1)
                Spacer(minLength: 0)
                Image(systemName: "arrow.right")
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(tint)
                    .opacity(hovering ? 1 : 0.35)
            }
            .padding(.horizontal, 11)
            .padding(.vertical, 8)
            .background(hovering ? tint.opacity(0.06) : V.elevated,
                        in: RoundedRectangle(cornerRadius: V.Radius.button, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: V.Radius.button, style: .continuous)
                    .strokeBorder(hovering ? tint.opacity(0.45) : V.border, lineWidth: 1)
            )
            .shadow(color: hovering ? tint.opacity(0.12) : V.Shadow.card, radius: hovering ? 6 : 2, x: 0, y: 1)
            .scaleEffect(hovering && !disabled && V.motionAllowed ? 1.015 : 1.0)
            .animation(V.motionAllowed ? V.spring : nil, value: hovering)
        }
        .buttonStyle(.plain)
        .disabled(disabled)
        .onHover { hovering = $0 }
    }
}
