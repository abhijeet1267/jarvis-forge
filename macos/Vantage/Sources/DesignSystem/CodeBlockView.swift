import SwiftUI
import AppKit

/// A fenced code block: language label, light syntax highlighting, copy, and a
/// collapse for very long output.
///
/// Copy takes `code` — the parser's exact block content, without the fence or the
/// language label — so what lands on the clipboard is what the model wrote and
/// what a compiler would accept.
struct CodeBlockView: View {
    let language: String?
    let code: String
    /// False while a streaming response has not yet closed its fence.
    let isTerminated: Bool

    @State private var copied = false
    @State private var expanded = false

    /// Above this many lines the block starts collapsed. A 300-line file in a
    /// chat transcript otherwise buries every message beneath it.
    private let collapseThreshold = 24

    private var highlighted: AttributedString {
        SyntaxHighlighter.highlight(code, language: language)
    }

    private var lines: Int { code.reduce(1) { $1 == "\n" ? $0 + 1 : $0 } }
    private var isLong: Bool { lines > collapseThreshold }

    private var displayLabel: String? {
        guard let language else { return nil }
        return SyntaxHighlighter.canonical(language) ?? language
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header

            Divider().overlay(CodeTheme.border)

            ScrollView(.horizontal, showsIndicators: false) {
                Text(highlighted)
                    .font(V.Font.monoBody)
                    .textSelection(.enabled)
                    .padding(.horizontal, V.Space.m)
                    .padding(.vertical, V.Space.s + 2)
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            .frame(maxHeight: isLong && !expanded ? 220 : .infinity, alignment: .top)
            .clipped()

            if isLong {
                Divider().overlay(CodeTheme.border)
                Button {
                    V.animate { expanded.toggle() }
                } label: {
                    HStack(spacing: V.Space.xs) {
                        Image(systemName: expanded ? "chevron.up" : "chevron.down")
                            .font(.system(size: 9, weight: .semibold))
                        Text(expanded ? "Collapse" : "Show all \(lines) lines")
                            .font(V.Font.caption)
                        Spacer(minLength: 0)
                    }
                    .foregroundStyle(V.textSecondary)
                    .padding(.horizontal, V.Space.m)
                    .padding(.vertical, 5)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel(expanded ? "Collapse code block" : "Show all \(lines) lines of code")
            }
        }
        .background(CodeTheme.background)
        .clipShape(RoundedRectangle(cornerRadius: V.Radius.button, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: V.Radius.button, style: .continuous)
                .strokeBorder(CodeTheme.border, lineWidth: 1)
        )
    }

    private var header: some View {
        HStack(spacing: V.Space.s) {
            Text(displayLabel?.uppercased() ?? "CODE")
                .font(.system(size: 9.5, weight: .semibold))
                .tracking(0.7)
                .foregroundStyle(V.textTertiary)

            if !isTerminated {
                Text("still arriving")
                    .font(V.Font.caption)
                    .foregroundStyle(V.textTertiary)
                    .italic()
            }

            Spacer(minLength: 0)

            Button {
                copy()
            } label: {
                HStack(spacing: 3) {
                    Image(systemName: copied ? "checkmark" : "doc.on.doc")
                        .font(.system(size: 9.5, weight: .semibold))
                    Text(copied ? "Copied" : "Copy")
                        .font(V.Font.caption)
                }
                .foregroundStyle(copied ? V.emerald : V.textSecondary)
                .padding(.horizontal, V.Space.s)
                .padding(.vertical, 3)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .help("Copy the code, without the language label")
            .accessibilityLabel(copied ? "Code copied" : "Copy code")
        }
        .padding(.horizontal, V.Space.m)
        .padding(.vertical, 6)
    }

    private func copy() {
        let board = NSPasteboard.general
        board.clearContents()
        board.setString(code, forType: .string)
        copied = true
        // Revert the confirmation without leaving a timer running if the view
        // goes away: `.task` cancels its sleep on disappear.
        Task { @MainActor in
            try? await Task.sleep(nanoseconds: 1_600_000_000)
            copied = false
        }
    }
}