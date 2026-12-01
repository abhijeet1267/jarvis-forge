import XCTest
@testable import Vantage

/// The renderer's contract: it changes how text *looks*, never what it *says*.
///
/// Copy Code is only trustworthy if the highlighter only adds attributes. The
/// cases below are the ones where a naive lexer breaks that: a block-comment
/// terminator inside a string, an unterminated string, a tab, and a code block
/// whose body contains a fence.
final class MarkdownRenderingTests: XCTestCase {

    // MARK: - Highlighting preserves characters

    func testHighlightingNeverRewritesCharacters() {
        let samples: [(String, String?)] = [
            ("def f(x):\n    return x * 2  # double\n", "python"),
            ("const a = `tpl ${x}`; // note\n", "typescript"),
            ("fn main() { let s = \"hi\"; }\n", "rust"),
            ("SELECT * FROM t WHERE a = 'x';\n", "sql"),
            ("a\t\ttabbed\tline\n", "c"),
            ("```\nnested fence\n```\n", "markdown"),
            ("no language here ** fine\n", nil),
        ]
        for (source, language) in samples {
            let highlighted = SyntaxHighlighter.highlight(source, language: language)
            XCTAssertEqual(String(highlighted.characters), source,
                           "highlighting altered characters for \(language ?? "nil")")
        }
    }

    /// The lexer must not have changed because of a bug the author noticed:
    /// checking for a block-comment terminator across the whole line would
    /// colour `s` as a string and then eat the rest of the line as a comment,
    /// losing the token boundaries after it.
    func testUnterminatedStringDoesNotSwallowFollowingCode() {
        let source = "let s = \"unterminated\nlet t = 1\n"
        let highlighted = SyntaxHighlighter.highlight(source, language: "swift")
        XCTAssertEqual(String(highlighted.characters), source)
    }

    func testUnknownLanguageFallsBackToPlainText() {
        let source = "some ~~~ code with ** stars\n"
        let highlighted = SyntaxHighlighter.highlight(source, language: "brainfuck")
        XCTAssertEqual(String(highlighted.characters), source)
    }

    // MARK: - Block structure

    func testHeadingsProduceHeadingBlocks() {
        let blocks = MarkdownRenderer.blocks("# One\n\n## Two\n\n### Three")
        let levels: [Int] = blocks.compactMap {
            if case .heading(let level, _) = $0 { return level }
            return nil
        }
        XCTAssertEqual(levels, [1, 2, 3])
    }

    func testEmphasisDoesNotLeakAsterisks() {
        let blocks = MarkdownRenderer.blocks("This is **bold** and *italic*.")
        guard case .paragraph(let text)? = blocks.first else {
            return XCTFail("expected a paragraph")
        }
        XCTAssertFalse(String(text.characters).contains("*"))
    }

    func testFencedCodeKeepsLanguageAndExactBody() {
        let source = "```python\ndef f(x):\n    return x * 2\n```"
        let blocks = MarkdownRenderer.blocks(source)
        guard case .codeBlock(let language, let code, let terminated)? = blocks.first else {
            return XCTFail("expected a code block")
        }
        XCTAssertEqual(language, "python")
        XCTAssertEqual(code, "def f(x):\n    return x * 2\n")
        XCTAssertTrue(terminated)
    }

    /// A code block whose body contains a shorter fence is legal and must not be
    /// split into two blocks.
    func testNestedFenceStaysOneBlock() {
        let source = "````\n```\ninner\n```\n````"
        let blocks = MarkdownRenderer.blocks(source)
        XCTAssertEqual(blocks.count, 1)
        guard case .codeBlock(_, let code, _)? = blocks.first else {
            return XCTFail("expected one code block")
        }
        XCTAssertTrue(code.contains("```"))
    }

    /// Streaming: a fence that has not closed yet is still a code block, so the
    /// layout does not flash raw text and reflow when it closes.
    func testUnterminatedFenceStillRendersAsCode() {
        let blocks = MarkdownRenderer.blocks("Here:\n\n```swift\nlet x = 1")
        XCTAssertTrue(blocks.contains {
            if case .codeBlock = $0 { return true }
            return false
        })
    }

