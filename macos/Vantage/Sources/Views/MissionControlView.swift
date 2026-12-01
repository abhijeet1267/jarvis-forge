import SwiftUI

/// Mission Control: the live state of every mission, and what actually verified it.
///
/// Three rules from the rest of the app apply here and are the reason this view
/// is not a simple list:
///
/// * **A count is a claim about the backend.** "No missions" is only shown when
///   the read succeeded; a failed read shows the error and nothing else.
/// * **A verdict is not a colour.** Each mission states in words whether it is
///   verified, partial, failed or unknown, because a person reading a screenshot
///   or using VoiceOver gets no information from a green dot.
/// * **Verification is inspectable.** Selecting a mission opens ProofLens, which
///   answers claim by claim what was observed -- including "nothing was", which
///   is the honest answer for a mission whose verifier could not check.
struct MissionControlView: View {

    @State private var missions: [APIModels.Mission] = []
    @State private var selected: APIModels.Mission?
    @State private var proof: APIModels.MissionProof?
    /// Set only when the proof read *failed*, so the panel can tell "still
    /// reading" from "asked and could not be read". Swallowing this made a
    /// failed read render as a permanent "Reading the evidence…".
    @State private var proofError: String?
    @State private var receipt: APIModels.MissionReceipt?
    /// Set only when the receipt read *failed*, so the panel can distinguish
    /// "not asked for yet" from "asked and could not be read". Silence on a
    /// failed read would read as a mission with no receipt.
    @State private var receiptError: String?
    @State private var receiptLoading = false
    @State private var isLoading = true
    @State private var errorMessage: String?
    /// The goal being composed. Creating a mission from here is the whole point
    /// of a control screen -- a list you can only read is a log, not a control.
    @State private var newGoal = ""
    @State private var newCondition = ""
    @State private var creating = false
    @State private var acting: String?
    @State private var runNote: String?
    /// Cancelling is not undoable, so it asks first.
    @State private var confirmingCancel = false
    /// Artifacts this mission produced, and which mission they were read for.
    @State private var missionArtifactsList: [APIModels.DesignAsset] = []
    @State private var missionArtifactsLoadedFor: String?
    @State private var missionArtifactsError: String?
    /// A mission another screen asked this one to open. Consumed once, so a
    /// re-render cannot keep re-selecting it and fighting the person.
    static var pendingFocus: String?

