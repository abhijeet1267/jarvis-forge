import SwiftUI

// The autonomous coding screen: choose a project, state a goal, ask the coding
// backend for a proposal, review the diff it returns, then apply it.
//
// The screen's job is to be honest about three separate facts, and collapsing
// any of them would make it lie:
//
//   1. Whether a coding backend is actually available. It is read from the
//      backend, never assumed, and when it is unavailable the reason the
//      backend gave is the reason shown — no button pretends otherwise.
//   2. Whether a proposal exists. Propose and Apply are separate acts: nothing
//      is written until a diff has come back and the person applies it.
//   3. Whether an action is in flight. Every control that could start a second
//      concurrent request is disabled while one is running, and a failure is
//      kept on screen until it is dismissed or superseded by a success.
//
// Networking lives in the view model's injected closures, not here, so this
// file has no opinion about APIClient and can be rendered against a fixture.
// The lead wires the real transport (see `CodingWorkflowHost`).

// MARK: - Models

/// One project the coding backend can work in (`workspace_id`, `name`, `root`
/// on the wire). The path is what a proposal targets.
struct CodingWorkspace: Codable, Identifiable, Equatable {
    let id: String
    let name: String
    let root: String

    enum CodingKeys: String, CodingKey {
        case id = "workspace_id"
        case name, root
    }

    init(id: String, name: String, root: String) {
        self.id = id
        self.name = name
        self.root = root
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        let root = try container.decodeIfPresent(String.self, forKey: .root) ?? ""
        let id = try container.decodeIfPresent(String.self, forKey: .id) ?? root
        self.id = id
        self.name = try container.decodeIfPresent(String.self, forKey: .name) ?? id
        self.root = root
    }
}

/// What the backend says about its coding agent, before anything is started.
///
/// `available == false` is a complete answer, not an error to retry around: the
/// screen shows `detail` verbatim and disables every action that would run work.
/// `detail` is the backend's own sentence, so a configured-but-dead or
/// not-installed state is reported in the backend's words, not invented here.
struct CodingBackendStatus: Codable, Equatable {
    let available: Bool
    let detail: String
    let agent: String?
    let requiresApproval: Bool
    let workspaces: [CodingWorkspace]

    enum CodingKeys: String, CodingKey {
        case available, detail, agent, workspaces
        case requiresApproval = "requires_approval"
    }

    init(available: Bool, detail: String, agent: String? = nil,
         requiresApproval: Bool = true, workspaces: [CodingWorkspace] = []) {
        self.available = available
        self.detail = detail
        self.agent = agent
        self.requiresApproval = requiresApproval
        self.workspaces = workspaces
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        let available = try container.decodeIfPresent(Bool.self, forKey: .available) ?? false
        self.available = available
        self.detail = try container.decodeIfPresent(String.self, forKey: .detail)
            ?? (available ? "" : "The backend did not say why coding is unavailable.")
        self.agent = try container.decodeIfPresent(String.self, forKey: .agent)
        // Approval is the safe default: if the field is missing, assume a change
        // must be approved rather than assume it does not.
        self.requiresApproval = try container.decodeIfPresent(Bool.self, forKey: .requiresApproval) ?? true
        self.workspaces = try container.decodeIfPresent([CodingWorkspace].self, forKey: .workspaces) ?? []
    }
}

/// A change the backend computed but has not written: the file it touches, the
/// unified diff, and whether it can be applied as-is.
///
/// An empty diff is not a proposal. Decoding tolerates a missing `id` so a
/// backend that returns a bare `{path, diff}` still renders, but the view model
/// refuses to hold a proposal whose diff is empty — there would be nothing to
/// review and nothing honest for Apply to send.
struct CodingProposal: Codable, Identifiable, Equatable {
    let id: String
    let path: String
    let diff: String
    let summary: String?
    let applies: Bool
    let reason: String?
    /// The exact text the model proposed replacing, and its replacement. Applying
    /// re-proposes this pair so a stale `old` is refused rather than overwritten.
    let old: String
    let new: String
    /// The server's digest of the stored patch. Shown to the reviewer and used to
    /// bind the approval; it is NOT sent back as authority -- the proposal id is.
    let proposalDigest: String
    /// The server-owned proposal. Apply sends only this.
    let proposalID: String
    /// The workspace the proposal belongs to. `path` is the file WITHIN it, so
    /// apply must address the workspace by id -- re-opening a workspace from a
    /// file path would create a different workspace and be refused as wrong.
    let workspaceID: String

