import SwiftUI

/// Root navigation: a quiet sidebar, a page surface, and one place that decides
/// the app's appearance.
///
/// Three changes from the earlier shell, each with a reason:
///
/// 1. **Light-first.** `VantageApp` used to pin `.preferredColorScheme(.dark)`,
///    so the warm-white design could never appear. Appearance is now decided
///    once, and dark still works from the same token set.
/// 2. **A real selected state.** The stock sidebar selection was a system blue
///    bar that fought the emerald/gold palette. Rows draw their own selection.
/// 3. **Screens ease in.** A short crossfade on navigation; skipped entirely
///    when Reduce Motion is on.
struct ContentView: View {

    @ObservedObject private var backend = BackendManager.shared
    @ObservedObject private var flows = FlowStore.shared
    @ObservedObject private var engine = FlowRuntime.shared.engine
    @ObservedObject private var control = MacControlCoordinator.shared
    /// Observed here as well as in the scene.
    ///
    /// This is what makes a theme change visible. The colour tokens are resolved
    /// eagerly from the stored preference, so AppKit has nothing to invalidate on
    /// its own, and the scene re-running is not enough: SwiftUI skips this body
    /// when nothing it *observes* changed. Measured, with the scene observing
    /// only: switching Aurora ↔ Classic White moved the checkmark and left three
    /// sampled background pixels byte-identical.
    ///
    /// Observing it here invalidates this body, and SwiftUI re-evaluates the
    /// subtree beneath it, so every `V.*` token resolves again. Unlike `.id()`,
    /// it keeps view identity — a live Command Center conversation, the Settings
    /// tab, and the scroll position all survive.
    @ObservedObject private var appearance = VantageAppearance.shared
    /// The screen the detail pane shows — **read from the history, never a copy**.
    ///
    /// This used to be `@State private var selection: NavItem = .home`, with the
    /// saved destination written to `NavigationHistory` and never read back, so
    /// every launch showed Home no matter what the person had been looking at.
    /// Seeding a second `@State` from the history would have left two places
    /// that can disagree; reading `history.current` makes the restored entry the
    /// single source of truth, so creation, window recreation and a full relaunch
    /// all restore the same way for the same reason.
    ///
    /// `NavigationHistory.shared` is initialised from `LastDestination.read()`,
    /// so a fresh process starts on the saved screen; an invalid saved value
    /// decodes to `nil` and falls back to Home.
    private var selection: NavItem { history.current.destination }
    /// Back/Forward over every destination change, however it arrived — a
    /// sidebar click, a palette handoff, or a mission opened from a briefing.
    /// `selection` stays the thing the detail pane switches on; the history is
    /// what makes ⌘[ / ⌘] mean "the screen I was just looking at".
    @StateObject private var history = NavigationHistory.shared
    /// A request the global palette handed to the full window. Held here so the
    /// Command Center opens on the right text instead of the palette quietly
    /// answering something it should not.
    @State private var handedOff: HandedOff?
    /// Cross-feature navigation (palette → inbox/briefing/documents, a capture
    /// item → a flow draft, a briefing card → a flow's history). Typed payloads,
    /// so a handoff cannot be re-parsed into something different.
    @ObservedObject private var navigation = AppNavigation.shared
    /// A flow draft handed to the Flows screen. Cleared once consumed.
    @State private var flowDraftHandoff: Flow?

