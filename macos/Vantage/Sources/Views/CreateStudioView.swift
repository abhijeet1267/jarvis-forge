import SwiftUI
import AppKit
import Foundation

/// Create Studio: the screen that makes real generative output reachable.
///
/// Before this view there were zero Swift call sites for `project_brain`,
/// `generative_canvas`, `write_document` or `write_presentation`. Those
/// capabilities existed only in Python. This is the door.
///
/// Three tabs, each driving one real surface:
///   * **Document** — `POST /generative/document` writes a real `.docx`.
///   * **Presentation** — `POST /generative/presentation` writes a real `.pptx`.
///   * **Canvas** — `POST /canvas/validate` + `POST /canvas/run` render and run a
///     generative-canvas document, inputs and all.
///
/// Two rules shape the code:
///
/// 1. **Every control calls a real endpoint.** There is no decorative button
///    and no client-side "sample result". The path, the validity and the
///    computed value shown are what the backend returned.
/// 2. **A failure is shown, never swallowed.** A `422`, a transport error, or
///    the backend's own `ok: false` with a `reason` all surface in a `Notice`
///    the person can read. The document route writes *nothing* when no model
///    is reachable, and this screen says exactly that instead of implying a
///    file exists.
///
/// The canvas tab is document-driven on purpose. The backend exposes
/// `/canvas/validate` and `/canvas/run` — not a "question in, nodes out" route —
/// so the person authors (or pastes) a canvas document, validates it against
/// the server, and runs its calculator against live input values. Rendering the
/// parsed nodes is a view concern; validity and arithmetic stay on the server.
struct CreateStudioView: View {
    private let api = APIClient.shared

    @State private var tab: CreateStudioTab = .document

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            PageHeader(
                title: "Create Studio",
                subtitle: "Generate real documents, decks and interactive canvases."
            )
            .padding(V.Space.gutter)

            Divider().overlay(V.divider)

            HStack {
                Picker("", selection: $tab) {
                    ForEach(CreateStudioTab.allCases) { item in
                        Text(item.title).tag(item)
                    }
                }
                .pickerStyle(.segmented)
                .labelsHidden()
                .frame(maxWidth: 360)
                Spacer()
            }
            .padding(.horizontal, V.Space.gutter)
            .padding(.top, V.Space.m)

            ScrollView {
                Group {
                    switch tab {
                    case .document:     CSDocumentTab()
                    case .presentation: CSPresentationTab()
                    case .canvas:       CSCanvasTab()
                    case .knowledge:    CSKnowledgeTab()
                    }
                }
                .padding(V.Space.gutter)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .background(V.background)
    }
}

private enum CreateStudioTab: String, CaseIterable, Identifiable {
    case document, presentation, canvas, knowledge

    var id: String { rawValue }

    var title: String {
        switch self {
        case .document: return "Document"
        case .presentation: return "Presentation"
        case .canvas: return "Canvas"
        case .knowledge: return "Knowledge"
        }
    }
}

// MARK: - Response shapes
//
// Each Codable type is local to this file, defined against the routes this
// view actually calls. The document/presentation routes answer `{ok, path,
// reason}` on failure and `{ok, path, bytes, problems}` on success; both
// `reason` and `error` are accepted so a wording change on either side does not
// silently produce an empty message.

private struct CSGeneratedArtifact: Decodable {
    let ok: Bool
    let path: String?
    let bytes: Int?
    let problems: [String]?
    let error: String?
    let reason: String?

    /// The one human-readable reason the backend gave for a refusal, if any.
    var failureReason: String? {
        if let reason, !reason.isEmpty { return reason }
        if let error, !error.isEmpty { return error }
        return nil
    }
}

private struct CSCanvasValidateResult: Decodable {
    let valid: Bool
    let problems: [String]?
}

private struct CSCanvasRunResult: Decodable {
    let node_id: String?
    let value: Double?
    let inputs: [String: Double]?
    // Forward-compatible with the written contract's `values: {name: number}`.
    let values: [String: Double]?
    let error: String?
}

// MARK: - Request bodies