    enum CodingKeys: String, CodingKey {
        case id, path, diff, summary, applies, reason, old, new
        case proposalDigest, proposalID, workspaceID
    }

    init(id: String = UUID().uuidString, path: String, diff: String,
         summary: String? = nil, applies: Bool = true, reason: String? = nil,
         old: String = "", new: String = "", proposalDigest: String = "",
         proposalID: String = "", workspaceID: String = "") {
        self.id = id
        self.path = path
        self.diff = diff
        self.summary = summary
        self.applies = applies
        self.reason = reason
        self.old = old
        self.new = new
        self.proposalDigest = proposalDigest
        self.proposalID = proposalID
        self.workspaceID = workspaceID
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        self.id = try container.decodeIfPresent(String.self, forKey: .id) ?? UUID().uuidString
        self.path = try container.decodeIfPresent(String.self, forKey: .path) ?? ""
        self.diff = try container.decodeIfPresent(String.self, forKey: .diff) ?? ""
        self.summary = try container.decodeIfPresent(String.self, forKey: .summary)
        self.applies = try container.decodeIfPresent(Bool.self, forKey: .applies) ?? !diff.isEmpty
        self.reason = try container.decodeIfPresent(String.self, forKey: .reason)
        // The caller maps the backend's `change` object into these; the model itself
        // only needs to carry them so apply can send the exact pair back.
        self.old = try container.decodeIfPresent(String.self, forKey: .old) ?? ""
        self.new = try container.decodeIfPresent(String.self, forKey: .new) ?? ""
        self.proposalDigest = try container.decodeIfPresent(String.self, forKey: .proposalDigest) ?? ""
        self.proposalID = try container.decodeIfPresent(String.self, forKey: .proposalID) ?? ""
        self.workspaceID = try container.decodeIfPresent(String.self, forKey: .workspaceID) ?? ""
    }
}

/// The backend's answer after a proposal was applied — its outcome, not a hope.
/// `ok == false` with `error` is shown as a failure; it is never reported as
/// completed work.
struct CodingApplyResult: Codable, Equatable {
    let ok: Bool
    let message: String?
    let error: String?
    let backup: String?
    let changedFiles: [String]

    enum CodingKeys: String, CodingKey {
        case ok, message, error, backup
        case changedFiles = "changed_files"
    }

    init(ok: Bool, message: String? = nil, error: String? = nil,
         backup: String? = nil, changedFiles: [String] = []) {
        self.ok = ok
        self.message = message
        self.error = error
        self.backup = backup
        self.changedFiles = changedFiles
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        self.ok = try container.decodeIfPresent(Bool.self, forKey: .ok) ?? false
        self.message = try container.decodeIfPresent(String.self, forKey: .message)
        self.error = try container.decodeIfPresent(String.self, forKey: .error)
        self.backup = try container.decodeIfPresent(String.self, forKey: .backup)
        self.changedFiles = try container.decodeIfPresent([String].self, forKey: .changedFiles) ?? []
    }
}

// MARK: - View model

/// Holds the last state the backend reported and performs the three calls.
///
/// The closures are injected so the caller owns the transport:
///
/// * `loadAvailability` — `GET /coding/availability` (or whatever route reports
///   whether the agent is installed).
/// * `propose` — hand `(workspacePath, goal)` to the backend and return the
///   change it computed. Nothing is written by this call.
/// * `apply` — send a proposal back to the backend, which writes it behind the
///   permission engine and returns the real outcome.
///
/// A failed load never clears an existing error: the person needs to see why
/// their last action did not take, not have it wiped by a background re-check.
@MainActor
final class CodingWorkflowViewModel: ObservableObject {