    private let api = APIClient.shared

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: V.Space.l) {
                PageHeader(title: "Mission Control",
                           subtitle: "What Vantage was asked to do, and what it can prove.")

                if let error = errorMessage {
                    ErrorBanner(message: error, retry: { Task { await load() } })
                }

                composer

                if missions.isEmpty && !isLoading && errorMessage == nil {
                    EmptyState(
                        symbol: "target",
                        title: "No missions yet",
                        message: "A mission records an outcome and the conditions that "
                            + "prove it. None has been created on this backend.")
                }

                if !missions.isEmpty {
                    SectionHeader("Missions")
                    VStack(spacing: V.Space.s) {
                        ForEach(missions) { mission in
                            MissionRow(mission: mission,
                                       isSelected: selected?.mission_id == mission.mission_id)
                                .contentShape(Rectangle())
                                .onTapGesture {
                                    selected = mission
                                    // A receipt belongs to the mission it was
                                    // read for; keeping the last one visible
                                    // would attribute evidence to the wrong
                                    // mission. loadProof clears it as well.
                                    Task { await loadProof(mission.mission_id) }
                                    Task { await loadMissionArtifacts(mission.mission_id) }
                                }
                                // A bare `onTapGesture` publishes no AXPress,
                                // so the row was mouse-only: VoiceOver could
                                // not select a mission, and neither could any
                                // other accessibility client -- including this
                                // project's own desktop executor, which found
                                // the row as inert text while a mission sat
                                // waiting for approval. The panel that holds
                                // Allow/Deny lives behind this selection, so
                                // the row is the only way in.
                                .accessibilityElement(children: .combine)
                                .accessibilityAddTraits(.isButton)
                                .accessibilityAction {
                                    selected = mission
                                    Task { await loadProof(mission.mission_id) }
                                    Task { await loadMissionArtifacts(mission.mission_id) }
                                }
                        }
                    }
                }

                if let mission = selected {
                    controls(for: mission)
                    stepPanel(mission)
                    ProofLensPanel(mission: mission, proof: proof, proofError: proofError,
                                   receipt: receipt, receiptError: receiptError,
                                   receiptLoading: receiptLoading,
                                   loadReceipt: { await loadReceipt(mission.mission_id) })
                    missionArtifacts(mission)
                }
            }
            .padding(V.Space.gutter)
        }
        .background(V.background)
        .task {
            await load()
            consumeFocus()
        }
        .vConfirm(
            "Cancel this mission?",
            message: "The backend records it as cancelled and it will not run. "
                + "Work that already happened is not undone, and a cancelled mission "
                + "does not resume automatically.",
            confirm: "Cancel mission",
            isPresented: $confirmingCancel
        ) {
            if let mission = selected {
                Task { await cancel(mission) }
            }
        }
        // Same reason as Artifacts: a handoff while this screen is already open
        // does not re-run `.task`, so the request has to be observed too.
        .onChange(of: AppNavigation.shared.request?.id) { _ in
            if AppNavigation.shared.request?.missionID != nil { consumeFocus() }
        }
    }

    /// Open the mission a handoff named, once.
    ///
    /// Searching the loaded list alone is not enough. "Open mission" fires right
    /// after JARVIS created one, and the list on screen was read before it
    /// existed -- so the id is not in `missions` yet and the handoff would do
    /// nothing at all. That is the common case, not an edge: the link exists
    /// precisely for the mission just made.
    ///
    /// So the id is fetched when it is not already known, which also means the
    /// screen shows the mission's *current* state rather than a stale row. A
    /// genuinely unknown id still selects nothing: the fetch fails and the list
    /// stays as it is, which is the honest outcome rather than an invented row.
    private func consumeFocus() {
        guard let wanted = Self.pendingFocus else { return }
        Self.pendingFocus = nil
        if let match = missions.first(where: { $0.mission_id == wanted }) {
            select(match)
            return
        }
        Task { @MainActor in
            guard let fetched: APIModels.Mission =
                    try? await api.get("/missions/\(wanted)") else { return }
            // The person may have picked a different mission while it loaded;
            // in that case their choice wins.
            if selected?.mission_id == nil || selected?.mission_id == wanted {
                select(fetched)
            }
        }
    }

    /// Stop a mission. The backend decides whether that is legal from its
    /// current state; a refusal is reported rather than retried.
    private func cancel(_ mission: APIModels.Mission) async {
        acting = "cancel:\(mission.mission_id)"
        runNote = nil
        defer { acting = nil }
        do {
            let updated: APIModels.Mission = try await api.post(
                "/missions/\(mission.mission_id)/cancel", body: nil,
                as: APIModels.Mission.self)
            runNote = "Cancelled."
            selected = updated
            await load()
        } catch {
            runNote = error.localizedDescription
        }
    }

    private func select(_ mission: APIModels.Mission) {
        selected = mission
        Task { await loadProof(mission.mission_id) }
        Task { await loadMissionArtifacts(mission.mission_id) }
    }

    private func load() async {
        isLoading = true
        errorMessage = nil
        do {
            let response: APIModels.MissionList = try await api.get("/missions?limit=50")
            missions = response.missions
        } catch {
            // Keep the previous list rather than claiming there are none.
            errorMessage = error.localizedDescription
        }
        isLoading = false
    }

    private func loadProof(_ missionID: String) async {
        proof = nil
        proofError = nil
        // A receipt read answers a question about one mission; selecting a
        // different one must not re-use it — nor leave its in-flight loading
        // flag set on the newly selected mission's panel.
        receipt = nil
        receiptError = nil
        receiptLoading = false
        do {
            let loaded: APIModels.MissionProof = try await api.get("/missions/\(missionID)/proof")
            // The read is asynchronous. If a different mission was selected
            // while it ran, this evidence answers the old question and must not
            // appear under the new one.
            guard selected?.mission_id == missionID else { return }
            proof = loaded
        } catch {
            guard selected?.mission_id == missionID else { return }
            proof = nil
            proofError = error.localizedDescription
        }
    }

    /// Read the Outcome Receipt on demand.
    ///
    /// Not loaded with ProofLens because it is the exportable record, asked for
    /// when a person wants it — a GET, so asking twice costs nothing and
    /// changes nothing. A failure is reported as a failed read, never as a
    /// mission that has no receipt.
    private func loadReceipt(_ missionID: String) async {
        receiptLoading = true
        receiptError = nil
        defer {
            // Only the selected mission owns the loading flag; a stale read for
            // a mission that is no longer selected must not clear it.
            if selected?.mission_id == missionID { receiptLoading = false }
        }
        do {
            let loaded: APIModels.MissionReceipt = try await api.get("/missions/\(missionID)/receipt")
            // A receipt belongs to the mission it was read for. If the selection
            // changed while this ran, attaching it here would attribute this
            // evidence to the wrong mission — the exact mistake this panel
            // exists to prevent.
            guard selected?.mission_id == missionID else { return }
            receipt = loaded
        } catch {
            guard selected?.mission_id == missionID else { return }
            receipt = nil
            receiptError = error.localizedDescription
        }
    }

    // MARK: - Controls

    /// Act on the selected mission: run it, or approve a parked one.
    ///
    /// Approving issues a scoped lease and submits the confirmation the mission
    /// is actually waiting on, so the resume is the same durable invocation
    /// rather than a fresh attempt. The button says what it will do; it never
    /// shows a success state the backend did not report.
    @ViewBuilder
    private func controls(for mission: APIModels.Mission) -> some View {
        VStack(alignment: .leading, spacing: V.Space.s) {
            SectionHeader("Actions")
            HStack(spacing: V.Space.s) {
                switch mission.state {
                case "draft":
                    actionButton("Run this mission", busyKey: "run:\(mission.mission_id)") {
                        await run(mission, approving: false)
                    }
                case "awaiting_approval":
                    actionButton("Approve and run", busyKey: "approve:\(mission.mission_id)") {
                        await run(mission, approving: true)
                    }
                case "running":
                    Text("This mission is running.").font(V.Font.caption)
                        .foregroundColor(V.textSecondary)
                case "paused", "blocked", "recovering":
                    // These are work that stopped, not work that finished. The
                    // backend can resume all three (`POST /missions/{id}/resume`)
                    // and used to be unable to -- `run()` moved to RUNNING only
                    // from PLANNED and AWAITING_APPROVAL, so a resume ran the
                    // steps and then died on the final transition. This screen
                    // said "Nothing to do" for them, which was wrong twice over.
                    //
                    // Resuming runs the plan; it does not authorize it. Any step
                    // that needs a person still parks, and this screen shows it.
                    actionButton("Resume this mission",
                                 busyKey: "resume:\(mission.mission_id)") {
                        await resume(mission)
                    }
                default:
                    Text("Nothing to do: this mission is \(mission.state).")
                        .font(V.Font.caption).foregroundColor(V.textTertiary)
                }
                // Cancelling is available whenever the backend would accept it.
                // A terminal mission has nothing to cancel, and offering the
                // button there would produce a 409 the person has to decode.
                if !["completed", "failed", "cancelled", "partially_completed"]
                    .contains(mission.state) {
                    Button("Cancel mission") { confirmingCancel = true }
                        .buttonStyle(VQuietButtonStyle(tint: V.danger))
                        .disabled(acting != nil)
                }
                Spacer()
            }

            if let note = runNote {
                Text(note)
                    .font(V.Font.caption)
                    .foregroundColor(V.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
            }

            stepDecisions(for: mission)

            if mission.state == "awaiting_approval" {
                Text("Approving grants a scoped, single-use lease for this mission's "
                     + "steps and submits the confirmation it is waiting on.")
                    .font(V.Font.caption)
                    .foregroundColor(V.textTertiary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(V.Space.m)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(V.surface)
        .clipShape(RoundedRectangle(cornerRadius: V.Radius.card))
        .overlay(RoundedRectangle(cornerRadius: V.Radius.card)
            .stroke(V.border, lineWidth: 1))
    }

    /// One row per pending step, with its own approve and deny.
    ///
    /// The two decisions are deliberately separate buttons on separate rows: an
    /// approval for one step must never be read as approval for another, and a
    /// single "approve everything" control would make that distinction
    /// invisible.
    @ViewBuilder
    private func stepDecisions(for mission: APIModels.Mission) -> some View {
        let pending = (mission.steps ?? []).filter { $0.status == "pending" }
        if !pending.isEmpty {
            VStack(alignment: .leading, spacing: V.Space.xs) {
                SectionHeader("Steps awaiting a decision")
                ForEach(pending) { step in
                    VStack(alignment: .leading, spacing: V.Space.xs) {
                        Text(step.title.isEmpty ? step.step_id : step.title)
                            .font(V.Font.label).foregroundColor(V.text)
                        if let detail = step.detail, !detail.isEmpty {
                            Text(detail)
                                .font(V.Font.caption)
                                .foregroundColor(V.textSecondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        HStack(spacing: V.Space.s) {
                            Button("Allow") {
                                Task { await decide(mission, step: step, approve: true) }
                            }
                            .buttonStyle(VPrimaryButtonStyle())
                            // An expired approval cannot authorize anything:
                            // the runner refuses it and the mission goes BLOCKED.
                            // Offering the button anyway is what made a person
                            // press Allow and read "Ended blocked" -- the button
                            // outlived the answer it submitted.
                            .disabled(acting != nil || !approvalAnswerable(mission))

                            if let note = mission.parked_approval?.expiredNote {
                                Text(note)
                                    .font(V.Font.caption)
                                    .foregroundColor(V.warning)
                                    .fixedSize(horizontal: false, vertical: true)
                            }

                            Button("Deny") {
                                Task { await decide(mission, step: step, approve: false) }
                            }
                            .buttonStyle(VPrimaryButtonStyle())
                            .tint(V.danger)
                            .disabled(acting != nil)
                            Spacer()
                        }
                    }
                    .padding(V.Space.s)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(V.surface)
                    .clipShape(RoundedRectangle(cornerRadius: V.Radius.control))
                }
            }
        }
    }

    private func decide(_ mission: APIModels.Mission, step: APIModels.MissionStep,
                        approve: Bool) async {
        acting = "step:\(step.step_id)"
        runNote = nil
        defer { acting = nil }
        do {
            var leaseID: String?
            if approve {
                // A lease is *scoped, single-use authority for one named
                // resource*, and only a step that writes one (`path`) can
                // satisfy that. Minting `write_file` unconditionally meant every
                // Allow on a desktop step created a lease that could never apply
                // -- and the backend answered 409 "the lease does not
                // authorize this step", so the approval never reached the
                // mission. Measured 2026-11-29 through the native Allow button
                // on S2 of a note mission (tool `desktop_shortcut`).
                //
                // `/steps/{id}/decide` is the confirmation itself and needs no
                // lease for a step that has no file scope; the mission-level Run
                // is the executor. So a lease is issued only where the step
                // names the resource it would spend it on.
                if let path = step.params?["path"]?.text, !path.isEmpty {
                    let lease: APIModels.MissionLease = try await api.post(
                        "/missions/\(mission.mission_id)/leases",
                        body: APIModels.MissionLeaseRequest(
                            capability: step.tool ?? "write_file", scope: [path],
                            max_uses: 1, ttl_seconds: 300),
                        as: APIModels.MissionLease.self)
                    leaseID = lease.lease_id
                }
            }
            let updated: APIModels.Mission = try await api.post(
                "/missions/\(mission.mission_id)/steps/\(step.step_id)/decide",
                body: APIModels.StepDecisionRequest(
                    decision: approve ? "approve" : "deny", lease_id: leaseID),
                as: APIModels.Mission.self)
            runNote = approve
                // "It runs when the mission runs" was the whole of the advice,
                // and after it the obvious next press was Run. But a note
                // mission parks each destructive step separately, so Run
                // executes the step that was just allowed and stops at the
                // next one -- which is correct, and looks like a failure unless
                // it is said in advance.
                ? "Allowed \(step.step_id). Press Run to execute it; if a later "
                  + "step comes up for approval, allow that one and run again."
                : "Denied \(step.step_id); the mission is blocked."
            selected = updated
            await load()
        } catch {
            runNote = error.localizedDescription
        }
    }

    private func actionButton(_ title: String, busyKey: String,
                              work: @escaping () async -> Void) -> some View {
        Button(acting == busyKey ? "Working…" : title) {
            Task { await work() }
        }
        .buttonStyle(VPrimaryButtonStyle())
        .disabled(acting != nil)
    }

    /// Run or approve. Approval issues a lease first, then submits the
    /// confirmation the mission recorded when it parked.
    private func run(_ mission: APIModels.Mission, approving: Bool) async {
        acting = (approving ? "approve:" : "run:") + mission.mission_id
        runNote = nil
        defer { acting = nil }
        do {
            var approval: APIModels.MissionApproval?
            if approving {
                guard let confirmation = parkedConfirmation(mission) else {
                    runNote = "This mission is waiting on a confirmation this app "
                        + "cannot read, so it was not approved."
                    return
                }
                // Same rule as the per-step Allow: a lease is only meaningful
                // for a step that names a file it writes. Creating one for a
                // desktop step made the backend refuse the whole approval with
                // "the lease does not authorize this step".
                var leaseID: String?
                if let path = mission.steps?.first?.params?["path"]?.text,
                   !path.isEmpty {
                    let lease: APIModels.MissionLease = try await api.post(
                        "/missions/\(mission.mission_id)/leases",
                        body: APIModels.MissionLeaseRequest(
                            capability: "write_file", scope: [path],
                            max_uses: 8, ttl_seconds: 600),
                        as: APIModels.MissionLease.self)
                    leaseID = lease.lease_id
                }
                approval = APIModels.MissionApproval(
                    confirmation_id: confirmation, lease_id: leaseID ?? "")
            }

            let updated: APIModels.Mission = try await api.post(
                "/missions/\(mission.mission_id)/run",
                body: APIModels.MissionRunRequest(approval: approval),
                as: APIModels.Mission.self)

            runNote = "Ended \(updated.state); outcome: \(updated.verdict)."
                + ((updated.reason ?? "").isEmpty ? "" : " \((updated.reason ?? ""))")
            selected = updated
            await load()
        } catch {
            runNote = error.localizedDescription
        }
    }

    /// Resume a mission that stopped in a state it can be continued from.
    ///
    /// `POST /missions/{id}/resume` is the backend's own gated path: it refuses a
    /// mission with no project link and a mission that already finished, and each
    /// step still goes through the permission engine. This screen does not
    /// re-implement any of that -- it reports what the backend answered, which is
    /// why a mission needing approval comes back parked rather than done.
    private func resume(_ mission: APIModels.Mission) async {
        acting = "resume:\(mission.mission_id)"
        runNote = nil
        defer { acting = nil }
        do {
            let updated: APIModels.Mission = try await api.post(
                "/missions/\(mission.mission_id)/resume",
                body: nil,
                as: APIModels.Mission.self)
            runNote = "Resumed; now \(updated.state)."
                + ((updated.reason ?? "").isEmpty ? "" : " \((updated.reason ?? ""))")
            selected = updated
            await load()
        } catch {
            // A refusal (a terminal mission, an unlinked one) is a real answer,
            // not a fault: the backend says which it was.
            runNote = error.localizedDescription
        }
    }

    /// The confirmation the mission is waiting on, from the backend's answer.
    ///
    /// This used to scan step details for `"confirmation "` and take the first
    /// hit. That reads correctly while the *first* step is the parked one, and
    /// wrongly the moment an earlier step has already been approved and run: its
    /// detail keeps a "approved by the operator; confirmation CONF-..." line, so
    /// the scan returned a spent id. Mission-level Run then submitted an
    /// approval the runner refused, and the mission went back to waiting while
    /// the person looked at a button that had just "worked". The backend knows
    /// which step is parked, so it says so (`parked_confirmation`) and this side
    /// stops parsing English.
    private func parkedConfirmation(_ mission: APIModels.Mission) -> String? {
        guard let id = mission.parked_confirmation, !id.isEmpty else { return nil }
        return id
    }

    /// Whether the parked approval is still worth offering.
    ///
    /// A backend that predates `parked_approval` reports nothing, and an old
    /// server's card is still the only way to answer it -- so an absent field
    /// keeps the button enabled and the send is left to the runner's own
    /// refusal. Only a server that explicitly says "not answerable" disables it.
    private func approvalAnswerable(_ mission: APIModels.Mission) -> Bool {
        guard let approval = mission.parked_approval else { return true }
        return approval.isAnswerable
    }

    /// The plan as the backend holds it: what has run, what has not, and what
    /// each waiting step is waiting for.
    ///
    /// The receipt shows this *after* the fact. While a mission is running the
    /// same information is the only way to tell "working" from "stuck": a step
    /// whose `depends_on` has not finished is waiting on purpose, and one with no
    /// dependencies that sits `pending` is a different problem. The backend has
    /// always sent `depends_on`; nothing decoded it, so the two looked identical.
    @ViewBuilder
    private func stepPanel(_ mission: APIModels.Mission) -> some View {
        if let steps = mission.steps, !steps.isEmpty {
            VStack(alignment: .leading, spacing: V.Space.s) {
                SectionHeader("Plan")
                Text("\(steps.filter { $0.status == "done" }.count) of \(steps.count) step(s) done.")
                    .font(V.Font.caption)
                    .foregroundColor(V.textSecondary)
                ForEach(steps) { step in
                    HStack(alignment: .top, spacing: V.Space.s) {
                        Text(marker(for: step.status))
                            .foregroundColor(colour(for: step.status))
                        VStack(alignment: .leading, spacing: 1) {
                            Text(step.title.isEmpty ? step.step_id : step.title)
                                .font(V.Font.body)
                                .foregroundColor(V.text)
                            HStack(spacing: V.Space.xs) {
                                Text(step.status)
                                    .font(V.Font.caption).foregroundColor(V.textTertiary)
                                if let tool = step.tool, !tool.isEmpty {
                                    Text("·").foregroundColor(V.textTertiary)
                                    Text(tool).font(V.Font.mono)
                                        .foregroundColor(V.textTertiary)
                                }
                                if !step.dependencies.isEmpty {
                                    Text("·").foregroundColor(V.textTertiary)
                                    // Named, not implied: this is the answer to
                                    // "why has nothing happened yet".
                                    Text("after " + step.dependencies.joined(separator: ", "))
                                        .font(V.Font.caption).foregroundColor(V.textSecondary)
                                }
                            }
                            if let detail = step.detail, !detail.isEmpty {
                                Text(detail)
                                    .font(V.Font.caption)
                                    .foregroundColor(V.textTertiary)
                                    .lineLimit(2)
                            }
                        }
                        Spacer()
                    }
                    .padding(.vertical, 2)
                }
            }
        }
    }

    private func marker(for status: String) -> String {
        switch status {
        case "done": return "●"
        case "failed": return "✕"
        case "skipped": return "–"
        case "running": return "◐"
        default: return "○"
        }
    }

    private func colour(for status: String) -> Color {
        switch status {
        case "done": return V.success
        case "failed": return V.danger
        case "running": return V.accent
        default: return V.textTertiary
        }
    }

    /// What this mission actually produced.
    ///
    /// Read from `/design/assets?mission_id=`, which is the store's own
    /// `for_mission` query -- a different question from "what is in this
    /// project", because a project accumulates artifacts from many missions.
    ///
    /// Nothing is shown until the read succeeds. An empty section after a failed
    /// read would say "this mission produced nothing", which is a claim the
    /// backend never made.
    @ViewBuilder
    private func missionArtifacts(_ mission: APIModels.Mission) -> some View {
        if missionArtifactsLoadedFor == mission.mission_id {
            if let error = missionArtifactsError {
                Notice(kind: .error, message: error, actionTitle: "Retry") {
                    Task { await loadMissionArtifacts(mission.mission_id) }
                }
            } else if !missionArtifactsList.isEmpty {
                VStack(alignment: .leading, spacing: V.Space.s) {
                    SectionHeader("Produced by this mission")
                    ForEach(missionArtifactsList) { asset in
                        HStack(alignment: .top, spacing: V.Space.s) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(asset.title).font(V.Font.body)
                                    .foregroundColor(V.text)
                                HStack(spacing: V.Space.xs) {
                                    Text(asset.kind).font(V.Font.caption)
                                        .foregroundColor(V.textSecondary)
                                    Text("·").foregroundColor(V.textTertiary)
                                    Text(asset.filename).font(V.Font.mono)
                                        .foregroundColor(V.textTertiary)
                                }
                            }
                            Spacer()
                            // Opens the exact artifact, not the Artifacts screen in
                            // general: the id travels with the handoff, so the
                            // destination selects this one rather than the first
                            // artifact that looks similar.
                            Button("Open") {
                                AppNavigation.shared.openArtifact(asset.asset_id)
                            }
                            .buttonStyle(VQuietButtonStyle())
                        }
                        .padding(.vertical, 2)
                    }
                }
            }
        }
    }

    private func loadMissionArtifacts(_ missionID: String) async {
        do {
            let reply: APIModels.DesignAssetList = try await api.get(
                "/design/assets?mission_id=\(missionID)")
            // Guard against a late response for a mission the person already
            // moved off: attributing artifacts to the wrong mission is exactly
            // the confusion this panel exists to remove.
            guard selected?.mission_id == missionID else { return }
            missionArtifactsList = reply.assets
            missionArtifactsLoadedFor = missionID
            missionArtifactsError = nil
        } catch {
            guard selected?.mission_id == missionID else { return }
            missionArtifactsList = []
            missionArtifactsLoadedFor = missionID
            missionArtifactsError = error.localizedDescription
        }
    }

    // MARK: - Composer

        /// Create a mission: a goal, and at least one condition that proves it.
        ///
        /// The acceptance condition is required here rather than optional, because a
        /// mission with nothing to check cannot honestly complete -- the backend
        /// refuses it, and asking up front is kinder than letting the person find
        /// out at the end.
        private var composer: some View {
            VStack(alignment: .leading, spacing: V.Space.s) {
                SectionHeader("New mission")
                TextField("What should Vantage achieve?", text: $newGoal)
                    .textFieldStyle(.roundedBorder)
                    .font(V.Font.body)
                TextField("How will we know it worked? (a condition you can check)",
                          text: $newCondition)
                    .textFieldStyle(.roundedBorder)
                    .font(V.Font.body)

                HStack(spacing: V.Space.s) {
                    Button(creating ? "Creating…" : "Create mission") {
                        Task { await createMission() }
                    }
                    .buttonStyle(VPrimaryButtonStyle())
                    .disabled(newGoal.trimmingCharacters(in: .whitespaces).isEmpty
                              || newCondition.trimmingCharacters(in: .whitespaces).isEmpty
                              || creating)
                    Spacer()
                }
            }
            .padding(V.Space.m)
            .background(V.surface)
            .clipShape(RoundedRectangle(cornerRadius: V.Radius.card))
            .overlay(RoundedRectangle(cornerRadius: V.Radius.card)
                .stroke(V.border, lineWidth: 1))
        }

        private func createMission() async {
            creating = true
            errorMessage = nil
            do {
                let created: APIModels.Mission = try await api.post(
                    "/missions",
                    body: APIModels.CreateMissionRequest(
                        request: newGoal.trimmingCharacters(in: .whitespaces),
                        outcome: newGoal.trimmingCharacters(in: .whitespaces),
                        conditions: [APIModels.CreateMissionCondition(
                            statement: newCondition.trimmingCharacters(in: .whitespaces))],
                        steps: []),
                    as: APIModels.Mission.self)
                newGoal = ""
                newCondition = ""
                selected = created
                await load()
            } catch {
                errorMessage = error.localizedDescription
            }
            creating = false
        }
}

// MARK: - Rows

private struct MissionRow: View {
    let mission: APIModels.Mission
    let isSelected: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.xs) {
            HStack(spacing: V.Space.s) {
                Text((mission.outcome ?? "").isEmpty ? mission.request : (mission.outcome ?? ""))
                    .font(V.Font.cardTitle)
                    .foregroundColor(V.text)
                    .lineLimit(2)
                Spacer(minLength: V.Space.s)
                VerdictBadge(verdict: mission.verdict)
            }

            HStack(spacing: V.Space.s) {
                Text(mission.state.replacingOccurrences(of: "_", with: " "))
                    .font(V.Font.caption)
                    .foregroundColor(stateTone(mission.state))
                if let summary = mission.condition_summary, !summary.isEmpty {
                    Text("· \(summaryLine(summary))")
                        .font(V.Font.caption)
                        .foregroundColor(V.textTertiary)
                }
            }
        }
        .padding(V.Space.m)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(isSelected ? V.surfaceAlt : V.surface)
        .clipShape(RoundedRectangle(cornerRadius: V.Radius.card))
        .overlay(RoundedRectangle(cornerRadius: V.Radius.card)
            .stroke(isSelected ? V.accent : V.border, lineWidth: 1))
    }

    private func summaryLine(_ summary: [String: Int]) -> String {
        let parts = ["verified", "failed", "unknown", "pending"]
            .compactMap { key -> String? in
                guard let n = summary[key], n > 0 else { return nil }
                return "\(n) \(key)"
            }
        return parts.joined(separator: ", ")
    }

    /// The state's own tone, distinct from the verdict badge.
    ///
    /// `failed`, `partially_completed` and `cancelled` are physically different
    /// outcomes that all wear the same grey word today, so a mission that
    /// crashed and one the operator stopped read alike. The word is unchanged
    /// (it is the meaning); only its tone now separates danger, partial, and
    /// stopped. The verdict badge stays the authority on *verification*, which
    /// is a separate question from how the run ended.
    private func stateTone(_ state: String) -> Color {
        switch state {
        case "failed": return V.danger
        case "partially_completed": return V.warning
        case "cancelled": return V.textTertiary
        case "completed": return V.textSecondary
        default: return V.textTertiary
        }
    }
}

private struct VerdictBadge: View {
    let verdict: String

    var body: some View {
        // Colour *and* words: the label carries the meaning on its own.
        let (label, tone) = style
        Text(label)
            .font(V.Font.label)
            .foregroundColor(tone)
            .padding(.horizontal, V.Space.s)
            .padding(.vertical, V.Space.xxs)
            .background(tone.opacity(0.12))
            .clipShape(Capsule())
    }

    private var style: (String, Color) {
        switch verdict {
        case "verified": return ("Verified", V.success)
        case "failed": return ("Failed", V.danger)
        case "partial": return ("Partially verified", V.warning)
        default: return ("Not verified", V.textSecondary)
        }
    }
}

// MARK: - ProofLens

private struct ProofLensPanel: View {
    let mission: APIModels.Mission
    let proof: APIModels.MissionProof?
    let proofError: String?
    let receipt: APIModels.MissionReceipt?
    let receiptError: String?
    let receiptLoading: Bool
    let loadReceipt: () async -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.s) {
            SectionHeader("ProofLens — why Vantage believes this")

            if let proof {
                ForEach(proof.claims) { claim in
                    VStack(alignment: .leading, spacing: V.Space.xxs) {
                        Text(claim.claim)
                            .font(V.Font.body)
                            .foregroundColor(V.text)
                        Text(claim.supported
                             ? "Supported by an observation, below."
                             : "Nothing observed. This claim rests on no evidence.")
                            .font(V.Font.caption)
                            .foregroundColor(claim.supported ? V.textSecondary : V.warning)
                        ForEach(Array(claim.observations.enumerated()), id: \.offset) { _, obs in
                            Text("• \(obs.observation)")
                                .font(V.Font.mono)
                                .foregroundColor(V.textSecondary)
                        }
                    }
                    .padding(V.Space.m)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(V.surface)
                    .clipShape(RoundedRectangle(cornerRadius: V.Radius.card))
                }

                Text(proof.evidence_integrity)
                    .font(V.Font.caption)
                    .foregroundColor(V.textTertiary)
                    .fixedSize(horizontal: false, vertical: true)
            } else if let error = proofError {
                // A failed read is not "still reading": say which it was.
                Text("The evidence could not be read: \(error)")
                    .font(V.Font.caption)
                    .foregroundColor(V.danger)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                Text("Reading the evidence…")
                    .font(V.Font.caption)
                    .foregroundColor(V.textTertiary)
            }

            receiptSection
        }
    }

    /// The Outcome Receipt: an exportable record of the same evidence, plus
    /// what each step did. It is read on request, not with ProofLens.
    @ViewBuilder
    private var receiptSection: some View {
        VStack(alignment: .leading, spacing: V.Space.s) {
            HStack(spacing: V.Space.s) {
                Button(receiptLoading ? "Reading receipt…"
                       : (receipt == nil ? "Show outcome receipt" : "Re-read receipt")) {
                    Task { await loadReceipt() }
                }
                .buttonStyle(VPrimaryButtonStyle())
                .disabled(receiptLoading)
                Spacer()
            }

            if let error = receiptError {
                Text("The receipt could not be read: \(error)")
                    .font(V.Font.caption)
                    .foregroundColor(V.danger)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if let receipt {
                ReceiptPanel(receipt: receipt)
            }
        }
        .padding(V.Space.m)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(V.surfaceAlt)
        .clipShape(RoundedRectangle(cornerRadius: V.Radius.card))
        .overlay(RoundedRectangle(cornerRadius: V.Radius.card)
            .stroke(V.border, lineWidth: 1))
    }
}

