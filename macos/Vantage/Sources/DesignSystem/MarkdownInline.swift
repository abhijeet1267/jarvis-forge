import SwiftUI
import Markdown

/// Inline Markdown → `AttributedString`.
///
/// `AttributedString` is the right vehicle for inline content: it carries
/// selection, accessibility and text layout for free, so a paragraph stays one
/// selectable run instead of a row of stitched `Text` views that select badly
/// and wrap wrong.
///
/// Security note: link destinations come from model output, so they are treated
/// as untrusted. Only `http`, `https` and `mailto` are offered as clickable;
/// anything else (including `javascript:` and `file:`) renders as plain text so
/// a model cannot produce a link into the filesystem or a script scheme.
enum InlineRenderer {

    static let clickableSchemes: Set<String> = ["http", "https", "mailto"]

    static func render(_ children: some Sequence<Markup>) -> AttributedString {
        var out = AttributedString()
        for child in children {
            out.append(render(child))
        }
        return out
    }

    static func render(_ markup: Markup) -> AttributedString {
        switch markup {
        case let text as Markdown.Text:
            return AttributedString(text.string)

        case let code as InlineCode:
            var s = AttributedString(code.code)
            s.font = V.Font.monoBody
            s.foregroundColor = V.text
            s.backgroundColor = V.surfaceAlt
            return s

        case let strong as Strong:
            var s = render(strong.children)
            s.inlinePresentationIntent = .stronglyEmphasized
            return s

        case let emphasis as Emphasis:
            var s = render(emphasis.children)
            s.inlinePresentationIntent = .emphasized
            return s

        case let strike as Strikethrough:
            var s = render(strike.children)
            s.strikethroughStyle = Text.LineStyle(pattern: .solid, color: nil)
            return s

        case let link as Markdown.Link:
            var s = render(link.children)
            if let destination = link.destination, isSafe(destination),
               let url = URL(string: destination) {
                s.link = url
                s.foregroundColor = V.azure
                s.underlineStyle = Text.LineStyle(pattern: .solid, color: nil)
            } else {
                // An unsafe or malformed destination keeps its text but is not
                // clickable: the reader sees what was written without gaining a
                // navigation into somewhere the model chose.
                s.foregroundColor = V.textSecondary
            }
            return s

        case is SoftBreak:
            return AttributedString(" ")

        case is LineBreak:
            return AttributedString("\n")

        case let image as Markdown.Image:
            // Remote images are not fetched: a model-supplied URL would make the
            // app issue an outbound request to a host it did not choose. The
            // alt text is shown so the reader knows an image was intended.
            let alt = image.plainTextForFallback
            var s = AttributedString("[image: \(alt.isEmpty ? "untitled" : alt)]")
            s.foregroundColor = V.textTertiary
            return s

        case let html as InlineHTML:
            return AttributedString(html.rawHTML)

        default:
            if markup.childCount > 0 {
                return render(markup.children)
            }
            return AttributedString(markup.plainTextForFallback)
        }
    }

    /// Only schemes that cannot reach the local machine or run code.
    static func isSafe(_ destination: String) -> Bool {
        guard let scheme = URLComponents(string: destination)?.scheme?.lowercased() else {
            // A destination with no scheme is treated as unsafe here: without a
            // base it is ambiguous, and guessing http:// is how a relative
            // model-produced path becomes a request to an unintended host.
            return false
        }
        return clickableSchemes.contains(scheme)
    }
}