    var body: some View {
        HStack(spacing: 0) {
            VantageSidebar(selection: selection, backend: backend) { item in
                navigate(to: NavLocation(destination: item))
            }
            .frame(width: 208)

            Rectangle()
                .fill(V.divider)
                .frame(width: 1)
                .ignoresSafeArea()

            VStack(spacing: 0) {
                VantageToolbar(
                    title: selection.title,
                    canGoBack: history.canGoBack,
                    canGoForward: history.canGoForward,
                    backend: backend,
                    onBack: goBack,
                    onForward: goForward,
                    onSearch: { AnywhereController.shared.show() },
                    onFocus: { destination in
                        navigate(to: NavLocation(destination: destination))
                    })

                Rectangle().fill(V.divider).frame(height: 1)

                ZStack {
                    AmbientAuroraBackground()

                    detailPane
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .background(V.background)
        .sheet(item: Binding(get: { control.pendingForPalette.map(PaletteApproval.init) },
                             set: { if $0 == nil { control.cancelPalettePending() } })) { item in
            PaletteApprovalSheet(summary: item.summary) {
                Task { await control.confirmPalettePending() }
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: .vantageGoBack)) { _ in
            goBack()
        }
        .onReceive(NotificationCenter.default.publisher(for: .vantageGoForward)) { _ in
            goForward()
        }
        .onReceive(NotificationCenter.default.publisher(for: .vantageOpenSearch)) { _ in
            AnywhereController.shared.show()
        }
        .onReceive(NotificationCenter.default.publisher(for: .anywhereAskConversation)) { note in
            let text = (note.userInfo?["text"] as? String)
                ?? (note.userInfo?["prefill"] as? String) ?? ""
            if !text.isEmpty {
                handedOff = HandedOff(text: text)
                navigate(to: NavLocation(destination: .command))
            } else {
                navigate(to: NavLocation(destination: .command))
            }
        }
        .onChange(of: engine.pendingApproval) { pending in
            // A flow the palette started paused on a protected step: show the
            // person exactly that step in the screen that can approve it.
            if pending != nil { navigate(to: NavLocation(destination: .flows)) }
        }
        .onReceive(navigation.$request) { request in
            guard let request else { return }
            // A flow drafted elsewhere is handed to Flows as an *unsaved* draft.
            // Every other handoff is navigation plus an optional prefill.
            if let draft = request.flowDraft { flowDraftHandoff = draft }
            if request.captureID != nil { CaptureInboxView.pendingFocus = request.captureID }
            if let flowID = request.flowID { FlowsView.pendingFocus = flowID }
            if let missionID = request.missionID { MissionControlView.pendingFocus = missionID }
            if let artifactID = request.artifactID { ArtifactsView.pendingFocus = artifactID }
            if let prefill = request.prefill { AnywhereController.shared.pendingPrefill = prefill }
            navigate(to: NavLocation(destination: request.destination,
                                     missionID: request.missionID,
                                     artifactID: request.artifactID,
                                     captureID: request.captureID,
                                     flowID: request.flowID,
                                     prefill: request.prefill))
            navigation.consume()
        }
        .task {
            FlowRuntime.shared.attach { navigate(to: NavLocation(destination: .flows)) }
            // A scene appearance, not a person's request: if they disconnected
            // before this view was rebuilt, `connect` refuses and reports the
            // stopped state rather than starting a backend they just stopped.
            await backend.connect(intent: .sceneAppearing)
            // The footer can only say "Older backend — upgrade available" if
            // the script's verdict has been read. Status is a read-only
            // question, so asking at launch is safe and changes nothing.
            await backend.refreshLifecycle()
        }
        // The lifecycle verdict is what produces the footer's recovery button
        // ("Start Backend" / "Restart Backend…"), and it was read exactly once
        // here at launch. A backend that later exited left that verdict stale,
        // so `recoveryTitle` stayed nil: the footer said the backend had died
        // and offered nothing to bring it back. Re-read it whenever the
        // connection changes — including on the way back to `.running`, or the
        // "Start Backend" button stays on screen after the backend it started
        // is already answering. This only reads status; it never signals
        // anything.
        .onChange(of: backend.state) { _ in
            Task { await backend.refreshLifecycle() }
        }
        // No .onDisappear { disconnect() }: this app is a service monitor.
        // Teardown happens once, on quit, in VantageApp.applicationWillTerminate.
    }

    // MARK: - Navigation history

    /// The single place a navigation is recorded. Every path that changes the
    /// screen calls this instead of assigning `selection`, so Back reaches it.
    /// The pane follows `history.current`, so recording the move *is* showing it.
    private func navigate(to location: NavLocation) {
        guard history.navigate(to: location) else { return }
        // No animation call here: the pane's own `.animation(..., value: selection)`
        // drives the crossfade declaratively, and `navigate` only returns true for
        // a real change, so it fires exactly when there is something to animate.
        LastDestination.write(location.destination)
    }

    private func goBack() {
        guard let location = history.goBack() else { return }
        apply(location)
    }

    private func goForward() {
        guard let location = history.goForward() else { return }
        apply(location)
    }

    /// Show a location that came from the stack. It is deliberately NOT pushed
    /// again — that is what would turn Back into a loop between two screens.
    private func apply(_ location: NavLocation) {
        // Re-issue only the payloads the destination screens consume as
        // one-shot focus requests. A mission id is applied through the same
        // typed request the forward path uses, so returning to a mission and
        // opening it fresh behave identically.
        if location.destination == .missions, let id = location.missionID {
            MissionControlView.pendingFocus = id
        }
        if location.destination == .artifacts, let id = location.artifactID {
            ArtifactsView.pendingFocus = id
        }
        if location.destination == .capture, let id = location.captureID {
            CaptureInboxView.pendingFocus = id
        }
        if location.destination == .flows, let id = location.flowID {
            FlowsView.pendingFocus = id
        }
        LastDestination.write(location.destination)
    }

    @ViewBuilder
    private var detailPane: some View {
        Group {
            switch selection {
            case .today:        TodayView()
            case .home:         HomeView()
            case .missions:     MissionControlView()
            case .smartfiles:   SmartFilesView()
            case .parallelworld: ParallelWorldView()
            case .safety:       SafetyCenterView()
            case .egress:       EgressFirewallView()
            case .autonomy:     AutonomyControlView()
            case .assurance:    OutcomeAssuranceView()
            case .undo:         UndoMapView()
            case .skills:       SkillsLibraryView()
            case .evolution:    SkillEvolutionView()
            case .passports:    CapabilityPassportsView()
            case .reality:      RealityHUDView()
            case .desktop:      DesktopControlView()
            case .desktopOperator: DesktopOperatorView()
            case .goals:        GoalGuardView()
            case .doctor:       ProjectDoctorView()
            case .vantageDoctor: DoctorView()
            case .clipboard:    ClipboardView()
            case .createStudio: CreateStudioView()
            case .developerTeam: DeveloperTeamView()
            case .planner:      PlannerView()
            case .operator_:    OperatorView()
            case .control:      MacControlView()
            case .workspaces:   WorkspacesView()
            case .studio:       AutomationStudioView()
            case .shadow:       ShadowMissionView()
            case .steer:        MissionSteeringView()
            case .tower:        ControlTowerView()
            case .recovery:     RecoveryLabView()
            case .flows:        FlowsView(handoff: $flowDraftHandoff)
            case .work:         WorkView()
            case .people:       PeopleView()
            case .connections:  ConnectionsView()
            case .google:       GoogleView()
            case .mcp:          MCPView()
            case .automation:   N8NView()
            case .command:      CommandCenterView(handoff: $handedOff)
            case .voiceOperator: VoiceOperatorV2View()
            case .research:      ResearchView()
            case .artifacts:     ArtifactsView()
            case .browser:       BrowserView()
            case .codingWorkflow: CodingWorkflowHost(
                loadAvailability: {
                    let a = try await APIClient.shared.codingAvailability()
                    // The view's own model wants a status; adapt the shared one
                    // rather than defining a second representation of the same
                    // endpoint. `backends` is flattened into the detail line so the
                    // screen can say WHICH path is ready.
                    let perPath = (a.backends ?? []).map { "\($0.label): \($0.available ? "ready" : "unavailable")" }
                    let detail = ([a.detail ?? ""] + perPath).filter { !$0.isEmpty }.joined(separator: " · ")
                    return CodingBackendStatus(available: a.available,
                                               detail: detail,
                                               agent: a.agent,
                                               requiresApproval: a.requires_approval ?? true,
                                               workspaces: [])
                },
                propose: { workspacePath, goal in
                    // The backend addresses workspaces by id, not path. Open (or
                    // find) the workspace for this path first, then propose.
                    let ws = try await APIClient.shared.openWorkspace(path: workspacePath)
                    let r = try await APIClient.shared.proposeCodeFix(
                        workspaceID: ws.workspace_id, goal: goal)
                    // The server persisted this patch and returned its id. From here
                    // the client holds an IDENTIFIER, not patch content -- apply
                    // sends the id and the server reads its own row, so no client
                    // can substitute a different change for the reviewed one.
                    let rec = r.proposal
                    return CodingProposal(id: rec?.proposal_id ?? r.path,
                                          path: rec?.path ?? r.path,
                                          diff: rec?.diff ?? r.diff,
                                          summary: r.summary,
                                          applies: (rec != nil),
                                          reason: r.reason,
                                          old: rec?.old ?? "",
                                          new: rec?.new ?? "",
                                          proposalDigest: rec?.proposal_digest ?? "",
                                          proposalID: rec?.proposal_id ?? "",
                                          workspaceID: ws.workspace_id)
                },
                apply: { proposal in
                    // Apply acts on the server-owned proposal: approve records a
                    // decision against its id, then apply names the same id and the
                    // server reads its own row. `proposal.path` is the file WITHIN
                    // the workspace, so the workspace is addressed by the id captured
                    // when it was opened -- never re-derived from a file path.
                    do {
                        if proposal.workspaceID.isEmpty || proposal.proposalID.isEmpty {
                            return CodingApplyResult(ok: false, message: nil,
                                                     error: "this proposal has no server id to apply; re-propose the fix",
                                                     backup: nil, changedFiles: [])
                        }
                        // Approve first -- an approval is a decision recorded against
                        // the proposal, not a flag on this request.
                        _ = try await APIClient.shared.decideProposal(
                            workspaceID: proposal.workspaceID,
                            proposalID: proposal.proposalID,
                            approve: true)
                        let r = try await APIClient.shared.applyProposal(
                            workspaceID: proposal.workspaceID,
                            proposalID: proposal.proposalID)
                        return CodingApplyResult(ok: r.ok,
                                                 message: r.backup.map { "Applied. Backup: \($0)" },
                                                 error: r.ok ? nil : "the change did not apply",
                                                 backup: r.backup,
                                                 changedFiles: [proposal.path])
                    } catch {
                        return CodingApplyResult(ok: false,
                                                 message: nil,
                                                 error: error.localizedDescription,
                                                 backup: nil,
                                                 changedFiles: [])
                    }
                })
            case .providers:    ProviderTabsView()
            case .capabilities: CapabilityRoutingView()
            case .devices:      DevicesView()
            case .approvals:    ApprovalsView()
            case .attentionCenter: AttentionCenterView()
            case .ownerAcceptance: OwnerAcceptanceCenterView()
            case .dataStudio: DataStudioView()
            case .interop: InteropConnectionsView()
            case .activity:     ActivityView()
            case .memory:       MemoryView()
            case .settings:     SettingsView()
            case .briefing:     BriefingView()
            case .capture:      CaptureInboxView()
            case .documents:    DocumentsView()
            case .preferences:  PreferencesView()
            }
        }
        .id(selection)
        .transition(.opacity)
        .animation(V.motionAllowed ? V.quick : nil, value: selection)
    }
}

// MARK: - Sidebar

private struct VantageSidebar: View {
    /// The current screen, read-only. A row click goes through `onNavigate` so
    /// the shell records history; a binding here would be a second writer that
    /// could bypass it.
    let selection: NavItem
    @ObservedObject var backend: BackendManager
    /// Called for a click on a row. The shell records history; the sidebar does
    /// not own navigation state.
    let onNavigate: (NavItem) -> Void
    /// The project every screen follows. Shown at the top so the answer to
    /// "which project am I working in" is never a guess.
    @ObservedObject private var navigation = AppNavigation.shared
    @State private var projects: [APIModels.WorkspaceInfo] = []

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            brand
            projectSelector

            ScrollView(showsIndicators: false) {
                VStack(alignment: .leading, spacing: V.Space.m) {
                    // Ten primary areas, in the order a person works through
                    // them: what is happening now, talk to it, work in a
                    // project, watch the work, then the surfaces underneath.
                    //
                    // Everything that was here is still here. Diagnostics moved
                    // into their own group rather than being removed -- a
                    // working screen a person relies on is not clutter, and
                    // hiding it would be a regression dressed as tidying.
                    // Aurora grouping: what is happening (WORKSPACE), what Vantage knows and
                    // produces (INTELLIGENCE), working in code (DEVELOPMENT), the
                    // machine and its safety (MAC OPERATOR), personal tools
                    // (PRODUCTIVITY), then SYSTEM. Every screen that was here is
                    // still here — this is a re-grouping, not a cull. Screens a
                    // person opens only when auditing stay in Diagnostics rather
                    // than being removed.
                    // Converged 10-primary grouping: every one of the 59 screens
                    // is placed exactly once, so nothing is lost, but the
                    // sidebar reads as the product's shape (Home through
                    // Settings) rather than as a flat feature list.
                    group("Home", [.home, .today, .briefing], tint: V.accent)
                    group("Intelligence", [.command, .voiceOperator, .memory, .planner], tint: V.violet)
                    group("Projects", [.workspaces, .work, .people], tint: V.azure)
                    group("Developer Studio", [.developerTeam, .codingWorkflow, .doctor,
                                               .parallelworld], tint: V.emerald)
                    group("Mission Control", [.missions, .steer, .shadow, .tower,
                                              .assurance, .undo, .goals], tint: V.amber)
                    group("Research & Data", [.research, .dataStudio, .documents,
                                              .artifacts, .capture, .browser, .createStudio], tint: V.rose)
                    group("Automations", [.flows, .studio, .automation, .skills, .evolution], tint: V.jade)
                    group("Devices", [.devices, .control, .desktop, .desktopOperator,
                                      .reality, .operator_, .interop, .smartfiles, .clipboard], tint: V.azure)
                    group("Approvals", [.approvals, .attentionCenter, .safety, .autonomy,
                                        .egress, .recovery, .passports], tint: V.warning)
                    group("Settings", [.settings, .preferences, .providers, .capabilities,
                                       .connections, .google, .mcp, .vantageDoctor,
                                       .ownerAcceptance, .activity], tint: V.textSecondary)
                }
                .padding(.horizontal, V.Space.s)
                .padding(.vertical, V.Space.m)
            }

            Spacer(minLength: 0)
            StatusFooter(backend: backend)
        }
        .background(V.sidebar)
    }

    /// Which project the app is working in, chosen once and followed everywhere.
    ///
    /// It reads the open projects from the backend rather than keeping a list of
    /// its own: the registry is authoritative, and a sidebar list that drifted
    /// from it would offer a project the backend does not have open.
    ///
    /// "No project" is stated plainly rather than shown as an empty menu. Every
    /// project-scoped screen then works globally, which is a real mode -- not a
    /// missing selection the person has to discover.
    private var projectSelector: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text("PROJECT")
                .font(V.Font.caption)
                .foregroundColor(V.textTertiary)
            Menu {
                Button("No project (global)") {
                    navigation.selectProject(nil)
                }
                if !projects.isEmpty {
                    Divider()
                    ForEach(projects) { project in
                        Button(project.name ?? project.workspace_id) {
                            navigation.selectProject(project)
                        }
                    }
                }
            } label: {
                HStack(spacing: 4) {
                    Text(navigation.selectedProject?.name ?? "None selected")
                        .font(V.Font.caption)
                        .foregroundColor(navigation.selectedProject == nil
                                         ? V.textTertiary : V.text)
                        .lineLimit(1)
                    Image(systemName: "chevron.up.chevron.down")
                        .font(.system(size: 8))
                        .foregroundColor(V.textTertiary)
                }
            }
            .menuStyle(.borderlessButton)
            .fixedSize()
        }
        .padding(.horizontal, V.Space.m)
        .padding(.bottom, V.Space.s)
        .task { await loadProjects() }
    }

    private func loadProjects() async {
        do {
            let reply: APIModels.OpenWorkspaceList =
                try await APIClient.shared.get("/workspaces")
            projects = reply.workspaces
            // A selection that is no longer open is stale, and must be dropped
            // rather than kept. The backend already ignores an id that is not
            // open when it scopes a mission, so keeping it would not corrupt
            // anything -- but the sidebar would go on saying "projB" while every
            // request was scoped to nothing, which is a lie the person cannot
            // see through.
            if let selected = navigation.selectedProject,
               !projects.contains(where: { $0.workspace_id == selected.workspace_id }) {
                navigation.selectProject(nil)
            }
        } catch {
            // A failed read is not evidence the project closed. Clearing the
            // selection here would drop a valid choice because the network
            // hiccuped, so the list is emptied and the selection is left alone:
            // the selector shows what is known, and the next successful read
            // decides.
            projects = []
        }
    }

    private var brand: some View {
        HStack(spacing: V.Space.s + 2) {
            ZStack {
                Circle()
                    .fill(V.accentGradient)
                    .frame(width: 28, height: 28)
                    .shadow(color: V.accent.opacity(0.32), radius: 5, x: 0, y: 2)
                Image(systemName: "sparkle")
                    .font(.system(size: 13, weight: .bold))
                    .foregroundStyle(Color.white)
            }
            VStack(alignment: .leading, spacing: 1) {
                Text("Vantage")
                    .font(.system(size: 16, weight: .bold, design: .rounded))
                    .foregroundStyle(V.text)
                Text("Personal AI")
                    .font(.system(size: 10.5, weight: .medium))
                    .foregroundStyle(V.textTertiary)
            }
            Spacer(minLength: 0)
        }
        .padding(.horizontal, V.Space.l)
        .padding(.top, V.Space.l)
        .padding(.bottom, V.Space.s)
    }

    private func group(_ title: String, _ items: [NavItem], tint: Color) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 5) {
                Circle()
                    .fill(tint.opacity(0.75))
                    .frame(width: 5, height: 5)
                Text(title.uppercased())
                    .font(.system(size: 9.5, weight: .bold))
                    .tracking(0.85)
                    .foregroundStyle(V.textTertiary)
            }
            .padding(.horizontal, V.Space.s + 2)
            .padding(.bottom, V.Space.xs)
            ForEach(items, id: \.self) { item in
                SidebarRow(item: item, groupTint: tint, isSelected: selection == item) {
                    onNavigate(item)
                }
            }
        }
    }
}

