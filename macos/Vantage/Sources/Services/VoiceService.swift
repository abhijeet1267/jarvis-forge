import Foundation
import AVFoundation
import Speech

/// One macOS privacy decision, kept as four distinguishable states.
///
/// Collapsing these into a `Bool` was the bug: `.notDetermined` (nobody has
/// been asked yet — pressing the mic will prompt) and `.denied` (the person
/// said no and only System Settings can undo it) both read as "not available",
/// so the screen could not tell the person which one they were looking at.
enum VoicePermission: String {
    case authorized
    case notDetermined
    case denied
    case restricted
    case unknown

    init(_ status: AVAuthorizationStatus) {
        switch status {
        case .authorized: self = .authorized
        case .notDetermined: self = .notDetermined
        case .denied: self = .denied
        case .restricted: self = .restricted
        @unknown default: self = .unknown
        }
    }

    init(_ status: SFSpeechRecognizerAuthorizationStatus) {
        switch status {
        case .authorized: self = .authorized
        case .notDetermined: self = .notDetermined
        case .denied: self = .denied
        case .restricted: self = .restricted
        @unknown default: self = .unknown
        }
    }

    /// What pressing the microphone button will do from here.
    var canPrompt: Bool { self == .notDetermined }
}

/// Print this bundle's two privacy decisions and exit.
///
/// Boundary detail that makes this the only trustworthy way to ask: macOS
/// attributes a privacy decision to the process's code signature and bundle
/// identity, so a `swiftc`-compiled probe and this app are two different
/// clients with two different answers. A probe reported "not determined" for a
/// bundle the system had never seen, which says nothing about Vantage.
enum VoicePermissionReporter {
    static func run() -> Never {
        let mic = VoicePermission(AVCaptureDevice.authorizationStatus(for: .audio))
        let speech = VoicePermission(SFSpeechRecognizer.authorizationStatus())
        print("microphone=\(mic.rawValue)")
        print("speech=\(speech.rawValue)")
        print("can_record_now=\(mic == .authorized && speech == .authorized)")
        exit(0)
    }
}

/// Native macOS voice: Speech framework for STT, AVSpeechSynthesizer for TTS.
///
/// This lives in the *signed Vantage.app*, not the backend. macOS attributes
/// microphone and Speech-Recognition consent to the app bundle, so a voice
/// pipeline that runs here asks the user once and then just works; the backend's
/// `/voice/transcribe` runs as a bare Python process and Apple's Speech framework
/// SIGABRTs when it cannot attribute the caller to a signed bundle.
final class VoiceService: NSObject, ObservableObject, AVSpeechSynthesizerDelegate {

    static let shared = VoiceService()

    @Published private(set) var isRecording = false
    @Published private(set) var liveTranscript = ""

    /// True while the composer holds words the recogniser produced.
    ///
    /// It decides the `source` a turn is sent with, and the backend lets only a
    /// spoken turn resolve a parked confirmation by saying "yes". Living here
    /// rather than in one view matters: Voice Operator and Command Center share
    /// this singleton, and a per-view flag meant the two entry points disagreed
    /// about whether the same words were spoken.
    @Published var lastComposerWasSpeech = false
    @Published private(set) var microphoneGranted = false
    @Published private(set) var speechGranted = false

    /// The system's actual answer, read without prompting.
    ///
    /// `microphoneGranted` alone is not enough to describe the state: "off"
    /// covers four different situations, and only one of them is the person's
    /// choice to fix in System Settings. The screen showed "the microphone is
    /// not available yet" on launch even when access was already granted,
    /// because the flag started `false` and nothing read the system until the
    /// mic button was pressed.
    @Published private(set) var microphoneStatus: VoicePermission = .unknown
    @Published private(set) var speechStatus: VoicePermission = .unknown

    @Published var errorMessage: String?

