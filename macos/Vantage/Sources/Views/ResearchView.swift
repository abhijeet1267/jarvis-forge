import SwiftUI

/// Research — the references Vantage actually has stored.
///
/// Every control on this screen maps to a real backend route:
/// * the list is `GET /papers` (the `{stats, papers}` wrapper);
/// * "Add paper" is `POST /papers`;
/// * a row's delete asks first, then `POST /papers/{id}/forget` — the backend
///   has no `DELETE /papers` route, so the UI does not pretend one exists.
///
/// A failed read is shown as a failure, not as an empty library, and every
/// error carries the backend's own `detail` rather than a generic sentence.
struct ResearchView: View {

    @State private var papers: [APIModels.Paper] = []
    @State private var search = ""
    @State private var isLoading = true
    @State private var addBusy = false
    @State private var forgetting: Set<String> = []
    @State private var errorMessage: String?
    /// The last read failed, so an empty list below is unknown, not empty.
    @State private var readFailed = false

    // Add form
    @State private var newTitle = ""
    @State private var newAuthors = ""
    @State private var newYear = ""
    @State private var newURL = ""

    // Delete confirmation
    @State private var deleteTarget: APIModels.Paper?
    @State private var confirmingDelete = false

    private let api = APIClient.shared

    private var filtered: [APIModels.Paper] {
        let needle = search.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !needle.isEmpty else { return papers }
        return papers.filter { paper in
            paper.title.localizedCaseInsensitiveContains(needle)
                || paper.authors.contains { $0.localizedCaseInsensitiveContains(needle) }
                || paper.year.map { String($0).contains(needle) } ?? false
                || paper.url.localizedCaseInsensitiveContains(needle)
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            if let error = errorMessage {
                ErrorBanner(message: error, retry: { Task { await load() } })
                    .padding(.horizontal, V.Space.gutter)
                    .padding(.bottom, V.Space.s)
            }
            if isLoading {
                Spacer()
                LoadingRow(text: "Reading stored papers…")
                    .frame(maxWidth: .infinity)
                Spacer()
            } else {
                ScrollView {
                    VStack(alignment: .leading, spacing: V.Space.xl) {
                        addForm
                        library
                    }
                    .padding(.horizontal, V.Space.gutter)
                    .padding(.vertical, V.Space.l)
                }
            }
        }
        .task { await load() }
        .alert("Delete this paper?", isPresented: $confirmingDelete,
               presenting: deleteTarget) { paper in
            Button("Delete", role: .destructive) { Task { await forget(paper) } }
            Button("Cancel", role: .cancel) { deleteTarget = nil }
        } message: { paper in
            // States exactly what is removed and that it is permanent; forget
            // deletes the stored row, it does not merely hide it.
            Text("“\(paper.title)” will be removed from Vantage's paper store. "
                 + "This cannot be undone.")
        }
    }

    // MARK: - Chrome

    private var header: some View {
        PageHeader(title: "Research",
                   subtitle: "References stored by Vantage. Entries you add are kept as "
                     + "unverified until a source confirms them.") {
            Button { Task { await load() } } label: {
                Label("Refresh", systemImage: "arrow.clockwise")
            }
            .buttonStyle(VSecondaryButtonStyle())
            .disabled(isLoading)
        }
        .padding(.horizontal, V.Space.gutter)
        .padding(.top, V.Space.section)
        .padding(.bottom, V.Space.l)
    }

    // MARK: - Add form

    private var addForm: some View {
        SectionBlock(title: "Add a paper") {
            Card {
                VStack(alignment: .leading, spacing: V.Space.m) {
                    VField(label: "Title (required)", placeholder: "Paper title",
                           text: $newTitle, onSubmit: { Task { await addPaper() } })
                    HStack(alignment: .bottom, spacing: V.Space.m) {
                        VField(label: "Authors", placeholder: "Comma-separated names",
                               text: $newAuthors, onSubmit: { Task { await addPaper() } })
                        VField(label: "Year", placeholder: "e.g. 2023", text: $newYear)
                            .frame(width: 110)
                        VField(label: "URL", placeholder: "https://…", text: $newURL,
                               monospaced: true, onSubmit: { Task { await addPaper() } })
                    }
                    HStack(spacing: V.Space.m) {
                        Button {
                            Task { await addPaper() }
                        } label: {
                            if addBusy {
                                HStack(spacing: V.Space.xs) {
                                    ProgressView().controlSize(.small)
                                    Text("Adding…")
                                }
                            } else {
                                Text("Add paper")
                            }
                        }
                        .buttonStyle(VPrimaryButtonStyle())
                        .disabled(addBusy || trimmedTitle.isEmpty)
                        if addBusy {
                            Text("Sending to the backend…")
                                .font(V.Font.caption)
                                .foregroundStyle(V.textSecondary)
                        } else if trimmedTitle.isEmpty {
                            Text("A title is required; the other fields are optional.")
                                .font(V.Font.caption)
                                .foregroundStyle(V.textTertiary)
                        }
                    }
                }
            }
        }
    }

    // MARK: - Library