private struct SidebarRow: View {
    let item: NavItem
    let groupTint: Color
    let isSelected: Bool
    let action: () -> Void
    @State private var hovering = false

    var body: some View {
        Button(action: action) {
            HStack(spacing: V.Space.s) {
                Image(systemName: item.symbol)
                    .font(.system(size: 12.5, weight: isSelected ? .semibold : .medium))
                    .frame(width: 17)
                    .foregroundStyle(isSelected ? V.accent : (hovering ? groupTint : groupTint.opacity(0.78)))
                Text(item.title)
                    .font(.system(size: 12.5, weight: isSelected ? .semibold : .regular))
                    .foregroundStyle(isSelected ? V.text : (hovering ? V.text : V.textSecondary))
                Spacer(minLength: 0)
            }
            .padding(.horizontal, V.Space.s + 2)
            .padding(.vertical, 5.5)
            .background(
                RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous)
                    .fill(isSelected ? V.accentSoft : (hovering ? V.fill : .clear))
            )
            .overlay(alignment: .leading) {
                RoundedRectangle(cornerRadius: 1.5)
                    .fill(V.accent)
                    .frame(width: 3, height: 15)
                    .opacity(isSelected ? 1 : 0)
                    .offset(x: -1)
            }
            .offset(x: hovering && !isSelected && V.motionAllowed ? 2 : 0)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
        .help(item.title)
        .accessibilityLabel(item.title)
        .accessibilityAddTraits(isSelected ? [.isSelected] : [])
        .animation(V.motionAllowed ? V.spring : nil, value: hovering)
        .animation(V.motionAllowed ? V.spring : nil, value: isSelected)
    }
}

