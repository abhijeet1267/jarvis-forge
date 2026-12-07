import SwiftUI

/// Native macOS surface for Vantage M1–M5 Local Intelligence:
/// - Adaptive 6-role model router profile & live unified memory / thermal pressure
/// - Secret-free M1 routing telemetry diagnostics (`GET /ai/router/diagnostics`)
/// - Read-only proactive intelligence brief (`GET /proactive/brief`)
/// - Honest hardware pairing readiness (`GET /hardware/readiness`)
struct LocalIntelligenceView: View {

    enum Tab: String, CaseIterable, Identifiable {
        case router = "6-Role Router"
        case proactive = "Proactive Brief"
        case hardware = "Hardware Readiness"

        var id: String { rawValue }
    }

    @State private var selectedTab: Tab = .router
    @State private var profile: APIModels.RouterProfileResponse?
    @State private var diagnostics: APIModels.RouterDiagnosticsResponse?
    @State private var brief: APIModels.ProactiveBriefResponse?
    @State private var hardware: APIModels.HardwareReadinessResponse?

    @State private var isLoading = false
    @State private var errorMessage: String?

    private let api = APIClient.shared
    private let roleOrder = ["fast", "general", "reasoning", "coding", "research", "vision"]

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: V.Space.l) {
                PageHeader(
                    title: "Local Intelligence",
                    subtitle: "Adaptive 6-role routing, secret-free telemetry, proactive brief, and hardware readiness."
                ) {
                    Button {
                        Task { await loadAll() }
                    } label: {
                        Label(isLoading ? "Refreshing…" : "Refresh", systemImage: "arrow.clockwise")
                    }
                    .disabled(isLoading)
                }

                if let errorMessage {
                    ErrorBanner(message: errorMessage, retry: { Task { await loadAll() } })
                }

                overviewStrip

                Picker("Section", selection: $selectedTab) {
                    ForEach(Tab.allCases) { tab in
                        Text(tab.rawValue).tag(tab)
                    }
                }
                .pickerStyle(.segmented)
                .frame(maxWidth: 460)

                switch selectedTab {
                case .router:
                    routerSection
                case .proactive:
                    proactiveSection
                case .hardware:
                    hardwareSection
                }
            }
            .padding(V.Space.gutter)
        }
        .background(Color.clear)
        .task { await loadAll() }
    }

    // MARK: - Overview Strip

    private var overviewStrip: some View {
        HStack(spacing: V.Space.m) {
            metricCard(
                title: "Active Provider",
                value: profile.map { $0.ai_provider.isEmpty ? "offline" : $0.ai_provider } ?? "—",
                subtitle: (profile?.llm_enabled == true) ? "LLM enabled" : "Rule planner",
                accent: (profile?.llm_enabled == true) ? V.success : V.textTertiary
            )

            metricCard(
                title: "Memory Headroom",
                value: formattedMemoryHeadroom,
                subtitle: "Thermal: \(profile?.pressure?.thermal_state ?? "unknown")",
                accent: pressureColor(profile?.pressure?.thermal_state)
            )

            metricCard(
                title: "Local Routing",
                value: diagnostics.map { String(format: "%.0f%%", $0.summary.local_ratio * 100) } ?? "—",
                subtitle: diagnostics.map { "\($0.summary.total_recorded) recorded events" } ?? "No events yet",
                accent: V.accent
            )

            metricCard(
                title: "Hardware Ready",
                value: hardware.map { "\($0.ready_count)/\($0.total_subsystems)" } ?? "—",
                subtitle: brief.map { "\($0.count) proactive item(s)" } ?? "Advisory brief",
                accent: (hardware?.ready_count ?? 0) > 0 ? V.success : V.warning
            )
        }
    }

    private func metricCard(title: String, value: String, subtitle: String, accent: Color) -> some View {
        VStack(alignment: .leading, spacing: V.Space.xs) {
            Text(title.uppercased())
                .font(.system(size: 10, weight: .semibold))
                .foregroundStyle(V.textTertiary)
            Text(value)
                .font(.system(size: 18, weight: .bold, design: .rounded))
                .foregroundStyle(accent)
                .lineLimit(1)
            Text(subtitle)
                .font(V.Font.caption)
                .foregroundStyle(V.textSecondary)
                .lineLimit(1)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(V.Space.m)
        .background(V.surface, in: RoundedRectangle(cornerRadius: V.Radius.card))
    }

    // MARK: - 6-Role Router & Diagnostics

    @ViewBuilder
    private var routerSection: some View {
        SectionHeader("Active 6-Role Routing Table")

        if let profile {
            VStack(spacing: V.Space.s) {
                ForEach(sortedRoles(profile.active_roles), id: \.0) { roleName, entry in
                    HStack(alignment: .top, spacing: V.Space.m) {
                        Text(roleName.uppercased())
                            .font(V.Font.mono)
                            .foregroundStyle(V.accent)
                            .frame(width: 84, alignment: .leading)
                        VStack(alignment: .leading, spacing: 2) {
                            HStack(spacing: V.Space.s) {
                                Text(entry.model.isEmpty ? "(unassigned)" : entry.model)
                                    .font(V.Font.body.weight(.semibold))
                                    .foregroundStyle(V.text)
                                StatusPill(
                                    kind: entry.provider == "refused" ? .error : .connected,
                                    text: entry.provider
                                )
                                if entry.effective_role != roleName {
                                    StatusPill(kind: .pending, text: "-> \(entry.effective_role)")
                                }
                            }
                            Text(entry.reason)
                                .font(V.Font.caption)
                                .foregroundStyle(V.textSecondary)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        Spacer(minLength: 0)
                    }
                    .padding(V.Space.m)
                    .background(V.surface, in: RoundedRectangle(cornerRadius: V.Radius.card))
                }
            }
        } else if isLoading {
            ProgressView("Loading router profile…")
                .padding(V.Space.m)
        } else {
            EmptyState(
                symbol: "cpu",
                title: "Router profile unavailable",
                message: "Start the Vantage backend to inspect active 6-role assignments."
            )
        }

        SectionHeader("Recent Routing Telemetry (Secret-Free)")

        if let diagnostics, !diagnostics.recent_events.isEmpty {
            VStack(spacing: V.Space.s) {
                ForEach(diagnostics.recent_events.reversed().prefix(15)) { ev in
                    HStack(alignment: .top, spacing: V.Space.m) {
                        StatusPill(kind: eventStatusKind(ev.status), text: ev.status)
                        VStack(alignment: .leading, spacing: 2) {
                            HStack(spacing: V.Space.s) {
                                Text(ev.role.uppercased())
                                    .font(V.Font.mono)
                                    .foregroundStyle(V.text)
                                Text(ev.model_id.isEmpty ? "none" : ev.model_id)
                                    .font(V.Font.caption.weight(.medium))
                                    .foregroundStyle(V.textSecondary)
                                Text(ev.local ? "LOCAL" : "CLOUD")
                                    .font(.system(size: 9.5, weight: .bold))
                                    .foregroundStyle(ev.local ? V.success : V.warning)
                                if ev.fallback_used {
                                    Text("FALLBACK")
                                        .font(.system(size: 9.5, weight: .bold))
                                        .foregroundStyle(V.warning)
                                }
                            }
                            if !ev.selection_reason.isEmpty {
                                Text(ev.selection_reason)
                                    .font(V.Font.caption)
                                    .foregroundStyle(V.textSecondary)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                        }
                        Spacer(minLength: 0)
                        VStack(alignment: .trailing, spacing: 2) {
                            Text("\(ev.latency_ms) ms")
                                .font(V.Font.mono)
                                .foregroundStyle(V.textTertiary)
                            Text(ev.pressure_state)
                                .font(.system(size: 10))
                                .foregroundStyle(V.textTertiary)
                        }
                    }
                    .padding(V.Space.m)
                    .background(V.surface, in: RoundedRectangle(cornerRadius: V.Radius.card))
                }
            }
        } else {
            EmptyState(
                symbol: "waveform.path.ecg",
                title: "No routing events yet",
                message: "Routing decisions will appear here automatically without storing prompts or secrets."
            )
        }
    }

    // MARK: - Proactive Brief

    @ViewBuilder
    private var proactiveSection: some View {
        HStack {
            SectionHeader("Prioritized Proactive Brief")
            Spacer()
            if brief?.advisory_only == true {
                StatusPill(kind: .idle, text: "Advisory only")
            }
        }

        if let brief, !brief.suggestions.isEmpty {
            VStack(spacing: V.Space.s) {
                ForEach(brief.suggestions) { item in
                    HStack(alignment: .top, spacing: V.Space.m) {
                        StatusPill(kind: priorityKind(item.priority), text: item.priority.uppercased())
                        VStack(alignment: .leading, spacing: V.Space.xs) {
                            Text(item.title)
                                .font(V.Font.body.weight(.semibold))
                                .foregroundStyle(V.text)
                            if !item.detail.isEmpty {
                                Text(item.detail)
                                    .font(V.Font.caption)
                                    .foregroundStyle(V.textSecondary)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            if !item.recommended_action.isEmpty {
                                Text("Next: \(item.recommended_action)")
                                    .font(V.Font.caption)
                                    .foregroundStyle(V.accent)
                            }
                        }
                        Spacer(minLength: 0)
                    }
                    .padding(V.Space.m)
                    .background(V.surface, in: RoundedRectangle(cornerRadius: V.Radius.card))
                }
            }
        } else if isLoading {
            ProgressView("Synthesizing proactive brief…")
                .padding(V.Space.m)
        } else {
            EmptyState(
                symbol: "checkmark.seal",
                title: "All clear",
                message: "No urgent pressure alerts, upcoming meetings, or hardware faults detected."
            )
        }
    }

    // MARK: - Hardware Readiness

    @ViewBuilder
    private var hardwareSection: some View {
        SectionHeader("Peripheral & Hardware Pairing Readiness")

        if let hardware, !hardware.subsystems.isEmpty {
            VStack(spacing: V.Space.s) {
                ForEach(hardware.subsystems.values.sorted(by: { $0.subsystem < $1.subsystem })) { sub in
                    HStack(alignment: .top, spacing: V.Space.m) {
                        StatusPill(
                            kind: hardwareStatusKind(sub.state),
                            text: sub.state.replacingOccurrences(of: "_", with: " ")
                        )
                        VStack(alignment: .leading, spacing: V.Space.xs) {
                            Text(subsystemTitle(sub.subsystem))
                                .font(V.Font.body.weight(.semibold))
                                .foregroundStyle(V.text)
                            Text(sub.next_step)
                                .font(V.Font.caption)
                                .foregroundStyle(V.textSecondary)
                                .fixedSize(horizontal: false, vertical: true)
                            if let err = sub.bridge_error, !err.isEmpty {
                                Text(err)
                                    .font(V.Font.caption)
                                    .foregroundStyle(V.danger)
                            }
                        }
                        Spacer(minLength: 0)
                        if let paired = sub.paired_devices {
                            Text("\(paired) paired")
                                .font(V.Font.mono)
                                .foregroundStyle(V.textTertiary)
                        } else if let devices = sub.device_count {
                            Text("\(devices) devices")
                                .font(V.Font.mono)
                                .foregroundStyle(V.textTertiary)
                        } else if let robots = sub.robot_count {
                            Text("\(robots) robots")
                                .font(V.Font.mono)
                                .foregroundStyle(V.textTertiary)
                        }
                    }
                    .padding(V.Space.m)
                    .background(V.surface, in: RoundedRectangle(cornerRadius: V.Radius.card))
                }
            }
        } else if isLoading {
            ProgressView("Checking hardware readiness…")
                .padding(V.Space.m)
        } else {
            EmptyState(
                symbol: "macbook.and.iphone",
                title: "Hardware readiness unavailable",
                message: "Could not read peripheral readiness from the backend."
            )
        }
    }

    // MARK: - Helpers & Loading

    private var formattedMemoryHeadroom: String {
        guard let free = profile?.pressure?.free_memory_gb else { return "—" }
        if let total = profile?.pressure?.total_memory_gb, total > 0 {
            return String(format: "%.1f / %.0f GB", free, total)
        }
        return String(format: "%.1f GB free", free)
    }

    private func sortedRoles(_ map: [String: APIModels.RouterRoleEntry]) -> [(String, APIModels.RouterRoleEntry)] {
        let ordered = roleOrder.compactMap { key -> (String, APIModels.RouterRoleEntry)? in
            guard let val = map[key] else { return nil }
            return (key, val)
        }
        let extras = map.filter { !roleOrder.contains($0.key) }.sorted { $0.key < $1.key }
        return ordered + extras
    }

    private func pressureColor(_ state: String?) -> Color {
        switch (state ?? "").lowercased() {
        case "nominal": return V.success
        case "fair": return V.warning
        case "serious", "critical": return V.danger
        default: return V.textSecondary
        }
    }

    private func eventStatusKind(_ status: String) -> StatusKind {
        switch status.uppercased() {
        case "COMPLETED": return .connected
        case "BLOCKED", "FAILED": return .error
        default: return .pending
        }
    }

    private func priorityKind(_ priority: String) -> StatusKind {
        switch priority.lowercased() {
        case "high": return .error
        case "medium": return .pending
        default: return .idle
        }
    }

    private func hardwareStatusKind(_ state: String) -> StatusKind {
        switch state.lowercased() {
        case "configured_online": return .connected
        case "configured_offline": return .error
        case "simulated": return .pending
        default: return .idle
        }
    }

    private func subsystemTitle(_ key: String) -> String {
        switch key {
        case "home_assistant": return "Home Assistant"
        case "ros2_robotics": return "ROS 2 Robotics Bridge"
        case "android_companion": return "Android Companion (TLS)"
        default: return key.replacingOccurrences(of: "_", with: " ").capitalized
        }
    }

    private func loadAll() async {
        isLoading = true
        errorMessage = nil
        defer { isLoading = false }

        async let pTask: APIModels.RouterProfileResponse? = try? api.routerProfile()
        async let dTask: APIModels.RouterDiagnosticsResponse? = try? api.routerDiagnostics(limit: 25)
        async let bTask: APIModels.ProactiveBriefResponse? = try? api.proactiveBrief(lookaheadMinutes: 60)
        async let hTask: APIModels.HardwareReadinessResponse? = try? api.hardwareReadiness()

        let (p, d, b, h) = await (pTask, dTask, bTask, hTask)
        profile = p
        diagnostics = d
        brief = b
        hardware = h

        if p == nil && d == nil && b == nil && h == nil {
            errorMessage = "Could not reach the Vantage backend for M1–M5 intelligence diagnostics."
        }
    }
}