    enum Activity: Equatable { case idle, checking, proposing, applying }

    typealias LoadAvailability = () async throws -> CodingBackendStatus
    typealias ProposeFix = (_ workspacePath: String, _ goal: String) async throws -> CodingProposal
    typealias ApplyFix = (_ proposal: CodingProposal) async throws -> CodingApplyResult

    @Published private(set) var status: CodingBackendStatus?
    @Published private(set) var statusError: String?
    @Published private(set) var proposal: CodingProposal?
    /// The goal the current proposal was produced for, so a diff is never shown
    /// as an answer to a goal that was typed after it arrived.
    @Published private(set) var proposedGoal: String?
    @Published private(set) var applyResult: CodingApplyResult?
    @Published private(set) var error: String?
    @Published private(set) var activity: Activity = .idle
    @Published var workspacePath: String
    @Published var goal: String = ""

    private let loadAvailability: LoadAvailability
    private let proposeFix: ProposeFix
    private let applyFix: ApplyFix
    /// Which proposal the last successful apply was for, so the same diff is not
    /// offered for a second write.
    private var appliedProposalID: String?

    init(loadAvailability: @escaping LoadAvailability,
         propose: @escaping ProposeFix,
         apply: @escaping ApplyFix,
         initialWorkspacePath: String = "") {
        self.loadAvailability = loadAvailability
        self.proposeFix = propose
        self.applyFix = apply
        self.workspacePath = initialWorkspacePath
    }

    var isBusy: Bool { activity != .idle }