// MARK: - Toolbar

/// The strip above every screen: history controls, where you are, and the two
/// things you should never have to hunt for — search and connection state.
///
/// It stays thin on purpose. A toolbar that grows a control per feature becomes
/// a second navigation; anything secondary belongs in the screen's own header
/// or in the palette.
private struct VantageToolbar: View {
    let title: String
    let canGoBack: Bool
    let canGoForward: Bool
    @ObservedObject var backend: BackendManager
    @ObservedObject private var appearance = VantageAppearance.shared
    @ObservedObject private var wake = WakeWordService.shared
    @ObservedObject private var desktopBot = DesktopBotController.shared
    let onBack: () -> Void
    let onForward: () -> Void
    let onSearch: () -> Void
    let onFocus: (NavItem) -> Void

    var body: some View {
        HStack(spacing: V.Space.s) {
            historyButton("chevron.backward", help: "Back (⌘[)",
                          enabled: canGoBack, action: onBack)
            historyButton("chevron.forward", help: "Forward (⌘])",
                          enabled: canGoForward, action: onForward)

            Rectangle().fill(V.border).frame(width: 1, height: 16)
                .padding(.horizontal, V.Space.xs)

            Text(title)
                .font(.system(size: 13.5, weight: .semibold))
                .foregroundStyle(V.text)
                .lineLimit(1)
                .accessibilityAddTraits(.isHeader)

            Spacer(minLength: V.Space.m)

            // Quick 1-click accent colour switcher + light/dark toggle right in the toolbar.
            HStack(spacing: 5) {
                ForEach(VantageAppearance.AccentPalette.allCases) { palette in
                    let active = appearance.accentPalette == palette
                    Button {
                        V.animate { appearance.selectAccent(palette) }
                    } label: {
                        Circle()
                            .fill(palette.swatchColor)
                            .frame(width: active ? 13 : 10, height: active ? 13 : 10)
                            .overlay(
                                Circle()
                                    .strokeBorder(active ? V.text : Color.clear, lineWidth: 1.5)
                            )
                            .scaleEffect(active ? 1.08 : 1.0)
                            .animation(V.motionAllowed ? .spring(response: 0.25, dampingFraction: 0.7) : nil, value: active)
                    }
                    .buttonStyle(.plain)
                    .help("Accent colour: \(palette.title)")
                    .accessibilityLabel("Accent \(palette.title)")
                }

                Rectangle().fill(V.border).frame(width: 1, height: 14)
                    .padding(.horizontal, 2)

                Button {
                    V.animate {
                        appearance.select(appearance.choice == .dark ? .aurora : .dark)
                    }
                } label: {
                    Image(systemName: appearance.choice == .dark ? "sun.max.fill" : "moon.stars.fill")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(V.accent)
                        .frame(width: 22, height: 22)
                }
                .buttonStyle(.plain)
                .help(appearance.choice == .dark ? "Switch to Aurora Light" : "Switch to Dark theme")
                .accessibilityLabel("Toggle Light or Dark theme")
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 3)
            .background(Capsule().fill(V.surfaceAlt))
            .overlay(Capsule().strokeBorder(V.border, lineWidth: 1))

            // System-wide "Hey Vantage" wake-word toggle (Gemini / Siri style)
            Button(action: { wake.toggle() }) {
                HStack(spacing: 4) {
                    Image(systemName: wake.isEnabled ? "ear.fill" : "ear")
                        .font(.system(size: 11, weight: .semibold))
                    Text(wake.isEnabled ? "Hey Vantage" : "Wake Off")
                        .font(V.Font.caption.weight(.semibold))
                }
                .foregroundStyle(wake.isEnabled ? V.violet : V.textSecondary)
                .padding(.horizontal, V.Space.s + 2)
                .padding(.vertical, 4)
                .background(
                    RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous)
                        .fill(wake.isEnabled ? V.violetSoft : V.surfaceAlt)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous)
                        .strokeBorder(wake.isEnabled ? V.violet.opacity(0.4) : V.border, lineWidth: 1)
                )
            }
            .buttonStyle(.plain)
            .help("Toggle hands-free \"Hey Vantage\" voice summoning across your entire Mac")

