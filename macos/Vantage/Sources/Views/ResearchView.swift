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

    // Detail pane: the paper whose detail is open, and the work done on it.
    @State private var detail: APIModels.Paper?
    @State private var extraction: APIClient.PaperExtraction?
    @State private var notes: [APIModels.ResearchNote] = []
    @State private var projects: [APIModels.ProjectInfo] = []
    @State private var extracting = false
    @State private var linking = false
    @State private var savingNote = false
    @State private var noteDraft = ""
    @State private var noteKind = "interpretation"
    @State private var selectedProjectID = ""

    /// The claim types the backend accepts, in the order the store presents
    /// them. Kept in step with `jarvis.research.notes.CLAIM_TYPES`.
    private let claimKinds: [(value: String, label: String)] = [
        ("interpretation", "Interpretation"),
        ("source_fact", "Source fact"),
        ("hypothesis", "Hypothesis"),
        ("unresolved", "Unresolved"),
    ]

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
                        if let detail {
                            detailPane(detail)
                        }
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
                Task { await openDetail(paper) }
            } label: {
                Label(detail?.id == paper.id ? "Close" : "Open",
                      systemImage: detail?.id == paper.id ? "rectangle.compress.vertical"
                                                          : "rectangle.expand.vertical")
            }
            .buttonStyle(VQuietButtonStyle())
            .disabled(isLoading)
            .help("Open “\(paper.title)” to extract methods, note findings and link a project")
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

    // MARK: - Detail pane

    /// The controls behind the three research operations that previously had
    /// a tool but no route: extract methods/limitations, record a note and
    /// link the paper to a project. Every button calls a verified route and
    /// renders what the backend actually answered — including the honest
    /// "no abstract stored" case, which is not shown as an empty finding.
    private func detailPane(_ paper: APIModels.Paper) -> some View {
        SectionBlock(title: "“\(paper.title)”",
                     trailing: AnyView(
                        Button("Close") { detail = nil; extraction = nil; notes = [] }
                            .buttonStyle(VQuietButtonStyle()))) {
            Card {
                VStack(alignment: .leading, spacing: V.Space.l) {
                    metadata(paper)
                    Divider()
                    extractionControls(paper)
                    if let extraction {
                        extractionResult(extraction)
                    }
                    Divider()
                    linkControls(paper)
                    Divider()
                    noteControls(paper)
                }
                .padding(V.Space.m)
            }
        }
    }

    @ViewBuilder
    private func metadata(_ paper: APIModels.Paper) -> some View {
        VStack(alignment: .leading, spacing: V.Space.xs) {
            if !paper.authors.isEmpty {
                labelled("Authors", paper.authors.joined(separator: ", "))
            }
            if let year = paper.year { labelled("Year", String(year)) }
            labelled("Source", paper.source_backend)
            if paper.url.isEmpty {
                Text("No source URL was stored, so there is nothing to open.")
                    .font(V.Font.caption).foregroundStyle(V.textTertiary)
            } else if let url = URL(string: paper.url) {
                Link("Open original source", destination: url)
                    .font(V.Font.body).foregroundStyle(V.accent)
            }
            if let projectID = paper.project_id, !projectID.isEmpty {
                labelled("Linked project", projectID)
            }
        }
    }

    @ViewBuilder
    private func labelled(_ label: String, _ value: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: V.Space.s) {
            Text(label).font(V.Font.label).foregroundStyle(V.textSecondary)
                .frame(width: 110, alignment: .leading)
            Text(value).font(V.Font.body).foregroundStyle(V.text)
                .textSelection(.enabled)
        }
    }

    @ViewBuilder
    private func extractionControls(_ paper: APIModels.Paper) -> some View {
        VStack(alignment: .leading, spacing: V.Space.s) {
            Text("Extraction").font(V.Font.sectionTitle).foregroundStyle(V.text)
            Text("Scans the stored abstract for the paper's own method and limitation "
                 + "sentences. It returns those sentences verbatim and never invents one.")
                .font(V.Font.caption).foregroundStyle(V.textSecondary)
            HStack(spacing: V.Space.m) {
                Button {
                    Task { await runExtraction(paper, kind: .methods) }
                } label: {
                    busyLabel("Extract methods", busy: extracting)
                }
                .buttonStyle(VSecondaryButtonStyle()).disabled(extracting)
                Button {
                    Task { await runExtraction(paper, kind: .limitations) }
                } label: {
                    busyLabel("Extract limitations", busy: extracting)
                }
                .buttonStyle(VSecondaryButtonStyle()).disabled(extracting)
            }
        }
    }

    @ViewBuilder
    private func extractionResult(_ result: APIClient.PaperExtraction) -> some View {
        VStack(alignment: .leading, spacing: V.Space.xs) {
            if !result.abstract_stored {
                Notice(kind: .warning, message: result.message)
            } else if result.items.isEmpty {
                Notice(kind: .info, message: result.message)
            } else {
                Text(result.message).font(V.Font.caption).foregroundStyle(V.textSecondary)
                ForEach(Array(result.items.enumerated()), id: \.offset) { _, sentence in
                    HStack(alignment: .firstTextBaseline, spacing: V.Space.s) {
                        Image(systemName: "quote.opening")
                            .font(.system(size: 9)).foregroundStyle(V.textTertiary)
                        Text(sentence).font(V.Font.message).foregroundStyle(V.text)
                            .textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
        }
        .padding(V.Space.s)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(V.surface, in: RoundedRectangle(cornerRadius: V.Radius.control))
    }

    @ViewBuilder
    private func linkControls(_ paper: APIModels.Paper) -> some View {
        VStack(alignment: .leading, spacing: V.Space.s) {
            Text("Link to a project").font(V.Font.sectionTitle).foregroundStyle(V.text)
            if projects.isEmpty {
                Text("No projects exist yet. Create one in Projects first; a paper can "
                     + "only be linked to a project that already exists.")
                    .font(V.Font.caption).foregroundStyle(V.textSecondary)
            } else {
                HStack(spacing: V.Space.m) {
                    Picker("Project", selection: $selectedProjectID) {
                        Text("Choose a project").tag("")
                        ForEach(projects) { project in
                            Text(project.name ?? project.id).tag(project.id)
                        }
                    }
                    .labelsHidden()
                    .frame(maxWidth: 280)
                    Button {
                        Task { await link(paper) }
                    } label: {
                        busyLabel("Link", busy: linking)
                    }
                    .buttonStyle(VSecondaryButtonStyle())
                    .disabled(linking || selectedProjectID.isEmpty)
                }
            }
        }
    }

    @ViewBuilder
    private func noteControls(_ paper: APIModels.Paper) -> some View {
        VStack(alignment: .leading, spacing: V.Space.s) {
            Text("Research notes").font(V.Font.sectionTitle).foregroundStyle(V.text)
            if notes.isEmpty {
                Text("No notes recorded for this paper yet.")
                    .font(V.Font.caption).foregroundStyle(V.textSecondary)
            } else {
                ForEach(notes) { note in
                    VStack(alignment: .leading, spacing: V.Space.xxs) {
                        HStack(spacing: V.Space.s) {
                            Text(note.claim_label)
                                .font(V.Font.caption.weight(.medium))
                                .foregroundStyle(note.claim_type == "source_fact"
                                                 ? V.accent : V.textSecondary)
                            if let addedAt = note.added_at {
                                Text(addedAt.prefix(10))
                                    .font(V.Font.caption).foregroundStyle(V.textTertiary)
                            }
                        }
                        Text(note.claim).font(V.Font.message).foregroundStyle(V.text)
                            .fixedSize(horizontal: false, vertical: true)
                        if !note.evidence.isEmpty {
                            Text(note.evidence).font(V.Font.caption)
                                .foregroundStyle(V.textSecondary)
                        }
                    }
                    .padding(.vertical, V.Space.xxs)
                }
            }
            HStack(alignment: .bottom, spacing: V.Space.m) {
                VField(label: "Note", placeholder: "What does this paper let you claim?",
                       text: $noteDraft, onSubmit: { Task { await saveNote(paper) } })
                Picker("Kind", selection: $noteKind) {
                    ForEach(claimKinds, id: \.value) { kind in
                        Text(kind.label).tag(kind.value)
                    }
                }
                .labelsHidden().frame(width: 130)
                Button {
                    Task { await saveNote(paper) }
                } label: {
                    busyLabel("Save note", busy: savingNote)
                }
                .buttonStyle(VPrimaryButtonStyle())
                .disabled(savingNote
                          || noteDraft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
    }

    @ViewBuilder
    private func busyLabel(_ title: String, busy: Bool) -> some View {
        if busy {
            HStack(spacing: V.Space.xs) {
                ProgressView().controlSize(.small)
                Text(title)
            }
        } else {
            Text(title)
        }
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
            if detail?.id == paper.id { detail = nil; extraction = nil; notes = [] }
            await load()
        } catch {
            errorMessage = describe(error)
        }
        forgetting.remove(paper.id)
    }

    // MARK: - Detail actions

    private enum ExtractionKind { case methods, limitations }

    /// Open the detail pane for a paper and load its notes and the project
    /// list. Extraction is not run on open: it is an explicit action, so the
    /// screen never claims a result the person did not ask for.
    private func openDetail(_ paper: APIModels.Paper) async {
        if detail?.id == paper.id {
            detail = nil; extraction = nil; notes = []
            return
        }
        detail = paper
        extraction = nil
        notes = []
        selectedProjectID = paper.project_id ?? ""
        errorMessage = nil
        do {
            async let loadedProjects: [APIModels.ProjectInfo] =
                api.get("/projects", as: [APIModels.ProjectInfo].self)
            let loadedNotes = try await api.researchNotes(paperID: paper.id)
            projects = (try? await loadedProjects) ?? []
            notes = loadedNotes
        } catch {
            errorMessage = describe(error)
        }
    }

    private func runExtraction(_ paper: APIModels.Paper, kind: ExtractionKind) async {
        guard !extracting else { return }
        extracting = true
        errorMessage = nil
        do {
            switch kind {
            case .methods:
                extraction = try await api.extractPaperMethods(paper.id)
            case .limitations:
                extraction = try await api.extractPaperLimitations(paper.id)
            }
        } catch {
            errorMessage = describe(error)
        }
        extracting = false
    }

    private func link(_ paper: APIModels.Paper) async {
        guard !linking, !selectedProjectID.isEmpty else { return }
        linking = true
        errorMessage = nil
        do {
            let linked = try await api.linkPaperToProject(paper.id, projectID: selectedProjectID)
            detail = linked
            // Reflect the persisted link in the list the backend just returned.
            await load()
        } catch {
            errorMessage = describe(error)
        }
        linking = false
    }

    private func saveNote(_ paper: APIModels.Paper) async {
        let claim = noteDraft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !claim.isEmpty, !savingNote else { return }
        savingNote = true
        errorMessage = nil
        do {
            let saved = try await api.addResearchNote(
                claim: claim, claimType: noteKind, paperID: paper.id)
            notes.insert(saved, at: 0)
            noteDraft = ""
        } catch {
            errorMessage = describe(error)
        }
        savingNote = false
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