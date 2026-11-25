import SwiftUI

/// Memory inspection, project browsing, and manual memory entry.
struct MemoryView: View {

    @State private var selectedTab: MemoryTab = .items

    /// A memory the palette's search asked this screen to open. Held statically
    /// because the handoff arrives before the view exists; cleared once the list
    /// has shown it, so coming back later does not re-open an old hit.
    static var pendingFocus: String?

    var body: some View {
        VStack(spacing: 0) {
            PageHeader(title: "Memory", subtitle: "What Vantage remembers, and the projects it knows.")
                .padding(.horizontal, V.Space.gutter)
                .padding(.top, V.Space.section)
                .padding(.bottom, V.Space.l)
                .frame(maxWidth: 760)
                .frame(maxWidth: .infinity, alignment: .center)

            Picker("View", selection: $selectedTab) {
                Text("Memory").tag(MemoryTab.items)
                Text("Procedures").tag(MemoryTab.procedures)
                Text("Experiences").tag(MemoryTab.experiences)
                Text("Projects").tag(MemoryTab.projects)
                Text("Activity").tag(MemoryTab.activity)
            }
            .pickerStyle(.segmented)
            .padding(.horizontal, V.Space.gutter)
            .padding(.bottom, V.Space.s)
            .frame(maxWidth: 760, alignment: .leading)
            // Five segments need more room than two did; at 460 the labels
            // truncate to initials.
            .frame(maxWidth: 620)

            switch selectedTab {
            case .items: MemoryItemsList()
            case .procedures: MemoryCategoryList(categories: ["procedural"],
                                                 emptyText: "No saved procedures yet. Ask me to remember a workflow and it will appear here.")
            // A mission outcome and an episodic record are both "something that
            // happened", which is what this tab is for. They are stored under
            // different categories, so both are shown rather than merging the
            // vocabulary.
            case .experiences: MemoryCategoryList(categories: ["mission", "episodic"],
                                                  emptyText: "No experiences recorded yet. Mission outcomes and past events are kept here.")
            case .projects: MemoryCategoryList(categories: ["project", "document"],
                                               emptyText: "No project memories yet. Decisions and specifications recorded for a project appear here.")
            case .activity: MemoryActivityList()
            }
        }
        .navigationTitle("Memory")
    }
}

enum MemoryTab { case items, procedures, experiences, projects, activity }

// MARK: - Memory items

struct MemoryItemsList: View {
    @State private var response: APIModels.MemoryResponse?
    @State private var isLoading = true
    @State private var errorMessage: String?
    @State private var newContent = ""
    @State private var showAddField = false

    private let api = APIClient.shared

    var body: some View {
        VStack(spacing: 0) {
            if let error = errorMessage {
                ErrorBanner(message: error, retry: { Task { await load() } })
                    .padding(.horizontal, 24)
                    .padding(.top, 8)
            }

            // Stats bar
            //
            // The backend returns a scope -> count map with a "total" key.
            // Rendered raw, that was a single unstyled pill reading "total: 0"
            // at the top of an otherwise empty screen -- a raw key:value dump
            // rather than a summary. Give the total the prominence it earns and
            // the per-scope counts the rest.
            //
            // Only when there is something to summarise: with no items the
            // empty state below already says so, and a "Nothing remembered
            // yet" line above it said the same thing twice.
            if let stats = response?.stats, !stats.isEmpty,
               (response?.items?.isEmpty == false) {
                HStack(spacing: 8) {
                    if let rawTotal = stats["total"]?.value {
                        let total = String(describing: rawTotal)
                        Text(total == "0" ? "Nothing remembered yet" : "\(total) remembered")
                            .font(.caption)
                            .foregroundStyle(total == "0" ? V.textSecondary : V.text)
                    }
                    // The per-scope counts, except the one that just restates
                    // the total: with every item long-term, the bar read
                    // "3 remembered  Long term 3".
                    let scopes = stats.keys.sorted().filter { $0 != "total" }
                    let nonZero = scopes.filter { String(describing: stats[$0]?.value ?? "") != "0" }
                    ForEach(Array(scopes.count == 1 ? [] : nonZero), id: \.self) { key in
                        if let val = stats[key]?.value {
                            Text("\(MemoryRow.humanised(key)) \(String(describing: val))")
                                .font(.caption2)
                                .foregroundStyle(V.textSecondary)
                                .padding(.horizontal, 6)
                                .padding(.vertical, 3)
                                .background(Capsule().fill(V.fill))
                        }
                    }
                }
                .padding(.horizontal, 24)
                .padding(.vertical, 8)
                .frame(maxWidth: .infinity, alignment: .leading)
            }

            // Add memory bar
            HStack {
                if showAddField {
                    TextField("New memory…", text: $newContent)
                        .textFieldStyle(.roundedBorder)
                    Button("Save") {
                        Task {
                            await addMemory()
                            showAddField = false
                        }
                    }
                    .disabled(newContent.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    Button("Cancel") { showAddField = false }
                        .buttonStyle(.plain)
                        .foregroundStyle(V.textSecondary)
                } else {
                    Button(action: { showAddField = true }) {
                        Label("Add Memory", systemImage: "plus")
                            .font(.caption)
                    }
                    Spacer()
                }
            }
            .padding(.horizontal, 24)
            .padding(.vertical, 8)

            if isLoading {
                Spacer()
                ProgressView()
                Spacer()
            } else if let items = response?.items, !items.isEmpty {
                List(items) { item in
                    MemoryRow(item: item)
                }
                .listStyle(.inset)
            } else {
                Spacer()
                // A failed read left `response` nil, which this branch used to
                // render as "No memory items" -- a claim about stored memory
                // that nothing had actually checked.
                if errorMessage != nil {
                    Text("I could not read memory, so this is not an empty list.")
                        .foregroundStyle(V.textSecondary)
                } else {
                    Text("No memory items.")
                        .foregroundStyle(V.textSecondary)
                }
                Spacer()
            }
        }
        .task { await load() }
        .refreshable { await load() }
    }

    private func load() async {
        isLoading = true
        errorMessage = nil
        do {
            response = try await api.get("/memory", as: APIModels.MemoryResponse.self)
        } catch {
            errorMessage = error.localizedDescription
        }
        isLoading = false
    }

    private func addMemory() async {
        let content = newContent.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !content.isEmpty else { return }
        do {
            let body = APIModels.CreateMemoryRequest(content: content)
            let _: APIModels.MemoryItem = try await api.post("/memory", body: body)
            newContent = ""
            await load()
        } catch {
            errorMessage = error.localizedDescription
        }
    }
}

struct MemoryRow: View {
    let item: APIModels.MemoryItem