            // Desktop Floating Bot show/hide toggle
            Button(action: { desktopBot.toggleVisibility() }) {
                Image(systemName: desktopBot.isVisible ? "sparkles" : "sparkles.rectangle.stack")
                    .font(.system(size: 11.5, weight: .semibold))
                    .foregroundStyle(desktopBot.isVisible ? V.accent : V.textSecondary)
                    .frame(width: 26, height: 24)
                    .background(
                        RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous)
                            .fill(desktopBot.isVisible ? V.accentSoft : V.surfaceAlt)
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous)
                            .strokeBorder(desktopBot.isVisible ? V.accent.opacity(0.35) : V.border, lineWidth: 1)
                    )
            }
            .buttonStyle(.plain)
            .help(desktopBot.isVisible ? "Hide Desktop Floating Bot" : "Show Desktop Floating Bot on whole Mac screen")

            Button(action: { onFocus(.voiceOperator) }) {
                HStack(spacing: 4) {
                    Image(systemName: "waveform.circle.fill")
                        .font(.system(size: 11.5, weight: .semibold))
                    Text("Voice")
                        .font(V.Font.caption.weight(.medium))
                }
                .foregroundStyle(V.accent)
                .padding(.horizontal, V.Space.s + 2)
                .padding(.vertical, 4)
                .background(
                    RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous)
                        .fill(V.accentSoft)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous)
                        .strokeBorder(V.accent.opacity(0.35), lineWidth: 1)
                )
            }
            .buttonStyle(.plain)
            .help("Open Voice Operator")
            .accessibilityLabel("Voice Operator")

            Button(action: onSearch) {
                HStack(spacing: V.Space.xs) {
                    Image(systemName: "magnifyingglass")
                        .font(.system(size: 11, weight: .medium))
                    Text("Search")
                        .font(V.Font.caption)
                    Text("⌘K")
                        .font(.system(size: 10, design: .monospaced))
                        .foregroundStyle(V.textTertiary)
                }
                .foregroundStyle(V.textSecondary)
                .padding(.horizontal, V.Space.s + 2)
                .padding(.vertical, 4)
                .background(
                    RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous)
                        .fill(V.surfaceAlt)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: V.Radius.control, style: .continuous)
                        .strokeBorder(V.border, lineWidth: 1)
                )
            }
            .buttonStyle(.plain)
            .help("Search screens and commands (⌘K)")
            .accessibilityLabel("Search")

            connectionState
        }
        .padding(.horizontal, V.Space.l)
        .frame(height: 44)
        .background(V.surface)
    }

    /// Back/Forward keep their space when disabled so the title does not jump
    /// sideways as you move through history.
    private func historyButton(_ symbol: String, help: String,
                               enabled: Bool, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(enabled ? V.textSecondary : V.textDisabled)
                .frame(width: 26, height: 24)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(!enabled)
        .help(help)
        .accessibilityLabel(help)
    }

    /// The state says what the backend actually proved. "Listening on a port"
    /// is not "connected": the app only claims a live link once an
    /// authenticated request has succeeded, and it distinguishes a rejected
    /// token from an absent server because those need different fixes.
    @ViewBuilder
    private var connectionState: some View {
        let presentation = ConnectionPresentation(backend: backend)
        HStack(spacing: V.Space.xs) {
            Circle()
                .fill(presentation.colour)
                .frame(width: 6, height: 6)
            Text(presentation.shortLabel)
                .font(V.Font.caption)
                .foregroundStyle(V.textSecondary)
                .lineLimit(1)
        }
        .padding(.leading, V.Space.s)
        .help(presentation.help)
        .accessibilityElement(children: .combine)
        .accessibilityLabel("Backend \(presentation.label). \(presentation.help)")
    }
}