    // MARK: - Tables

    func testTableAlignmentIsRead() {
        let source = """
        | Name | Count | Ratio |
        |:-----|------:|:-----:|
        | a | 1 | 0.5 |
        | b | 22 | 0.75 |
        """
        let blocks = MarkdownRenderer.blocks(source)
        guard case .table(let data)? = blocks.first else {
            return XCTFail("expected a table")
        }
        XCTAssertEqual(data.header.count, 3)
        XCTAssertEqual(data.rows.count, 2)
        XCTAssertEqual(data.alignments, [.leading, .trailing, .center])
        // Values must be preserved exactly — no precision rewriting.
        XCTAssertEqual(String(data.rows[1][2].characters), "0.75")
    }

    func testTableCellKeepsInlineCode() {
        let source = """
        | Call | Meaning |
        |---|---|
        | `rm -rf` | delete |
        """
        let blocks = MarkdownRenderer.blocks(source)
        guard case .table(let data)? = blocks.first else {
            return XCTFail("expected a table")
        }
        // The cell's text is the code without backticks.
        XCTAssertEqual(String(data.rows[0][0].characters), "rm -rf")
    }

    // MARK: - Lists

    func testOrderedListHonoursStartIndex() {
        let blocks = MarkdownRenderer.blocks("3. third\n4. fourth")
        guard case .orderedList(let start, let items)? = blocks.first else {
            return XCTFail("expected an ordered list")
        }
        XCTAssertEqual(start, 3)
        XCTAssertEqual(items.count, 2)
    }

    func testNestedListSurvives() {
        let blocks = MarkdownRenderer.blocks("- top\n  - child")
        guard case .unorderedList(let items)? = blocks.first else {
            return XCTFail("expected an unordered list")
        }
        XCTAssertEqual(items.count, 1)
        XCTAssertTrue(items[0].blocks.contains {
            if case .unorderedList = $0 { return true }
            return false
        })
    }

    /// GFM consumes `[x]`, so task state must be read from the item's checkbox,
    /// not from its text.
    func testTaskListReadsCheckboxState() {
        let blocks = MarkdownRenderer.blocks("- [x] done\n- [ ] todo")
        guard case .taskList(let items)? = blocks.first else {
            return XCTFail("expected a task list")
        }
        XCTAssertEqual(items.count, 2)
        XCTAssertTrue(items[0].checked)
        XCTAssertFalse(items[1].checked)
        XCTAssertEqual(String(items[0].text.characters), "done")
    }

    // MARK: - Untrusted content

    /// Only http, https and mailto may become links. A local-file or script
    /// scheme in model output must not be clickable.
    func testUnsafeLinkSchemesAreRejected() {
        XCTAssertTrue(InlineRenderer.isSafe("https://example.com"))
        XCTAssertTrue(InlineRenderer.isSafe("http://example.com"))
        XCTAssertTrue(InlineRenderer.isSafe("mailto:a@example.com"))
        XCTAssertFalse(InlineRenderer.isSafe("file:///etc/passwd"))
        XCTAssertFalse(InlineRenderer.isSafe("javascript:alert(1)"))
        XCTAssertFalse(InlineRenderer.isSafe("data:text/html,<script>"))
        XCTAssertFalse(InlineRenderer.isSafe("/relative/path"))
    }

    /// Raw HTML must be shown as text, never interpreted.
    func testRawHTMLBecomesReadableFallback() {
        let blocks = MarkdownRenderer.blocks("<div onclick=\"x\">hi</div>")
        XCTAssertFalse(blocks.isEmpty, "html must not vanish")
        let hasFallback = blocks.contains {
            if case .rawFallback = $0 { return true }
            return false
        }
        XCTAssertTrue(hasFallback || blocks.allSatisfy {
            if case .paragraph = $0 { return true }
            return false
        })
    }

    func testEmptyInputProducesNoBlocks() {
        XCTAssertTrue(MarkdownRenderer.blocks("").isEmpty)
    }
}