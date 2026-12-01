import SwiftUI

/// Draws parsed assistant Markdown.
///
/// The typing scale is deliberate and follows the brief: a response's first
/// heading is not a page title, so the largest in-message heading is 22 pt rather
/// than the 26 pt a screen header uses. Everything below steps down to 13 pt body
/// — the same body size the rest of the app reads at, so a long answer and a
/// settings row do not look like two different products.
struct MarkdownText: View {
    let source: String
    /// True while tokens are still arriving. Only affects an unterminated code
    /// fence, which is otherwise a perfectly good half-answer.
    var isStreaming: Bool = false

    @State private var blocks: [MarkdownBlock] = []
    @State private var parsedSource: String?

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.m) {
            ForEach(blocks) { block in
                blockView(block)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .onAppear { parseIfNeeded() }
        .onChange(of: source) { _ in parseIfNeeded() }
    }

    /// Parse only when the text actually changed. During streaming this runs per
    /// update; the parent throttles emission, and the block list is what SwiftUI
    /// diffs instead of re-laying-out one giant string.
    private func parseIfNeeded() {
        guard parsedSource != source else { return }
        parsedSource = source
        blocks = MarkdownRenderer.blocks(source)
    }

    @ViewBuilder
    private func blockView(_ block: MarkdownBlock) -> some View {
        switch block {
        case .heading(let level, let text):
            Text(text)
                .font(headingFont(level))
                .foregroundStyle(V.text)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, level <= 2 ? V.Space.s : 0)

        case .paragraph(let text):
            Text(text)
                .font(V.Font.message)
                .foregroundStyle(V.text)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
                .lineSpacing(2)

        case .codeBlock(let language, let code, let terminated):
            CodeBlockView(language: language, code: code,
                          isTerminated: terminated || !isStreaming)

        case .unorderedList(let items):
            VStack(alignment: .leading, spacing: V.Space.xs) {
                ForEach(items) { item in
                    ListItemView(item: item, marker: .bullet)
                }
            }

        case .orderedList(let start, let items):
            VStack(alignment: .leading, spacing: V.Space.xs) {
                ForEach(Array(items.enumerated()), id: \.element.id) { index, item in
                    ListItemView(item: item, marker: .number(start + index))
                }
            }

        case .taskList(let items):
            VStack(alignment: .leading, spacing: V.Space.xs) {
                ForEach(items) { item in
                    HStack(alignment: .firstTextBaseline, spacing: V.Space.s) {
                        Image(systemName: item.checked ? "checkmark.square.fill" : "square")
                            .font(.system(size: 11))
                            .foregroundStyle(item.checked ? V.emerald : V.textTertiary)
                        Text(item.text)
                            .font(V.Font.message)
                            .foregroundStyle(item.checked ? V.textSecondary : V.text)
                            .strikethrough(item.checked, color: V.textTertiary)
                            .textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                        Spacer(minLength: 0)
                    }
                    // Illustrative only: this reflects what the model wrote and
                    // is not wired to the task backend.
                    .accessibilityElement(children: .combine)
                    .accessibilityLabel("\(item.checked ? "Checked" : "Unchecked") item: \(String(item.text.characters))")
                }
            }

        case .blockquote(let inner):
            HStack(alignment: .top, spacing: V.Space.m) {
                RoundedRectangle(cornerRadius: 1.5)
                    .fill(V.borderStrong)
                    .frame(width: 3)
                VStack(alignment: .leading, spacing: V.Space.s) {
                    ForEach(inner) { block in
                        AnyView(NestedBlockView(block: block))
                    }
                }
            }
            .padding(.vertical, V.Space.xxs)

        case .table(let data):
            MarkdownTableView(data: data)

        case .thematicBreak:
            Rectangle().fill(V.border).frame(height: 1)
                .padding(.vertical, V.Space.xs)

        case .rawFallback(let raw):
            // Readable, clearly-not-rendered text rather than a blank gap.
            Text(raw)
                .font(V.Font.mono)
                .foregroundStyle(V.textTertiary)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    /// 22 / 19 / 16 / 14, then body for deeper levels.
    private func headingFont(_ level: Int) -> Font {
        switch level {
        case 1: return .system(size: 22, weight: .semibold)
        case 2: return .system(size: 19, weight: .semibold)
        case 3: return .system(size: 16, weight: .semibold)
        case 4: return .system(size: 14, weight: .semibold)
        default: return .system(size: 13.5, weight: .semibold)
        }
    }
}

/// A list row: marker in a fixed gutter so wrapped text aligns under itself
/// rather than under the bullet.
struct ListItemView: View {
    let item: ListItem
    let marker: Marker

    enum Marker { case bullet, number(Int) }

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: V.Space.s) {
            Group {
                switch marker {
                case .bullet:
                    Text("•")
                case .number(let n):
                    Text("\(n).")
                }
            }
            .font(V.Font.message)
            .foregroundStyle(V.textSecondary)
            .frame(minWidth: 16, alignment: .trailing)

            VStack(alignment: .leading, spacing: V.Space.xs) {
                ForEach(item.blocks) { block in
                    inlineBlock(block)
                }
            }
            Spacer(minLength: 0)
        }
        // Nested lists are indented by their own container in the parent; this
        // view draws one level.
    }

    @ViewBuilder
    private func inlineBlock(_ block: MarkdownBlock) -> some View {
        switch block {
        case .paragraph(let text):
            Text(text)
                .font(V.Font.message)
                .foregroundStyle(V.text)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
                .lineSpacing(2)
        default:
            // A list item containing a nested list, code block or table is rare
            // but legal. Rendering it recursively needs type erasure here: a
            // `some View` that contains `MarkdownText` is the opaque type defined
            // in terms of itself, which Swift rejects. The erasure is confined to
            // this one rare branch so the common path stays a concrete type.
            AnyView(NestedBlockView(block: block))
        }
    }

}

private extension Array where Element == MarkdownBlock {
    var joinedText: String {
        map { block in
            if case .paragraph(let t) = block { return String(t.characters) }
            return ""
        }.joined(separator: " ")
    }
}

/// Renders a block nested inside a list item.
///
/// Separate from `ListItemView` on purpose: a helper that mentions `ListItemView`
/// and is also referenced by it makes the opaque return type defined in terms of
/// itself, which Swift rejects. As its own view using `AnyView` across the
/// recursive edge, the type graph is finite.
struct NestedBlockView: View {
    let block: MarkdownBlock

    var body: some View {
        switch block {
        case .unorderedList(let items):
            VStack(alignment: .leading, spacing: V.Space.xs) {
                ForEach(items) { item in
                    ListItemView(item: item, marker: .bullet)
                }
            }
            .padding(.leading, V.Space.s)
        case .orderedList(let start, let items):
            VStack(alignment: .leading, spacing: V.Space.xs) {
                ForEach(Array(items.enumerated()), id: \.element.id) { index, item in
                    ListItemView(item: item, marker: .number(start + index))
                }
            }
            .padding(.leading, V.Space.s)
        case .codeBlock(let language, let code, let terminated):
            CodeBlockView(language: language, code: code, isTerminated: terminated)
        case .table(let data):
            MarkdownTableView(data: data)
        case .paragraph(let text):
            Text(text)
                .font(V.Font.message)
                .foregroundStyle(V.text)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
        default:
            EmptyView()
        }
    }
}