private struct StatusFooter: View {
    @ObservedObject var backend: BackendManager

    private var presentation: ConnectionPresentation {
        ConnectionPresentation(backend: backend)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.xs) {
            Rectangle().fill(V.divider).frame(height: 1)
            HStack(spacing: V.Space.s) {
                Circle()
                    .fill(presentation.colour)
                    .frame(width: 6, height: 6)
                Text(presentation.shortLabel)
                    .font(V.Font.caption)
                    .foregroundStyle(V.textSecondary)
                    .lineLimit(1)
                Spacer(minLength: 0)
            }
            // The same recovery surface the rest of the app shows. It renders
            // only while something needs attention, so a healthy backend leaves
            // the footer to its one status line.
            BackendRecoveryCard(backend: backend)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, V.Space.l)
        .padding(.vertical, V.Space.s + 2)
        .background(V.sidebar)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Backend status: \(presentation.label)")
    }
}

// MARK: - Navigation model

enum NavItem: String, Identifiable, CaseIterable {
    case today, home, missions, desktop, desktopOperator, smartfiles, parallelworld, safety, skills, evolution, passports, reality, goals, doctor, vantageDoctor, clipboard, createStudio, developerTeam, planner, operator_, control, flows, work, people, connections, workspaces, studio, shadow, steer, tower, recovery, egress, autonomy, assurance, undo,
         google, mcp, automation, command, providers, capabilities, devices, approvals,
         activity, memory, settings, attentionCenter, ownerAcceptance, dataStudio, interop
    // Phase 3
    case briefing, capture, documents, preferences

