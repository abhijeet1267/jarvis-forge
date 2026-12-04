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

            // Eight segments do not fit a segmented control at any useful width, so
            // the picker is a menu. That also fixes the truncation the old comment
            // complained about at five, and leaves room for future categories.
            Picker("View", selection: $selectedTab) {
                Text("Overview").tag(MemoryTab.overview)
                Text("All memories").tag(MemoryTab.items)
                Text("Personal").tag(MemoryTab.personal)
                Text("Procedures").tag(MemoryTab.procedures)
                Text("Experiences").tag(MemoryTab.experiences)
                Text("Projects").tag(MemoryTab.projects)
                Text("Documents").tag(MemoryTab.documents)
                Text("Activity").tag(MemoryTab.activity)
            }
            .pickerStyle(.menu)
            .labelsHidden()
            .padding(.horizontal, V.Space.gutter)
            .padding(.bottom, V.Space.s)
            .frame(maxWidth: 760, alignment: .leading)

            switch selectedTab {
            case .overview: MemoryOverview()
            // "Preferences" is not a stored category. The extractor files a stated
            // preference under `personal` (jarvis/memory/extract.py: "I prefer X"
            // -> personal), so a separate tab would be a second door onto the same
            // rows and would promise a filter the store cannot honour. Personal
            // facts and preferences live together, which is where they are kept.
            case .personal: MemoryCategoryList(categories: ["personal"],
                                               emptyText: "No personal facts or preferences yet. Tell me something about yourself and it will appear here.")
            case .items: MemoryItemsList()
            case .procedures: MemoryCategoryList(categories: ["procedural"],
                                                 emptyText: "No saved procedures yet. Ask me to remember a workflow and it will appear here.")
            // A mission outcome and an episodic record are both "something that
            // happened", which is what this tab is for. They are stored under
            // different categories, so both are shown rather than merging the
            // vocabulary.
            case .experiences: MemoryCategoryList(categories: ["mission", "episodic"],
                                                  emptyText: "No experiences recorded yet. Mission outcomes and past events are kept here.")
            case .projects: MemoryCategoryList(categories: ["project"],
                                               emptyText: "No project memories yet. Decisions and specifications recorded for a project appear here.")
            case .documents: MemoryCategoryList(categories: ["document"],
                                                emptyText: "No documents recorded yet. Research and reference material kept from conversations appears here.")
            case .activity: MemoryActivityList()
            }
        }
        .navigationTitle("Memory")
    }
}