private struct CSDocumentRequest: Encodable {
    let title: String
    let prompt: String
    let sections: [String]
}

private struct CSPresentationRequest: Encodable {
    let title: String
    let prompt: String
    let slides: [String]
}

/// The canvas document is sent as the caller authored it, wrapped so the JSON
/// object round-trips unchanged. `AnyCodable` is the module's existing bridge
/// for shape-varying JSON (`APIModels.swift`); it is not redefined here.
private struct CSCanvasValidateRequest: Encodable {
    let document: AnyCodable
}

private struct CSCanvasRunRequest: Encodable {
    let document: AnyCodable
    let inputs: [String: Double]
}

// MARK: - Document tab

private struct CSDocumentTab: View {
    private let api = APIClient.shared

    @State private var title = ""
    @State private var prompt = ""
    @State private var sectionsText = "Overview, Details, Next steps"

    @State private var result: CSGeneratedArtifact?
    @State private var error: String?
    @State private var working = false

    private var sections: [String] {
        sectionsText.split(separator: ",")
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
    }

    private var canGenerate: Bool {
        !title.trimmingCharacters(in: .whitespaces).isEmpty
            && !sections.isEmpty && !working
    }

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.l) {
            Card {
                VStack(alignment: .leading, spacing: V.Space.m) {
                    VField(label: "Title", placeholder: "Quarterly reliability review", text: $title)
                    multilineField("Prompt", placeholder: "What should the report cover?", text: $prompt)
                    VField(label: "Sections (comma-separated)",
                           placeholder: "Overview, Details, Next steps", text: $sectionsText)
                    HStack(spacing: V.Space.s) {
                        Button(working ? "Generating…" : "Generate report") {
                            Task { await generate() }
                        }
                        .buttonStyle(VPrimaryButtonStyle())
                        .disabled(!canGenerate)
                        if working { ProgressView().controlSize(.small) }
                        Spacer()
                    }
                }
            }
            resultView
        }
    }

    @ViewBuilder
    private var resultView: some View {
        if let error {
            Notice(kind: .error, message: error)
        } else if let result {
            CSArtifactCard(result: result,
                         successLabel: "Report written",
                         failureLabel: "No report was written")
        }
    }

    private func generate() async {
        error = nil
        result = nil
        working = true
        defer { working = false }
        let request = CSDocumentRequest(title: title, prompt: prompt, sections: sections)
        do {
            let answer = try await api.post("/generative/document",
                                            body: request,
                                            timeout: 120,
                                            as: CSGeneratedArtifact.self)
            if answer.ok {
                result = answer
            } else {
                // A refusal is a real answer: the backend wrote nothing and
                // said why. Show the why, not a generic failure.
                error = answer.failureReason ?? "The backend declined to generate a document."
            }
        } catch {
            self.error = error.localizedDescription
        }
    }
}

// MARK: - Presentation tab

private struct CSPresentationTab: View {
    private let api = APIClient.shared

    @State private var title = ""
    @State private var prompt = ""
    @State private var slideCount = 5

    @State private var result: CSGeneratedArtifact?
    @State private var error: String?
    @State private var working = false

    private var slides: [String] {
        (1...max(1, slideCount)).map { "Slide \($0)" }
    }

    private var canGenerate: Bool {
        !title.trimmingCharacters(in: .whitespaces).isEmpty && !working
    }

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.l) {
            Card {
                VStack(alignment: .leading, spacing: V.Space.m) {
                    VField(label: "Title", placeholder: "Reliability roadmap", text: $title)
                    multilineField("Prompt", placeholder: "What should the deck argue?", text: $prompt)
                    Stepper(value: $slideCount, in: 1...20) {
                        Text("Slides: \(slideCount)")
                            .font(V.Font.body)
                            .foregroundStyle(V.text)
                    }
                    HStack(spacing: V.Space.s) {
                        Button(working ? "Generating…" : "Generate deck") {
                            Task { await generate() }
                        }
                        .buttonStyle(VPrimaryButtonStyle())
                        .disabled(!canGenerate)
                        if working { ProgressView().controlSize(.small) }
                        Spacer()
                    }
                }
            }
            resultView
        }
    }

    @ViewBuilder
    private var resultView: some View {
        if let error {
            Notice(kind: .error, message: error)
        } else if let result {
            CSArtifactCard(result: result,
                         successLabel: "Deck written",
                         failureLabel: "No deck was written")
        }
    }

    private func generate() async {
        error = nil
        result = nil
        working = true
        defer { working = false }
        let request = CSPresentationRequest(title: title, prompt: prompt, slides: slides)
        do {
            let answer = try await api.post("/generative/presentation",
                                            body: request,
                                            timeout: 120,
                                            as: CSGeneratedArtifact.self)
            if answer.ok {
                result = answer
            } else {
                error = answer.failureReason ?? "The backend declined to generate a deck."
            }
        } catch {
            self.error = error.localizedDescription
        }
    }
}

