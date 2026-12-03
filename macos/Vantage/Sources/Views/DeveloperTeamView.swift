import SwiftUI
import AppKit
import Foundation

/// Developer Team: a workspace that launches a *team* of coding workers on a
/// project folder and shows exactly what each one did.
///
/// `jarvis/coding/agent_team.py` runs a mission's tasks concurrently, each in
/// its own worktree, and reports per-task `id`, `state`, `start`/`finish`,
/// `files_changed`, `diff` and `error`, plus the observed `peak_concurrent`. That
/// power had no screen: the only native coding surface drove a single agent.
/// This is the door to the team.
///
/// Three rules, the same ones the rest of the app holds screens to:
///
/// 1. **Every control calls the real route.** No decorative button and no
///    client-side "sample run". The tasks listed are the ones the backend
///    returned — their states, changed files and diffs are what it reported.
/// 2. **Nothing is faked.** The task list shows the real states (`QUEUED`,
///    `RUNNING`, `COMPLETED`, `FAILED`, `BLOCKED`, `CANCELLED`); there is no
///    invented progress bar standing in for work that has not happened.
/// 3. **A failure is shown, never swallowed.** A transport error, a non-2xx, or
///    the backend's own `ok: false` with an `error` all surface in a `Notice`
///    the person can read.
///
/// There is no `/coding/team` route on the backend yet, so this view is coded
/// against the written contract and decodes it **tolerantly** — `files_changed`
/// as either a list of paths (the contract) or a count (what the engine's
/// `run()` returns today), absent task fields defaulted — so a wording change on
/// either side degrades to "shown less", not "every run fails to decode".
struct DeveloperTeamView: View {
    private let api = APIClient.shared

    /// The backend's real accepted range — `MAX_TEAM_TASKS` /`MAX_TEAM_CONCURRENCY`
    /// in `jarvis/coding/agent_team.py`. The steppers must not offer more than the
    /// route will honour: before this, the view offered wider ranges than the
    /// route accepts, so a person's choice was silently reduced.
    private static let maxTasks = 6
    private static let maxConcurrency = 4

    @State private var projectPath = ""
    @State private var goal = ""
    @State private var taskCount = 3
    @State private var maxConcurrent = 3

    @State private var result: TeamRunResult?
    @State private var error: String?
    @State private var running = false
    /// Set when the backend returned a plan that needs a person's approval.
    @State private var pendingConfirmation: String?
    @State private var approvalMessage: String?
    @State private var plannedTasks: [PlannedTeamTask] = []

    /// The backend's wall-clock budget for one orchestrator turn is 60s with a
    /// per-task timeout inside it. Three sequential rounds of tasks is the
    /// realistic worst case, so the request is allowed to sit well past the
    /// client's 8s default while the team works.
    private let runTimeout: TimeInterval = 300

    private var canRun: Bool {
        !projectPath.trimmingCharacters(in: .whitespaces).isEmpty
            && !goal.trimmingCharacters(in: .whitespaces).isEmpty
            && !running
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            PageHeader(
                title: "Developer Team",
                subtitle: "Point at a project, describe the goal, and run a team of coding workers."
            )
            .padding(V.Space.gutter)

            Divider().overlay(V.divider)

            ScrollView {
                VStack(alignment: .leading, spacing: V.Space.l) {
                    configCard
                    outcomeView
                }
                .padding(V.Space.gutter)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
        }
        .background(V.background)
    }

    // MARK: - Configuration

    private var configCard: some View {
        Card {
            VStack(alignment: .leading, spacing: V.Space.m) {
                folderPicker
                multilineGoal
                HStack(alignment: .top, spacing: V.Space.xl) {
                    Stepper(value: $taskCount, in: 1...Self.maxTasks) {
                        Text("Tasks: \(taskCount)")
                            .font(V.Font.body)
                            .foregroundStyle(V.text)
                    }
                    Stepper(value: $maxConcurrent, in: 1...Self.maxConcurrency) {
                        Text("Max concurrent: \(maxConcurrent)")
                            .font(V.Font.body)
                            .foregroundStyle(V.text)
                    }
                    Spacer()
                }
                HStack(spacing: V.Space.s) {
                    Button(running ? "Running…" : "Run team") {
                        Task { await runTeam() }
                    }
                    .buttonStyle(VPrimaryButtonStyle())
                    .disabled(!canRun)
                    if running { ProgressView().controlSize(.small) }
                    Spacer()
                }
            }
        }
    }

