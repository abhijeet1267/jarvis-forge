import SwiftUI

/// The retained conversation list beside JARVIS.
///
/// Loads lazily: the list endpoint returns metadata only, and a conversation's
/// messages are fetched when it is opened. A technical user can accumulate years
/// of conversation, and loading every message of every conversation to draw a
/// sidebar would make opening the app slower the longer it has been used -- the
/// opposite of what a history feature should do.
///
/// Grouping is by the dates the server reports, not by a client-side guess about
/// "today": the sidebar and the backend must agree about which day a
/// conversation happened on, and only one of them knows the stored timestamp.
struct ConversationSidebar: View {

    /// The conversation the person picked, or nil for a new one.
    @Binding var selectedId: String?

    @State private var conversations: [APIModels.ConversationSummary] = []
    @State private var isLoading = true
    @State private var errorMessage: String?
    @State private var searchText = ""
    @State private var pendingRename: APIModels.ConversationSummary?
    @State private var renameText = ""
    @State private var showArchived = false
    @State private var pendingDelete: APIModels.ConversationSummary?

    private let api = APIClient.shared

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header

            ScrollView {
                LazyVStack(alignment: .leading, spacing: 2) {
                    if isLoading && conversations.isEmpty {
                        ProgressView().padding(.top, V.Space.m)
                    } else if let error = errorMessage {
                        ErrorBanner(message: error, retry: { Task { await load() } })
                            .padding(.horizontal, V.Space.xs)
                    } else if groups.isEmpty {
                        emptyState
                    } else {
                        ForEach(groups, id: \.title) { group in
                            Text(group.title)
                                .font(.caption2.weight(.semibold))
                                .foregroundStyle(V.textSecondary)
                                .padding(.top, V.Space.s)
                                .padding(.horizontal, V.Space.xxs)
                            ForEach(group.items) { conversation in
                                row(conversation)
                            }
                        }
                    }
                }
                .padding(.horizontal, V.Space.xs)
                .padding(.bottom, V.Space.m)
            }
        }
        .frame(minWidth: 200, idealWidth: 232, maxWidth: 300)
        .background(V.surface.opacity(0.4))
        .task { await load() }
        .onChange(of: searchText) { _ in Task { await load() } }
    }

    // MARK: - Pieces

    private var header: some View {
        VStack(spacing: V.Space.xs) {
            Button {
                selectedId = nil
            } label: {
                Label("New conversation", systemImage: "square.and.pencil")
                    .frame(maxWidth: .infinity, alignment: .leading)
            }
            // Was `.borderedProminent`, which is the system accent — on this
            // Mac that is iOS blue, so the single most prominent control in the
            // Command Centre was the one colour Aurora does not use. The shared
            // primary style is the classic-gold action.
            .buttonStyle(VPrimaryButtonStyle(fullWidth: true))
            .controlSize(.small)

            TextField("Search conversations", text: $searchText)
                .textFieldStyle(.roundedBorder)
                .controlSize(.small)

            Toggle("Archived", isOn: $showArchived)
                .toggleStyle(.checkbox)
                .font(.caption2)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.horizontal, V.Space.xs)
        .padding(.vertical, V.Space.s)
    }

    private var emptyState: some View {
        Text(searchText.isEmpty
             ? "No conversations yet. Say something and it will be kept here."
             : "No retained conversation matches “\(searchText)”.")
            .font(.caption)
            .foregroundStyle(V.textSecondary)
            .padding(.top, V.Space.m)
            .padding(.horizontal, V.Space.xxs)
    }

    private func row(_ conversation: APIModels.ConversationSummary) -> some View {
        Button {
            selectedId = conversation.id
        } label: {
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 4) {
                    if conversation.pinned == true {
                        Image(systemName: "pin.fill")
                            .font(.caption2)
                            .foregroundStyle(V.accent)
                    }
                    Text(conversation.title?.isEmpty == false
                         ? conversation.title! : "Untitled conversation")
                        .font(.caption.weight(selectedId == conversation.id ? .semibold : .regular))
                        .lineLimit(1)
                }
                HStack(spacing: 4) {
                    if let when = conversation.last_activity {
                        Text(Self.shortDate(when))
                            .font(.caption2)
                            .foregroundStyle(V.textSecondary)
                    }
                    if let preview = conversation.preview, !preview.isEmpty {
                        Text(preview)
                            .font(.caption2)
                            .foregroundStyle(V.textSecondary)
                            .lineLimit(1)
                    }
                }
                if let project = conversation.project_id, !project.isEmpty {
                    Text(project)
                        .font(.caption2)
                        .foregroundStyle(V.accent.opacity(0.8))
                        .lineLimit(1)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.vertical, 3)
            .padding(.horizontal, 4)
            .background(
                RoundedRectangle(cornerRadius: 4)
                    .fill(selectedId == conversation.id ? V.accent.opacity(0.12) : .clear))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .contextMenu {
            Button("Rename…") {
                pendingRename = conversation
                renameText = conversation.title ?? ""
            }
            Divider()
            Button(conversation.pinned == true ? "Unpin" : "Pin") {
                Task { await setPinned(conversation, !(conversation.pinned ?? false)) }
            }
            Button(conversation.archived == true ? "Unarchive" : "Archive") {
                Task { await setArchived(conversation, !(conversation.archived ?? false)) }
            }
            Divider()
            Menu("Export") {
                Button("Markdown…") { Task { await export(conversation, format: "markdown") } }
                Button("JSON…") { Task { await export(conversation, format: "json") } }
                Button("Plain text…") { Task { await export(conversation, format: "text") } }
            }
            Divider()
            Button("Delete…", role: .destructive) { pendingDelete = conversation }
        }
        .sheet(item: $pendingRename) { target in
            RenameConversationSheet(
                title: $renameText,
                onCancel: { pendingRename = nil },
                onSave: { newTitle in
                    pendingRename = nil
                    Task { await rename(target, to: newTitle) }
                })
        }
        .confirmationDialog(
            "Delete this conversation?",
            isPresented: Binding(
                get: { pendingDelete?.id == conversation.id },
                set: { if !$0 { pendingDelete = nil } }),
            presenting: conversation
        ) { target in
            // Two distinct operations, stated as such. Removing a sidebar entry
            // is not the same request as destroying what was said, and offering
            // only the destructive one would answer a question nobody asked.
            Button("Remove from list, keep messages") {
                Task { await delete(target, mode: "record") }
            }
            Button("Delete conversation and messages", role: .destructive) {
                Task { await delete(target, mode: "all") }
            }
            Button("Cancel", role: .cancel) { pendingDelete = nil }
        } message: { _ in
            Text("Keeping the messages removes it from this list but retains what was said.")
        }
    }

    // MARK: - Grouping

    private struct Group { let title: String; let items: [APIModels.ConversationSummary] }

    /// Today / Yesterday / Previous 7 days / Previous 30 days / Older, from the
    /// server's timestamp. Pinned conversations come first regardless of age --
    /// that is what a pin is for.
    private var groups: [Group] {
        let calendar = Calendar.current
        let now = Date()
        var buckets: [String: [APIModels.ConversationSummary]] = [:]
        var pinned: [APIModels.ConversationSummary] = []

        for conversation in conversations {
            if conversation.pinned == true { pinned.append(conversation); continue }
            guard let date = Self.parse(conversation.last_activity) else {
                buckets["Older conversations", default: []].append(conversation)
                continue
            }
            let days = calendar.dateComponents([.day], from: calendar.startOfDay(for: date),
                                               to: calendar.startOfDay(for: now)).day ?? 999
            let title: String
            switch days {
            case ..<1: title = "Today"
            case 1: title = "Yesterday"
            case 2...7: title = "Previous 7 days"
            case 8...30: title = "Previous 30 days"
            default: title = "Older conversations"
            }
            buckets[title, default: []].append(conversation)
        }

        let order = ["Today", "Yesterday", "Previous 7 days", "Previous 30 days",
                     "Older conversations"]
        var result: [Group] = []
        if !pinned.isEmpty { result.append(Group(title: "Pinned", items: pinned)) }
        for title in order where !(buckets[title] ?? []).isEmpty {
            result.append(Group(title: title, items: buckets[title] ?? []))
        }
        return result
    }

    static func parse(_ iso: String?) -> Date? {
        guard let iso, !iso.isEmpty else { return nil }
        let withFraction = ISO8601DateFormatter()
        withFraction.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = withFraction.date(from: iso) { return date }
        return ISO8601DateFormatter().date(from: iso)
    }

    static func shortDate(_ iso: String?) -> String {
        guard let date = parse(iso) else { return "" }
        let formatter = DateFormatter()
        formatter.dateFormat = Calendar.current.isDateInToday(date) ? "HH:mm" : "d MMM"
        return formatter.string(from: date)
    }

    // MARK: - Actions

    private func load() async {
        isLoading = true
        errorMessage = nil
        do {
            var path = "/conversations?include_archived=\(showArchived ? "true" : "false")"
            let trimmed = searchText.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty {
                let escaped = trimmed.addingPercentEncoding(
                    withAllowedCharacters: .urlQueryAllowed) ?? trimmed
                path += "&query=\(escaped)"
            }
            conversations = try await api.get(path,
                                              as: [APIModels.ConversationSummary].self)
        } catch {
            errorMessage = error.localizedDescription
        }
        isLoading = false
    }

    private func setPinned(_ conversation: APIModels.ConversationSummary,
                           _ pinned: Bool) async {
        await patch(conversation, ["pinned": pinned])
    }

    private func setArchived(_ conversation: APIModels.ConversationSummary,
                             _ archived: Bool) async {
        await patch(conversation, ["archived": archived])
    }

    /// Rename through the route that already exists.
    ///
    /// The backend has had `ConversationService.rename` and `PATCH /conversations/{id}`
    /// for a while; the sidebar simply never offered it, so the only way to fix a
    /// title was to start the conversation again. `PATCH` takes the title as a
    /// string, which is why this cannot go through `patch(_:_:)` — that helper is
    /// typed `[String: Bool]`.
    private func rename(_ conversation: APIModels.ConversationSummary,
                        to title: String) async {
        let trimmed = title.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed != conversation.title else { return }
        struct Ignored: Decodable {}
        do {
            _ = try await api.patch("/conversations/\(conversation.id)",
                                    body: ["title": trimmed], as: Ignored.self)
            await load()
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    /// Export the conversation the backend already knows how to render.
    ///
    /// Two formats, because they answer different needs: Markdown is what a person
    /// reads or pastes elsewhere, JSON is what another tool can parse. The body is
    /// written straight to a file the person chooses — nothing leaves the machine.
    private func export(_ conversation: APIModels.ConversationSummary,
                        format: String) async {
        struct ExportBody: Decodable {
            let content: String?
            let text: String?
            let markdown: String?
            let messages: [Message]?

            struct Message: Decodable {
                let role: String?
                let content: String?
            }
        }
        do {
            let body = try await api.get("/conversations/\(conversation.id)/export?format=\(format)",
                                         as: ExportBody.self)
            let text = body.content ?? body.markdown ?? body.text
                ?? (body.messages ?? []).map { "\($0.role ?? "?"): \($0.content ?? "")" }
                    .joined(separator: "\n\n")
            let panel = NSSavePanel()
            panel.nameFieldStringValue = "\(conversation.id).\(format == "markdown" ? "md" : format)"
            panel.canCreateDirectories = true
            if panel.runModal() == .OK, let url = panel.url {
                try text.write(to: url, atomically: true, encoding: .utf8)
            }
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    private func patch(_ conversation: APIModels.ConversationSummary,
                       _ body: [String: Bool]) async {
        struct Ignored: Decodable {}
        do {
            _ = try await api.patch("/conversations/\(conversation.id)",
                                    body: body, as: Ignored.self)
            await load()
        } catch {
            errorMessage = error.localizedDescription
        }
    }

    private func delete(_ conversation: APIModels.ConversationSummary,
                        mode: String) async {
        pendingDelete = nil
        struct Ignored: Decodable {}
        do {
            _ = try await api.delete("/conversations/\(conversation.id)?mode=\(mode)",
                                     as: Ignored.self)
            if selectedId == conversation.id { selectedId = nil }
            await load()
        } catch {
            errorMessage = error.localizedDescription
        }
    }
}

/// Rename a conversation.
///
/// A sheet rather than an inline field: the sidebar row is also the control that
/// opens the conversation, so editing in place would fight the selection. The
/// Save button is disabled on an empty name, because the backend treats an empty
/// title as "leave it" and a person who cleared the box would get no change and
/// no explanation.
private struct RenameConversationSheet: View {
    @Binding var title: String
    var onCancel: () -> Void
    var onSave: (String) -> Void

    private var trimmed: String {
        title.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.m) {
            Text("Rename conversation").font(V.Font.sectionTitle)
            TextField("Name", text: $title)
                .textFieldStyle(.roundedBorder)
                .onSubmit { if !trimmed.isEmpty { onSave(trimmed) } }
            HStack {
                Spacer()
                Button("Cancel", action: onCancel)
                    .keyboardShortcut(.cancelAction)
                Button("Save") { onSave(trimmed) }
                    .keyboardShortcut(.defaultAction)
                    .disabled(trimmed.isEmpty)
            }
        }
        .padding(V.Space.l)
        .frame(width: 380)
    }
}
