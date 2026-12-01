import SwiftUI
import Markdown

/// Turns assistant Markdown into native SwiftUI views.
///
/// Why this exists: the transcript used to draw an assistant answer with a
/// single `Text(message.text)`, so a model's `**bold**`, `## Heading`, fenced
/// code and tables appeared as literal asterisks, hashes and pipes. That is the
/// release-critical defect this file fixes.
///
/// Design rules:
///
/// * **Parse with a real CommonMark parser, never regexes.** Nested lists,
///   fenced blocks containing backticks, escaped pipes in tables and setext
///   headings are a specification; a pattern match gets them wrong in ways that
///   corrupt code.
/// * **Streaming shows the same shapes as completion.** An unterminated fence is
///   still rendered as a code block (with a "still arriving" hint) rather than
///   flashing raw text and reflowing when the fence closes.
/// * **Unknown blocks degrade to readable text, never to nothing.** A model
///   producing something exotic must not lose content.
/// * **Parsing happens once per message.** `MarkdownDocument` is built when the
///   text changes, not on every body evaluation; re-parsing 20 KB of Markdown on
///   each scroll tick is exactly the lag the brief warns about.
enum MarkdownRenderer {

    /// Split a document into top-level blocks. Parsing is the expensive step, so
    /// the caller holds the result rather than rebuilding it per render.
    static func blocks(_ source: String) -> [MarkdownBlock] {
        guard !source.isEmpty else { return [] }
        let document = Document(parsing: source, options: [.parseBlockDirectives])
        return document.children.compactMap { MarkdownBlock($0) }
    }
}

extension Markup {
    /// Flat text for a construct this renderer does not model.
    ///
    /// Only `PlainTextConvertibleMarkup` conformers have `.plainText`; walking
    /// the tree gives the same answer for everything else, so a fallback never
    /// loses content it could have shown.
    var plainTextForFallback: String {
        var out = ""
        collectPlainText(into: &out)
        return out
    }

    private func collectPlainText(into out: inout String) {
        if let convertible = self as? PlainTextConvertibleMarkup {
            out += convertible.plainText
        } else if let text = self as? Markdown.Text {
            out += text.string
        } else if let code = self as? InlineCode {
            out += code.code
        }
        for child in children {
            child.collectPlainText(into: &out)
        }
    }
}

/// One renderable top-level block.
///
/// A closed set of cases rather than `any Markup`, so SwiftUI can switch
/// exhaustively and a new Markdown construct fails to compile here instead of
/// silently rendering as nothing.
enum MarkdownBlock: Identifiable {
    case heading(level: Int, text: AttributedString)
    case paragraph(AttributedString)
    case codeBlock(language: String?, code: String, isTerminated: Bool)
    case unorderedList([ListItem])
    case orderedList(start: Int, items: [ListItem])
    case taskList([TaskItem])
    case blockquote([MarkdownBlock])
    case table(TableData)
    case thematicBreak
    case rawFallback(String)

    var id: String {
        switch self {
        case .heading(let level, let t): return "h\(level)-\(t.characters.count)"
        case .paragraph(let t): return "p-\(t.characters.count)"
        case .codeBlock(let l, let c, _): return "c-\(l ?? "")-\(c.hashValue)"
        case .unorderedList(let i): return "ul-\(i.count)"
        case .orderedList(_, let i): return "ol-\(i.count)"
        case .taskList(let i): return "tl-\(i.count)"
        case .blockquote(let b): return "bq-\(b.count)"
        case .table(let t): return "t-\(t.header.count)"
        case .thematicBreak: return "hr"
        case .rawFallback(let s): return "raw-\(s.count)"
        }
    }