// MARK: - Canvas tab

private struct CSCanvasTab: View {
    private let api = APIClient.shared

    /// A small, valid canvas the person can edit or replace. This is *input* —
    /// the server validates it and computes the calculator; nothing here is a
    /// displayed result.
    private let starterDocument = """
    {
      "version": 1,
      "title": "Trip budget",
      "nodes": [
        { "id": "title1", "type": "heading", "props": { "value": "Trip budget", "level": 1 } },
        { "id": "intro", "type": "text", "props": { "value": "Edit the inputs; the total recomputes." } },
        { "id": "nights", "type": "input_number", "props": { "label": "Nights", "value": 3, "min": 0, "max": 60 } },
        { "id": "nightly", "type": "input_number", "props": { "label": "Cost per night", "value": 120, "min": 0 } },
        { "id": "total", "type": "calculator", "props": { "label": "Total", "expression": "nights * nightly" } },
        { "id": "costs", "type": "table", "props": { "columns": ["Item", "Amount"], "rows": [["Lodging", "computed by the calculator"]] } }
      ]
    }
    """

    @State private var documentText: String = ""
    @State private var parsed: [String: Any]?
    @State private var inputValues: [String: String] = [:]

    @State private var valid: Bool?
    @State private var problems: [String] = []
    @State private var error: String?
    @State private var working = false

    @State private var runValue: Double?
    @State private var runNodeID: String?
    @State private var runError: String?