    /// "long_term" -> "Long term", so the badge reads as a label.
    static func humanised(_ key: String) -> String {
        let words = key.replacingOccurrences(of: "_", with: " ")
        return words.prefix(1).uppercased() + words.dropFirst()
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(item.content ?? "(empty)")
                .font(.callout)
            HStack(spacing: 8) {
                if let scope = item.scope {
                    // The scope is a database token ("long_term"); a badge is
                    // read by a person, so it is shown as words.
                    Text(MemoryRow.humanised(scope))
                        .font(.caption2)
                        .foregroundStyle(V.textSecondary)
                        .padding(.horizontal, 4)
                        .padding(.vertical, 1)
                        .background(Capsule().fill(V.accent.opacity(0.1)))
                }
                if let created = item.created_at {
                    Text(created)
                        .font(.caption2)
                        .foregroundStyle(V.textSecondary)
                }
            }
        }
        .padding(.vertical, 2)
    }
}

// MARK: - Projects

struct ProjectsList: View {
    @State private var projects: [APIModels.ProjectInfo] = []
    @State private var isLoading = true
    @State private var errorMessage: String?

    private let api = APIClient.shared

    var body: some View {
        VStack {
            if let error = errorMessage {
                ErrorBanner(message: error, retry: { Task { await load() } })
                    .padding(.horizontal, 24)
            }

            if isLoading {
                Spacer()
                ProgressView()
                Spacer()
            } else if projects.isEmpty {
                Spacer()
                if errorMessage != nil {
                    Text("I could not read the project list, so this is not an empty list.")
                        .foregroundStyle(V.textSecondary)
                } else {
                    Text("No projects.")
                        .foregroundStyle(V.textSecondary)
                }
                Spacer()
            } else {
                List(projects) { project in
                    HStack {
                        Image(systemName: "folder.fill")
                            .foregroundStyle(V.accent)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(project.name ?? "Unnamed")
                                .font(.callout)
                            if let desc = project.description {
                                Text(desc)
                                    .font(.caption)
                                    .foregroundStyle(V.textSecondary)
                                    .lineLimit(1)
                            }
                        }
                    }
                    .padding(.vertical, 2)
                }
                .listStyle(.inset)
            }
        }
        .task { await load() }
        .refreshable { await load() }
    }

    private func load() async {
        isLoading = true
        errorMessage = nil
        do {
            projects = try await api.get("/projects", as: [APIModels.ProjectInfo].self)
        } catch {
            errorMessage = error.localizedDescription
        }
        isLoading = false
    }
}
// MARK: - Category lists (procedures, experiences)

