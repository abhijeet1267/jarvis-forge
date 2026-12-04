import SwiftUI

/// Presentation state of one Home screen section. R3.3: a failed fetch must be a
/// distinct state, never collapsed into "loaded empty" — before this, an erroring
/// `/devices` fetch rendered exactly like a backend with zero devices. Kept as a
/// value (not a view) so the invariant is unit-testable without a SwiftUI runtime.
enum SectionPresentation: Equatable {
    case empty          // fetched cleanly; there is genuinely nothing
    case hasItems       // fetched cleanly; data is present
    case failed(String) // the fetch failed — never rendered as empty
}

/// Maps a section's fetch outcome + item count to its presentation. A non-nil
/// `error` means the fetch failed (a distinct, non-empty state); otherwise the
/// count decides between a genuine empty result and populated data.
func sectionPresentation(error: String?, itemCount: Int) -> SectionPresentation {
    if let error { return .failed(error) }
    return itemCount > 0 ? .hasItems : .empty
}

/// Operational overview showing backend status, provider availability,
/// pending approvals, connected devices, active tasks.
struct HomeView: View {

    /// Observe the shared manager — do NOT own it with @StateObject (see ContentView:
    /// a view-owned @StateObject releases the shared singleton when the view goes away,
    /// which cancelled the backend's health polling).
    @ObservedObject private var backend = BackendManager.shared
    @State private var providers: [APIModels.ProviderInfo] = []
    @State private var devices: [APIModels.Device] = []
    @State private var tasks: [APIModels.TaskInfo] = []
    @State private var pendingCount: Int = 0
    /// Everything that needs a person right now (`/attention`).
    @State private var attention: [APIModels.AttentionItem] = []
    /// The newest conversation, for the "continue" affordance. Optional: absent
    /// means there is genuinely nothing to resume, and the section is not drawn.
    @State private var recentConversation: APIModels.ConversationSummary?
    @State private var isLoading = true
    @State private var errorMessage: String?
    /// Per-section fetch failures (R3.3). Keyed by section ("providers",
    /// "devices", "tasks", "pending"). A non-nil entry means that section's
    /// fetch FAILED — it must be shown as an error, never as an empty list.
    @State private var sectionErrors: [String: String] = [:]
    /// Whether the Home screen has completed its initial entrance animation.
    @State private var appeared = false

    private let api = APIClient.shared

    /// A greeting that matches the actual time of day.
    private var greeting: String {
        switch Calendar.current.component(.hour, from: Date()) {
        case 5..<12: return "Good morning"
        case 12..<18: return "Good afternoon"
        default: return "Good evening"
        }
    }