    init() {
        _documentText = State(initialValue: starterDocument)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.l) {
            Card {
                VStack(alignment: .leading, spacing: V.Space.s) {
                    Text("Canvas document")
                        .font(V.Font.label)
                        .foregroundStyle(V.textSecondary)
                    TextEditor(text: $documentText)
                        .font(V.Font.monoBody)
                        .frame(minHeight: 160)
                        .padding(6)
                        .background(V.surface, in: RoundedRectangle(cornerRadius: V.Radius.control))
                        .overlay(
                            RoundedRectangle(cornerRadius: V.Radius.control)
                                .strokeBorder(V.border, lineWidth: 1))
                    HStack(spacing: V.Space.s) {
                        Button(working ? "Generating…" : "Generate") {
                            Task { await generate() }
                        }
                        .buttonStyle(VPrimaryButtonStyle())
                        .disabled(working)
                        if working { ProgressView().controlSize(.small) }
                        Spacer()
                    }
                }
            }

            if let error {
                Notice(kind: .error, message: error)
            }
            if valid == false && !problems.isEmpty {
                Card(tone: .danger) {
                    VStack(alignment: .leading, spacing: V.Space.xs) {
                        Text("The document is not valid")
                            .font(V.Font.cardTitle).foregroundStyle(V.danger)
                        ForEach(problems, id: \.self) { problem in
                            Text("• \(problem)")
                                .font(V.Font.caption).foregroundStyle(V.text)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
            }

            if let parsed, valid == true {
                renderedCanvas(parsed)
            }
        }
    }

    // MARK: Generation + run

    private func generate() async {
        error = nil
        problems = []
        valid = nil
        runValue = nil
        runNodeID = nil
        runError = nil
        parsed = nil

        guard let any = parseDocument() else { return }  // sets `error`
        parsed = any
        working = true
        defer { working = false }

        do {
            let body = CSCanvasValidateRequest(document: AnyCodable(any))
            let answer = try await api.post("/canvas/validate",
                                            body: body,
                                            timeout: 30,
                                            as: CSCanvasValidateResult.self)
            valid = answer.valid
            problems = answer.problems ?? []
            if answer.valid {
                seedInputs(from: any)
                if hasCalculator(any) { await run() }
            }
        } catch {
            self.error = error.localizedDescription
        }
    }

    /// Parse the edited text into a JSON object. A parse failure is the
    /// person's input problem and is reported as such — no server call is made
    /// with a document that is not even JSON.
    private func parseDocument() -> [String: Any]? {
        guard let data = documentText.data(using: .utf8) else {
            error = "The document could not be read as text."
            return nil
        }
        do {
            let object = try JSONSerialization.jsonObject(with: data)
            guard let dict = object as? [String: Any] else {
                error = "A canvas document must be a JSON object with a \"nodes\" list."
                return nil
            }
            return dict
        } catch {
            self.error = "Not valid JSON: \(error.localizedDescription)"
            return nil
        }
    }

    private func seedInputs(from doc: [String: Any]) {
        var seeded: [String: String] = [:]
        for node in nodes(in: doc) where nodeType(node) == "input_number" || nodeType(node) == "slider" {
            guard let id = node["id"] as? String else { continue }
            let props = node["props"] as? [String: Any] ?? [:]
            let start = number(props["value"]) ?? number(props["min"]) ?? 0
            seeded[id] = trimmedNumber(start)
        }
        inputValues = seeded
    }

    private func run() async {
        guard let doc = parsed else { return }
        let inputs = inputValues.compactMapValues { Double($0.trimmingCharacters(in: .whitespaces)) }
        do {
            let body = CSCanvasRunRequest(document: AnyCodable(doc), inputs: inputs)
            let answer = try await api.post("/canvas/run",
                                            body: body,
                                            timeout: 30,
                                            as: CSCanvasRunResult.self)
            runValue = answer.value ?? answer.values?.values.first
            runNodeID = answer.node_id
            runError = answer.error
        } catch {
            // A 422 here (bad input, unknown node) is a real, reportable state.
            runError = error.localizedDescription
        }
    }

    // MARK: Rendering

    private func renderedCanvas(_ doc: [String: Any]) -> some View {
        Card {
            VStack(alignment: .leading, spacing: V.Space.m) {
                if let title = doc["title"] as? String, !title.isEmpty {
                    Text(title).font(V.Font.cardTitle).foregroundStyle(V.text)
                }
                ForEach(Array(nodes(in: doc).enumerated()), id: \.offset) { _, node in
                    nodeView(node)
                }
                if let runError {
                    Notice(kind: .error, message: runError)
                }
            }
        }
    }

    @ViewBuilder
    private func nodeView(_ node: [String: Any]) -> some View {
        let props = node["props"] as? [String: Any] ?? [:]
        switch nodeType(node) {
        case "heading":
            let level = Int(number(props["level"]) ?? 1)
            Text(string(props["value"]) ?? "")
                .font(level <= 1 ? V.Font.cardTitle
                      : level == 2 ? V.Font.label
                      : V.Font.caption.weight(.semibold))
                .foregroundStyle(V.text)
        case "text":
            Text(string(props["value"]) ?? "")
                .font(V.Font.body)
                .foregroundStyle(V.textSecondary)
                .fixedSize(horizontal: false, vertical: true)
        case "table":
            tableView(props)
        case "input_number", "slider":
            inputView(node: node, props: props)
        case "calculator":
            calculatorView(node: node, props: props)
        default:
            Text("(unsupported node: \(nodeType(node) ?? "?"))")
                .font(V.Font.caption)
                .foregroundStyle(V.textTertiary)
        }
    }

    @ViewBuilder
    private func tableView(_ props: [String: Any]) -> some View {
        let columns = stringList(props["columns"]) ?? []
        let rows = stringRows(props["rows"]) ?? []
        VStack(alignment: .leading, spacing: 0) {
            if !columns.isEmpty {
                HStack(spacing: V.Space.s) {
                    ForEach(Array(columns.enumerated()), id: \.offset) { _, column in
                        Text(column)
                            .font(V.Font.caption.weight(.semibold))
                            .foregroundStyle(V.textTertiary)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
                .padding(.vertical, V.Space.xs)
                Divider().overlay(V.divider)
            }
            ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
                HStack(spacing: V.Space.s) {
                    ForEach(Array(row.enumerated()), id: \.offset) { _, cell in
                        Text(cell)
                            .font(V.Font.body)
                            .foregroundStyle(V.text)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
                .padding(.vertical, V.Space.xs)
            }
        }
        .padding(V.Space.s)
        .background(V.surfaceAlt, in: RoundedRectangle(cornerRadius: V.Radius.control))
    }

    @ViewBuilder
    private func inputView(node: [String: Any], props: [String: Any]) -> some View {
        let id = node["id"] as? String ?? ""
        let label = string(props["label"]) ?? "Input"
        VStack(alignment: .leading, spacing: V.Space.xs) {
            Text(label).font(V.Font.label).foregroundStyle(V.textSecondary)
            TextField("", text: Binding(
                get: { inputValues[id] ?? "" },
                set: { newValue in
                    inputValues[id] = newValue
                    // Every edit feeds a fresh recompute on the server.
                    Task { await run() }
                }
            ))
            .textFieldStyle(.plain)
            .font(V.Font.body)
            .padding(.horizontal, V.Space.m)
            .padding(.vertical, 7)
            .background(V.surface, in: RoundedRectangle(cornerRadius: V.Radius.control))
            .overlay(
                RoundedRectangle(cornerRadius: V.Radius.control)
                    .strokeBorder(V.border, lineWidth: 1))
            .frame(maxWidth: 220)
        }
    }

    @ViewBuilder
    private func calculatorView(node: [String: Any], props: [String: Any]) -> some View {
        let id = node["id"] as? String ?? ""
        let label = string(props["label"]) ?? "Result"
        let expression = string(props["expression"]) ?? ""
        HStack(alignment: .firstTextBaseline, spacing: V.Space.s) {
            Text(label).font(V.Font.label).foregroundStyle(V.textSecondary)
            Text(expression).font(V.Font.mono).foregroundStyle(V.textTertiary)
            Spacer()
            if runNodeID == id, let runValue {
                Text(trimmedNumber(runValue))
                    .font(V.Font.cardTitle)
                    .foregroundStyle(V.goldText)
            } else {
                Text("—").font(V.Font.body).foregroundStyle(V.textDisabled)
            }
        }
        .padding(.vertical, V.Space.xs)
    }

    // MARK: Node helpers

    private func nodes(in doc: [String: Any]) -> [[String: Any]] {
        (doc["nodes"] as? [[String: Any]]) ?? []
    }

    private func nodeType(_ node: [String: Any]) -> String? {
        node["type"] as? String
    }

    private func hasCalculator(_ doc: [String: Any]) -> Bool {
        nodes(in: doc).contains { nodeType($0) == "calculator" }
    }

    private func string(_ any: Any?) -> String? { any as? String }

    /// JSON numbers arrive as `NSNumber`; `doubleValue` covers Int and Double.
    private func number(_ any: Any?) -> Double? { (any as? NSNumber)?.doubleValue }

    private func stringList(_ any: Any?) -> [String]? {
        (any as? [Any])?.compactMap { $0 as? String }
    }

    private func stringRows(_ any: Any?) -> [[String]]? {
        (any as? [Any])?.map { row in
            (row as? [Any])?.compactMap { $0 as? String } ?? []
        }
    }

    /// Whole numbers read without a trailing ".0".
    private func trimmedNumber(_ value: Double) -> String {
        value == value.rounded() ? String(Int(value)) : String(value)
    }
}

// MARK: - Shared small views

/// A labelled multi-line text area matching `VField`'s chrome.
private func multilineField(_ label: String, placeholder: String,
                            text: Binding<String>) -> some View {
    VStack(alignment: .leading, spacing: V.Space.xs) {
        Text(label).font(V.Font.label).foregroundStyle(V.textSecondary)
        TextEditor(text: text)
            .font(V.Font.body)
            .frame(height: 90)
            .padding(6)
            .background(V.surface, in: RoundedRectangle(cornerRadius: V.Radius.control))
            .overlay(
                RoundedRectangle(cornerRadius: V.Radius.control)
                    .strokeBorder(V.border, lineWidth: 1))
            .overlay(alignment: .topLeading) {
                if text.wrappedValue.isEmpty {
                    Text(placeholder)
                        .font(V.Font.body)
                        .foregroundStyle(V.textTertiary)
                        .padding(.horizontal, V.Space.m)
                        .padding(.vertical, 12)
                        .allowsHitTesting(false)
                }
            }
    }
}

/// The result of a document/presentation generation: the real path, an Open
/// button that actually opens it, or the writer's own problems.
private struct CSArtifactCard: View {
    let result: CSGeneratedArtifact
    let successLabel: String
    let failureLabel: String

    @State private var openError: String?

    var body: some View {
        Card(tone: result.ok ? .plain : .danger) {
            VStack(alignment: .leading, spacing: V.Space.s) {
                HStack(alignment: .firstTextBaseline, spacing: V.Space.s) {
                    StatusPill(kind: result.ok ? .connected : .error,
                               text: result.ok ? successLabel : failureLabel)
                    Spacer()
                    if let bytes = result.bytes, bytes > 0 {
                        Text(ByteCountFormatter.string(fromByteCount: Int64(bytes),
                                                       countStyle: .file))
                            .font(V.Font.mono).foregroundStyle(V.textTertiary)
                    }
                }

                if result.ok, let path = result.path, !path.isEmpty {
                    Text(path)
                        .font(V.Font.monoBody)
                        .foregroundStyle(V.text)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                    HStack(spacing: V.Space.s) {
                        Button("Open") { open(path) }
                            .buttonStyle(VPrimaryButtonStyle())
                        Button("Reveal in Finder") {
                            NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
                        }
                        .buttonStyle(VSecondaryButtonStyle())
                        Spacer()
                    }
                } else {
                    Text(result.failureReason ?? "The backend returned no file and no reason.")
                        .font(V.Font.body)
                        .foregroundStyle(V.text)
                        .fixedSize(horizontal: false, vertical: true)
                }

                if let problems = result.problems, !problems.isEmpty {
                    VStack(alignment: .leading, spacing: V.Space.xxs) {
                        ForEach(problems, id: \.self) { problem in
                            Text("• \(problem)")
                                .font(V.Font.caption)
                                .foregroundStyle(V.warning)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }

                if let openError {
                    Text(openError)
                        .font(V.Font.caption)
                        .foregroundStyle(V.danger)
                }
            }
        }
    }

    private func open(_ path: String) {
        openError = nil
        if !NSWorkspace.shared.open(URL(fileURLWithPath: path)) {
            openError = "Could not open \(path). The file may have been moved."
        }
    }
}

/// Ask questions about files you choose, with real citations.
///
/// The Project Brain existed with a working `/brain/index` and `/brain/ask`
/// route and no way to reach either — an independent review caught that it was
/// API-only. This is that UI. Two steps, deliberately separated: indexing is an
/// explicit act with an explicit file list, and asking is only possible once
/// something is indexed, so an empty index cannot produce a confident answer
/// about nothing.
private struct CSKnowledgeTab: View {
    private let api = APIClient.shared

    @State private var paths = ""
    @State private var indexID: String?
    @State private var question = ""
    @State private var answer: CSBrainAnswer?
    @State private var error: String?
    @State private var busy = false

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.m) {
            Text("Index files").font(V.Font.cardTitle)
            Text("List one path per line. Only these files are read — nothing is discovered implicitly.")
                .font(V.Font.caption).foregroundStyle(V.textSecondary)
                .fixedSize(horizontal: false, vertical: true)
            TextEditor(text: $paths)
                .font(V.Font.mono)
                .frame(minHeight: 80)
                .overlay(RoundedRectangle(cornerRadius: 6).stroke(V.divider))
            HStack {
                Button(busy ? "Indexing…" : "Index these files") { Task { await index() } }
                    .disabled(busy)
                if let indexID {
                    Text("indexed: \(indexID)").font(V.Font.mono)
                        .foregroundStyle(V.textSecondary)
                }
            }

            Divider().overlay(V.divider)

            Text("Ask").font(V.Font.cardTitle)
            HStack {
                TextField("What does this project implement?", text: $question)
                    .textFieldStyle(.roundedBorder)
                Button("Ask") { Task { await ask() } }
                    .disabled(indexID == nil || busy || question.isEmpty)
            }

            if let error {
                Text(error).font(V.Font.caption).foregroundStyle(V.danger)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if let answer {
                // The route is retrieval: it either matched the indexed text or it
                // did not, and that verdict is shown plainly. When it matched, the
                // excerpts it returned are quoted verbatim with their real
                // `path:line-line` citations -- nothing is synthesised.
                Text(answer.matched ? "MATCHED" : "INSUFFICIENT")
                    .font(V.Font.mono).foregroundStyle(V.textTertiary)
                if !answer.citations.isEmpty {
                    Text("Sources").font(V.Font.caption).foregroundStyle(V.textSecondary)
                    ForEach(answer.citations, id: \.self) { cite in
                        Text(cite).font(V.Font.mono).foregroundStyle(V.accent)
                    }
                }
                ForEach(Array(answer.answerChunks.enumerated()), id: \.offset) { _, chunk in
                    Text(chunk).font(V.Font.monoBody).foregroundStyle(V.text)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if !answer.note.isEmpty {
                    Text(answer.note).font(V.Font.caption).foregroundStyle(V.textTertiary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    private var selectedPaths: [String] {
        paths.split(whereSeparator: \.isNewline).map(String.init)
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
    }

    struct Indexed: Decodable { let index_id: String }
    struct AskBody: Encodable { let index_id: String; let question: String }

    private func index() async {
        busy = true; error = nil; answer = nil
        defer { busy = false }
        // Report an empty selection instead of sending `paths: []` (which the
        // route refuses with 422) -- a disabled-looking button that silently
        // does nothing is the "inert control" this screen must not have.
        guard !selectedPaths.isEmpty else {
            error = "Add at least one file or directory path to index."
            return
        }
        do {
            let r: Indexed = try await api.post("/brain/index",
                                                body: ["paths": selectedPaths],
                                                as: Indexed.self)
            indexID = r.index_id
        } catch let failure { error = failure.localizedDescription }
    }

    private func ask() async {
        busy = true; error = nil
        defer { busy = false }
        guard let indexID else { return }
        do {
            answer = try await api.post("/brain/ask",
                                        body: AskBody(index_id: indexID, question: question),
                                        as: CSBrainAnswer.self)
        } catch let failure { error = failure.localizedDescription }
    }
}

private struct CSBrainAnswer: Decodable {
    /// What `/brain/ask` actually returns: `ProjectBrain.ask(...).as_dict()`.
    /// ``matched`` is the honesty flag -- false means nothing matched and both
    /// lists are empty. ``answerChunks`` hold the file's own text, and each
    /// ``citations[i]`` is the ``path:start-end`` span that chunk came from.
    /// (The `mode`/`answered`/`text` fields belong to `jarvis.core.brain_answer`,
    /// a synthesis module that is wired to no route; decoding them here would
    /// make every answer fail to decode.)
    let matched: Bool
    let note: String
    let citations: [String]
    let answerChunks: [String]

    private enum CodingKeys: String, CodingKey {
        case matched, note, citations
        case answerChunks = "answer_chunks"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        matched = try c.decode(Bool.self, forKey: .matched)
        note = try c.decodeIfPresent(String.self, forKey: .note) ?? ""
        citations = try c.decodeIfPresent([String].self, forKey: .citations) ?? []
        answerChunks = try c.decodeIfPresent([String].self, forKey: .answerChunks) ?? []
    }
}