/// Memories of one category, with provenance shown on each row.
///
/// The category is a filter, not a separate store: a procedure is a memory whose
/// `category` is `procedural`, so this view and the main list read the same
/// records through the same endpoint. Two stores would let the same fact live in
/// both and drift.
struct MemoryCategoryList: View {
    /// Which stored categories this tab shows. More than one where two
    /// categories describe the same area to a person ("mission" outcomes and
    /// "episodic" events are both experiences) -- the storage vocabulary stays
    /// separate from the tab's name.
    let categories: [String]
    let emptyText: String

    @State private var response: APIModels.MemoryResponse?
    @State private var isLoading = true
    @State private var errorMessage: String?
    @State private var selected: APIModels.MemoryItem?

    private let api = APIClient.shared

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: V.Space.s) {
                if let error = errorMessage {
                    ErrorBanner(message: error, retry: { Task { await load() } })
                }

                if isLoading && response == nil {
                    ProgressView().padding(.top, V.Space.l)
                } else if let items = filtered, items.isEmpty {
                    Text(emptyText)
                        .font(.callout)
                        .foregroundStyle(V.textSecondary)
                        .padding(.top, V.Space.m)
                } else if let items = filtered {
                    ForEach(items) { item in
                        Button { selected = item } label: {
                            MemoryRowWithProvenance(item: item)
                        }
                        .buttonStyle(.plain)
                        Divider().opacity(0.3)
                    }
                }
            }
            .padding(.horizontal, V.Space.gutter)
            .padding(.vertical, V.Space.s)
            .frame(maxWidth: 760, alignment: .leading)
            .frame(maxWidth: .infinity, alignment: .center)
        }
        .task { await load() }
        .refreshable { await load() }
        .sheet(item: $selected) { item in
            MemoryDetailSheet(item: item)
        }
    }

    /// Category filtering happens here because `/memory` returns every record;
    /// a server-side filter would be a second contract to keep in step for a
    /// list this size.
    private var filtered: [APIModels.MemoryItem]? {
        guard let items = response?.items else { return nil }
        let wanted = Set(categories)
        return items.filter { wanted.contains($0.category ?? "") }
    }

    /// Open the memory a search result named, once it is present in this list.
    ///
    /// The sheet is shown from the item the *list* holds, not from an id
    /// carried in the handoff: a row that no longer exists should show nothing
    /// rather than an empty sheet.
    private func consumeFocus() {
        guard let wanted = MemoryView.pendingFocus else { return }
        guard let items = response?.items else { return }
        MemoryView.pendingFocus = nil
        selected = items.first { $0.id == wanted }
    }

    private func load() async {
        isLoading = true
        errorMessage = nil
        do {
            response = try await api.get("/memory", as: APIModels.MemoryResponse.self)
        } catch {
            errorMessage = error.localizedDescription
        }
        isLoading = false
        consumeFocus()
    }
}

/// A row that says where the memory came from, not just what it says.
struct MemoryRowWithProvenance: View {
    let item: APIModels.MemoryItem

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            if let summary = item.summary, !summary.isEmpty {
                Text(summary).font(.callout)
                if let content = item.content, !content.isEmpty, content != summary {
                    Text(content)
                        .font(.caption)
                        .foregroundStyle(V.textSecondary)
                        .lineLimit(2)
                }
            } else {
                Text(item.content ?? "(empty)").font(.callout)
            }

            HStack(spacing: 8) {
                if let source = item.source_type {
                    // The distinction the plan insists on: a fact the person
                    // stated is not the same as one the assistant inferred, and
                    // a badge is where that becomes visible.
                    Text(Self.humanised(source))
                        .font(.caption2)
                        .foregroundStyle(Self.isInferred(source) ? V.textSecondary : V.accent)
                        .padding(.horizontal, 4)
                        .padding(.vertical, 1)
                        .background(Capsule().fill(
                            (Self.isInferred(source) ? V.textSecondary : V.accent).opacity(0.1)))
                }
                if item.pinned == true {
                    Image(systemName: "pin.fill")
                        .font(.caption2)
                        .foregroundStyle(V.accent)
                }
                if let status = item.status, status != "active" {
                    Text(Self.humanised(status))
                        .font(.caption2)
                        .foregroundStyle(V.textSecondary)
                }
                if let created = item.created_at {
                    Text(Self.shortDate(created))
                        .font(.caption2)
                        .foregroundStyle(V.textSecondary)
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.vertical, 4)
        .contentShape(Rectangle())
    }

    static func isInferred(_ source: String) -> Bool {
        source.uppercased().contains("INFERENCE") || source.uppercased().contains("SUMMARY")
    }

    static func humanised(_ key: String) -> String {
        let words = key.replacingOccurrences(of: "_", with: " ").lowercased()
        return words.prefix(1).uppercased() + words.dropFirst()
    }