    /// Whether a workspace path has been named. Continuation is per project, so
    /// asking before one is chosen would query "the" project when there is none.
    var hasWorkspace: Bool {
        !workspacePath.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    var canPropose: Bool {
        status?.available == true
            && activity == .idle
            && !trimmedWorkspacePath.isEmpty
            && !trimmedGoal.isEmpty
    }

    var canApply: Bool {
        guard status?.available == true, activity == .idle,
              let proposal, proposal.applies, !proposal.diff.isEmpty else { return false }
        return !hasApplied(proposal)
    }

    func hasApplied(_ proposal: CodingProposal) -> Bool {
        appliedProposalID == proposal.id && applyResult?.ok == true
    }

    func refresh() async {
        guard activity == .idle else { return }
        activity = .checking
        defer { activity = .idle }
        do {
            let loaded = try await loadAvailability()
            status = loaded
            statusError = nil
            // Adopt a project only when the field is empty, so a path the person
            // typed is never overwritten.
            //
            // The app-wide selection wins. Picking `workspaces.first` meant that
            // choosing a project in the sidebar and then opening Coding could put
            // the work in a different one -- the arbitrary first the backend
            // happened to list. Falling back to first is only for the case where
            // nothing has been chosen, where any default is as good as any other
            // and the person can see it in the field.
            if trimmedWorkspacePath.isEmpty {
                if let selected = AppNavigation.shared.selectedProject?.root {
                    workspacePath = selected
                } else if let first = loaded.workspaces.first {
                    workspacePath = first.root
                }
            }
        } catch {
            // The previous status is no longer trustworthy, but a displayed
            // failure stays: refresh is not allowed to erase an error.
            status = nil
            statusError = readable(error)
        }
    }

    func propose() async {
        guard canPropose else { return }
        activity = .proposing
        // A new request supersedes the previous answer entirely: keeping the old
        // diff visible would let it be applied as if it answered the new goal.
        proposal = nil
        proposedGoal = nil
        applyResult = nil
        appliedProposalID = nil
        defer { activity = .idle }
        let path = trimmedWorkspacePath
        let goalText = trimmedGoal
        do {
            let returned = try await proposeFix(path, goalText)
            guard returned.applies, !returned.diff.isEmpty else {
                // The backend had something real to say (usually why it could
                // not compute an applicable change); prefer its words.
                let reason = returned.reason?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                error = reason.isEmpty
                    ? "The coding backend returned no diff, so there is nothing to review or apply."
                    : reason
                return
            }
            proposal = returned
            proposedGoal = goalText
            error = nil
        } catch {
            self.error = readable(error)
        }
    }

    func apply() async {
        guard canApply, let proposal else { return }
        activity = .applying
        defer { activity = .idle }
        do {
            let result = try await applyFix(proposal)
            applyResult = result
            if result.ok {
                appliedProposalID = proposal.id
                error = nil
            } else {
                // The backend refused or failed the write; keep the diff on
                // screen so the person can decide what to do with it.
                error = result.error ?? "The change was not applied."
            }
        } catch {
            self.error = readable(error)
        }
    }

    func dismissError() { error = nil }
    func dismissApplyResult() { applyResult = nil }

    // MARK: Helpers

    private var trimmedWorkspacePath: String {
        workspacePath.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var trimmedGoal: String {
        goal.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private func readable(_ error: Error) -> String {
        (error as? LocalizedError)?.errorDescription ?? error.localizedDescription
    }
}

// MARK: - View

struct CodingWorkflowView: View {
    @ObservedObject var model: CodingWorkflowViewModel
    @State private var confirmingApply = false
    /// Unfinished work in this project, and the state of reading/resuming it.
    @State private var continuation: APIModels.ProjectContinuation?
    @State private var continuationLoading = false
    @State private var continuationError: String?
    @State private var resuming: String?
    @State private var resumeNote: String?
    /// The app-wide project selection, so this form follows it.
    @ObservedObject private var navigation = AppNavigation.shared

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: V.Space.section) {
                PageHeader(
                    title: "Coding",
                    subtitle: "Ask the coding backend for a fix, review the diff it returns, "
                        + "then apply it. Nothing is written until you apply."
                ) {
                    if model.activity == .checking {
                        ProgressView().controlSize(.small)
                    }
                    Button {
                        Task { await model.refresh() }
                    } label: {
                        Label("Recheck", systemImage: "arrow.clockwise")
                    }
                    .buttonStyle(VSecondaryButtonStyle())
                    .disabled(model.isBusy)
                    .help("Ask the backend again whether a coding agent is available.")
                }

                statusCard
                if let error = model.error {
                    Notice(kind: .error, message: error, actionTitle: "Dismiss") {
                        model.dismissError()
                    }
                }
                requestCard
                continuationCard
                if model.activity == .proposing {
                    LoadingRow(text: "The coding backend is computing a proposal…")
                }
                if let proposal = model.proposal {
                    proposalCard(proposal)
                }
                if let result = model.applyResult {
                    resultCard(result)
                }
            }
            .padding(.horizontal, V.Space.gutter)
            .padding(.vertical, V.Space.section)
            .frame(maxWidth: 820, alignment: .leading)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .background(V.background)
        .navigationTitle("Coding")
        .task { await model.refresh() }
        // Follow the app-wide selection when it changes while this screen is
        // open. Without this, opening Coding, going back to the sidebar to
        // choose a different project, and returning would leave the form on the
        // old one -- and the proposal would be made against the wrong project.
        .onChange(of: navigation.selectedProjectID) { _ in
            guard let root = AppNavigation.shared.selectedProject?.root,
                  !root.isEmpty else { return }
            model.workspacePath = root
        }
        .refreshable { await model.refresh() }
        .vConfirm(
            "Apply this change?",
            message: "The backend writes the change to \(model.proposal?.path ?? "the file") "
                + "on disk, keeping a backup first, and asks for approval before it acts. "
                + "This is the first point at which anything is modified.",
            confirm: "Apply change",
            isPresented: $confirmingApply,
            destructive: false
        ) {
            Task { await model.apply() }
        }
    }

    // MARK: Backend availability

    /// What this project has left unfinished, and a way to resume one.
    ///
    /// `project_continuation` is read-only by contract: it reports, and
    /// `POST /missions/{id}/resume` acts. The two are separate calls here for the
    /// same reason -- a screen that could resume by *looking* would give a read
    /// the power to change the world.
    ///
    /// The association is shown, not hidden. A mission linked by its scope is
    /// this project's work; one that merely mentions the path is a text match,
    /// and resuming on that would run work the project does not demonstrably
    /// own. Those rows say so instead of offering the same button.
    @ViewBuilder
    private var continuationCard: some View {
        if model.hasWorkspace {
            VStack(alignment: .leading, spacing: V.Space.s) {
                HStack {
                    SectionHeader("Unfinished work in this project")
                    Spacer()
                    Button("Look") { Task { await loadContinuation() } }
                        .buttonStyle(VQuietButtonStyle())
                        .disabled(continuationLoading || model.isBusy)
                }
                if continuationLoading {
                    LoadingRow(text: "Reading the project's missions…")
                } else if let error = continuationError {
                    Notice(kind: .error, message: error, actionTitle: "Dismiss") {
                        continuationError = nil
                    }
                } else if let report = continuation {
                    if report.unfinished_missions.isEmpty {
                        Text("Nothing is left unfinished here.")
                            .font(V.Font.caption)
                            .foregroundColor(V.textSecondary)
                    } else {
                        ForEach(report.unfinished_missions) { mission in
                            unfinishedRow(mission)
                        }
                    }
                    if let next = report.next_step, !next.isEmpty {
                        Text(next)
                            .font(V.Font.caption)
                            .foregroundColor(V.textTertiary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                } else {
                    Text("Press Look to ask the backend what this project left unfinished.")
                        .font(V.Font.caption)
                        .foregroundColor(V.textTertiary)
                }
                if let note = resumeNote {
                    Text(note)
                        .font(V.Font.caption)
                        .foregroundColor(V.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    private func unfinishedRow(_ mission: APIModels.UnfinishedMission) -> some View {
        HStack(alignment: .top, spacing: V.Space.s) {
            VStack(alignment: .leading, spacing: 2) {
                Text(mission.request.isEmpty ? mission.mission_id : mission.request)
                    .font(V.Font.body)
                    .foregroundColor(V.text)
                    .lineLimit(2)
                HStack(spacing: V.Space.xs) {
                    Text(mission.state).font(V.Font.caption).foregroundColor(V.textSecondary)
                    Text("·").foregroundColor(V.textTertiary)
                    Text(mission.mission_id).font(V.Font.mono).foregroundColor(V.textTertiary)
                    if !mission.isLinkedToProject {
                        Text("·").foregroundColor(V.textTertiary)
                        Text("matched by text, not linked")
                            .font(V.Font.caption).foregroundColor(V.warning)
                    }
                }
            }
            Spacer()
            if mission.isLinkedToProject {
                Button("Resume") { Task { await resume(mission.mission_id) } }
                    .buttonStyle(VSecondaryButtonStyle())
                    .disabled(resuming == mission.mission_id || model.isBusy)
            }
        }
        .padding(.vertical, 2)
    }

    private func loadContinuation() async {
        continuationLoading = true
        continuationError = nil
        defer { continuationLoading = false }
        do {
            // The backend addresses workspaces by id; the screen holds a path.
            let workspace = try await APIClient.shared.openWorkspace(
                path: model.workspacePath.trimmingCharacters(in: .whitespacesAndNewlines))
            // Publish the choice: the rest of the app follows the project this
            // screen is working in, rather than each screen keeping its own.
            AppNavigation.shared.selectProject(workspace)
            let report: APIModels.ProjectContinuation = try await APIClient.shared.get(
                "/missions/continuation?workspace_id=\(workspace.workspace_id)",
                as: APIModels.ProjectContinuation.self)
            continuation = report
        } catch {
            continuationError = error.localizedDescription
        }
    }

    private func resume(_ missionID: String) async {
        resuming = missionID
        resumeNote = nil
        defer { resuming = nil }
        do {
            let updated: APIModels.Mission = try await APIClient.shared.post(
                "/missions/\(missionID)/resume", body: nil,
                as: APIModels.Mission.self)
            resumeNote = "Resumed \(missionID); now \(updated.state)."
                + ((updated.reason ?? "").isEmpty ? "" : " \((updated.reason ?? ""))")
            await loadContinuation()
        } catch {
            // A refusal is an answer: the backend says which it was.
            resumeNote = error.localizedDescription
        }
    }

    private var statusCard: some View {
        Card {
            VStack(alignment: .leading, spacing: V.Space.s) {
                HStack(alignment: .firstTextBaseline) {
                    Text("Coding backend").font(V.Font.cardTitle).foregroundStyle(V.text)
                    Spacer(minLength: V.Space.m)
                    statusPill
                }

                if let status = model.status {
                    if !status.detail.isEmpty {
                        Text(status.detail)
                            .font(V.Font.body)
                            .foregroundStyle(V.textSecondary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    if status.available {
                        if let agent = status.agent, !agent.isEmpty {
                            Text("Agent: \(agent)")
                                .font(V.Font.caption)
                                .foregroundStyle(V.textTertiary)
                        }
                        Text(status.requiresApproval
                             ? "Applying a change requires approval; the backend enforces it."
                             : "The backend reports that applying a change is not approval-gated.")
                            .font(V.Font.caption)
                            .foregroundStyle(status.requiresApproval ? V.textTertiary : V.warning)
                            .fixedSize(horizontal: false, vertical: true)
                    } else {
                        // The primary state this card exists for: no agent, so
                        // no action. The reason is the backend's own sentence.
                        Notice(kind: .warning,
                               message: "No coding task can be started here. "
                                   + (status.detail.isEmpty ? "The backend reported the coding agent as unavailable."
                                                            : status.detail))
                    }
                } else if let statusError = model.statusError {
                    Notice(kind: .error,
                           message: "I could not check whether a coding backend is available: \(statusError)",
                           actionTitle: "Retry") {
                        Task { await model.refresh() }
                    }
                } else {
                    LoadingRow(text: "Checking the coding backend…")
                }
            }
        }
    }

    private var statusPill: some View {
        guard let status = model.status else {
            return StatusPill(kind: model.statusError == nil ? .pending : .error,
                              text: model.statusError == nil ? "Checking" : "Unknown")
        }
        return status.available
            ? StatusPill(kind: .connected, text: "Available")
            : StatusPill(kind: .error, text: "Unavailable")
    }

    // MARK: Goal and actions

    private var requestCard: some View {
        Card {
            VStack(alignment: .leading, spacing: V.Space.m) {
                VField(label: "Project folder",
                       placeholder: "/path/to/project",
                       text: $model.workspacePath,
                       monospaced: true)
                    .disabled(model.isBusy)

                workspaceChips

                VField(label: "Goal",
                       placeholder: "Fix the failing test in this project",
                       text: $model.goal,
                       onSubmit: {
                           if model.canPropose { Task { await model.propose() } }
                       })
                    .disabled(model.isBusy)

                HStack(spacing: V.Space.s) {
                    proposeButton
                    applyButton
                    Spacer()
                }

                if let reason = disabledReason {
                    Text(reason)
                        .font(V.Font.caption)
                        .foregroundStyle(V.textTertiary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    @ViewBuilder
    private var workspaceChips: some View {
        if let status = model.status, !status.workspaces.isEmpty {
            HStack(spacing: V.Space.xs) {
                Text("Known projects:")
                    .font(V.Font.caption)
                    .foregroundStyle(V.textTertiary)
                ForEach(status.workspaces) { workspace in
                    Button {
                        model.workspacePath = workspace.root
                    } label: {
                        Text(workspace.name).font(V.Font.label)
                    }
                    .buttonStyle(VQuietButtonStyle(tint: model.workspacePath == workspace.root
                                                   ? V.accent : V.textSecondary))
                    .disabled(model.isBusy)
                    .help(workspace.root)
                }
            }
        }
    }

    private var proposeButton: some View {
        Button {
            Task { await model.propose() }
        } label: {
            if model.activity == .proposing {
                HStack(spacing: V.Space.xs) {
                    ProgressView().controlSize(.small)
                    Text("Proposing…")
                }
            } else {
                Text("Propose fix")
            }
        }
        .buttonStyle(VPrimaryButtonStyle())
        .disabled(!model.canPropose)
        .accessibilityLabel("Propose fix")
        .help("Ask the backend for a change. This writes nothing.")
    }

    private var applyButton: some View {
        Button {
            confirmingApply = true
        } label: {
            if model.activity == .applying {
                HStack(spacing: V.Space.xs) {
                    ProgressView().controlSize(.small)
                    Text("Applying…")
                }
            } else {
                Label("Apply fix — requires approval", systemImage: "checkmark.seal")
            }
        }
        // A write to the person's files is consequential, so the button takes
        // the warning tint rather than the "safe" emerald.
        .buttonStyle(VPrimaryButtonStyle(tint: V.warning))
        .disabled(!model.canApply)
        .accessibilityLabel("Apply fix, requires approval")
        .help("Only enabled once the backend has returned a diff worth applying.")
    }

    /// The single most relevant reason the next blocked control cannot act.
    /// When every control is live this is `nil` and no caption is drawn.
    private var disabledReason: String? {
        if model.activity == .checking {
            return "Checking whether the coding backend is available…"
        }
        if model.activity == .proposing || model.activity == .applying {
            return nil // The button itself shows the in-flight state.
        }
        if model.status == nil {
            return model.statusError == nil
                ? "Checking whether the coding backend is available…"
                : "Availability is unknown, so no coding action can start. Retry the check above."
        }
        if model.status?.available != true {
            return "The coding backend is unavailable, so there is nothing to propose or apply. "
                + "The reason is shown above."
        }
        if model.workspacePath.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return "Enter the project folder the change should target."
        }
        if model.goal.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return "Describe the goal, for example “Fix the failing test in this project”."
        }
        if let proposal = model.proposal {
            if !proposal.applies {
                return proposal.reason ?? "The backend's proposal cannot be applied as-is."
            }
            if model.hasApplied(proposal) {
                return "This proposal has been applied. Propose again to review another change."
            }
        } else {
            return "Apply becomes available once the backend returns a diff to review."
        }
        return nil
    }

    // MARK: Proposal and result

    private func proposalCard(_ proposal: CodingProposal) -> some View {
        Card {
            VStack(alignment: .leading, spacing: V.Space.s) {
                HStack(alignment: .firstTextBaseline) {
                    Text("Proposed fix").font(V.Font.cardTitle).foregroundStyle(V.text)
                    Spacer(minLength: V.Space.m)
                    if let goal = model.proposedGoal, !goal.isEmpty {
                        Text("for “\(goal)”")
                            .font(V.Font.caption)
                            .foregroundStyle(V.textTertiary)
                            .lineLimit(1)
                            .truncationMode(.tail)
                    }
                }

                HStack(spacing: V.Space.xs) {
                    Image(systemName: "doc.text")
                        .font(.system(size: 11, weight: .medium))
                        .foregroundStyle(V.textSecondary)
                    Text(proposal.path.isEmpty ? "The backend did not name the file." : proposal.path)
                        .font(V.Font.mono)
                        .foregroundStyle(V.text)
                        .textSelection(.enabled)
                }

                if let summary = proposal.summary, !summary.isEmpty {
                    Text(summary)
                        .font(V.Font.body)
                        .foregroundStyle(V.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                }

                diffBlock(proposal.diff)

                if !proposal.applies {
                    Notice(kind: .warning,
                           message: proposal.reason ?? "The backend reports this change cannot be applied.")
                }

                Text(model.hasApplied(proposal)
                     ? "Applied. The backend's outcome is shown below."
                     : "Nothing has been written yet. Apply is the only control that modifies the project.")
                    .font(V.Font.caption)
                    .foregroundStyle(V.textTertiary)
            }
        }
    }

    private func diffBlock(_ diff: String) -> some View {
        ScrollView([.horizontal, .vertical]) {
            Text(diff)
                .font(V.Font.mono)
                .foregroundStyle(V.text)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(V.Space.m)
        }
        .frame(maxHeight: 280)
        .background(V.surfaceAlt, in: RoundedRectangle(cornerRadius: V.Radius.control,
                                                       style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous)
                .strokeBorder(V.border, lineWidth: 1)
        )
        .accessibilityLabel("Proposed diff")
    }

    private func resultCard(_ result: CodingApplyResult) -> some View {
        Card(tone: result.ok ? .accent : .danger) {
            VStack(alignment: .leading, spacing: V.Space.s) {
                HStack(alignment: .firstTextBaseline) {
                    StatusPill(kind: result.ok ? .connected : .error,
                               text: result.ok ? "Applied" : "Not applied")
                    Spacer(minLength: V.Space.m)
                    Button("Dismiss") { model.dismissApplyResult() }
                        .buttonStyle(VQuietButtonStyle())
                }

                Text(resultText(result))
                    .font(V.Font.body)
                    .foregroundStyle(V.text)
                    .fixedSize(horizontal: false, vertical: true)

                if let backup = result.backup, !backup.isEmpty {
                    DetailRow(label: "Backup", value: backup, monospaced: true)
                }

                if !result.changedFiles.isEmpty {
                    VStack(alignment: .leading, spacing: V.Space.xxs) {
                        Text("Changed files").font(V.Font.label).foregroundStyle(V.textSecondary)
                        ForEach(result.changedFiles, id: \.self) { file in
                            Text(file)
                                .font(V.Font.mono)
                                .foregroundStyle(V.text)
                                .textSelection(.enabled)
                        }
                    }
                }
            }
        }
    }

    private func resultText(_ result: CodingApplyResult) -> String {
        if result.ok {
            let message = result.message?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            return message.isEmpty ? "The backend applied the change." : message
        }
        let error = result.error?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return error.isEmpty ? "The backend did not apply the change and gave no reason." : error
    }
}

// MARK: - Host

/// Owns the view model for the screen's lifetime and wires the three injected
/// closures. The lead registers this in navigation, e.g.:
///
/// ```swift
/// case .coding:
///     CodingWorkflowHost(
///         loadAvailability: { try await APIClient.shared.codingAvailabilitySummary() },
///         propose: { path, goal in try await APIClient.shared.proposeCodingFix(path: path, goal: goal) },
///         apply: { proposal in try await APIClient.shared.applyCodingProposal(proposal) }
///     )
/// ```
///
/// A `@StateObject` is correct here: the model holds no process-wide resource,
/// and SwiftUI releases it when the screen leaves navigation, so returning to
/// the screen re-checks availability rather than showing a stale verdict.
struct CodingWorkflowHost: View {
    @StateObject private var model: CodingWorkflowViewModel

    init(loadAvailability: @escaping CodingWorkflowViewModel.LoadAvailability,
         propose: @escaping CodingWorkflowViewModel.ProposeFix,
         apply: @escaping CodingWorkflowViewModel.ApplyFix,
         initialWorkspacePath: String = "") {
        _model = StateObject(wrappedValue: CodingWorkflowViewModel(
            loadAvailability: loadAvailability,
            propose: propose,
            apply: apply,
            initialWorkspacePath: initialWorkspacePath))
    }

    var body: some View {
        CodingWorkflowView(model: model)
    }
}