    /// V26: the optional voice surface. A case of its own rather than a mode of
    /// Command Center, so the existing screen is untouched when it is not used.
    case voiceOperator

    /// V28.1: the provider-backed coding workflow.
    case codingWorkflow

    /// V28.9: the research library. The paper tools existed only through
    /// conversation; this is the screen that makes them visible and operable.
    case research

    /// V32: what the work actually produced. The artifact store, its project
    /// association and its mission link all existed in the backend with no way
    /// to see them from this application.
    case artifacts

    /// The controllable browser session. Seven tools existed (`browser_open`,
    /// `_read`, `_page_info`, `_click`, `_type`, `_close`, `_save`) reachable
    /// only by typing a sentence, with no screen showing what page Vantage had
    /// actually opened. This is that screen — it drives the same `/command`
    /// route (and therefore the same permission gate) rather than calling a
    /// tool directly, because there is deliberately no such route.
    case browser

    var id: String { rawValue }

    var title: String {
        switch self {
        case .today: return "Today"
        case .home: return "Home"
        case .missions: return "Mission Control"
        case .desktop: return "Desktop Control"
        case .desktopOperator: return "Desktop Operator"
        case .smartfiles: return "Smart Files"
        case .parallelworld: return "ParallelWorld"
        case .safety: return "Safety Center"
        case .egress: return "Egress Firewall"
        case .autonomy: return "Autonomy Control"
        case .assurance: return "Outcome Assurance"
        case .undo: return "Undo Map"
        case .skills: return "Skills Library"
        case .evolution: return "Skill Evolution"
        case .passports: return "Capability Passports"
        case .reality: return "Reality HUD"
        case .goals: return "GoalGuard"
        case .doctor: return "Project Doctor"
        // Distinct from Project Doctor, which inspects one repository. This one
        // asks whether the installed app actually works.
        case .vantageDoctor: return "Vantage Doctor"
        case .clipboard: return "Clipboard"
        case .createStudio: return "Create Studio"
        case .developerTeam: return "Developer Team"
        case .planner: return "Planner"
        case .codingWorkflow: return "Coding"
        case .research: return "Research"
        case .artifacts: return "Artifacts"
        case .browser: return "Browser"
        case .operator_: return "Operator"
        case .control: return "Control Mac"
        case .workspaces: return "Workspaces"
        case .studio: return "Automation Studio"
        case .shadow: return "ShadowMission"
        case .steer: return "Steering"
        case .tower: return "Control Tower"
        case .recovery: return "Recovery Lab"
        case .flows: return "Flows"
        case .work: return "Work"
        case .people: return "People"
        case .connections: return "Connections"
        case .google: return "Google"
        case .mcp: return "MCP"
        case .automation: return "Automation"
        case .command: return "Command Center"
        case .voiceOperator: return "Voice Operator"
        case .providers: return "AI Providers"
        case .capabilities: return "Capabilities"
        case .devices: return "Devices"
        case .approvals: return "Approvals"
        case .attentionCenter: return "Attention Center"
        case .ownerAcceptance: return "Owner Acceptance"
        case .dataStudio: return "Data Studio"
        case .interop: return "Interop"
        case .activity: return "Activity"
        case .memory: return "Memory"
        case .settings: return "Settings"
        case .briefing: return "Daily Briefing"
        case .capture: return "Quick Capture"
        case .documents: return "Documents"
        case .preferences: return "Preferences"
        }
    }

