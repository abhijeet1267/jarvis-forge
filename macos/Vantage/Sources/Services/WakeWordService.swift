import Foundation
import AVFoundation
import Speech
import AppKit

/// Always-on passive wake-word listener ("Hey Vantage" / "Hey Jarvis") using
/// macOS Speech Recognition. When triggered, it plays a subtle chime, pauses
/// passive listening so active voice capture has exclusive microphone access,
/// and summons `DesktopBotController` right over whatever app is in front.
@MainActor
final class WakeWordService: ObservableObject {

    static let shared = WakeWordService()
    static let enabledKey = "VantageWakeWordEnabled"

    @Published private(set) var isEnabled: Bool = false
    @Published private(set) var isListening: Bool = false
    @Published var statusText: String = "Off"
    @Published var errorMessage: String?

    /// Invoked on MainActor when the wake phrase is heard.
    /// Passes any trailing command spoken right after the wake phrase (may be empty).
    var onWakeDetected: ((String) -> Void)?

    private let audioEngine = AVAudioEngine()
    private var recognizer: SFSpeechRecognizer?
    private var recognitionRequest: SFSpeechAudioBufferRecognitionRequest?
    private var recognitionTask: SFSpeechRecognitionTask?
    private var recycleTimer: Task<Void, Never>?
    private var pausedForActiveVoice = false
    private var lastTriggerTime: Date = .distantPast

    private static let wakePhrases = [
        "hey vantage",
        "ok vantage",
        "okay vantage",
        "hi vantage",
        "hey jarvis",
        "ok jarvis",
        "okay jarvis",
        "vantage",
    ]

    private init() {
        isEnabled = UserDefaults.standard.bool(forKey: Self.enabledKey)
    }

    func startIfPreviouslyEnabled() {
        guard UserDefaults.standard.bool(forKey: Self.enabledKey) else { return }
        Task { await setEnabled(true) }
    }

    func toggle() {
        Task { await setEnabled(!isEnabled) }
    }

    func setEnabled(_ enable: Bool) async {
        errorMessage = nil
        if !enable {
            isEnabled = false
            UserDefaults.standard.set(false, forKey: Self.enabledKey)
            stopPassiveEngine()
            statusText = "Off"
            return
        }

        let granted = await VoiceService.shared.requestPermissions()
        guard granted else {
            isEnabled = false
            UserDefaults.standard.set(false, forKey: Self.enabledKey)
            errorMessage = VoiceService.shared.errorMessage ?? "Enable Microphone & Speech Recognition in System Settings."
            statusText = "Needs Mic"
            return
        }

        isEnabled = true
        UserDefaults.standard.set(true, forKey: Self.enabledKey)
        pausedForActiveVoice = false
        startPassiveEngine()
    }

    /// Pause passive wake-word listening while active voice capture or TTS runs.
    func pauseForActiveVoice() {
        guard isEnabled else { return }
        pausedForActiveVoice = true
        stopPassiveEngine()
        statusText = "Paused"
    }