enum MemoryTab { case overview, personal, items, procedures, experiences, projects, documents, activity }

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

            // Clean visual stats & category bar (never prints raw dictionary literals).
            if let stats = response?.stats, !stats.isEmpty,
               (response?.items?.isEmpty == false) {
                let totalCount = (stats["total"]?.value as? NSNumber)?.intValue ?? (response?.items?.count ?? 0)
                let scalarKeys = ["long_term", "session", "pinned", "projects"]
                let categoryMap: [(name: String, count: Int, color: Color)] = {
                    guard let raw = stats["by_category"]?.value as? [String: Any] else { return [] }
                    let palette: [Color] = [V.violet, V.azure, V.emerald, V.amber, V.rose]
                    return raw.compactMap { k, v -> (String, Int)? in
                        guard let n = (v as? NSNumber)?.intValue, n > 0 else { return nil }
                        let label = k.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "General" : MemoryRow.humanised(k)
                        return (label, n)
                    }
                    .sorted { $0.1 > $1.1 }
                    .enumerated()
                    .map { idx, pair in (pair.0, pair.1, palette[idx % palette.count]) }
                }()

                VStack(alignment: .leading, spacing: 10) {
                    HStack(spacing: 8) {
                        Text("\(totalCount) remembered")
                            .font(V.Font.label)
                            .foregroundStyle(V.text)
                            .padding(.horizontal, 10)
                            .padding(.vertical, 4)
                            .background(V.accentSoft, in: Capsule())

                        ForEach(scalarKeys, id: \.self) { key in
                            if let n = (stats[key]?.value as? NSNumber)?.intValue, n > 0 {
                                Text("\(MemoryRow.humanised(key)) · \(n)")
                                    .font(V.Font.caption.weight(.medium))
                                    .foregroundStyle(V.textSecondary)
                                    .padding(.horizontal, 9)
                                    .padding(.vertical, 4)
                                    .background(V.surfaceAlt, in: Capsule())
                            }
                        }
                        Spacer()
                    }

                    if !categoryMap.isEmpty {
                        GeometryReader { barGeo in
                            HStack(spacing: 3) {
                                ForEach(categoryMap, id: \.name) { entry in
                                    let frac = max(0.04, CGFloat(entry.count) / CGFloat(max(totalCount, 1)))
                                    RoundedRectangle(cornerRadius: 4, style: .continuous)
                                        .fill(entry.color.gradient)
                                        .frame(width: max(8, (barGeo.size.width - CGFloat(categoryMap.count - 1) * 3) * frac))
                                }
                            }
                        }
                        .frame(height: 8)

                        HStack(spacing: 12) {
                            ForEach(categoryMap.prefix(5), id: \.name) { entry in
                                HStack(spacing: 4) {
                                    Circle().fill(entry.color).frame(width: 6, height: 6)
                                    Text("\(entry.name) (\(entry.count))")
                                        .font(.system(size: 11, weight: .medium))
                                        .foregroundStyle(V.textSecondary)
                                }
                            }
                            Spacer()
                        }
                    }
                }
                .padding(12)
                .background(V.elevated, in: RoundedRectangle(cornerRadius: V.Radius.card, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: V.Radius.card, style: .continuous).strokeBorder(V.border, lineWidth: 1))
                .padding(.horizontal, 24)
                .padding(.vertical, 8)
            }

            // Add memory bar
            HStack(spacing: 8) {
                if showAddField {
                    TextField("New memory…", text: $newContent)
                        .textFieldStyle(.roundedBorder)
                    Button("Save") {
                        Task {
                            await addMemory()
                            showAddField = false
                        }
                    }
                    .buttonStyle(VPrimaryButtonStyle())
                    .disabled(newContent.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    Button("Cancel") { showAddField = false }
                        .buttonStyle(VSecondaryButtonStyle())
                } else {
                    Button(action: { showAddField = true }) {
                        Label("Add Memory", systemImage: "plus")
                    }
                    .buttonStyle(VPrimaryButtonStyle())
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
        VStack(alignment: .leading, spacing: 5) {
            Text(item.content ?? "(empty)")
                .font(V.Font.body)
                .foregroundStyle(V.text)
                .lineSpacing(2)
            HStack(spacing: 8) {
                if let scope = item.scope {
                    let isLong = scope == "long_term"
                    Text(MemoryRow.humanised(scope))
                        .font(.system(size: 10.5, weight: .semibold))
                        .foregroundStyle(isLong ? V.violet : V.azure)
                        .padding(.horizontal, 7)
                        .padding(.vertical, 2)
                        .background(Capsule().fill((isLong ? V.violet : V.azure).opacity(0.12)))
                }
                if let created = item.created_at {
                    Text(MemoryRowWithProvenance.shortDate(created))
                        .font(V.Font.caption)
                        .foregroundStyle(V.textTertiary)
                }
            }
        }
        .padding(.vertical, 4)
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

/// Memories of one category, paged and filtered by the server.
///
/// The category is a filter, not a separate store: a procedure is a memory whose
/// `category` is `procedural`, so this view and the main list read the same
/// records through the same endpoint. Two stores would let the same fact live in
/// both and drift.
///
/// The filter runs on the server. Doing it here meant fetching the whole table
/// and hiding most of it: a fixed page size could report "nothing here" while
/// matching rows sat past the cut, and a category with thousands of records was
/// never browsable. `total` from the response is what makes "showing 50 of 900"
/// truthful, and paging is a plain offset because the server orders by
/// `created_at DESC, rowid DESC`.
struct MemoryCategoryList: View {
    /// Which stored categories this tab shows. More than one where two
    /// categories describe the same area to a person ("mission" outcomes and
    /// "episodic" events are both experiences) -- the storage vocabulary stays
    /// separate from the tab's name. More than one is fetched as separate pages
    /// and merged, because the endpoint takes one category per call.
    let categories: [String]
    let emptyText: String

    @State private var items: [APIModels.MemoryItem] = []
    @State private var total = 0
    @State private var isLoading = true
    @State private var isLoadingMore = false
    @State private var errorMessage: String?
    @State private var selected: APIModels.MemoryItem?
    @State private var searchText = ""
    @State private var searchTask: Task<Void, Never>?

    private let api = APIClient.shared
    private let pageSize = 50

    private var hasMore: Bool { items.count < total }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: V.Space.s) {
                HStack(spacing: V.Space.s) {
                    Image(systemName: "magnifyingglass")
                        .foregroundStyle(V.textTertiary)
                        .font(.system(size: 11))
                    TextField("Search this category", text: $searchText)
                        .textFieldStyle(.plain)
                        .font(V.Font.body)
                        .onChange(of: searchText) { _ in scheduleSearch() }
                    if !searchText.isEmpty {
                        Button { searchText = ""; scheduleSearch() } label: {
                            Image(systemName: "xmark.circle.fill")
                                .foregroundStyle(V.textTertiary)
                        }
                        .buttonStyle(.plain)
                    }
                }
                .padding(V.Space.s)
                .background(V.surfaceAlt)
                .clipShape(RoundedRectangle(cornerRadius: V.Radius.control))

                if let error = errorMessage {
                    ErrorBanner(message: error, retry: { Task { await reload() } })
                }

                if isLoading && items.isEmpty {
                    ProgressView().padding(.top, V.Space.l)
                } else if items.isEmpty {
                    // Distinguishes "this category has nothing" from "your search
                    // matched nothing"; they are different facts and the same
                    // sentence for both reads as a bug in the store.
                    Text(searchText.isEmpty
                         ? emptyText
                         : "No memory in this category matches \u{201C}\(searchText)\u{201D}.")
                        .font(.callout)
                        .foregroundStyle(V.textSecondary)
                        .padding(.top, V.Space.m)
                } else {
                    ForEach(items) { item in
                        Button { selected = item } label: {
                            MemoryRowWithProvenance(item: item)
                        }
                        .buttonStyle(.plain)
                        Divider().opacity(0.3)
                    }
                    HStack {
                        Text("Showing \(items.count) of \(total)")
                            .font(V.Font.caption)
                            .foregroundStyle(V.textTertiary)
                        Spacer()
                        if hasMore {
                            Button(isLoadingMore ? "Loading..." : "Load more") {
                                Task { await load(reset: false) }
                            }
                            .disabled(isLoadingMore)
                        }
                    }
                    .padding(.vertical, V.Space.s)
                }
            }
            .padding(.horizontal, V.Space.gutter)
            .padding(.vertical, V.Space.s)
            .frame(maxWidth: 760, alignment: .leading)
            .frame(maxWidth: .infinity, alignment: .center)
        }
        .task { await reload() }
        .refreshable { await reload() }
        .sheet(item: $selected) { item in
            MemoryDetailSheet(item: item)
        }
        .onDisappear { searchTask?.cancel() }
    }

    /// Debounced and cancellable: a keystroke must not start a request that lands
    /// after the next one and replaces newer results with older ones.
    private func scheduleSearch() {
        searchTask?.cancel()
        let term = searchText
        searchTask = Task {
            try? await Task.sleep(nanoseconds: 250_000_000)
            if Task.isCancelled { return }
            await load(reset: true, term: term)
        }
    }

    private func reload() async {
        await load(reset: true, term: searchText)
    }

    private func load(reset: Bool, term: String? = nil) async {
        if reset {
            isLoading = true
        } else {
            isLoadingMore = true
        }
        if reset { errorMessage = nil }
        let offset = reset ? 0 : items.count
        var fetched: [APIModels.MemoryItem] = []
        var counted = 0
        do {
            for category in categories {
                var comps = URLComponents()
                comps.queryItems = [
                    URLQueryItem(name: "limit", value: "\(pageSize)"),
                    URLQueryItem(name: "offset", value: "\(offset)"),
                    URLQueryItem(name: "category", value: category),
                ]
                let query = term ?? searchText
                if !query.isEmpty {
                    comps.queryItems?.append(URLQueryItem(name: "q", value: query))
                }
                let path = "/memory?" + (comps.percentEncodedQuery ?? "")
                let page = try await api.get(path, as: APIModels.MemoryResponse.self)
                fetched.append(contentsOf: page.items ?? [])
                counted += page.total ?? (page.items?.count ?? 0)
            }
            if reset {
                items = fetched
            } else {
                let known = Set(items.map(\.id))
                items.append(contentsOf: fetched.filter { !known.contains($0.id) })
            }
            total = counted
        } catch {
            errorMessage = error.localizedDescription
        }
        isLoading = false
        isLoadingMore = false
        if reset { consumeFocus() }
    }

    /// Open the memory a search result named, once it is present in this list.
    ///
    /// The sheet is shown from the item the *list* holds, not from an id
    /// carried in the handoff: a row that no longer exists should show nothing
    /// rather than an empty sheet.
    private func consumeFocus() {
        guard let wanted = MemoryView.pendingFocus else { return }
        MemoryView.pendingFocus = nil
        selected = items.first { $0.id == wanted }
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

// MARK: - Overview

/// What the store actually holds, in numbers.
///
/// Built from the `stats` block `GET /memory` already returns — total, per-scope,
/// per-category, per-status, project count and pins. It exists because the tab
/// picker showed five lists and no summary: a person could not tell whether a
/// memory they asked Vantage to keep had been stored, or how much was there.
///
/// This is a read of the real response, not a count derived in the client. When a
/// fetch fails it says so and offers a retry rather than showing zeroes, because
/// "0 memories" and "could not ask" are different facts.
struct MemoryOverview: View {
    @State private var stats: [String: AnyCodable]?
    @State private var totalItems = 0
    @State private var isLoading = true
    @State private var errorMessage: String?

    private let api = APIClient.shared

    private var categories: [String: Int] {
        guard let raw = stats?["by_category"]?.value as? [String: Any] else { return [:] }
        return raw.compactMapValues { ($0 as? NSNumber)?.intValue }
    }

    private var scopes: [String: Int] {
        (stats ?? [:]).compactMapValues { ($0.value as? NSNumber)?.intValue }
            .filter { ["session", "long_term", "project", "global"].contains($0.key) }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: V.Space.l) {
                if let error = errorMessage {
                    ErrorBanner(message: error, retry: { Task { await load() } })
                }
                if isLoading && stats == nil {
                    ProgressView().padding(.top, V.Space.l)
                } else if let stats {
                    let total = int(stats["total"])
                    HStack(spacing: V.Space.l) {
                        stat("Total", total)
                        stat("Pinned", int(stats["pinned"]))
                        stat("Projects", int(stats["projects"]))
                    }
                    if !scopes.isEmpty {
                        section("By scope") {
                            ForEach(scopes.sorted { $0.key < $1.key }, id: \.key) { key, value in
                                row(pretty(key), value, of: total)
                            }
                        }
                    }
                    if !categories.isEmpty {
                        section("By category") {
                            ForEach(categories.sorted { $0.value > $1.value }, id: \.key) { key, value in
                                // The store leaves `category` empty on rows that
                                // predate classification; naming that plainly beats
                                // an empty label.
                                row(key.isEmpty ? "unclassified" : pretty(key), value, of: total)
                            }
                        }
                    }
                }
            }
            .frame(maxWidth: 760, alignment: .leading)
            .padding(.horizontal, V.Space.gutter)
            .padding(.bottom, V.Space.xl)
        }
        .task { await load() }
    }

    private func int(_ value: AnyCodable?) -> Int {
        (value?.value as? NSNumber)?.intValue ?? 0
    }

    private func pretty(_ key: String) -> String {
        key.replacingOccurrences(of: "_", with: " ").capitalized
    }

    private func stat(_ label: String, _ value: Int) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text("\(value)").font(V.Font.pageTitle)
            Text(label).font(V.Font.caption).foregroundStyle(V.textSecondary)
        }
        .frame(minWidth: 90, alignment: .leading)
    }

    private func section<Content: View>(_ title: String,
                                        @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: V.Space.xs) {
            Text(title).font(V.Font.sectionTitle).foregroundStyle(V.textSecondary)
            content()
        }
    }

    private func row(_ label: String, _ value: Int, of total: Int) -> some View {
        HStack {
            Text(label).font(V.Font.body)
            Spacer()
            Text("\(value)").font(V.Font.body).foregroundStyle(V.textSecondary)
        }
        .padding(.vertical, 2)
        .overlay(alignment: .bottom) { Rectangle().fill(V.border).frame(height: 1) }
    }

    private func load() async {
        isLoading = true
        errorMessage = nil
        do {
            let response = try await api.get("/memory", as: APIModels.MemoryResponse.self)
            stats = response.stats
            totalItems = response.items?.count ?? 0
        } catch {
            errorMessage = error.localizedDescription
        }
        isLoading = false
    }
}