    var symbol: String {
        switch self {
        case .today: return "sun.horizon.fill"
        case .home: return "house.fill"
        case .missions: return "target"
        case .desktop: return "cursorarrow.and.square.on.square.dashed"
        case .desktopOperator: return "cursorarrow.click.2"
        case .smartfiles: return "folder.badge.gearshape"
        case .parallelworld: return "rectangle.split.3x1"
        case .safety: return "lock.shield"
        case .egress: return "arrow.up.right.circle"
        case .autonomy: return "dial.medium"
        case .assurance: return "checkmark.seal"
        case .undo: return "arrow.uturn.backward"
        case .skills: return "square.stack.3d.up"
        case .evolution: return "wand.and.stars"
        case .passports: return "person.text.rectangle"
        case .reality: return "rectangle.inset.filled.on.rectangle"
        case .goals: return "eye"
        case .doctor: return "stethoscope"
        case .vantageDoctor: return "cross.case"
        case .clipboard: return "doc.on.clipboard"
        case .createStudio: return "sparkles"
        case .developerTeam: return "person.3.sequence.fill"
        case .planner: return "calendar.day.timeline.left"
        case .codingWorkflow: return "chevron.left.forwardslash.chevron.right"
        case .research: return "books.vertical"
        case .artifacts: return "square.stack.3d.up"
        case .browser: return "globe"
        case .operator_: return "rectangle.on.rectangle"
        case .control: return "slider.horizontal.3"
        case .workspaces: return "square.grid.2x2.fill"
        case .studio: return "wand.and.stars"
        case .shadow: return "moon.stars"
        case .steer: return "slider.horizontal.below.square.filled.and.square"
        case .tower: return "square.grid.3x3.topleft.filled"
        case .recovery: return "arrow.triangle.2.circlepath"
        case .flows: return "square.stack.3d.up"
        case .work: return "hammer.fill"
        case .people: return "person.2.fill"
        case .connections: return "link"
        case .google: return "calendar.badge.clock"
        case .mcp: return "puzzlepiece.extension.fill"
        case .automation: return "point.3.connected.trianglepath.dotted"
        case .command: return "bubble.left.and.bubble.right.fill"
        case .voiceOperator: return "waveform.circle.fill"
        case .providers: return "key.fill"
        case .capabilities: return "sparkles.rectangle.stack"
        case .devices: return "macbook.and.iphone"
        case .approvals: return "checkmark.shield.fill"
        case .attentionCenter: return "bell.badge.fill"
        case .ownerAcceptance: return "checklist"
        case .dataStudio: return "tablecells"
        case .interop: return "point.3.connected.trianglepath.dotted"
        case .activity: return "clock.arrow.circlepath"
        case .memory: return "brain.head.profile"
        case .settings: return "gearshape.fill"
        case .briefing: return "sun.max.fill"
        case .capture: return "tray.and.arrow.down.fill"
        case .documents: return "doc.text.fill"
        case .preferences: return "slider.horizontal.2.square"
        }
    }
}

// MARK: - Handoffs from Vantage Anywhere

/// Text the palette passed to the full window to answer conversationally.
struct HandedOff: Identifiable, Equatable {
    let id = UUID()
    let text: String
}

/// Identity wrapper so `.sheet(item:)` can present the palette's parked approval.
struct PaletteApproval: Identifiable {
    let id = UUID()
    let summary: String
    init(_ pending: MacControlCoordinator.PendingConfirmation) {
        summary = pending.summary
    }
}

/// The confirmation a palette-originated protected action needs.
///
/// It runs through the same policy as Control Mac: the request shown is the
/// request that runs, and declining leaves everything untouched.
struct PaletteApprovalSheet: View {
    let summary: String
    let onConfirm: () -> Void
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(alignment: .leading, spacing: V.Space.m) {
            Text("Vantage Anywhere needs your approval")
                .font(V.Font.cardTitle).foregroundStyle(V.text)
            Text(summary)
                .font(V.Font.body).foregroundStyle(V.textSecondary)
                .fixedSize(horizontal: false, vertical: true)
            Text("This changes something on your Mac. Nothing has run yet.")
                .font(V.Font.caption).foregroundStyle(V.textTertiary)
            HStack {
                Spacer()
                Button("Cancel") { dismiss() }
                    .buttonStyle(VSecondaryButtonStyle())
                Button("Run it") { onConfirm(); dismiss() }
                    .buttonStyle(VPrimaryButtonStyle())
            }
        }
        .padding(V.Space.xl)
        .frame(width: 420)
        .background(V.background)
    }
}