    /// Vibrant hero banner with Aurora ribbon artwork, floating 3D bot mascot,
    /// live connection pill, and instant Voice + Command Center launchers.
    private var heroBanner: some View {
        HStack(alignment: .center, spacing: V.Space.l) {
            VStack(alignment: .leading, spacing: V.Space.m) {
                HStack(alignment: .center, spacing: V.Space.s) {
                    StatusPill(kind: heroStatusKind, text: heroStatusLabel)
                    if let tools = backend.health?.tools, tools > 0 {
                        Text("\(tools) tools active")
                            .font(V.Font.caption.weight(.semibold))
                            .foregroundStyle(V.violet)
                            .padding(.horizontal, 8)
                            .padding(.vertical, 4)
                            .background(V.violetSoft, in: Capsule())
                    }
                }

                VStack(alignment: .leading, spacing: 5) {
                    Text(greeting)
                        .font(V.Font.heroTitle)
                        .foregroundStyle(V.text)
                    Text("What would you like Vantage to help with today?")
                        .font(V.Font.body)
                        .foregroundStyle(V.textSecondary)
                }

                HStack(spacing: V.Space.s) {
                    Button {
                        AppNavigation.shared.go(.voiceOperator)
                    } label: {
                        Label("Speak to Vantage", systemImage: "waveform.circle.fill")
                    }
                    .buttonStyle(VGlowActionButtonStyle(startColor: V.violet, endColor: V.accent))

                    Button {
                        AppNavigation.shared.go(.command)
                    } label: {
                        Label("Command Center", systemImage: "bubble.left.and.bubble.right.fill")
                    }
                    .buttonStyle(VSecondaryButtonStyle())
                }
            }

            Spacer(minLength: V.Space.s)

            VantageBotAvatar(size: 68, statusColor: heroStatusKind.colour)
                .padding(.trailing, 4)
        }
        .padding(V.Space.l + 4)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            ZStack {
                V.elevated.opacity(0.94)
                V.heroGlow
                HeroAuroraVisualArt()
            }
            .clipShape(RoundedRectangle(cornerRadius: V.Radius.container, style: .continuous))
        )
        .overlay(
            RoundedRectangle(cornerRadius: V.Radius.container, style: .continuous)
                .strokeBorder(V.accent.opacity(0.28), lineWidth: 1)
        )
        .shadow(color: V.accent.opacity(0.11), radius: 14, x: 0, y: 5)
    }

    private var heroStatusKind: StatusKind {
        switch backendStatus {
        case .ok: return .connected
        case .warn: return .pending
        case .bad: return .error
        case .off: return .idle
        }
    }

    private var heroStatusLabel: String {
        switch backendStatus {
        case .ok: return "Backend Running"
        case .warn: return "Starting…"
        case .bad: return "Backend Offline"
        case .off: return "Checking…"
        }
    }

    /// The launch pad: every tile navigates to a screen that exists and does
    /// real work. These are the actions a person actually starts from, so they
    /// come before any status metric.
    private var launchPad: some View {
        VStack(alignment: .leading, spacing: V.Space.s) {
            SectionHeader("Quick Launch", accent: V.accent)
            LazyVGrid(
                columns: Array(repeating: GridItem(.flexible(), spacing: V.Space.m), count: 3),
                spacing: V.Space.m
            ) {
                ForEach(QuickAction.all) { action in
                    QuickActionTile(action: action) {
                        AppNavigation.shared.go(action.destination)
                    }
                }
            }
        }
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: V.Space.l) {
                heroBanner
                    .opacity(appeared || !V.motionAllowed ? 1 : 0)
                    .offset(y: appeared || !V.motionAllowed ? 0 : 8)

                launchPad
                    .opacity(appeared || !V.motionAllowed ? 1 : 0)
                    .offset(y: appeared || !V.motionAllowed ? 0 : 12)

                // Where the conversation left off.
                if let recent = recentConversation {
                    SectionHeader("Continue Where You Left Off", accent: V.violet)
                    RecentConversationCard(recent: recent) {
                        CommandCenterView.pendingConversationID = recent.id
                        AppNavigation.shared.go(.command)
                    }
                }

                if let error = errorMessage {
                    ErrorBanner(message: error) { Task { await loadAll() } }
                }

                // Backend status row
                StatusCard(
                    title: "Backend Engine",
                    icon: "network",
                    status: backendStatus,
                    detail: backendDetail
                )

                // The one recovery surface.
                BackendRecoveryCard(backend: backend)

                // Needs attention — shown only when there are items.
                if !attention.isEmpty {
                    SectionHeader("Needs Attention", accent: V.warning)
                    Card(tone: .warning, accentEdge: V.warning) {
                        VStack(alignment: .leading, spacing: V.Space.s) {
                            ForEach(attention) { item in
                                HStack(alignment: .top, spacing: V.Space.s) {
                                    Image(systemName: "exclamationmark.triangle.fill")
                                        .foregroundStyle(V.warning)
                                        .font(.system(size: 12, weight: .semibold))
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(item.title)
                                            .font(V.Font.label)
                                            .foregroundStyle(V.text)
                                        if let d = item.detail, !d.isEmpty {
                                            Text(d)
                                                .font(V.Font.caption)
                                                .foregroundStyle(V.textSecondary)
                                        }
                                    }
                                    Spacer()
                                }
                            }
                        }
                    }
                } else if let err = sectionErrors["attention"], !backendDown {
                    Notice(kind: .error, message: err, actionTitle: "Retry") {
                        Task { await loadAll() }
                    }
                }

                if backendDown {
                    Notice(kind: .error,
                           message: "Could not read " + unreadSections.joined(separator: ", ")
                            + " — the backend did not answer.",
                           actionTitle: "Retry") {
                        Task { await loadAll() }
                    }
                }

                // Live architecture flow diagram
                SectionHeader("Live Architecture & Telemetry", accent: V.violet)
                SystemPipelineDiagram(
                    toolCount: backend.health?.tools ?? 0,
                    providerName: backend.health?.ai_provider ?? "",
                    isRunning: backendStatus == .ok
                ) { destination in
                    AppNavigation.shared.go(destination)
                }

                HStack(alignment: .top, spacing: V.Space.m) {
                    SystemHealthRingsDiagram(
                        providersConfigured: providers.filter { $0.configured }.count,
                        providersTotal: providers.count,
                        devicesOnline: devices.filter { $0.online == true }.count,
                        devicesTotal: devices.count,
                        pendingApprovals: pendingCount
                    )
                    ActivityWaveCard(
                        toolCount: backend.health?.tools ?? 0,
                        runningTasks: tasks.filter { $0.status == "running" }.count,
                        isRunning: backendStatus == .ok
                    )
                }

                // Quick stats grid
                SectionHeader("System Overview", accent: V.azure)
                LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: V.Space.m) {
                    MetricCard(
                        title: "Pending Approvals",
                        value: valueOrUnknown("pending", "\(pendingCount)"),
                        icon: "checkmark.shield.fill",
                        color: pendingCount > 0 ? V.amber : V.emerald
                    )
                    MetricCard(
                        title: "Connected Devices",
                        value: valueOrUnknown("devices", "\(devices.count)"),
                        icon: "macbook.and.iphone",
                        color: V.azure
                    )
                    MetricCard(
                        title: "Active Tasks",
                        value: valueOrUnknown("tasks", "\(tasks.filter { $0.status == "running" }.count)"),
                        icon: "bolt.horizontal.circle.fill",
                        color: V.violet
                    )
                    MetricCard(
                        title: "AI Providers",
                        value: valueOrUnknown("providers", "\(providers.filter { $0.configured }.count)/\(providers.count)"),
                        icon: "sparkles",
                        color: providers.contains(where: { $0.verified }) ? V.accent : V.rose
                    )
                }

                if !failedMetricOnlySections.isEmpty && !backendDown {
                    Notice(kind: .error,
                           message: failedMetricOnlySections.map { $0.0 }.joined(separator: ", ")
                            + " could not be loaded.",
                           actionTitle: "Retry") {
                        Task { await loadAll() }
                    }
                }

                // Provider status
                if case .hasItems = sectionPresentation(error: sectionErrors["providers"], itemCount: providers.count) {
                    SectionHeader("AI Providers", accent: V.emerald)
                    Card(padding: V.Space.m) {
                        VStack(spacing: V.Space.s) {
                            ForEach(Array(providers.enumerated()), id: \.element.id) { idx, p in
                                ProviderStatusRow(provider: p)
                                if idx < providers.count - 1 {
                                    Divider().opacity(0.6)
                                }
                            }
                        }
                    }
                } else if case .failed(let msg) = sectionPresentation(error: sectionErrors["providers"], itemCount: providers.count), !backendDown {
                    SectionErrorRow(message: msg) { Task { await loadAll() } }
                }

                // Connected devices
                if case .hasItems = sectionPresentation(error: sectionErrors["devices"], itemCount: devices.count) {
                    SectionHeader("Connected Devices", accent: V.azure)
                    Card(padding: V.Space.m) {
                        VStack(spacing: V.Space.s) {
                            ForEach(Array(devices.enumerated()), id: \.element.id) { idx, d in
                                DeviceStatusRow(device: d)
                                if idx < devices.count - 1 {
                                    Divider().opacity(0.6)
                                }
                            }
                        }
                    }
                } else if case .failed(let msg) = sectionPresentation(error: sectionErrors["devices"], itemCount: devices.count), !backendDown {
                    SectionErrorRow(message: msg) { Task { await loadAll() } }
                }
            }
            .padding(.horizontal, V.Space.gutter)
            .padding(.vertical, V.Space.section)
            .frame(maxWidth: 840)
            .frame(maxWidth: .infinity, alignment: .center)
        }
        .background(Color.clear)
        .navigationTitle("Home")
        .onAppear {
            if !appeared {
                V.animate(V.smoothSpring) { appeared = true }
            }
        }
        .task { await loadAll() }
        .onChange(of: backend.state) { newValue in
            guard newValue == .running else { return }
            Task { await loadAll() }
        }
        .refreshable { await loadAll() }
    }

    // MARK: - Computed

    private var backendDown: Bool {
        let all = ["attention", "providers", "devices", "tasks", "pending"]
        return all.allSatisfy { sectionErrors[$0] != nil }
    }

    private var unreadSections: [String] {
        self.sectionErrors.keys.sorted().map { key in
            switch key {
            case "attention": return "attention"
            case "providers": return "AI providers"
            case "devices": return "devices"
            case "tasks": return "tasks"
            case "pending": return "pending approvals"
            default: return key
            }
        }
    }

    private var failedMetricOnlySections: [(name: String, message: String)] {
        let metricOnly = ["pending": "Pending Approvals", "tasks": "Active Tasks"]
        return metricOnly.compactMap { key, label in
            guard let message = sectionErrors[key] else { return nil }
            return (label, message)
        }.sorted { $0.0 < $1.0 }
    }

    private func valueOrUnknown(_ section: String, _ knownValue: String) -> String {
        sectionErrors[section] == nil ? knownValue : "—"
    }

    private var connection: ConnectionPresentation {
        ConnectionPresentation(backend: backend)
    }

    private var backendStatus: StatusCard.Status {
        switch connection.kind {
        case .connected: return .ok
        case .starting, .reconnecting, .recovering: return .warn
        case .restartRequired, .backendConflict: return .warn
        case .recoveryFailed, .authenticationFailed: return .bad
        case .stopped: return .off
        }
    }

    private var backendDetail: String {
        switch connection.kind {
        case .recoveryFailed, .backendConflict, .authenticationFailed,
             .restartRequired, .stopped:
            return connection.help
        case .starting, .reconnecting, .recovering:
            return connection.help
        case .connected:
            break
        }
        if let h = backend.health {
            var parts: [String] = ["\(h.tools ?? 0) tools ready"]
            if let src = h.llm_source { parts.append("LLM: \(src)") }
            if let prov = h.ai_provider { parts.append("Provider: \(prov)") }
            return parts.joined(separator: " · ")
        }
        return connection.help
    }

    // MARK: - Data loading

    private func loadAll() async {
        isLoading = true
        errorMessage = nil
        sectionErrors = [:]
        await backend.refreshHealth()
        async let provs: () = loadProviders()
        async let devs: () = loadDevices()
        async let tsk: () = loadTasks()
        async let pend: () = loadPending()
        async let att: () = loadAttention()
        async let recent: () = loadRecentConversation()
        _ = await (provs, devs, tsk, pend, att, recent)
        isLoading = false
    }

    private func loadRecentConversation() async {
        do {
            let rows = try await APIClient.shared.get(
                "/conversations?limit=1&include_archived=false",
                as: [APIModels.ConversationSummary].self)
            recentConversation = rows.first
        } catch {
            recentConversation = nil
        }
    }

    private func loadAttention() async {
        do {
            attention = try await api.attention()
            sectionErrors["attention"] = nil
        } catch {
            sectionErrors["attention"] = "Couldn't check what needs attention."
        }
    }

    private func loadProviders() async {
        do {
            providers = try await api.get("/ai/providers", as: [APIModels.ProviderInfo].self)
            sectionErrors["providers"] = nil
        } catch {
            sectionErrors["providers"] = "Couldn't load AI providers."
        }
    }

    private func loadDevices() async {
        do {
            devices = try await api.get("/devices", as: [APIModels.Device].self)
            sectionErrors["devices"] = nil
        } catch {
            sectionErrors["devices"] = "Couldn't load connected devices."
        }
    }

    private func loadTasks() async {
        do {
            let raw: [APIModels.TaskInfo] = try await api.get("/tasks")
            tasks = raw
            sectionErrors["tasks"] = nil
        } catch {
            sectionErrors["tasks"] = "Couldn't load active tasks."
        }
    }

    private func loadPending() async {
        do {
            let raw: [APIModels.Confirmation] = try await api.get("/confirmations")
            pendingCount = raw.count
            sectionErrors["pending"] = nil
        } catch {
            sectionErrors["pending"] = "Couldn't load pending approvals."
        }
    }
}