    private var library: some View {
        SectionBlock(title: "Stored papers", trailing: searchField) {
            if readFailed && papers.isEmpty {
                Notice(kind: .error,
                       message: "I could not read the stored papers, so this is not an "
                         + "empty library.",
                       actionTitle: "Retry") { Task { await load() } }
            } else if papers.isEmpty {
                EmptyState(symbol: "books.vertical",
                           title: "No papers stored yet",
                           message: "Add a reference above. Search sources such as arXiv "
                             + "run through the Research tools, and everything they store "
                             + "appears here.")
            } else if filtered.isEmpty {
                Notice(kind: .info,
                       message: "No stored paper matches “\(search)”. "
                         + "Clear the filter to see all \(papers.count).")
            } else {
                Card {
                    VStack(alignment: .leading, spacing: 0) {
                        if !search.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                            Text("Showing \(filtered.count) of \(papers.count)")
                                .font(V.Font.caption)
                                .foregroundStyle(V.textTertiary)
                                .padding(.bottom, V.Space.s)
                        }
                        ForEach(Array(filtered.enumerated()), id: \.element.id) { index, paper in
                            row(paper)
                            if index < filtered.count - 1 { Divider() }
                        }
                    }
                }
            }
        }
    }

    private var searchField: AnyView {
        AnyView(
            HStack(spacing: V.Space.xs) {
                Image(systemName: "magnifyingglass")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(V.textTertiary)
                TextField("Filter papers", text: $search)
                    .textFieldStyle(.plain)
                    .font(V.Font.body)
            }
            .padding(.horizontal, V.Space.s)
            .padding(.vertical, 5)
            .frame(width: 220)
            .background(V.surface, in: RoundedRectangle(cornerRadius: V.Radius.control,
                                                        style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous)
                    .strokeBorder(V.border, lineWidth: 1)
            )
        )
    }

    private func row(_ paper: APIModels.Paper) -> some View {
        HStack(alignment: .top, spacing: V.Space.l) {
            VStack(alignment: .leading, spacing: V.Space.xxs) {
                Text(paper.title)
                    .font(V.Font.cardTitle)
                    .foregroundStyle(V.text)
                    .fixedSize(horizontal: false, vertical: true)
                HStack(spacing: V.Space.s) {
                    if !paper.authors.isEmpty {
                        Text(paper.authors.joined(separator: ", "))
                            .font(V.Font.caption)
                            .foregroundStyle(V.textSecondary)
                    }
                    if let year = paper.year {
                        Text(String(year))
                            .font(V.Font.caption)
                            .foregroundStyle(V.textSecondary)
                    }
                    if paper.source_backend != "user" {
                        Text(paper.source_backend)
                            .font(V.Font.caption.weight(.medium))
                            .foregroundStyle(V.gold)
                    }
                }
                if !paper.url.isEmpty, let url = URL(string: paper.url) {
                    Link(paper.url, destination: url)
                        .font(V.Font.mono)
                        .foregroundStyle(V.accent)
                        .lineLimit(1)
                }
            }
            Spacer(minLength: V.Space.m)
            Button {
                deleteTarget = paper
                confirmingDelete = true
            } label: {
                if forgetting.contains(paper.id) {
                    ProgressView().controlSize(.small)
                } else {
                    Label("Delete", systemImage: "trash")
                }
            }
            .buttonStyle(VDestructiveButtonStyle())
            .disabled(forgetting.contains(paper.id) || isLoading)
            .help("Remove “\(paper.title)” from the paper store")
        }
        .padding(.vertical, V.Space.s)
    }

    // MARK: - Actions

    private var trimmedTitle: String {
        newTitle.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private func load() async {
        isLoading = true
        errorMessage = nil
        readFailed = false
        do {
            papers = try await api.papers()
        } catch {
            papers = []
            errorMessage = describe(error)
            readFailed = true
        }
        isLoading = false
    }

    private func addPaper() async {
        let title = trimmedTitle
        guard !title.isEmpty, !addBusy else { return }

        // A year is optional, but one that was typed must be a number: sending
        // a dropped value would silently store "unknown" after the person
        // said otherwise.
        let yearText = newYear.trimmingCharacters(in: .whitespacesAndNewlines)
        var year = 0
        if !yearText.isEmpty {
            guard let parsed = Int(yearText), parsed > 0 else {
                errorMessage = "The year must be a number such as 2023, or left empty."
                return
            }
            year = parsed
        }

        addBusy = true
        errorMessage = nil
        do {
            try await api.addPaper(
                title: title,
                authors: newAuthors.trimmingCharacters(in: .whitespacesAndNewlines),
                year: year,
                url: newURL.trimmingCharacters(in: .whitespacesAndNewlines))
            newTitle = ""; newAuthors = ""; newYear = ""; newURL = ""
            addBusy = false
            await load()
        } catch {
            errorMessage = describe(error)
            addBusy = false
        }
    }

    private func forget(_ paper: APIModels.Paper) async {
        guard !forgetting.contains(paper.id) else { return }
        forgetting.insert(paper.id)
        errorMessage = nil
        do {
            try await api.forgetPaper(paper.id)
            deleteTarget = nil
            await load()
        } catch {
            errorMessage = describe(error)
        }
        forgetting.remove(paper.id)
    }

    /// The backend's own `detail` when it sent one — that sentence says what
    /// actually went wrong; the transport wrapper only adds noise around it.
    private func describe(_ error: Error) -> String {
        if let api = error as? APIError {
            if case .httpError(_, let detail) = api, !detail.isEmpty {
                return detail
            }
            return api.localizedDescription
        }
        return error.localizedDescription
    }
}