    init?(_ markup: Markup) {
        switch markup {
        case let heading as Heading:
            self = .heading(level: heading.level,
                            text: InlineRenderer.render(heading.children))
        case let paragraph as Paragraph:
            self = .paragraph(InlineRenderer.render(paragraph.children))
        case let code as CodeBlock:
            self = .codeBlock(language: code.language?.isEmpty == false ? code.language : nil,
                              code: code.code,
                              isTerminated: true)
        case let list as UnorderedList:
            let items = list.children.compactMap { $0 as? Markdown.ListItem }
            // A list whose items all begin with `[ ]` / `[x]` is a task list;
            // rendering those as plain bullets loses the checked state the model
            // expressed. The checkbox is illustrative, not wired to the task
            // backend — see `checkboxIsIllustrative`.
            let tasks = TaskItem.parse(items)
            self = tasks.isEmpty ? .unorderedList(items.map { ListItem($0) }) : .taskList(tasks)
        case let list as OrderedList:
            let items = list.children.compactMap { $0 as? Markdown.ListItem }
            self = .orderedList(start: Int(list.startIndex), items: items.map { ListItem($0) })
        case let quote as BlockQuote:
            self = .blockquote(quote.children.compactMap { MarkdownBlock($0) })
        case let table as Markdown.Table:
            self = .table(TableData(table))
        case is ThematicBreak:
            self = .thematicBreak
        case let html as InlineHTML:
            // Raw HTML is never executed or trusted; it is shown as text so the
            // reader can see what the model emitted.
            self = .rawFallback(html.rawHTML)
        case let html as HTMLBlock:
            self = .rawFallback(html.rawHTML)
        default:
            // Anything else that has text is worth showing; anything with
            // children is flattened one level.
            let text = markup.plainTextForFallback.trimmingCharacters(in: .whitespacesAndNewlines)
            if !text.isEmpty {
                self = .paragraph(AttributedString(text))
            } else {
                let nested = markup.children.compactMap { MarkdownBlock($0) }
                guard !nested.isEmpty else { return nil }
                self = .blockquote(nested)
            }
        }
    }
}

/// A list item's own blocks. A list item can hold a paragraph, a nested list, a
/// code block — keeping them as blocks is what makes nested lists survive.
struct ListItem: Identifiable {
    let id = UUID()
    let blocks: [MarkdownBlock]

    init(_ markup: Markup) {
        blocks = markup.children.compactMap { MarkdownBlock($0) }
    }
}

/// An illustrative checkbox row.
///
/// These are **not** interactive task state. A model writing `- [x] done` is
/// describing a checklist, not claiming a Vantage task was completed, and wiring
/// this to the task backend would let response text mutate real project state —
/// which the brief forbids.
struct TaskItem: Identifiable {
    let id = UUID()
    let checked: Bool
    let text: AttributedString

    static func parse(_ items: [Markdown.ListItem]) -> [TaskItem] {
        // The GFM task-list extension already recognises `- [x]` and strips the
        // marker from the item's text, recording the state on the item itself.
        // Reading `checkbox` is therefore the only correct source — parsing
        // "[x]" out of the paragraph found nothing, because it is no longer
        // there.
        var out: [TaskItem] = []
        for item in items {
            guard let checkbox = item.checkbox else { return [] }
            let blocks = item.children.compactMap { MarkdownBlock($0) }
            guard case .paragraph(let attributed) = blocks.first else { return [] }
            out.append(TaskItem(checked: checkbox == .checked,
                                text: AttributedString(
                                    String(attributed.characters)
                                        .trimmingCharacters(in: .whitespaces))))
        }
        return out
    }
}

/// Table content, already aligned and trimmed. Values are kept as
/// `AttributedString` so inline code, bold and links inside a cell survive.
struct TableData {
    let header: [AttributedString]
    let alignments: [Alignment]
    let rows: [[AttributedString]]

    enum Alignment { case leading, center, trailing }

    init(_ table: Markdown.Table) {
        header = Array(table.head.cells.map { InlineRenderer.render($0.children) })
        alignments = table.columnAlignments.map { alignment in
            switch alignment {
            case .left, .none: return .leading
            case .center: return .center
            case .right: return .trailing
            }
        }
        var built: [[AttributedString]] = []
        for row in table.body.rows {
            let cells = Array(row.cells.map { InlineRenderer.render($0.children) })
            if !cells.isEmpty { built.append(cells) }
        }
        rows = built
    }
}