    /// True while the synthesizer is actually producing speech.
    ///
    /// The UI needs to show that a reply is being spoken, and needs a Stop
    /// control next to that state. Without it, "on" is only a preference: the
    /// person cannot tell whether the silence means off, finished, or broken.
    /// Driven by the synthesizer's own delegate callbacks rather than by a
    /// timer or a guess, so it cannot drift from what is audible.
    @Published private(set) var isSpeaking = false

    /// Whether Vantage may speak its replies.
    ///
    /// Every `speak(...)` call site used to speak unconditionally, so a reply
    /// was audible with no way to turn it off — including in a quiet room or
    /// with headphones off. The preference lives here, on the object that owns
    /// the synthesizer, so all call sites honour it without each screen
    /// re-implementing the rule.
    ///
    /// Persisted, because a voice preference that resets on launch is not a
    /// preference. `false` is the default: speech is a deliberate choice, and
    /// an assistant that talks before being asked is a surprise.
    @Published var speakReplies: Bool {
        didSet {
            UserDefaults.standard.set(speakReplies, forKey: Self.speakRepliesKey)
            if !speakReplies { stopSpeaking() }
        }
    }

    /// Persisted voice identifier (empty = best available English voice).
    @Published var selectedVoiceIdentifier: String {
        didSet {
            UserDefaults.standard.set(selectedVoiceIdentifier, forKey: Self.voiceIdKey)
        }
    }

    /// Persisted speech rate (0.35...0.65, default natural pace).
    @Published var speechRate: Float {
        didSet {
            UserDefaults.standard.set(speechRate, forKey: Self.speechRateKey)
        }
    }

    /// Play a short sample, so the toggle proves it works rather than only
    /// claiming to. Deliberately bypasses the gate: the person asked to hear
    /// it, and the setting stays exactly as they left it.
    func previewVoice() {
        speakNow("Hi, I'm Vantage. Ready for your next voice command.")
    }

    /// English voices available on this Mac, preferring Enhanced / Premium voices first.
    static func availableEnglishVoices() -> [AVSpeechSynthesisVoice] {
        let english = AVSpeechSynthesisVoice.speechVoices().filter {
            $0.language.lowercased().hasPrefix("en")
        }
        return english.sorted { a, b in
            if a.quality.rawValue != b.quality.rawValue {
                return a.quality.rawValue > b.quality.rawValue
            }
            return a.name < b.name
        }
    }

    static let speakRepliesKey = "VantageSpeakReplies"
    static let voiceIdKey = "VantageVoiceIdentifier"
    static let speechRateKey = "VantageSpeechRate"
    static let aecEnabledKey = "VantageVoiceAECEnabled"

    /// Whether Apple VoiceProcessingIO acoustic echo cancellation is requested.
    @Published var echoCancellationEnabled: Bool {
        didSet {
            UserDefaults.standard.set(echoCancellationEnabled, forKey: Self.aecEnabledKey)
        }
    }

    /// True when VoiceProcessingIO AEC was actually enabled on the active input node.
    @Published private(set) var echoCancellationActive: Bool = false

    /// Live RMS microphone level (0.0...1.0) for the animated Voice Operator waveform.
    @Published private(set) var audioLevel: Float = 0

    /// Called on the main thread when a transcription completes with its final text.
    var onFinalTranscript: ((String) -> Void)?

    /// Called on the main thread when spoken playback finishes naturally (not on cancel).
    var onFinishedSpeaking: (() -> Void)?

    private let audioEngine = AVAudioEngine()
    private let synthesizer = AVSpeechSynthesizer()
    private var recognizer: SFSpeechRecognizer?
    private var recognitionRequest: SFSpeechAudioBufferRecognitionRequest?
    private var recognitionTask: SFSpeechRecognitionTask?
    private var stoppedByUser = false
    private var didEmitFinalForCurrentSession = false

