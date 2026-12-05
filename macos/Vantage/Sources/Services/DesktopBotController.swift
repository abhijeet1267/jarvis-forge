import SwiftUI
import AppKit

/// Custom borderless transparent floating panel that can receive keyboard input
/// when expanded and float above every app on all macOS Spaces.
private final class DesktopBotPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

/// Manages the system-wide floating Vantage Bot window that hovers anywhere on
/// the user's Mac desktop — even when the main Vantage Studio window is closed
/// or hidden behind other apps — and pops open on click or "Hey Vantage".
@MainActor
final class DesktopBotController: NSObject, ObservableObject, NSWindowDelegate {

    static let shared = DesktopBotController()

    @Published var isVisible: Bool = true
    @Published var isExpanded: Bool = false

    private var panel: DesktopBotPanel?
    private let chat = ConversationService()
    private var silenceTimer: Task<Void, Never>?
    private var started = false

    private static let posXKey = "VantageDesktopBotOriginX"
    private static let posYKey = "VantageDesktopBotOriginY"

    private let compactSize = NSSize(width: 88, height: 88)
    private let expandedSize = NSSize(width: 372, height: 376)

    func start() {
        guard !started else { return }
        started = true

        WakeWordService.shared.onWakeDetected = { [weak self] trailing in
            Task { @MainActor in
                self?.summonByVoice(inlineCommand: trailing)
            }
        }

        buildPanelIfNeeded()
        show()
    }

    func stop() {
        silenceTimer?.cancel()
        silenceTimer = nil
        panel?.orderOut(nil)
        panel = nil
        started = false
    }

    func show() {
        buildPanelIfNeeded()
        isVisible = true
        panel?.orderFrontRegardless()
    }

    func hide() {
        isVisible = false
        isExpanded = false
        panel?.orderOut(nil)
    }

    func toggleVisibility() {
        if isVisible { hide() } else { show() }
    }

    func setExpanded(_ expand: Bool, focus: Bool = false) {
        guard let panel else { return }
        isExpanded = expand
        let targetSize = expand ? expandedSize : compactSize
        let currentFrame = panel.frame
        // Anchor around the right-bottom edge so expanding feels anchored to the orb.
        var newOrigin = NSPoint(
            x: currentFrame.maxX - targetSize.width,
            y: currentFrame.minY
        )
        if let screen = panel.screen ?? NSScreen.main {
            let vis = screen.visibleFrame
            newOrigin.x = min(max(newOrigin.x, vis.minX + 12), vis.maxX - targetSize.width - 12)
            newOrigin.y = min(max(newOrigin.y, vis.minY + 12), vis.maxY - targetSize.height - 12)
        }
        let targetFrame = NSRect(origin: newOrigin, size: targetSize)
        panel.setFrame(targetFrame, display: true, animate: V.motionAllowed)
        if expand {
            panel.orderFrontRegardless()
            if focus { panel.makeKeyAndOrderFront(nil) }
        }
    }

    func resetPosition() {
        UserDefaults.standard.removeObject(forKey: Self.posXKey)
        UserDefaults.standard.removeObject(forKey: Self.posYKey)
        guard let panel, let screen = NSScreen.main else { return }
        let vis = screen.visibleFrame
        let size = isExpanded ? expandedSize : compactSize
        let origin = NSPoint(x: vis.maxX - size.width - 28, y: vis.minY + 96)
        panel.setFrame(NSRect(origin: origin, size: size), display: true, animate: V.motionAllowed)
    }

    /// Summon the floating desktop bot directly via "Hey Vantage" or menu bar
    /// voice shortcut — works over any app without opening Vantage Studio.
    func summonByVoice(inlineCommand: String = "") {
        show()
        setExpanded(true, focus: true)

        let trimmed = inlineCommand.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty {
            Task {
                await sendCommand(trimmed, spoken: true)
                WakeWordService.shared.resumeIfEnabled()
            }
            return
        }

        // Start active listening immediately, just like Siri / Gemini on mobile.
        startActiveVoiceCapture()
    }

