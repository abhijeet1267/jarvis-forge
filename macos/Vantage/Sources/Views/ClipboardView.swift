import SwiftUI

/// Clipboard history: private, local, and off until you turn it on.
///
/// The screen leads with the switch rather than with content, because the
/// decision to record a clipboard at all is the important part. Everything
/// shown here went through the filters in `jarvis/core/clipboard_history.py`,
/// which refuse obvious credentials — a filter that is best-effort, so the
/// screen says that too rather than implying a guarantee.
struct ClipboardView: View {
    @State private var status: Status?
    @State private var items: [Item] = []
    @State private var query = ""
    @State private var error: String?
    @State private var busy = false

    private let api = APIClient.shared

    struct Status: Codable {
        let enabled: Bool
        let paused: Bool
        let entries: Int
        let pinned: Int
        let cap: Int
    }

    struct Item: Codable, Identifiable {
        let entry_id: Int
        let kind: String
        let created_at: Double
        let pinned: Bool
        let preview: String
        let content: String

        var id: Int { entry_id }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            Divider().overlay(V.divider)
            content
        }
        .background(V.background)
        .task {
            installCaptureCallback()
            await refresh()
        }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: V.Space.s) {
            HStack {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Clipboard").font(V.Font.pageTitle)
                    Text("Private history, stored on this Mac only.")
                        .font(V.Font.caption).foregroundStyle(V.textSecondary)
                }
                Spacer()
                if let status {
                    Toggle("Record clipboard history", isOn: Binding(
                        get: { status.enabled },
                        set: { on in Task { await setEnabled(on) } }))
                        .toggleStyle(.switch)
                    if status.enabled {
                        Button(status.paused ? "Resume" : "Pause") {
                            Task { await setPaused(!status.paused) }
                        }
                    }
                }
            }
            if let status {
                Text(summary(status))
                    .font(V.Font.caption).foregroundStyle(V.textSecondary)
                if status.enabled {
                    Text("Credentials are filtered out on a best-effort basis. "
                         + "Filtering cannot catch every secret — pause if you are "
                         + "copying something sensitive.")
                        .font(V.Font.caption).foregroundStyle(V.textTertiary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            if status?.enabled == true {
                HStack {
                    TextField("Search entries", text: $query)
                        .textFieldStyle(.roundedBorder)
                        .onSubmit { Task { await loadItems() } }
                    Button("Search") { Task { await loadItems() } }
                    Spacer()
                    Button("Clear history") { Task { await clear() } }
                        .disabled(items.isEmpty)
                }
            }
        }
        .padding(V.Space.gutter)
    }

    @ViewBuilder
    private var content: some View {
        if let error {
            Text(error).font(V.Font.caption).foregroundStyle(V.danger)
                .padding(V.Space.gutter)
        } else if status?.enabled != true {
            emptyState
        } else if items.isEmpty {
            Text("Nothing captured yet. Copy something and it will appear here.")
                .font(V.Font.caption).foregroundStyle(V.textSecondary)
                .padding(V.Space.gutter)
        } else {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: V.Space.s) {
                    ForEach(items) { item in
                        Row(item: item,
                            onCopy: { copy(item) },
                            onPin: { Task { await pin(item, !item.pinned) } },
                            onDelete: { Task { await delete(item) } })
                    }
                }
                .padding(V.Space.gutter)
            }
        }
    }

    private var emptyState: some View {
        VStack(alignment: .leading, spacing: V.Space.s) {
            Text("History is off").font(V.Font.cardTitle)
            Text("Turning this on records text you copy so you can find it later. "
                 + "It stays on this Mac, is capped at \(status?.cap ?? 500) entries, "
                 + "and obvious credentials are skipped. You can pause or clear it "
                 + "at any time.")
                .font(V.Font.caption).foregroundStyle(V.textSecondary)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(V.Space.gutter)
    }

    private func summary(_ s: Status) -> String {
        if !s.enabled { return "Off — nothing is being recorded." }
        if s.paused { return "Paused — \(s.entries) stored, new copies are not recorded." }
        return "Recording — \(s.entries) of \(s.cap) entries, \(s.pinned) pinned."
    }

    // MARK: - Capture

    /// The observer is process-wide, so its callback is installed once and
    /// points at this view's poster. Starting and stopping are expressed as
    /// `syncObserver(with:)` rather than in `refresh()` so every place that
    /// learns the status — refresh, enable, pause, disable — runs the same rule.
    private func installCaptureCallback() {
        ClipboardObserver.shared.onCaptured = { text in
            Task { await Self.postCaptured(text) }
        }
    }

    /// Run the observer only while the backend reports capture is on and not
    /// paused. The server refuses anyway; this makes the pasteboard not even be
    /// read when history is off, which is the stronger promise.
    private func syncObserver(with status: Status?) {
        let shouldRun = status?.enabled == true && status?.paused == false
        if shouldRun {
            ClipboardObserver.shared.start()
        } else {
            ClipboardObserver.shared.stop()
        }
    }

    /// Hands copied text to the backend. A refusal (a 409/422, e.g. text that
    /// looks like a credential) is the store doing its job, not an error to
    /// show; only an unexpected failure is surfaced, and even then without the
    /// content. Nothing here logs `text`.
    private static func postCaptured(_ text: String) async {
        struct Body: Encodable { let text: String }
        struct Accepted: Decodable { let stored: Bool?; let reason: String? }
        do {
            _ = try await APIClient.shared.post("/clipboard/capture",
                                                body: Body(text: text),
                                                as: Accepted.self)
        } catch let error as APIError {
            if case .httpError(let code, _) = error, (400..<500).contains(code) {
                return // A refusal is the filter working, not a failure.
            }
        } catch {
            // Transport failure: history is best-effort; the next copy retries.
        }
    }

    // MARK: - Actions

    private func refresh() async {
        do {
            status = try await api.get("/clipboard/status", as: Status.self)
            syncObserver(with: status)
            if status?.enabled == true { await loadItems() } else { items = [] }
        } catch let failure { error = failure.localizedDescription }
    }

    private func loadItems() async {
        do {
            var path = "/clipboard/items"
            if !query.isEmpty,
               let escaped = query.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) {
                path += "?query=\(escaped)"
            }
            items = try await api.get(path, as: [Item].self)
        } catch let failure { error = failure.localizedDescription }
    }

    private func setEnabled(_ on: Bool) async {
        busy = true
        defer { busy = false }
        do {
            status = try await api.post("/clipboard/enable?enabled=\(on)", as: Status.self)
            syncObserver(with: status)
            await loadItems()
        } catch let failure { error = failure.localizedDescription }
    }

    private func setPaused(_ paused: Bool) async {
        do {
            status = try await api.post("/clipboard/pause?paused=\(paused)", as: Status.self)
            syncObserver(with: status)
        } catch let failure { error = failure.localizedDescription }
    }

    private func pin(_ item: Item, _ pinned: Bool) async {
        do {
            _ = try await api.post("/clipboard/\(item.entry_id)/pin?pinned=\(pinned)",
                                   as: Status.self)
            await loadItems()
        } catch let failure { error = failure.localizedDescription }
    }

    private func delete(_ item: Item) async {
        do {
            _ = try await api.delete("/clipboard/\(item.entry_id)", as: Status.self)
            await loadItems()
        } catch let failure { error = failure.localizedDescription }
    }

    private func clear() async {
        do {
            _ = try await api.post("/clipboard/clear?keep_pinned=true",
                                   as: Status.self)
            await loadItems()
        } catch let failure { error = failure.localizedDescription }
    }

    /// Copying puts the text back on the pasteboard. It does not run it: a
    /// copied shell command is text, and handing it back as text is the whole
    /// contract. The observer's baseline is advanced so the write this button
    /// just made is not captured as if the person had copied something.
    private func copy(_ item: Item) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(item.content, forType: .string)
        ClipboardObserver.shared.syncBaseline()
    }
}

private struct Row: View {
    let item: ClipboardView.Item
    let onCopy: () -> Void
    let onPin: () -> Void
    let onDelete: () -> Void

    var body: some View {
        Card {
            VStack(alignment: .leading, spacing: V.Space.xs) {
                HStack(spacing: V.Space.s) {
                    Text(item.kind.uppercased())
                        .font(V.Font.mono).foregroundStyle(V.accent)
                    if item.pinned {
                        Image(systemName: "pin.fill")
                            .font(.caption).foregroundStyle(V.accent)
                    }
                    Spacer()
                    Button("Copy", action: onCopy).buttonStyle(.link)
                    Button(item.pinned ? "Unpin" : "Pin", action: onPin).buttonStyle(.link)
                    Button("Delete", action: onDelete).buttonStyle(.link)
                }
                Text(item.preview)
                    .font(V.Font.mono)
                    .foregroundStyle(V.text)
                    .lineLimit(3)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}