    override init() {
        // Read the stored preference before the first `speak` can run. A
        // `@Published var` with a default would reset to that default on every
        // launch, which for a voice setting means talking when the person had
        // turned it off.
        speakReplies = UserDefaults.standard.object(forKey: Self.speakRepliesKey) as? Bool ?? false
        selectedVoiceIdentifier = UserDefaults.standard.string(forKey: Self.voiceIdKey) ?? ""
        let storedRate = UserDefaults.standard.object(forKey: Self.speechRateKey) as? Float
        speechRate = storedRate ?? AVSpeechUtteranceDefaultSpeechRate
        echoCancellationEnabled = UserDefaults.standard.object(forKey: Self.aecEnabledKey) as? Bool ?? true
        super.init()
        // The synthesizer's own callbacks are what make `isSpeaking` true to
        // what is audible. No second synthesizer: one object owns one queue.
        synthesizer.delegate = self
        refreshPermissionState()
    }

    // MARK: - Permissions

    /// Read both authorization statuses and publish them.
    ///
    /// Reading is free: `AVCaptureDevice.authorizationStatus` and
    /// `SFSpeechRecognizer.authorizationStatus` answer from cache without
    /// prompting, without showing UI, and without touching the microphone. Safe
    /// to call on launch and on every return from the background, which is what
    /// makes the screen truthful again after the person fixes a setting in
    /// System Settings.
    func refreshPermissionState() {
        microphoneStatus = VoicePermission(AVCaptureDevice.authorizationStatus(for: .audio))
        speechStatus = VoicePermission(SFSpeechRecognizer.authorizationStatus())
        microphoneGranted = microphoneStatus == .authorized
        speechGranted = speechStatus == .authorized
    }

    /// Whether recording can start without asking the person anything.
    var canRecordNow: Bool { microphoneGranted && speechGranted }

    @discardableResult
    func requestPermissions() async -> Bool {
        let mic = await requestMicrophone()
        let speech = await requestSpeech()
        refreshPermissionState()
        // Both prompts are answered, so the generic "denied" text is no longer
        // the best explanation. Name only the one that is still off.
        if !mic && !speech { errorMessage = "Microphone and Speech Recognition are both off." }
        else if !mic { errorMessage = "Microphone access is off." }
        else if !speech { errorMessage = "Speech Recognition is off." }
        return mic && speech
    }

    private func requestMicrophone() async -> Bool {
        let status = AVCaptureDevice.authorizationStatus(for: .audio)
        switch status {
        case .authorized:
            microphoneGranted = true
            return true
        case .notDetermined:
            let granted = await AVCaptureDevice.requestAccess(for: .audio)
            microphoneGranted = granted
            if !granted { errorMessage = "Microphone access was denied." }
            return granted
        case .denied, .restricted:
            microphoneGranted = false
            errorMessage = "Microphone access is off. Enable it in System Settings → Privacy & Security → Microphone."
            return false
        @unknown default:
            return false
        }
    }

    private func requestSpeech() async -> Bool {
        let status = SFSpeechRecognizer.authorizationStatus()
        switch status {
        case .authorized:
            speechGranted = true
            return true
        case .notDetermined:
            let granted = await withCheckedContinuation { (cont: CheckedContinuation<Bool, Never>) in
                SFSpeechRecognizer.requestAuthorization { s in
                    cont.resume(returning: s == .authorized)
                }
            }
            speechGranted = granted
            if !granted { errorMessage = "Speech Recognition was denied." }
            return granted
        case .denied, .restricted:
            speechGranted = false
            errorMessage = "Speech Recognition is off. Enable it in System Settings → Privacy & Security → Speech Recognition."
            return false
        @unknown default:
            return false
        }
    }

    // MARK: - Recording + transcription