    func startActiveVoiceCapture() {
        WakeWordService.shared.pauseForActiveVoice()
        Task {
            let ok = await VoiceService.shared.requestPermissions()
            guard ok else {
                WakeWordService.shared.resumeIfEnabled()
                return
            }
            // Preserve and restore whatever screen owned `onFinalTranscript` before us.
            let previousHandler = VoiceService.shared.onFinalTranscript
            VoiceService.shared.onFinalTranscript = { [weak self] text in
                VoiceService.shared.onFinalTranscript = previousHandler
                guard let self else { return }
                self.silenceTimer?.cancel()
                let clean = text.trimmingCharacters(in: .whitespacesAndNewlines)
                Task {
                    if !clean.isEmpty {
                        await self.sendCommand(clean, spoken: true)
                    }
                    WakeWordService.shared.resumeIfEnabled()
                }
            }
            VoiceService.shared.startRecording()
            armSilenceAutoStop()
        }
    }

    func stopActiveVoiceCapture() {
        silenceTimer?.cancel()
        silenceTimer = nil
        let partial = VoiceService.shared.liveTranscript.trimmingCharacters(in: .whitespacesAndNewlines)
        VoiceService.shared.stopRecording()
        // Fallback if recognizer doesn't emit final callback quickly
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 1_600_000_000)
            if !VoiceService.shared.isRecording && !chat.isThinking && !partial.isEmpty {
                let lastUser = chat.conversation.messages.last(where: { $0.role == .user })?.text
                if lastUser != partial {
                    await sendCommand(partial, spoken: true)
                    WakeWordService.shared.resumeIfEnabled()
                }
            }
        }
    }

    func sendCommand(_ text: String, spoken: Bool) async {
        let clean = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty else { return }
        if await chat.send(clean, source: spoken ? "voice" : "native") != nil {
            if let last = chat.conversation.messages.last,
               (last.role == .assistant || last.role == .tool),
               !last.text.isEmpty {
                if spoken || VoiceService.shared.speakReplies {
                    // Always answer aloud when summoned by voice, or when AI Voice is On.
                    if !VoiceService.shared.speakReplies {
                        VoiceService.shared.speakReplies = true
                    }
                    VoiceService.shared.speak(last.text)
                }
            }
        }
    }

    /// Auto-stop active listening after ~2.0 seconds of silence once the user has
    /// started speaking, for effortless hands-free Gemini/Siri-style interaction.
    private func armSilenceAutoStop() {
        silenceTimer?.cancel()
        silenceTimer = Task { @MainActor in
            var lastSeenTranscript = ""
            var quietTicks = 0
            for _ in 0..<40 { // up to 12 seconds max
                try? await Task.sleep(nanoseconds: 300_000_000)
                guard !Task.isCancelled, VoiceService.shared.isRecording else { return }
                let current = VoiceService.shared.liveTranscript.trimmingCharacters(in: .whitespacesAndNewlines)
                if !current.isEmpty {
                    if current == lastSeenTranscript {
                        quietTicks += 1
                        if quietTicks >= 6 { // ~1.8s of silence after speech
                            VoiceService.shared.stopRecording()
                            return
                        }
                    } else {
                        lastSeenTranscript = current
                        quietTicks = 0
                    }
                }
            }
            if VoiceService.shared.isRecording {
                VoiceService.shared.stopRecording()
            }
        }
    }

    // MARK: - Panel Setup

    private func buildPanelIfNeeded() {
        guard panel == nil else { return }
        let screenFrame = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1280, height: 800)
        let savedX = UserDefaults.standard.object(forKey: Self.posXKey) as? Double
        let savedY = UserDefaults.standard.object(forKey: Self.posYKey) as? Double
        let origin = NSPoint(
            x: savedX.map { CGFloat($0) } ?? (screenFrame.maxX - compactSize.width - 28),
            y: savedY.map { CGFloat($0) } ?? (screenFrame.minY + 96)
        )

        let p = DesktopBotPanel(
            contentRect: NSRect(origin: origin, size: compactSize),
            styleMask: [.borderless, .nonactivatingPanel],
            backing: .buffered,
            defer: false
        )
        p.isOpaque = false
        p.backgroundColor = .clear
        p.hasShadow = false
        p.level = .floating
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        p.isMovableByWindowBackground = true
        p.hidesOnDeactivate = false
        p.delegate = self

        let rootView = DesktopBotRootView(controller: self, chat: chat)
        let hosting = NSHostingView(rootView: rootView)
        hosting.wantsLayer = true
        hosting.layer?.backgroundColor = NSColor.clear.cgColor
        p.contentView = hosting
        panel = p
    }

    func windowDidMove(_ notification: Notification) {
        guard let origin = panel?.frame.origin else { return }
        UserDefaults.standard.set(Double(origin.x), forKey: Self.posXKey)
        UserDefaults.standard.set(Double(origin.y), forKey: Self.posYKey)
    }
}

