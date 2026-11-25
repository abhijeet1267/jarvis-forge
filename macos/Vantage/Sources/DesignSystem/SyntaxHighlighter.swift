import SwiftUI
import AppKit

/// Token colours for the Aurora light code theme.
///
/// These are the specification's values, kept in one place so a code block cannot
/// drift from the palette. The background is a light silver (#F4F6F8), never the
/// black or navy the brief forbids — a dark slab inside a white conversation
/// reads as a different application.
enum CodeTheme {
    static let background = Color(nsColor: NSColor(hex: "F4F6F8"))
    static let border = Color(nsColor: NSColor(hex: "DDE2E8"))
    static let plain = Color(nsColor: NSColor(hex: "30343B"))
    static let keyword = Color(nsColor: NSColor(hex: "8056B3"))
    static let string = Color(nsColor: NSColor(hex: "287D61"))
    static let number = Color(nsColor: NSColor(hex: "A36A25"))
    static let function = Color(nsColor: NSColor(hex: "326DA8"))
    static let comment = Color(nsColor: NSColor(hex: "747D89"))
    static let error = Color(nsColor: NSColor(hex: "C94C55"))
}

/// A light-weight syntax highlighter.
///
/// Scope: the languages the brief lists, recognised by keyword sets, string and
/// number literals and comment syntax. It is deliberately a *lexer*, not a
/// parser — it colours tokens and never reorders, trims or rewrites a single
/// character of the code, so what is displayed and what "Copy Code" yields are
/// byte-identical to what the model produced.
///
/// Anything unrecognised — including an absent language label — renders as plain
/// monospaced text rather than being guessed at.
enum SyntaxHighlighter {

    struct Token {
        let range: NSRange
        let colour: NSColor
    }

    /// Canonical names a fence label maps to. Aliases matter: models write
    /// `py`, `js`, `ts`, `sh`, `c++` and `objective-c` as often as the long form.
    static func canonical(_ raw: String?) -> String? {
        guard let raw, !raw.isEmpty else { return nil }
        let key = raw.lowercased().trimmingCharacters(in: .whitespaces)
        let aliases: [String: String] = [
            "py": "python", "python3": "python",
            "js": "javascript", "jsx": "javascript", "mjs": "javascript",
            "ts": "typescript", "tsx": "typescript",
            "sh": "bash", "shell": "bash", "zsh": "bash", "console": "bash",
            "c++": "cpp", "cxx": "cpp", "cc": "cpp", "hpp": "cpp",
            "rs": "rust", "kt": "kotlin", "kts": "kotlin",
            "yml": "yaml", "toml": "toml", "md": "markdown",
            "jsonc": "json", "htm": "html", "xml": "xml", "svg": "xml",
            "patch": "diff", "sql": "sql", "objc": "objectivec", "m": "objectivec",
        ]
        return aliases[key] ?? key
    }

    private static let keywords: [String: Set<String>] = [
        "python": ["def","class","return","if","elif","else","for","while","import",
                   "from","as","try","except","finally","with","lambda","yield","raise",
                   "pass","break","continue","and","or","not","in","is","None","True",
                   "False","async","await","global","nonlocal","assert","del"],
        "swift": ["func","let","var","if","else","guard","return","class","struct",
                  "enum","protocol","extension","import","for","while","switch","case",
                  "default","break","continue","init","deinit","self","super","nil",
                  "true","false","try","catch","throw","throws","async","await","public",
                  "private","internal","fileprivate","static","final","override","some","any"],
        "javascript": ["function","const","let","var","return","if","else","for","while",
                       "class","extends","new","this","import","export","default","from",
                       "async","await","try","catch","finally","throw","typeof","instanceof",
                       "null","undefined","true","false","switch","case","break","continue"],
        "typescript": ["function","const","let","var","return","if","else","for","while",
                       "class","extends","interface","type","enum","import","export","default",
                       "from","async","await","try","catch","finally","throw","typeof",
                       "null","undefined","true","false","public","private","protected",
                       "readonly","implements","as","satisfies"],
        "c": ["int","char","float","double","void","struct","union","enum","typedef",
              "if","else","for","while","do","switch","case","break","continue","return",
              "const","static","extern","sizeof","unsigned","signed","long","short"],
        "cpp": ["int","char","float","double","void","struct","class","union","enum",
                "typedef","template","typename","namespace","using","public","private",
                "protected","virtual","override","const","static","auto","nullptr",
                "if","else","for","while","do","switch","case","break","continue","return",
                "new","delete","try","catch","throw"],
        "rust": ["fn","let","mut","const","struct","enum","trait","impl","use","mod","pub",
                 "crate","self","super","if","else","match","for","while","loop","return",
                 "break","continue","async","await","move","ref","where","unsafe","dyn",
                 "true","false","Some","None","Ok","Err"],
        "java": ["public","private","protected","class","interface","extends","implements",
                 "static","final","void","int","long","double","float","boolean","char",
                 "String","if","else","for","while","do","switch","case","break","continue",
                 "return","new","try","catch","finally","throw","throws","import","package",
                 "null","true","false"],
        "kotlin": ["fun","val","var","class","object","interface","data","sealed","when",
                   "if","else","for","while","do","return","break","continue","import",
                   "package","private","public","internal","protected","override","open",
                   "null","true","false","try","catch","finally","throw","is","as","in"],
        "sql": ["select","from","where","join","left","right","inner","outer","on","group",
                "by","order","having","limit","insert","into","values","update","set",
                "delete","create","table","index","view","drop","alter","and","or","not",
                "null","as","distinct","union","case","when","then","else","end"],
        "bash": ["if","then","else","elif","fi","for","while","do","done","case","esac",
                 "function","return","export","local","echo","cd","source","set","unset"],
        "yaml": ["true","false","null"],
        "json": ["true","false","null"],
    ]