    /// Domain vocabulary hints to improve recognition of product/dev terms and paths (G1).
    static let defaultContextualVocabulary: [String] = [
        "Vantage", "Jarvis", "ActionMesh", "TextEdit", "LM Studio", "AI Studio",
        "Mission Control", "ParallelWorld", "GoalGuard", "Desktop Operator",
        "CapabilityRegistry", "JARVIS_HOME", "pytest", "swift", "git", "Safari",
        "Finder", "INR", "USD", "EUR", "IST", "UTC",
    ]

    /// Last measured barge-in TTS stop interval in milliseconds (D7).
    @Published private(set) var lastStopLatencyMs: Double = 0

    private func makeAvailableRecognizer() -> SFSpeechRecognizer? {
        let candidates: [SFSpeechRecognizer?] = [
            SFSpeechRecognizer(locale: Locale.current),
            SFSpeechRecognizer(locale: Locale(identifier: "en-IN")),
            SFSpeechRecognizer(locale: Locale(identifier: "en-US")),
            SFSpeechRecognizer(),
        ]
        for candidate in candidates {
            if let rec = candidate, rec.isAvailable {
                return rec
            }
        }
        return candidates.compactMap { $0 }.first
    }

    func startRecording() {
        // Pause passive wake-word listening so active capture has exclusive mic access.
        Task { @MainActor in WakeWordService.shared.pauseForActiveVoice() }
        if isRecording || recognitionTask != nil || audioEngine.isRunning {
            teardownAudio()
        }
        errorMessage = nil
        liveTranscript = ""
        audioLevel = 0
        stoppedByUser = false
        didEmitFinalForCurrentSession = false
        lastComposerWasSpeech = false

        if isSpeaking { stopSpeaking() }

        guard let recognizer = makeAvailableRecognizer(),
              recognizer.isAvailable else {
            errorMessage = "Speech recognition is unavailable on this Mac. Enable Dictation / Speech Recognition in System Settings."
            return
        }
        self.recognizer = recognizer
        recognizer.defaultTaskHint = .dictation

        let request = SFSpeechAudioBufferRecognitionRequest()
        request.shouldReportPartialResults = true
        request.contextualStrings = Self.defaultContextualVocabulary
        if recognizer.supportsOnDeviceRecognition {
            request.requiresOnDeviceRecognition = true
        }
        if #available(macOS 13.0, *) {
            request.addsPunctuation = true
        }
        recognitionRequest = request

        recognitionTask = recognizer.recognitionTask(with: request) { [weak self] result, error in
            guard let self else { return }
            let isFinal = result?.isFinal == true || error != nil
            DispatchQueue.main.async {
                if let text = result?.bestTranscription.formattedString, !text.isEmpty {
                    self.liveTranscript = text
                }
                if isFinal {
                    let wasUserStop = self.stoppedByUser
                    let final = (result?.bestTranscription.formattedString ?? "")
                        .trimmingCharacters(in: .whitespacesAndNewlines)
                    let fallback = self.liveTranscript.trimmingCharacters(in: .whitespacesAndNewlines)
                    let resolved = final.isEmpty ? fallback : final

                    self.teardownAudio()
                    self.isRecording = false
                    self.audioLevel = 0

                    if !self.didEmitFinalForCurrentSession {
                        self.didEmitFinalForCurrentSession = true
                        if !resolved.isEmpty {
                            self.onFinalTranscript?(resolved)
                        } else if let error, !wasUserStop {
                            self.errorMessage = "Transcription failed: \(error.localizedDescription)"
                        } else {
                            self.onFinalTranscript?("")
                        }
                    }
                }
            }
        }