    /// "2026-11-25T14:34:11.588258Z" -> "25 Nov 2026". The raw ISO stamp is a
    /// database value; a date is what a person reads.
    static func shortDate(_ iso: String) -> String {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        guard let date = formatter.date(from: iso) ?? ISO8601DateFormatter().date(from: iso)
        else { return iso }
        let out = DateFormatter()
        out.dateFormat = "d MMM yyyy"
        return out.string(from: date)
    }
}

// MARK: - Memory detail

/// Everything known about one memory, including what it came from.
///
/// The plan's transparency requirement: recalled information must support a
/// source inspection. A record with no conversation behind it says so rather
/// than showing an empty row that reads like a broken link.
struct MemoryDetailSheet: View {
    let item: APIModels.MemoryItem

    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.m) {
            HStack {
                Text("Memory").font(.title3.weight(.semibold))
                Spacer()
                Button("Done") { dismiss() }.keyboardShortcut(.defaultAction)
            }

            ScrollView {
                VStack(alignment: .leading, spacing: V.Space.s) {
                    labelled("Remembered", item.content ?? "—")
                    if let summary = item.summary, !summary.isEmpty {
                        labelled("Summary", summary)
                    }
                    labelled("Category", item.category.map(MemoryRowWithProvenance.humanised) ?? "—")
                    labelled("Scope", item.scope.map(MemoryRow.humanised) ?? "—")
                    if let source = item.source_type {
                        labelled("Source", MemoryRowWithProvenance.humanised(source))
                    }
                    if let status = item.status {
                        labelled("Status", MemoryRowWithProvenance.humanised(status))
                    }
                    if let confidence = item.confidence {
                        labelled("Confidence", String(format: "%.2f", confidence))
                    }
                    if let created = item.created_at {
                        labelled("Created", MemoryRowWithProvenance.shortDate(created))
                    }
                    if let recalled = item.last_recalled_at, !recalled.isEmpty {
                        labelled("Last recalled", MemoryRowWithProvenance.shortDate(recalled))
                    }
                    if let conversation = item.conversation_id, !conversation.isEmpty {
                        labelled("From conversation", conversation)
                    } else {
                        labelled("From conversation",
                                 "Not linked to a conversation — recorded directly.")
                    }
                    if let supersedes = item.supersedes_id, !supersedes.isEmpty {
                        labelled("Replaces", supersedes)
                    }
                    if item.pinned == true {
                        labelled("Pinned", "Yes")
                    }
                }
            }
        }
        .padding(V.Space.section)
        .frame(minWidth: 460, minHeight: 340)
    }

    @ViewBuilder
    private func labelled(_ title: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title)
                .font(.caption2)
                .foregroundStyle(V.textSecondary)
            Text(value).font(.callout)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

// MARK: - Activity

/// What memory has done recently, derived from the records themselves.
///
/// Deliberately not a separate event log: a log would be a second source of
/// truth that can disagree with the store. These are the records, sorted by the
/// timestamps they already carry.
struct MemoryActivityList: View {
    @State private var response: APIModels.MemoryResponse?
    @State private var isLoading = true
    @State private var errorMessage: String?

    private let api = APIClient.shared

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: V.Space.s) {
                if let error = errorMessage {
                    ErrorBanner(message: error, retry: { Task { await load() } })
                }
                if isLoading && response == nil {
                    ProgressView().padding(.top, V.Space.l)
                } else if recent.isEmpty {
                    Text("Nothing remembered yet, so there is no activity to show.")
                        .font(.callout)
                        .foregroundStyle(V.textSecondary)
                        .padding(.top, V.Space.m)
                } else {
                    Text("Recently created or updated")
                        .font(.caption)
                        .foregroundStyle(V.textSecondary)
                    ForEach(recent) { item in
                        MemoryRowWithProvenance(item: item)
                        Divider().opacity(0.3)
                    }
                }
            }
            .padding(.horizontal, V.Space.gutter)
            .padding(.vertical, V.Space.s)
            .frame(maxWidth: 760, alignment: .leading)
            .frame(maxWidth: .infinity, alignment: .center)
        }
        .task { await load() }
        .refreshable { await load() }
    }

    private var recent: [APIModels.MemoryItem] {
        let items = response?.items ?? []
        return items.sorted {
            ($0.updated_at ?? $0.created_at ?? "") > ($1.updated_at ?? $1.created_at ?? "")
        }
    }

    private func load() async {
        isLoading = true
        errorMessage = nil
        do {
            response = try await api.get("/memory", as: APIModels.MemoryResponse.self)
        } catch {
            errorMessage = error.localizedDescription
        }
        isLoading = false
    }
}