    /// A folder picker that sets the project path. It asks the person for the
    /// folder via `NSOpenPanel`; the chosen path is a real directory, not text
    /// the view typed for them.
    private var folderPicker: some View {
        VStack(alignment: .leading, spacing: V.Space.xs) {
            Text("Project folder").font(V.Font.label).foregroundStyle(V.textSecondary)
            HStack(spacing: V.Space.s) {
                Text(projectPath.isEmpty ? "No folder selected" : projectPath)
                    .font(projectPath.isEmpty ? V.Font.body : V.Font.monoBody)
                    .foregroundStyle(projectPath.isEmpty ? V.textTertiary : V.text)
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, V.Space.m)
                    .padding(.vertical, 7)
                    .background(V.surface, in: RoundedRectangle(cornerRadius: V.Radius.control))
                    .overlay(
                        RoundedRectangle(cornerRadius: V.Radius.control)
                            .strokeBorder(V.border, lineWidth: 1))
                Button("Choose…") { chooseFolder() }
                    .buttonStyle(VSecondaryButtonStyle())
                    .disabled(running)
            }
        }
    }

    /// The goal is multi-line on purpose: a team goal is a paragraph of intent,
    /// not one word, and a single-line field would hide the half of it that ran
    /// off the edge.
    private var multilineGoal: some View {
        VStack(alignment: .leading, spacing: V.Space.xs) {
            Text("Goal").font(V.Font.label).foregroundStyle(V.textSecondary)
            TextEditor(text: $goal)
                .font(V.Font.body)
                .frame(height: 96)
                .padding(6)
                .background(V.surface, in: RoundedRectangle(cornerRadius: V.Radius.control))
                .overlay(
                    RoundedRectangle(cornerRadius: V.Radius.control)
                        .strokeBorder(V.border, lineWidth: 1))
                .overlay(alignment: .topLeading) {
                    if goal.isEmpty {
                        Text("What should the team accomplish? e.g. Add input validation and tests to the parser module.")
                            .font(V.Font.body)
                            .foregroundStyle(V.textTertiary)
                            .padding(.horizontal, V.Space.m)
                            .padding(.vertical, 12)
                            .allowsHitTesting(false)
                    }
                }
                .disabled(running)
        }
    }

    // MARK: - Outcome

    @ViewBuilder
    private var outcomeView: some View {
        if let pending = pendingConfirmation {
            approvalCard(confirmationId: pending)
        }
        if let error {
            Notice(kind: .error, message: error)
        } else if let result {
            runSummary(result)
            ForEach(result.tasks) { task in
                TeamTaskCard(task: task)
            }
        }
    }

    /// The plan, shown before it runs. The tasks listed are the ones the
    /// backend derived from the goal -- not copies of the goal text -- and
    /// approving runs exactly this plan.
    private func approvalCard(confirmationId: String) -> some View {
        Card(tone: .plain) {
            VStack(alignment: .leading, spacing: V.Space.s) {
                HStack(spacing: V.Space.s) {
                    Image(systemName: "checkmark.shield").foregroundStyle(V.warning)
                    Text("Approval needed before the team runs")
                        .font(V.Font.cardTitle)
                }
                if let approvalMessage {
                    Text(approvalMessage)
                        .font(V.Font.caption)
                        .foregroundStyle(V.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                ForEach(plannedTasks) { task in
                    HStack(alignment: .top, spacing: V.Space.s) {
                        Text(task.id).font(V.Font.mono).foregroundStyle(V.textSecondary)
                        VStack(alignment: .leading, spacing: 1) {
                            Text(task.outputs.isEmpty ? "(no files named)" : task.outputs)
                                .font(V.Font.body)
                            if let deps = task.depends_on, !deps.isEmpty {
                                Text("after \(deps.joined(separator: ", "))")
                                    .font(V.Font.caption).foregroundStyle(V.textTertiary)
                            }
                        }
                        Spacer()
                    }
                }
                HStack(spacing: V.Space.s) {
                    Button(running ? "Starting…" : "Approve and run") {
                        Task { await approveAndRun() }
                    }
                    .buttonStyle(VPrimaryButtonStyle())
                    .disabled(running)
                    Button("Cancel") {
                        pendingConfirmation = nil
                        plannedTasks = []
                        approvalMessage = nil
                    }
                    .buttonStyle(VQuietButtonStyle())
                    .disabled(running)
                    Spacer()
                }
            }
        }
    }

    /// The whole-run verdict: success only if every task completed, and the
    /// measured peak concurrency — a measurement, not a claim.
    private func runSummary(_ result: TeamRunResult) -> some View {
        Card(tone: result.ok ? .plain : .danger) {
            VStack(alignment: .leading, spacing: V.Space.xs) {
                HStack(alignment: .firstTextBaseline, spacing: V.Space.s) {
                    StatusPill(kind: result.ok ? .connected : .error,
                               text: result.ok ? "Team completed" : "Team did not complete")
                    Spacer()
                    Text("Peak concurrent: \(result.peak_concurrent)")
                        .font(V.Font.mono)
                        .foregroundStyle(V.textSecondary)
                }
                Text(summaryLine(result))
                    .font(V.Font.caption)
                    .foregroundStyle(V.textSecondary)
                if let reason = result.reason, !reason.isEmpty {
                    Text(reason)
                        .font(V.Font.body)
                        .foregroundStyle(V.text)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
    }

    private func summaryLine(_ result: TeamRunResult) -> String {
        // Count per state in a fixed order so the breakdown is stable between
        // runs and a state with zero is simply absent.
        let order = ["COMPLETED", "RUNNING", "QUEUED", "FAILED", "BLOCKED", "CANCELLED"]
        let counts = Dictionary(grouping: result.tasks, by: { $0.state.uppercased() })
            .mapValues { $0.count }
        let parts = order.compactMap { state -> String? in
            guard let n = counts[state], n > 0 else { return nil }
            return "\(n) \(state.lowercased())"
        }
        let base = parts.isEmpty ? "no tasks ran" : parts.joined(separator: " · ")
        return "\(result.tasks.count) task\(result.tasks.count == 1 ? "" : "s") · \(base)"
    }

    // MARK: - Actions

    private func chooseFolder() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.prompt = "Choose"
        panel.message = "Choose the project folder the team should work in."
        if panel.runModal() == .OK, let url = panel.url {
            projectPath = url.path
        }
    }

    private func runTeam(confirmationId: String = "") async {
        error = nil
        running = true
        defer { running = false }
        if confirmationId.isEmpty { result = nil }

        let body = TeamRunRequest(path: projectPath.trimmingCharacters(in: .whitespaces),
                                  goal: goal.trimmingCharacters(in: .whitespaces),
                                  tasks: taskCount,
                                  max_concurrent: maxConcurrent,
                                  confirmation_id: confirmationId.isEmpty ? nil : confirmationId)
        do {
            let answer = try await api.post("/coding/team",
                                            body: body,
                                            timeout: runTimeout,
                                            as: TeamRunResult.self)
            if answer.needsConfirmation, let cid = answer.confirmation_id, !cid.isEmpty {
                // The plan is real and ready; a person has to approve running it.
                // Approving resumes THIS plan rather than re-planning.
                pendingConfirmation = cid
                plannedTasks = answer.plan?.tasks ?? []
                approvalMessage = answer.reply
                    ?? "Running a team of coding workers needs your approval."
                return
            }
            if answer.ok || !answer.tasks.isEmpty {
                result = answer
                pendingConfirmation = nil
                plannedTasks = []
            } else {
                // The backend ran but declined: it said why. Show the why, not
                // an empty screen that looks like nothing happened.
                error = answer.reason ?? "The backend returned no team result."
            }
        } catch {
            self.error = error.localizedDescription
        }
    }

    /// Approve the pending plan (the confirm button in the approval notice).
    private func approveAndRun() async {
        guard let cid = pendingConfirmation else { return }
        // Resolve the confirmation through the same route every other surface
        // uses; the backend checks who may approve it.
        do {
            struct Body: Encodable { let approve: Bool }
            let _: [String: AnyCodable] = try await api.post(
                "/confirm/\(cid)?approve=true", body: Body(approve: true))
        } catch {
            self.error = "The approval could not be recorded: \(error.localizedDescription)"
            return
        }
        await runTeam(confirmationId: cid)
    }
}

// MARK: - Response shapes
//
// Local to this file, defined against the route this view calls. Decoding is
// tolerant because the route does not exist yet and the engine underneath
// reports `files_changed` as a count while the written contract promises a list
// of paths. Both are accepted; neither is invented.

private struct TeamRunRequest: Encodable {
    let path: String
    let goal: String
    let tasks: Int
    let max_concurrent: Int
    let confirmation_id: String?
}

/// The plan the backend derived, shown before approval so the person can see
/// what they are authorising.
private struct PlannedTeamTask: Decodable, Identifiable {
    let id: String
    let writes: [String]?
    let depends_on: [String]?

    var outputs: String { (writes ?? []).joined(separator: ", ") }
}

private struct TeamPlan: Decodable {
    let tasks: [PlannedTeamTask]
    let order: [String]?
}

private struct TeamRunResult: Decodable {
    let ok: Bool
    let peak_concurrent: Int
    let tasks: [TeamTask]
    let error: String?
    let mode: String?
    let needs_confirmation: Bool?
    let confirmation_id: String?
    let reply: String?
    let plan: TeamPlan?

    var needsConfirmation: Bool { needs_confirmation == true }

    /// The one human-readable reason the backend gave for the run's verdict.
    var reason: String? {
        if let error, !error.isEmpty { return error }
        if let reply, !reply.isEmpty { return reply }
        return nil
    }

    private enum CodingKeys: String, CodingKey {
        case ok, peak_concurrent, tasks, error, mode, needs_confirmation,
             confirmation_id, reply, plan
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        ok = try c.decodeIfPresent(Bool.self, forKey: .ok) ?? false
        peak_concurrent = try c.decodeIfPresent(Int.self, forKey: .peak_concurrent) ?? 0
        tasks = try c.decodeIfPresent([TeamTask].self, forKey: .tasks) ?? []
        error = try c.decodeIfPresent(String.self, forKey: .error)
        mode = try c.decodeIfPresent(String.self, forKey: .mode)
        needs_confirmation = try c.decodeIfPresent(Bool.self, forKey: .needs_confirmation)
        confirmation_id = try c.decodeIfPresent(String.self, forKey: .confirmation_id)
        reply = try c.decodeIfPresent(String.self, forKey: .reply)
        plan = try c.decodeIfPresent(TeamPlan.self, forKey: .plan)
    }
}

private struct TeamTask: Decodable, Identifiable {
    let id: String
    let state: String
    let start: Double?
    let finish: Double?
    /// The changed files, whether the backend sent a list of paths or a count.
    let changedFiles: [String]
    let changedCount: Int
    let diff: String
    let error: String?

    private enum CodingKeys: String, CodingKey {
        case id, state, start, finish, diff, error
        case files_changed
        case files
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decodeIfPresent(String.self, forKey: .id) ?? "?"
        state = try c.decodeIfPresent(String.self, forKey: .state) ?? "UNKNOWN"
        start = try c.decodeIfPresent(Double.self, forKey: .start)
        finish = try c.decodeIfPresent(Double.self, forKey: .finish)
        diff = try c.decodeIfPresent(String.self, forKey: .diff) ?? ""
        error = try c.decodeIfPresent(String.self, forKey: .error)

        // The engine sends `files_changed` as a COUNT and `files` as the path
        // list (agent_team.py). The old decode read the count from
        // `files_changed` and never read `files`, so the paths it was sent were
        // discarded. Read both; a legacy list under `files_changed` still works.
        let paths = try c.decodeIfPresent([String].self, forKey: .files)
            ?? (try? c.decode([String].self, forKey: .files_changed))
            ?? []
        let count = try c.decodeIfPresent(Int.self, forKey: .files_changed)
            ?? paths.count
        changedFiles = paths
        changedCount = max(count, paths.count)
    }

    /// Seconds the task held a slot, once it has both endpoints.
    var elapsed: Double? {
        guard let start, let finish else { return nil }
        return max(0, finish - start)
    }

    var isTerminal: Bool {
        ["COMPLETED", "FAILED", "BLOCKED", "CANCELLED"].contains(state.uppercased())
    }
}

// MARK: - Task row

private struct TeamTaskCard: View {
    let task: TeamTask

    var body: some View {
        Card {
            VStack(alignment: .leading, spacing: V.Space.s) {
                HStack(alignment: .firstTextBaseline, spacing: V.Space.s) {
                    Text(task.id)
                        .font(V.Font.monoBody)
                        .foregroundStyle(V.text)
                        .lineLimit(1)
                    Spacer()
                    if let elapsed = task.elapsed {
                        Text(String(format: "%.1fs", elapsed))
                            .font(V.Font.mono)
                            .foregroundStyle(V.textTertiary)
                    }
                    StatusPill(kind: kind, text: task.state)
                }

                if let error = task.error, !error.isEmpty {
                    Text(error)
                        .font(V.Font.caption)
                        .foregroundStyle(V.danger)
                        .fixedSize(horizontal: false, vertical: true)
                }

                // Changed files and the diff are shown once the task has
                // finished — there is nothing to report while it is still
                // running, and inventing a placeholder would be the fake
                // progress this screen must never show.
                if task.isTerminal {
                    changedFilesView
                    diffView
                }
            }
        }
    }

    @ViewBuilder
    private var changedFilesView: some View {
        if !task.changedFiles.isEmpty {
            VStack(alignment: .leading, spacing: V.Space.xxs) {
                Text("Changed files")
                    .font(V.Font.label)
                    .foregroundStyle(V.textSecondary)
                ForEach(task.changedFiles, id: \.self) { file in
                    Text(file)
                        .font(V.Font.mono)
                        .foregroundStyle(V.text)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        } else if task.changedCount > 0 {
            // The engine reported a count, not paths. Say exactly that rather
            // than pretending the paths are known.
            Text("\(task.changedCount) file\(task.changedCount == 1 ? "" : "s") changed")
                .font(V.Font.caption)
                .foregroundStyle(V.textSecondary)
        } else if task.state.uppercased() == "COMPLETED" {
            Text("No files changed")
                .font(V.Font.caption)
                .foregroundStyle(V.textTertiary)
        }
    }

    @ViewBuilder
    private var diffView: some View {
        if !task.diff.isEmpty {
            VStack(alignment: .leading, spacing: V.Space.xxs) {
                Text("Diff")
                    .font(V.Font.label)
                    .foregroundStyle(V.textSecondary)
                // A preview, not the whole patch: a long diff would push the
                // rest of the report off-screen.
                ScrollView(.horizontal, showsIndicators: true) {
                    Text(diffPreview)
                        .font(V.Font.mono)
                        .foregroundStyle(V.text)
                        .textSelection(.enabled)
                        .padding(V.Space.s)
                }
                .frame(maxHeight: 200)
                .background(V.surfaceAlt, in: RoundedRectangle(cornerRadius: V.Radius.control))
            }
        }
    }

    /// The first handful of diff lines, with a clear note when more were cut.
    private var diffPreview: String {
        let lines = task.diff.split(separator: "\n", omittingEmptySubsequences: false)
        let limit = 40
        if lines.count <= limit { return task.diff }
        let head = lines.prefix(limit).joined(separator: "\n")
        return head + "\n… \(lines.count - limit) more line\(lines.count - limit == 1 ? "" : "s")"
    }

    private var kind: StatusKind {
        switch task.state.uppercased() {
        case "COMPLETED": return .connected
        case "RUNNING", "QUEUED": return .pending
        case "FAILED", "BLOCKED": return .error
        case "CANCELLED": return .idle
        default: return .idle
        }
    }
}