        let inputNode = audioEngine.inputNode
        inputNode.removeTap(onBus: 0)
        // Stage 2: Enable Apple's hardware-tuned VoiceProcessingIO acoustic echo
        // cancellation when requested, falling back cleanly if the current audio
        // route (e.g. certain Bluetooth profiles) rejects voice processing.
        if echoCancellationEnabled {
            do {
                try inputNode.setVoiceProcessingEnabled(true)
                echoCancellationActive = true
            } catch {
                echoCancellationActive = false
            }
        } else {
            try? inputNode.setVoiceProcessingEnabled(false)
            echoCancellationActive = false
        }
        let format = inputNode.outputFormat(forBus: 0)
        let tapFormat: AVAudioFormat? = (format.sampleRate > 0 && format.channelCount > 0) ? format : nil
        inputNode.installTap(onBus: 0, bufferSize: 1024, format: tapFormat) { [weak self] buffer, _ in
            guard let self else { return }
            self.recognitionRequest?.append(buffer)
            let level = Self.rmsLevel(from: buffer)
            DispatchQueue.main.async {
                self.audioLevel = level
            }
        }

        audioEngine.prepare()
        do {
            try audioEngine.start()
            isRecording = true
        } catch {
            errorMessage = "Could not start recording: \(error.localizedDescription)"
            teardownAudio()
        }
    }

    func clearLiveTranscript() {
        if Thread.isMainThread {
            liveTranscript = ""
        } else {
            DispatchQueue.main.async { [weak self] in self?.liveTranscript = "" }
        }
    }

    /// Immediately interrupt active TTS playback (barge-in) and start listening.
    func bargeInAndListen() {
        if isSpeaking {
            stopSpeaking()
        }
        startRecording()
    }

    func stopRecording() {
        guard isRecording else { return }
        stoppedByUser = true
        audioEngine.inputNode.removeTap(onBus: 0)
        if audioEngine.isRunning { audioEngine.stop() }
        recognitionRequest?.endAudio()
        isRecording = false
        audioLevel = 0
    }

    private func teardownAudio() {
        audioEngine.inputNode.removeTap(onBus: 0)
        if audioEngine.isRunning { audioEngine.stop() }
        recognitionRequest = nil
        recognitionTask?.cancel()
        recognitionTask = nil
        recognizer = nil
        audioLevel = 0
        Task { @MainActor in WakeWordService.shared.resumeIfEnabled() }
    }

    private static func rmsLevel(from buffer: AVAudioPCMBuffer) -> Float {
        guard let channelData = buffer.floatChannelData?[0] else { return 0 }
        let frameLength = Int(buffer.frameLength)
        guard frameLength > 0 else { return 0 }
        var sum: Float = 0
        for i in 0..<frameLength {
            let s = channelData[i]
            sum += s * s
        }
        let rms = sqrt(sum / Float(frameLength))
        return min(1.0, max(0.0, rms * 6.0))
    }

    // MARK: - Speech output

    func speak(_ text: String) {
        // The preference is enforced here rather than at each call site: every
        // reply used to be spoken with no way to turn it off, and a rule
        // repeated in three screens is a rule one of them will forget.
        guard speakReplies else { return }
        speakNow(text)
    }

    /// Queue one streamed sentence for seamless back-to-back playback without
    /// interrupting sentences already queued on `AVSpeechSynthesizer` (M2 full-duplex).
    func enqueueSentence(_ text: String) {
        guard speakReplies else { return }
        let clean = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty else { return }
        if isRecording {
            stopRecording()
        }
        synthesizer.speak(makeUtterance(clean))
    }

    private func makeUtterance(_ clean: String) -> AVSpeechUtterance {
        let utterance = AVSpeechUtterance(string: clean)
        if !selectedVoiceIdentifier.isEmpty,
           let chosen = AVSpeechSynthesisVoice(identifier: selectedVoiceIdentifier) {
            utterance.voice = chosen
        } else {
            utterance.voice = Self.availableEnglishVoices().first
                ?? AVSpeechSynthesisVoice(language: "en-US")
        }
        utterance.rate = min(max(speechRate, 0.35), 0.65)
        return utterance
    }

    /// Say it regardless of the preference. Only the settings preview uses
    /// this; everything that answers a person goes through `speak`.
    private func speakNow(_ text: String) {
        let clean = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty else { return }
        if synthesizer.isSpeaking { synthesizer.stopSpeaking(at: .immediate) }
        // Speaking while the microphone is open feeds Vantage's own voice back
        // into the recogniser. Close the input before the first word rather than
        // hoping the transcript looks wrong enough to discard.
        if isRecording {
            stopRecording()
        }
        synthesizer.speak(makeUtterance(clean))
    }

    /// Convert Markdown-formatted replies into a concise natural summary for TTS (G4).
    static func spokenSummary(from markdown: String) -> String {
        var text = markdown
        // Replace fenced code blocks with a brief spoken note.
        text = text.replacingOccurrences(of: #"```[\s\S]*?```"#, with: " (code snippet shown on screen) ", options: .regularExpression)
        // Convert Markdown links [label](url) -> label.
        text = text.replacingOccurrences(of: #"\[([^\]]+)\]\([^)]+\)"#, with: "$1", options: .regularExpression)
        // Strip headings, bold/italic/code markers, and bullet prefixes.
        text = text.replacingOccurrences(of: #"(?m)^\s{0,3}#{1,6}\s+"#, with: "", options: .regularExpression)
        text = text.replacingOccurrences(of: #"(?m)^\s*[-*•]\s+"#, with: "", options: .regularExpression)
        text = text.replacingOccurrences(of: #"[*_`~]"#, with: "", options: .regularExpression)
        text = text.replacingOccurrences(of: #"\s+"#, with: " ", options: .regularExpression)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if text.count > 420 {
            let idx = text.index(text.startIndex, offsetBy: 420)
            return String(text[..<idx]).trimmingCharacters(in: .whitespaces) + "… Full details are on screen."
        }
        return text
    }

    func stopSpeaking() {
        let started = CFAbsoluteTimeGetCurrent()
        if synthesizer.isSpeaking { synthesizer.stopSpeaking(at: .immediate) }
        let elapsedMs = (CFAbsoluteTimeGetCurrent() - started) * 1000.0
        if Thread.isMainThread {
            lastStopLatencyMs = elapsedMs
            if isSpeaking { isSpeaking = false }
        } else {
            DispatchQueue.main.async { [weak self] in
                self?.lastStopLatencyMs = elapsedMs
                if self?.isSpeaking == true { self?.isSpeaking = false }
            }
        }
        Task { @MainActor in WakeWordService.shared.resumeIfEnabled() }
    }

    // MARK: - AVSpeechSynthesizerDelegate

    // Callbacks may arrive on a non-main thread; publishing state must happen
    // on main. `MainActor.assumeIsolated` is not safe without a guarantee, so
    // hop explicitly when needed.

    private func setSpeaking(_ value: Bool) {
        if Thread.isMainThread {
            isSpeaking = value
        } else {
            DispatchQueue.main.async { [weak self] in self?.isSpeaking = value }
        }
    }

    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer,
                           didStart utterance: AVSpeechUtterance) {
        setSpeaking(true)
        Task { @MainActor in WakeWordService.shared.pauseForActiveVoice() }
    }

    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer,
                           didFinish utterance: AVSpeechUtterance) {
        // If another utterance is already speaking (a queued reply), the
        // synthesizer is still producing speech: do not clear the state.
        if !synthesizer.isSpeaking {
            setSpeaking(false)
            Task { @MainActor in
                WakeWordService.shared.resumeIfEnabled()
                self.onFinishedSpeaking?()
            }
        }
    }

    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer,
                           didCancel utterance: AVSpeechUtterance) {
        // `speakNow` stops the current utterance and immediately queues the
        // next one; the cancel callback for the old utterance can land while
        // the new one is already playing. Clearing unconditionally there left
        // the UI saying "not speaking" during audible speech.
        if !synthesizer.isSpeaking {
            setSpeaking(false)
            Task { @MainActor in WakeWordService.shared.resumeIfEnabled() }
        }
    }
}