// MARK: - Desktop Floating Bot SwiftUI Surface

private struct DesktopBotRootView: View {
    @ObservedObject var controller: DesktopBotController
    @ObservedObject var chat: ConversationService
    @ObservedObject private var voice = VoiceService.shared
    @ObservedObject private var wake = WakeWordService.shared
    @ObservedObject private var backend = BackendManager.shared
    @ObservedObject private var appearance = VantageAppearance.shared

    @State private var inputText = ""
    @State private var hovering = false

    private var statusColor: Color {
        if voice.isRecording { return V.danger }
        if wake.isListening { return V.violet }
        return ConnectionPresentation(backend: backend).colour
    }

    var body: some View {
        Group {
            if controller.isExpanded {
                expandedAssistantCard
            } else {
                compactFloatingOrb
            }
        }
        .preferredColorScheme(appearance.choice.scheme)
    }

    private var compactFloatingOrb: some View {
        ZStack(alignment: .topTrailing) {
            VantageBotAvatar(
                size: 52,
                isListening: voice.isRecording,
                audioLevel: voice.audioLevel,
                statusColor: statusColor
            )
            .scaleEffect(hovering && V.motionAllowed ? 1.08 : 1.0)
            .animation(V.motionAllowed ? V.spring : nil, value: hovering)

            // Live status / wake-word badge
            Circle()
                .fill(statusColor)
                .frame(width: 11, height: 11)
                .overlay(Circle().strokeBorder(V.elevated, lineWidth: 2))
                .offset(x: -6, y: 6)
        }
        .frame(width: 88, height: 88)
        .contentShape(Circle())
        .onTapGesture {
            controller.setExpanded(true, focus: true)
        }
        .onHover { hovering = $0 }
        .help("Vantage Floating Bot — drag anywhere on your Mac screen · click to talk or run commands")
    }

    private var expandedAssistantCard: some View {
        VStack(alignment: .leading, spacing: 11) {
            // Top bar with reactive bot avatar + controls
            HStack(spacing: 10) {
                VantageBotAvatar(
                    size: 40,
                    isListening: voice.isRecording,
                    audioLevel: voice.audioLevel,
                    statusColor: statusColor
                )
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 6) {
                        Text("Vantage")
                            .font(.system(size: 15, weight: .bold, design: .rounded))
                            .foregroundStyle(V.text)
                        if wake.isEnabled {
                            Text("Hey Vantage")
                                .font(.system(size: 9.5, weight: .bold))
                                .foregroundStyle(V.violet)
                                .padding(.horizontal, 6)
                                .padding(.vertical, 2)
                                .background(V.violetSoft, in: Capsule())
                        }
                    }
                    Text(voice.isRecording
                         ? "Listening… speak naturally"
                         : (chat.isThinking ? "Thinking…" : "Floating across your Mac · drag to move"))
                        .font(.system(size: 10.5))
                        .foregroundStyle(voice.isRecording ? V.danger : V.textSecondary)
                }
                Spacer()

                Button {
                    controller.resetPosition()
                } label: {
                    Image(systemName: "arrow.counterclockwise")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(V.textTertiary)
                }
                .buttonStyle(.plain)
                .help("Reset bot position")

                Button {
                    MainWindowRegistry.shared.show()
                } label: {
                    Image(systemName: "macwindow")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(V.textSecondary)
                }
                .buttonStyle(.plain)
                .help("Open Vantage Studio")

                Button {
                    if voice.isRecording { controller.stopActiveVoiceCapture() }
                    controller.setExpanded(false)
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .font(.system(size: 15))
                        .foregroundStyle(V.textTertiary)
                }
                .buttonStyle(.plain)
                .help("Collapse to floating orb")
            }

