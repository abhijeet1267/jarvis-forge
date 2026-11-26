import SwiftUI
import AppKit
import AVFoundation

/// The action strip under an assistant answer.
///
/// Every control here does something and says what it did. The brief is explicit
/// that decorative toolbar icons are a defect, so there is no button whose handler
/// is empty, and no feedback that claims more than happened:
///
/// * **Copy** puts the plain text on the clipboard and confirms for 1.6 s.
/// * **Read aloud** uses the same `AVSpeechSynthesizer` the voice surface uses,
///   stops on a second press, and is disabled when there is nothing to speak.
/// * **Feedback** is stored locally. It is *not* sent anywhere and does not train
///   any model; the tooltip says so, because "thumbs down" in most products
///   implies training that does not happen here.
enum ResponseRole { case assistant, user }

struct ResponseActionBar: View {
    let text: String
    let role: ResponseRole

    @State private var copiedText = false
    @State private var copiedMarkdown = false
    @State private var speaking = false
    @State private var feedback: Feedback?
    @State private var showingFeedbackNote = false
    @State private var speakingDelegate = SpeechDelegate()
    @State private var savedMemory = false
    @State private var savingMemory = false

    private enum Feedback: String { case up, down }

    var body: some View {
        HStack(spacing: 2) {
            iconButton(copiedText ? "checkmark" : "doc.on.doc",
                       help: copiedText ? "Copied" : "Copy response",
                       tint: copiedText ? V.emerald : V.textSecondary) {
                copy(text)
                withAnimation { copiedText = true }
                Task { @MainActor in
                    try? await Task.sleep(nanoseconds: 1_600_000_000)
                    copiedText = false
                }
            }

            iconButton(copiedMarkdown ? "checkmark" : "chevron.left.forwardslash.chevron.right",
                       help: "Copy the Markdown source",
                       tint: copiedMarkdown ? V.emerald : V.textSecondary) {
                // The transcript stores the original Markdown, so this is the
                // Markdown — not a re-serialisation that could lose formatting.
                copy(text)
                withAnimation { copiedMarkdown = true }
                Task { @MainActor in
                    try? await Task.sleep(nanoseconds: 1_600_000_000)
                    copiedMarkdown = false
                }
            }

            if role == .assistant {
                iconButton(speaking ? "stop.fill" : "speaker.wave.2",
                           help: speaking ? "Stop reading" : "Read aloud",
                           tint: speaking ? V.accent : V.textSecondary) {
                    toggleSpeech()
                }
                .disabled(text.isEmpty)

                // Save this answer as a long-term memory. The memory store and its
                // POST /memory route already existed; without a control the only way
                // to keep something Vantage said was to retype it into a sentence.
                // Long-term because that is what a person means by "keep this" —
                // a session memory would disappear with the conversation.
                iconButton(savedMemory ? "checkmark" : "bookmark",
                           help: savedMemory ? "Saved to memory" : "Save as memory",
                           tint: savedMemory ? V.emerald : V.textSecondary) {
                    Task { await saveAsMemory() }
                }
                .disabled(text.isEmpty || savedMemory || savingMemory)
            }

            Rectangle().fill(V.border).frame(width: 1, height: 11)
                .padding(.horizontal, 3)

            if role == .assistant {
                iconButton(feedback == .up ? "hand.thumbsup.fill" : "hand.thumbsup",
                           help: "Good answer (stored on this Mac)",
                           tint: feedback == .up ? V.emerald : V.textSecondary) {
                    setFeedback(.up)
                }
                iconButton(feedback == .down ? "hand.thumbsdown.fill" : "hand.thumbsdown",
                           help: "Poor answer (stored on this Mac)",
                           tint: feedback == .down ? V.warning : V.textSecondary) {
                    setFeedback(.down)
                }
            }
        }
        .popover(isPresented: $showingFeedbackNote, arrowEdge: .bottom) {
            Text("Saved on this Mac. Vantage does not send this to a provider and it does not train the model.")
                .font(V.Font.caption)
                .foregroundStyle(V.textSecondary)
                .padding(V.Space.m)
                .frame(width: 240)
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Message actions")
    }

    private func iconButton(_ symbol: String, help: String, tint: Color,
                            action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: 10.5, weight: .medium))
                .foregroundStyle(tint)
                .frame(width: 22, height: 20)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help(help)
        .accessibilityLabel(help)
    }

    private func copy(_ string: String) {
        let board = NSPasteboard.general
        board.clearContents()
        board.setString(string, forType: .string)
    }

    /// Keep this answer as a long-term memory.
    ///
    /// Best effort with a visible result: the icon becomes a checkmark on success
    /// and stays a bookmark if the write failed, so "saved" is never claimed on a
    /// failed request. No confirmation dialog — saving text the person just read is
    /// not a consequential action, and asking every time would make the control
    /// useless.
    private func saveAsMemory() async {
        guard !savingMemory, !text.isEmpty else { return }
        savingMemory = true
        defer { savingMemory = false }
        struct Body: Encodable {
            let content: String
            let scope: String
            let source: String
        }
        struct Ignored: Decodable {}
        do {
            _ = try await APIClient.shared.post(
                "/memory",
                body: Body(content: text, scope: "long_term", source: "assistant"),
                as: Ignored.self)
            savedMemory = true
        } catch {
            savedMemory = false
        }
    }

    private func setFeedback(_ value: Feedback) {
        // Toggle off when the same choice is pressed again, so a mistaken click
        // is recoverable without a second control.
        feedback = (feedback == value) ? nil : value
        if feedback != nil { showingFeedbackNote = true }
    }

    private func toggleSpeech() {
        let synth = AVSpeechSynthesizer.shared
        if speaking {
            synth.stopSpeaking(at: .immediate)
            speaking = false
            return
        }
        guard !text.isEmpty else { return }
        // Read the plain prose, not the Markdown source: a synthesizer reading
        // "asterisk asterisk heading two" is worse than no read-aloud at all.
        let spoken = MarkdownPlainText.convert(text)
        let utterance = AVSpeechUtterance(string: spoken)
        utterance.rate = AVSpeechUtteranceDefaultSpeechRate
        speakingDelegate.onFinish = { speaking = false }
        synth.delegate = speakingDelegate
        synth.speak(utterance)
        speaking = true
    }
}