/// What the receipt says, field by field. Every line shown is a field the
/// server sent; a field that is empty is omitted rather than given placeholder
/// text, so a reviewer can tell what the receipt actually recorded.
private struct ReceiptPanel: View {
    let receipt: APIModels.MissionReceipt

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.s) {
            HStack(spacing: V.Space.s) {
                VerdictBadge(verdict: receipt.verdict)
                Text("Plan revision \(receipt.plan_revision) · record v\(receipt.record_version)")
                    .font(V.Font.caption)
                    .foregroundColor(V.textTertiary)
                Spacer()
            }

            if !receipt.objective.isEmpty {
                Text(receipt.objective)
                    .font(V.Font.cardTitle)
                    .foregroundColor(V.text)
                    .fixedSize(horizontal: false, vertical: true)
            }

            // Step outcomes. A step ran is not a step succeeded, so the status
            // is shown as the server wrote it.
            if !receipt.steps.isEmpty {
                Text("Steps").font(V.Font.label).foregroundColor(V.textSecondary)
                ForEach(receipt.steps) { step in
                    VStack(alignment: .leading, spacing: V.Space.xxs) {
                        HStack(spacing: V.Space.xs) {
                            Text(step.title.isEmpty ? step.step_id : step.title)
                                .font(V.Font.body).foregroundColor(V.text)
                            Spacer(minLength: V.Space.s)
                            Text(step.status)
                                .font(V.Font.mono)
                                .foregroundColor(statusTone(step.status))
                        }
                        if let tool = step.tool, !tool.isEmpty {
                            Text("tool: \(tool)")
                                .font(V.Font.mono).foregroundColor(V.textTertiary)
                        }
                        if let detail = step.detail, !detail.isEmpty {
                            Text(detail)
                                .font(V.Font.caption)
                                .foregroundColor(V.textSecondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .padding(V.Space.s)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(V.surface)
                    .clipShape(RoundedRectangle(cornerRadius: V.Radius.control))
                }
            }

            // Conditions: what was asked, what was seen. An unknown stays
            // labelled unknown — it is never rendered as a pass.
            if !receipt.conditions.isEmpty {
                Text("Conditions").font(V.Font.label).foregroundColor(V.textSecondary)
                ForEach(receipt.conditions) { condition in
                    VStack(alignment: .leading, spacing: V.Space.xxs) {
                        Text(condition.statement)
                            .font(V.Font.body).foregroundColor(V.text)
                            .fixedSize(horizontal: false, vertical: true)
                        Text(condition.status)
                            .font(V.Font.mono)
                            .foregroundColor(statusTone(condition.status))
                        if let observation = condition.observation, !observation.isEmpty {
                            Text(observation)
                                .font(V.Font.mono).foregroundColor(V.textSecondary)
                                .fixedSize(horizontal: false, vertical: true)
                        } else if condition.status != "verified" {
                            Text("No observation was recorded for this condition.")
                                .font(V.Font.caption).foregroundColor(V.warning)
                        }
                        if !condition.evidence.isEmpty {
                            Text("evidence: \(condition.evidence.joined(separator: ", "))")
                                .font(V.Font.mono).foregroundColor(V.textTertiary)
                        }
                    }
                    .padding(V.Space.s)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(V.surface)
                    .clipShape(RoundedRectangle(cornerRadius: V.Radius.control))
                }
            }

            if !receipt.evidence_references.isEmpty {
                Text("Evidence references")
                    .font(V.Font.label).foregroundColor(V.textSecondary)
                ForEach(receipt.evidence_references) { ref in
                    Text("\(ref.condition_id) · \(ref.evidence_id): \(ref.observation)")
                        .font(V.Font.mono)
                        .foregroundColor(V.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }

            // Citations the receipt could not resolve. Named, not hidden.
            if !receipt.unresolvable_evidence.isEmpty {
                Text("Evidence this receipt could not resolve: "
                     + receipt.unresolvable_evidence.joined(separator: ", "))
                    .font(V.Font.caption)
                    .foregroundColor(V.warning)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if receipt.recovery_attempts > 0 {
                Text("Recovery attempts: \(receipt.recovery_attempts)")
                    .font(V.Font.caption).foregroundColor(V.textSecondary)
            }

            // The verification statement and the receipt's own limits: the two
            // sentences that say what this receipt does and does not establish.
            if !receipt.evidence_integrity.isEmpty {
                Text(receipt.evidence_integrity)
                    .font(V.Font.caption)
                    .foregroundColor(V.textTertiary)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if !receipt.honesty.isEmpty {
                Text(receipt.honesty)
                    .font(V.Font.caption)
                    .foregroundColor(V.textTertiary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    private func statusTone(_ status: String) -> Color {
        switch status {
        case "verified", "done": return V.success
        case "failed": return V.danger
        case "unknown": return V.warning
        default: return V.textSecondary
        }
    }
}