            // Live waveform banner while listening
            if voice.isRecording {
                HStack(spacing: 8) {
                    HStack(spacing: 3) {
                        ForEach(0..<5, id: \.self) { idx in
                            let boost: CGFloat = idx == 2 ? 1.0 : (idx == 1 || idx == 3 ? 0.78 : 0.55)
                            let barH = max(5, min(20, 5 + CGFloat(voice.audioLevel) * 16 * boost))
                            Capsule()
                                .fill(V.danger)
                                .frame(width: 3, height: barH)
                                .animation(V.motionAllowed ? .easeOut(duration: 0.08) : nil, value: voice.audioLevel)
                        }
                    }
                    .frame(height: 20)
                    Text(voice.liveTranscript.isEmpty ? "Listening…" : voice.liveTranscript)
                        .font(V.Font.caption.weight(.medium))
                        .foregroundStyle(V.text)
                        .lineLimit(2)
                    Spacer()
                    Button("Stop") { controller.stopActiveVoiceCapture() }
                        .buttonStyle(VDestructiveButtonStyle())
                }
                .padding(.horizontal, 10)
                .padding(.vertical, 7)
                .background(V.dangerSoft, in: RoundedRectangle(cornerRadius: 10, style: .continuous))
            }

            // Recent response or quick prompts
            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    if let confirmation = chat.pendingConfirmation {
                        VStack(alignment: .leading, spacing: 7) {
                            Label("Approval Required", systemImage: "checkmark.shield.fill")
                                .font(V.Font.caption.weight(.bold))
                                .foregroundStyle(V.accent)
                            Text(confirmation.prompt)
                                .font(V.Font.caption)
                                .foregroundStyle(V.textSecondary)
                            HStack(spacing: 8) {
                                Button("Approve") {
                                    Task {
                                        await chat.resolvePendingConfirmation(approve: true)
                                        if let last = chat.conversation.messages.last, !last.text.isEmpty {
                                            VoiceService.shared.speak(last.text)
                                        }
                                    }
                                }
                                .buttonStyle(VPrimaryButtonStyle())
                                Button("Deny") {
                                    Task { await chat.resolvePendingConfirmation(approve: false) }
                                }
                                .buttonStyle(VSecondaryButtonStyle())
                            }
                        }
                        .padding(10)
                        .background(V.accentSoft.opacity(0.6), in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                    }

                    if let desktopApproval = chat.pendingDesktopApproval {
                        VStack(alignment: .leading, spacing: 7) {
                            Label("Desktop Plan Approval", systemImage: "macwindow.badge.plus")
                                .font(V.Font.caption.weight(.bold))
                                .foregroundStyle(V.violet)
                            Text(desktopApproval.summary)
                                .font(V.Font.caption)
                                .foregroundStyle(V.textSecondary)
                            HStack(spacing: 8) {
                                Button("Approve") {
                                    Task {
                                        await chat.approvePendingDesktop()
                                        if let last = chat.conversation.messages.last, !last.text.isEmpty {
                                            VoiceService.shared.speak(last.text)
                                        }
                                    }
                                }
                                .buttonStyle(VPrimaryButtonStyle())
                                Button("Deny") {
                                    Task { await chat.denyPendingDesktop() }
                                }
                                .buttonStyle(VSecondaryButtonStyle())
                            }
                        }
                        .padding(10)
                        .background(V.violetSoft.opacity(0.7), in: RoundedRectangle(cornerRadius: 10, style: .continuous))
                    }

                    if chat.conversation.messages.isEmpty {
                        Text("Say \"Hey Vantage\" anytime or tap a quick action:")
                            .font(V.Font.caption)
                            .foregroundStyle(V.textSecondary)
                        HStack(spacing: 6) {
                            quickChip("Battery & Status", "Check system status and battery", V.azure)
                            quickChip("Today's Plan", "What is my plan for today?", V.violet)
                        }
                    } else {
                        ForEach(chat.conversation.messages.suffix(4)) { msg in
                            HStack(alignment: .top, spacing: 7) {
                                Circle()
                                    .fill(msg.role == .user ? V.azure : V.accent)
                                    .frame(width: 6, height: 6)
                                    .padding(.top, 5)
                                Text(msg.text)
                                    .font(V.Font.caption)
                                    .foregroundStyle(V.text)
                                    .textSelection(.enabled)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(8)
                            .background(msg.role == .user ? V.surfaceAlt : V.surface,
                                        in: RoundedRectangle(cornerRadius: 9, style: .continuous))
                        }
                    }
                }
            }
            .frame(maxHeight: 140)