    /// Resume passive wake-word listening after active voice capture finishes.
    func resumeIfEnabled() {
        guard isEnabled else { return }
        pausedForActiveVoice = false
        guard !VoiceService.shared.isRecording else { return }
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 600_000_000)
            guard self.isEnabled, !self.pausedForActiveVoice, !VoiceService.shared.isRecording else { return }
            self.startPassiveEngine()
        }
    }

    func stop() {
        recycleTimer?.cancel()
        recycleTimer = nil
        stopPassiveEngine()
    }

    // MARK: - Passive Recognition Engine

    private func startPassiveEngine() {
        stopPassiveEngine()
        guard isEnabled, !pausedForActiveVoice, !VoiceService.shared.isRecording else { return }

        let rec = SFSpeechRecognizer(locale: Locale(identifier: "en-US"))
            ?? SFSpeechRecognizer(locale: Locale.current)
            ?? SFSpeechRecognizer()

        guard let rec, rec.isAvailable else {
            errorMessage = "Speech recognition is unavailable right now."
            statusText = "Unavailable"
            return
        }

        recognizer = rec
        let request = SFSpeechAudioBufferRecognitionRequest()
        request.shouldReportPartialResults = true
        recognitionRequest = request

        recognitionTask = rec.recognitionTask(with: request) { [weak self] result, error in
            guard let self else { return }
            Task { @MainActor in
                guard self.isEnabled, !self.pausedForActiveVoice else { return }

                if let transcript = result?.bestTranscription.formattedString, !transcript.isEmpty {
                    let lower = transcript.lowercased().trimmingCharacters(in: .whitespacesAndNewlines)
                    if lower.hasSuffix("jarvis stop") || lower.hasSuffix("vantage stop") || lower == "stop" {
                        if VoiceService.shared.isSpeaking {
                            VoiceService.shared.stopSpeaking()
                            return
                        }
                    }
                    if let trailing = Self.extractCommandAfterWakePhrase(in: transcript) {
                        let now = Date()
                        if now.timeIntervalSince(self.lastTriggerTime) > 2.0 {
                            self.lastTriggerTime = now
                            self.handleWakeTrigger(trailingCommand: trailing)
                            return
                        }
                    }
                }

                if error != nil || result?.isFinal == true {
                    if self.isEnabled && !self.pausedForActiveVoice {
                        self.scheduleRestart()
                    }
                }
            }
        }

        let inputNode = audioEngine.inputNode
        inputNode.removeTap(onBus: 0)
        let format = inputNode.outputFormat(forBus: 0)
        let tapFormat: AVAudioFormat? = (format.sampleRate > 0 && format.channelCount > 0) ? format : nil
        inputNode.installTap(onBus: 0, bufferSize: 1024, format: tapFormat) { [weak self] buffer, _ in
            self?.recognitionRequest?.append(buffer)
        }

        audioEngine.prepare()
        do {
            try audioEngine.start()
            isListening = true
            statusText = "Listening"
            scheduleRecycle()
        } catch {
            errorMessage = "Wake-word mic error: \(error.localizedDescription)"
            stopPassiveEngine()
            statusText = "Error"
        }
    }

    private func stopPassiveEngine() {
        recycleTimer?.cancel()
        recycleTimer = nil
        audioEngine.inputNode.removeTap(onBus: 0)
        if audioEngine.isRunning { audioEngine.stop() }
        recognitionRequest?.endAudio()
        recognitionRequest = nil
        recognitionTask?.cancel()
        recognitionTask = nil
        recognizer = nil
        isListening = false
    }

    private func scheduleRecycle() {
        recycleTimer?.cancel()
        recycleTimer = Task { @MainActor in
            try? await Task.sleep(nanoseconds: 45_000_000_000)
            guard !Task.isCancelled, self.isEnabled, !self.pausedForActiveVoice else { return }
            self.startPassiveEngine()
        }
    }

    private func scheduleRestart() {
        stopPassiveEngine()
        recycleTimer = Task { @MainActor in
            try? await Task.sleep(nanoseconds: 1_000_000_000)
            guard !Task.isCancelled, self.isEnabled, !self.pausedForActiveVoice else { return }
            self.startPassiveEngine()
        }
    }

    private func handleWakeTrigger(trailingCommand: String) {
        pauseForActiveVoice()
        NSSound(named: NSSound.Name("Pop"))?.play()
        statusText = "Awake!"
        onWakeDetected?(trailingCommand)
    }

    static func extractCommandAfterWakePhrase(in transcript: String) -> String? {
        let lower = transcript.lowercased()
        for phrase in wakePhrases {
            if let range = lower.range(of: phrase, options: .backwards) {
                let tail = String(transcript[range.upperBound...])
                    .trimmingCharacters(in: CharacterSet.whitespacesAndNewlines.union(.punctuationCharacters))
                return tail
            }
        }
        return nil
    }
}