// MARK: - Subviews

private struct QuickActionTile: View {
    let action: QuickAction
    let onTap: () -> Void
    @State private var hovering = false

    var body: some View {
        Button(action: onTap) {
            VStack(alignment: .leading, spacing: V.Space.s) {
                HStack(alignment: .top) {
                    VIconBadge(symbol: action.symbol, color: action.tint, size: 32, iconSize: 14)
                    Spacer()
                    Image(systemName: "arrow.up.right")
                        .font(.system(size: 10, weight: .bold))
                        .foregroundStyle(action.tint)
                        .opacity(hovering ? 1 : 0.25)
                        .offset(x: hovering ? 1 : -1, y: hovering ? -1 : 1)
                }

                VStack(alignment: .leading, spacing: 3) {
                    Text(action.title)
                        .font(V.Font.label)
                        .foregroundStyle(V.text)
                        .lineLimit(1)
                    Text(action.detail)
                        .font(V.Font.caption)
                        .foregroundStyle(V.textSecondary)
                        .lineSpacing(1.5)
                        .lineLimit(3)
                        .multilineTextAlignment(.leading)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            .frame(maxWidth: .infinity, minHeight: 96, alignment: .topLeading)
            .padding(V.Space.m)
            .background(
                ZStack {
                    V.elevated
                    if hovering {
                        action.tint.opacity(0.05)
                    }
                }
                .clipShape(RoundedRectangle(cornerRadius: V.Radius.card, style: .continuous))
            )
            .overlay(
                RoundedRectangle(cornerRadius: V.Radius.card, style: .continuous)
                    .strokeBorder(hovering ? action.tint.opacity(0.48) : V.border, lineWidth: hovering ? 1.25 : 1)
            )
            .shadow(color: hovering ? action.tint.opacity(0.14) : V.Shadow.card,
                    radius: hovering ? 10 : 4, x: 0, y: hovering ? 4 : 1)
            .scaleEffect(hovering && V.motionAllowed ? 1.018 : 1.0)
            .animation(V.motionAllowed ? V.spring : nil, value: hovering)
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
        .accessibilityLabel("\(action.title). \(action.detail)")
    }
}

private struct RecentConversationCard: View {
    let recent: APIModels.ConversationSummary
    let onOpen: () -> Void
    @State private var hovering = false

    var body: some View {
        Button(action: onOpen) {
            HStack(alignment: .center, spacing: V.Space.m) {
                VIconBadge(symbol: "bubble.left.and.bubble.right.fill", color: V.violet, size: 34, iconSize: 14)
                VStack(alignment: .leading, spacing: 3) {
                    Text(recent.title?.isEmpty == false ? recent.title! : "Recent Conversation")
                        .font(V.Font.label)
                        .foregroundStyle(V.text)
                        .lineLimit(1)
                    if let preview = recent.preview, !preview.isEmpty {
                        Text(preview)
                            .font(V.Font.caption)
                            .foregroundStyle(V.textSecondary)
                            .lineLimit(1)
                    }
                }
                Spacer()
                if let when = recent.last_activity {
                    Text(ConversationSidebar.shortDate(when))
                        .font(V.Font.caption)
                        .foregroundStyle(V.textTertiary)
                }
                Image(systemName: "chevron.right")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(hovering ? V.violet : V.textTertiary)
            }
            .padding(V.Space.m)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(V.elevated, in: RoundedRectangle(cornerRadius: V.Radius.card, style: .continuous))
            .overlay(
                RoundedRectangle(cornerRadius: V.Radius.card, style: .continuous)
                    .strokeBorder(hovering ? V.violet.opacity(0.45) : V.border, lineWidth: 1)
            )
            .shadow(color: hovering ? V.violet.opacity(0.10) : V.Shadow.card, radius: hovering ? 8 : 3, x: 0, y: 2)
            .animation(V.motionAllowed ? V.hover : nil, value: hovering)
        }
        .buttonStyle(.plain)
        .onHover { hovering = $0 }
        .accessibilityLabel("Continue the last conversation")
    }
}

struct StatusCard: View {
    enum Status { case ok, warn, bad, off }

    let title: String
    let icon: String
    let status: Status
    let detail: String

    var body: some View {
        Card(accentEdge: statusColor) {
            HStack(spacing: V.Space.m) {
                VIconBadge(symbol: icon, color: statusColor, size: 34, iconSize: 15)
                VStack(alignment: .leading, spacing: 3) {
                    Text(title)
                        .font(V.Font.cardTitle)
                        .foregroundStyle(V.text)
                    Text(detail)
                        .font(V.Font.caption)
                        .foregroundStyle(V.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Spacer()
                StatusPill(kind: statusKind, text: statusLabel)
            }
        }
    }

    private var statusKind: StatusKind {
        switch status {
        case .ok: return .connected
        case .warn: return .pending
        case .bad: return .error
        case .off: return .idle
        }
    }

    private var statusLabel: String {
        switch status {
        case .ok: return "Running"
        case .warn: return "Starting"
        case .bad: return "Down"
        case .off: return "Unknown"
        }
    }

    private var statusColor: Color { statusKind.colour }
}

struct MetricCard: View {
    let title: String
    let value: String
    let icon: String
    let color: Color
    @State private var hovering = false

    var body: some View {
        HStack(spacing: V.Space.m) {
            VIconBadge(symbol: icon, color: color, size: 36, iconSize: 16)
            VStack(alignment: .leading, spacing: 2) {
                Text(value)
                    .font(V.Font.metric.monospacedDigit())
                    .foregroundStyle(V.text)
                Text(title)
                    .font(V.Font.caption.weight(.medium))
                    .foregroundStyle(V.textSecondary)
            }
            Spacer()
        }
        .padding(V.Space.m + 2)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(V.elevated, in: RoundedRectangle(cornerRadius: V.Radius.card, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: V.Radius.card, style: .continuous)
                .strokeBorder(hovering ? color.opacity(0.45) : V.border, lineWidth: 1)
        )
        .shadow(color: hovering ? color.opacity(0.12) : V.Shadow.card, radius: hovering ? 8 : 4, x: 0, y: 2)
        .scaleEffect(hovering && V.motionAllowed ? 1.012 : 1.0)
        .animation(V.motionAllowed ? V.spring : nil, value: hovering)
        .onHover { hovering = $0 }
    }
}

struct SectionHeader: View {
    let _title: String
    var accent: Color = V.accent
    init(_ title: String, accent: Color = V.accent) {
        self._title = title
        self.accent = accent
    }

    var body: some View {
        HStack(spacing: 6) {
            RoundedRectangle(cornerRadius: 1.5)
                .fill(accent)
                .frame(width: 3, height: 11)
            Text(_title.uppercased())
                .font(V.Font.caption.weight(.bold))
                .tracking(0.8)
                .foregroundStyle(V.textTertiary)
        }
        .padding(.top, V.Space.xs)
    }
}

struct ProviderStatusRow: View {
    let provider: APIModels.ProviderInfo

    var body: some View {
        HStack(spacing: V.Space.s) {
            Circle()
                .fill(provider.verified ? V.emerald
                      : provider.configured ? V.amber : V.textTertiary.opacity(0.4))
                .frame(width: 8, height: 8)
            Text(provider.display_name)
                .font(V.Font.body.weight(.medium))
                .foregroundStyle(V.text)
            Spacer()
            if provider.verified {
                StatusPill(kind: .connected, text: "Verified")
            } else if provider.configured {
                StatusPill(kind: .pending, text: "Configured")
            } else {
                StatusPill(kind: .setup, text: "Not configured")
            }
        }
        .padding(.vertical, V.Space.xxs)
    }
}

struct DeviceStatusRow: View {
    let device: APIModels.Device

    var body: some View {
        HStack(spacing: V.Space.s) {
            Image(systemName: device.is_host == true ? "laptopcomputer" : "iphone")
                .font(.system(size: 13, weight: .medium))
                .foregroundStyle(device.online == true ? V.azure : V.textTertiary)
                .frame(width: 18)
            Text(device.displayName)
                .font(V.Font.body.weight(.medium))
                .foregroundStyle(V.text)
            if device.is_host == true {
                Text("This Mac")
                    .font(V.Font.caption.weight(.medium))
                    .foregroundStyle(V.accent)
                    .padding(.horizontal, 6)
                    .padding(.vertical, 2)
                    .background(V.accentSoft, in: Capsule())
            }
            Spacer()
            StatusPill(
                kind: device.online == true ? .connected : .idle,
                text: device.online == true ? "Online" : "Offline"
            )
        }
        .padding(.vertical, V.Space.xxs)
    }
}

/// Section-level error (R3.3).
struct SectionErrorRow: View {
    let message: String
    var retry: (() -> Void)?

    var body: some View {
        Notice(kind: .error, message: message, actionTitle: retry == nil ? nil : "Retry",
               action: retry)
    }
}

/// Reusable error banner with retry button.
struct ErrorBanner: View {
    let message: String
    var retry: (() -> Void)?

    var body: some View {
        Notice(kind: .error, message: message, actionTitle: retry == nil ? nil : "Retry",
               action: retry)
    }
}

/// The Home launch pad's actions. Each one is a real screen that exists in the
/// sidebar, so a tile can never lead somewhere that does nothing.
private struct QuickAction: Identifiable {
    let id: String
    let title: String
    let detail: String
    let symbol: String
    let destination: NavItem
    let tint: Color

    static var all: [QuickAction] {
        [
            QuickAction(id: "voice", title: "Voice Operator",
                        detail: "Speak commands aloud with live waveform and instant approvals",
                        symbol: "waveform.circle.fill", destination: .voiceOperator, tint: V.violet),
            QuickAction(id: "command", title: "Command Center",
                        detail: "Ask for anything in your own words with full tool execution",
                        symbol: "bubble.left.and.bubble.right.fill", destination: .command, tint: V.accent),
            QuickAction(id: "missions", title: "Mission Control",
                        detail: "Track active missions, progress, and verified outcomes",
                        symbol: "target", destination: .missions, tint: V.amber),
            QuickAction(id: "smartfiles", title: "Smart Files",
                        detail: "Find duplicates and inspect what is taking up disk space",
                        symbol: "folder.badge.gearshape", destination: .smartfiles, tint: V.azure),
            QuickAction(id: "files", title: "Preview File Changes",
                        detail: "Inspect and approve edits before they touch your workspace",
                        symbol: "rectangle.split.3x1", destination: .parallelworld, tint: V.emerald),
            QuickAction(id: "skills", title: "Skills Library",
                        detail: "Reusable automations and how reliably they perform",
                        symbol: "square.stack.3d.up", destination: .skills, tint: V.rose),
            QuickAction(id: "doctor", title: "Project Doctor",
                        detail: "Diagnose what is actually broken in a codebase",
                        symbol: "stethoscope", destination: .doctor, tint: V.jade),
            QuickAction(id: "goals", title: "GoalGuard",
                        detail: "Watch a service or file and see why it last failed",
                        symbol: "eye", destination: .goals, tint: V.azure),
            QuickAction(id: "safety", title: "Safety Center",
                        detail: "Control what Vantage may do right now and stop it anytime",
                        symbol: "lock.shield", destination: .safety, tint: V.danger),
        ]
    }
}