    /// Line-comment prefixes and block-comment pairs per language.
    private static let comments: [String: (line: [String], block: (String, String)?)] = [
        "python": (["#"], nil),
        "bash": (["#"], nil),
        "yaml": (["#"], nil),
        "toml": (["#"], nil),
        "swift": (["//"], ("/*", "*/")),
        "javascript": (["//"], ("/*", "*/")),
        "typescript": (["//"], ("/*", "*/")),
        "c": (["//"], ("/*", "*/")),
        "cpp": (["//"], ("/*", "*/")),
        "java": (["//"], ("/*", "*/")),
        "kotlin": (["//"], ("/*", "*/")),
        "rust": (["//"], ("/*", "*/")),
        "objectivec": (["//"], ("/*", "*/")),
        "sql": (["--"], ("/*", "*/")),
    ]

    private static let stringDelimiters: [String: [Character]] = [
        "python": ["\"", "'"], "swift": ["\""], "javascript": ["\"", "'", "`"],
        "typescript": ["\"", "'", "`"], "c": ["\"", "'"], "cpp": ["\"", "'"],
        "java": ["\"", "'"], "kotlin": ["\"", "'"], "rust": ["\""],
        "bash": ["\"", "'"], "sql": ["'", "\""], "yaml": ["\"", "'"],
        "json": ["\""], "toml": ["\"", "'"], "objectivec": ["\""],
    ]

    /// Colour runs for a code block. Returns an attributed string whose
    /// characters are exactly `code` — the caller asserts that in tests.
    static func highlight(_ code: String, language: String?) -> AttributedString {
        let plain = NSMutableAttributedString(
            string: code,
            attributes: [.foregroundColor: NSColor(CodeTheme.plain)])
        guard let language = canonical(language), keywords[language] != nil
                || comments[language] != nil else {
            return AttributedString(plain)
        }

        let ns = code as NSString
        let length = ns.length
        var i = 0
        let lineComments = comments[language]?.line ?? []
        let blockComment = comments[language]?.block
        let quotes = Set(stringDelimiters[language] ?? [])

        while i < length {
            let ch = ns.character(at: i)

            // Block comment
            if let (open, close) = blockComment,
               matches(ns, i, open) {
                let end = find(ns, from: i + open.utf16.count, close)
                let range = NSRange(location: i, length: end - i)
                plain.addAttribute(.foregroundColor, value: NSColor(CodeTheme.comment), range: range)
                i = end
                continue
            }

            // Line comment
            if let line = lineComments.first(where: { matches(ns, i, $0) }) {
                let end = find(ns, from: i, "\n")
                let range = NSRange(location: i, length: end - i)
                plain.addAttribute(.foregroundColor, value: NSColor(CodeTheme.comment), range: range)
                i = end
                continue
            }

            // String literal
            if let scalar = UnicodeScalar(ch), quotes.contains(Character(scalar)) {
                let quote = Character(scalar)
                var j = i + 1
                while j < length {
                    let c = ns.character(at: j)
                    if c == 0x5C { j += 2; continue }        // backslash escape
                    if c == ch { j += 1; break }
                    if Character(UnicodeScalar(c) ?? " ") == "\n" && quote != "`" {
                        break                                 // unterminated: stop at EOL
                    }
                    j += 1
                }
                let range = NSRange(location: i, length: min(j, length) - i)
                plain.addAttribute(.foregroundColor, value: NSColor(CodeTheme.string), range: range)
                i = j
                continue
            }

            // Number
            if isDigit(ch) {
                var j = i + 1
                while j < length, isDigit(ns.character(at: j)) || ns.character(at: j) == 0x2E {
                    j += 1
                }
                plain.addAttribute(.foregroundColor, value: NSColor(CodeTheme.number),
                                   range: NSRange(location: i, length: j - i))
                i = j
                continue
            }

            // Identifier / keyword
            if isIdentStart(ch) {
                var j = i + 1
                while j < length, isIdent(ns.character(at: j)) { j += 1 }
                let word = ns.substring(with: NSRange(location: i, length: j - i))
                if let set = keywords[language], set.contains(word) {
                    plain.addAttribute(.foregroundColor, value: NSColor(CodeTheme.keyword),
                                       range: NSRange(location: i, length: j - i))
                } else if j < length, ns.character(at: j) == 0x28 {   // '('
                    plain.addAttribute(.foregroundColor, value: NSColor(CodeTheme.function),
                                       range: NSRange(location: i, length: j - i))
                }
                i = j
                continue
            }

            i += 1
        }
        return AttributedString(plain)
    }

    // MARK: - Character helpers

    private static func matches(_ s: NSString, _ at: Int, _ needle: String) -> Bool {
        let n = needle as NSString
        guard at + n.length <= s.length else { return false }
        return s.substring(with: NSRange(location: at, length: n.length)) == needle
    }

    private static func find(_ s: NSString, from: Int, _ needle: String) -> Int {
        let n = needle as NSString
        guard from <= s.length else { return s.length }
        let found = s.range(of: needle,
                            options: [],
                            range: NSRange(location: from, length: s.length - from))
        return found.location == NSNotFound ? s.length : found.location
    }

    private static func isDigit(_ c: unichar) -> Bool { c >= 0x30 && c <= 0x39 }
    private static func isIdentStart(_ c: unichar) -> Bool {
        (c >= 0x41 && c <= 0x5A) || (c >= 0x61 && c <= 0x7A) || c == 0x5F
    }
    private static func isIdent(_ c: unichar) -> Bool {
        isIdentStart(c) || isDigit(c)
    }
}