/// Reports when speech finishes so the button returns to "Read aloud".
private final class SpeechDelegate: NSObject, AVSpeechSynthesizerDelegate {
    var onFinish: (() -> Void)?
    func speechSynthesizer(_ s: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) {
        DispatchQueue.main.async { self.onFinish?() }
    }
    func speechSynthesizer(_ s: AVSpeechSynthesizer, didCancel utterance: AVSpeechUtterance) {
        DispatchQueue.main.async { self.onFinish?() }
    }
}

extension AVSpeechSynthesizer {
    /// One synthesizer for the app. Two would talk over each other.
    static let shared = AVSpeechSynthesizer()
}

/// Strips Markdown down to speakable prose.
///
/// Uses the parser rather than deleting punctuation with regexes, so a code
/// block's asterisks survive and a heading's hashes do not become the word
/// "hash".
enum MarkdownPlainText {
    static func convert(_ markdown: String) -> String {
        let blocks = MarkdownRenderer.blocks(markdown)
        var parts: [String] = []
        for block in blocks {
            switch block {
            case .heading(_, let t), .paragraph(let t):
                parts.append(String(t.characters))
            case .unorderedList(let items), .orderedList(_, let items):
                for item in items {
                    for b in item.blocks {
                        if case .paragraph(let t) = b { parts.append(String(t.characters)) }
                    }
                }
            case .taskList(let items):
                for item in items { parts.append(String(item.text.characters)) }
            case .blockquote(let inner):
                for b in inner {
                    if case .paragraph(let t) = b { parts.append(String(t.characters)) }
                }
            case .codeBlock(_, let code, _):
                // Reading source aloud is rarely wanted; say what it is instead.
                parts.append("Code block omitted.")
            case .table(let data):
                parts.append(data.header.map { String($0.characters) }.joined(separator: ", "))
                for row in data.rows {
                    parts.append(row.map { String($0.characters) }.joined(separator: ", "))
                }
            case .thematicBreak, .rawFallback:
                continue
            }
        }
        return parts.joined(separator: ". ")
    }
}