            // Input bar
            HStack(spacing: 7) {
                TextField("Ask Vantage anything…", text: $inputText)
                    .textFieldStyle(.plain)
                    .font(V.Font.body)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 7)
                    .background(V.surface, in: RoundedRectangle(cornerRadius: 9, style: .continuous))
                    .overlay(RoundedRectangle(cornerRadius: 9, style: .continuous).strokeBorder(V.border, lineWidth: 1))
                    .onSubmit { submitTyped() }

                Button {
                    if voice.isRecording {
                        controller.stopActiveVoiceCapture()
                    } else {
                        controller.startActiveVoiceCapture()
                    }
                } label: {
                    Image(systemName: voice.isRecording ? "stop.fill" : "mic.fill")
                        .font(.system(size: 13, weight: .bold))
                        .foregroundStyle(Color.white)
                        .frame(width: 32, height: 32)
                        .background(
                            Circle().fill(voice.isRecording ? V.danger : V.violet)
                        )
                }
                .buttonStyle(.plain)
                .help(voice.isRecording ? "Stop listening" : "Speak to Vantage")

                Button {
                    submitTyped()
                } label: {
                    Image(systemName: "arrow.up")
                        .font(.system(size: 13, weight: .bold))
                        .foregroundStyle(Color.white)
                        .frame(width: 32, height: 32)
                        .background(Circle().fill(inputText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? V.textTertiary.opacity(0.4) : V.accent))
                }
                .buttonStyle(.plain)
                .disabled(inputText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || chat.isThinking)
            }

            // Bottom wake-word & voice bar
            HStack(spacing: 8) {
                Button {
                    wake.toggle()
                } label: {
                    HStack(spacing: 5) {
                        Image(systemName: wake.isEnabled ? "ear.fill" : "ear")
                            .font(.system(size: 10.5, weight: .semibold))
                        Text(wake.isEnabled ? "Hey Vantage: On" : "Hey Vantage: Off")
                            .font(.system(size: 11, weight: .semibold))
                    }
                    .foregroundStyle(wake.isEnabled ? V.violet : V.textSecondary)
                    .padding(.horizontal, 9)
                    .padding(.vertical, 4)
                    .background(wake.isEnabled ? V.violetSoft : V.surfaceAlt, in: Capsule())
                    .overlay(Capsule().strokeBorder(wake.isEnabled ? V.violet.opacity(0.35) : V.border, lineWidth: 1))
                }
                .buttonStyle(.plain)
                .help("Say \"Hey Vantage\" anywhere on your Mac to summon this bot")

                Spacer()

                Button {
                    voice.speakReplies.toggle()
                } label: {
                    Image(systemName: voice.speakReplies ? "speaker.wave.2.fill" : "speaker.slash")
                        .font(.system(size: 11.5, weight: .semibold))
                        .foregroundStyle(voice.speakReplies ? V.accent : V.textTertiary)
                }
                .buttonStyle(.plain)
                .help(voice.speakReplies ? "Spoken replies On" : "Spoken replies Off")
            }
        }
        .padding(14)
        .frame(width: 372, height: 376)
        .background(
            ZStack {
                V.elevated.opacity(0.97)
                V.heroGlow
            }
            .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
        )
        .overlay(
            RoundedRectangle(cornerRadius: 20, style: .continuous)
                .strokeBorder(voice.isRecording ? V.danger.opacity(0.6) : V.accent.opacity(0.35), lineWidth: 1.5)
        )
        .shadow(color: Color.black.opacity(0.22), radius: 22, x: 0, y: 10)
    }

    private func quickChip(_ title: String, _ cmd: String, _ tint: Color) -> some View {
        Button {
            Task { await controller.sendCommand(cmd, spoken: false) }
        } label: {
            Text(title)
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(tint)
                .padding(.horizontal, 10)
                .padding(.vertical, 5)
                .background(tint.opacity(0.11), in: Capsule())
                .overlay(Capsule().strokeBorder(tint.opacity(0.25), lineWidth: 1))
        }
        .buttonStyle(.plain)
    }

    private func submitTyped() {
        let text = inputText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        inputText = ""
        Task { await controller.sendCommand(text, spoken: false) }
    }
}
