import SwiftUI

/// Owner Acceptance Center: one checklist of what is actually ready, built from
/// the backend's own observations (`GET /acceptance/center`).
///
/// This is the native surface for the readiness the backend already measures.
/// It deliberately renders the backend's status verbatim rather than deciding
/// anything here: an item the backend reports `unknown`, `action_required` or
/// `blocked_external` is shown as exactly that, never as success. A control here
/// re-reads the state; none of them grants an OS permission or installs anything.
struct OwnerAcceptanceCenterView: View {

    @State private var report: AcceptanceReport?
    @State private var isLoading = true
    @State private var errorMessage: String?

    private let api = APIClient.shared

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: V.Space.l) {
                PageHeader(title: "Owner Acceptance",
                           subtitle: "What is actually ready, observed now.") {
                    Button {
                        Task { await load() }
                    } label: {
                        Label("Refresh", systemImage: "arrow.clockwise")
                    }
                    .disabled(isLoading)
                }

                if let error = errorMessage {
                    ErrorBanner(message: error, retry: { Task { await load() } })
                }

                if let report {
                    summaryStrip(report)
                    ForEach(report.groups, id: \.id) { group in
                        SectionHeader(group.title)
                        ForEach(group.items) { item in
                            row(item)
                        }
                    }
                } else if isLoading {
                    ProgressView("Reading acceptance state…")
                        .frame(maxWidth: .infinity, alignment: .center)
                        .padding(V.Space.l)
                } else if errorMessage == nil {
                    EmptyState(symbol: "checklist",
                               title: "No acceptance state",
                               message: "The backend returned no acceptance items.")
                }
            }
            .padding(V.Space.gutter)
        }
        .background(V.background)
        .task { await load() }
    }

    // MARK: - Summary

    private func summaryStrip(_ report: AcceptanceReport) -> some View {
        VStack(alignment: .leading, spacing: V.Space.s) {
        // The backend's own sentence about the overall state; decoded before but
        // never shown, so a person had to infer it from the pills.
        if let summary = report.ownerSummary, !summary.isEmpty {
            Text(summary)
                .font(V.Font.caption)
                .foregroundStyle(V.textSecondary)
                .fixedSize(horizontal: false, vertical: true)
        }
        HStack(spacing: V.Space.m) {
            ForEach(report.counts.sorted(by: { $0.key < $1.key }), id: \.key) { key, value in
                if value > 0 {
                    CountPill(label: key.replacingOccurrences(of: "_", with: " "),
                              count: value, kind: AcceptanceStatus(rawValue: key))
                }
            }
            Spacer()
        }
        }
        .padding(V.Space.m)
        .background(V.surface, in: RoundedRectangle(cornerRadius: V.Radius.card))
    }

    // MARK: - Row

    private func row(_ item: AcceptanceItem) -> some View {
        let status = AcceptanceStatus(rawValue: item.status)
        return HStack(alignment: .top, spacing: V.Space.m) {
            Image(systemName: status.symbol)
                .foregroundStyle(status.color)
                .frame(width: 20)
            VStack(alignment: .leading, spacing: V.Space.xs) {
                Text(item.label)
                    .font(V.Font.body.weight(.medium))
                    .foregroundStyle(V.text)
                Text(item.detail)
                    .font(V.Font.caption)
                    .foregroundStyle(V.textSecondary)
                    .fixedSize(horizontal: false, vertical: true)
                if !item.ownerAction.isEmpty && status != .ok {
                    Text(item.ownerAction)
                        .font(V.Font.caption)
                        .foregroundStyle(status.color)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer(minLength: 0)
            Text(status.badge)
                .font(V.Font.caption.weight(.semibold))
                .foregroundStyle(status.color)
        }
        .padding(V.Space.m)
        .background(V.surface, in: RoundedRectangle(cornerRadius: V.Radius.card))
    }

    // MARK: - Load

    private func load() async {
        isLoading = true
        errorMessage = nil
        do {
            report = try await api.get("/acceptance/center", as: AcceptanceReport.self)
        } catch {
            errorMessage = "Could not read the acceptance center: \(error.localizedDescription)"
        }
        isLoading = false
    }
}

// MARK: - Wire types (mirror jarvis/api/acceptance_routes.py build_report)

struct AcceptanceReport: Decodable {
    let schema: String
    let counts: [String: Int]
    let ownerSummary: String?
    let items: [AcceptanceItem]

    /// The backend returns a flat `items` list; group it for display without
    /// inventing sections. Identity-ish items first, then the rest in order.
    var groups: [AcceptanceGroup] {
        let order: [(String, String, [String])] = [
            ("identity", "Application identity",
             ["native_backend", "candidate"]),
            ("native", "Native readiness",
             ["accessibility", "screen_recording"]),
            ("voice", "Voice",
             ["microphone", "speech_recognition"]),
            ("interop", "Interoperability",
             ["ai_studio", "actionmesh"]),
            ("release", "Migration & release",
             ["migration_copy"]),
        ]
        var grouped: [AcceptanceGroup] = []
        var placed = Set<String>()
        for (id, title, ids) in order {
            let items = ids.compactMap { key in self.items.first { $0.id == key } }
            guard !items.isEmpty else { continue }
            items.forEach { placed.insert($0.id) }
            grouped.append(AcceptanceGroup(id: id, title: title, items: items))
        }
        let rest = self.items.filter { !placed.contains($0.id) }
        if !rest.isEmpty {
            grouped.append(AcceptanceGroup(id: "other", title: "Other", items: rest))
        }
        return grouped
    }

    enum CodingKeys: String, CodingKey {
        case schema, counts, items
        case ownerSummary = "owner_summary"
    }
}

struct AcceptanceGroup: Identifiable {
    let id: String
    let title: String
    let items: [AcceptanceItem]
}

struct AcceptanceItem: Decodable, Identifiable {
    let id: String
    let label: String
    let status: String
    let detail: String
    let ownerAction: String

    enum CodingKeys: String, CodingKey {
        case id, label, status, detail
        case ownerAction = "owner_action"
    }
}

/// The four honest statuses the backend emits. Anything unrecognised renders as
/// `unknown`, never as success.
enum AcceptanceStatus: String {
    case ok
    case actionRequired = "action_required"
    case blockedExternal = "blocked_external"
    case unknown

    init(rawValue: String) {
        switch rawValue {
        case "ok": self = .ok
        case "action_required": self = .actionRequired
        case "blocked_external": self = .blockedExternal
        default: self = .unknown
        }
    }

    var badge: String {
        switch self {
        case .ok: return "READY"
        case .actionRequired: return "ACTION"
        case .blockedExternal: return "BLOCKED"
        case .unknown: return "UNKNOWN"
        }
    }

    var symbol: String {
        switch self {
        case .ok: return "checkmark.circle.fill"
        case .actionRequired: return "exclamationmark.circle"
        case .blockedExternal: return "xmark.octagon"
        case .unknown: return "questionmark.circle"
        }
    }

    var color: Color {
        switch self {
        case .ok: return V.success
        case .actionRequired: return V.warning
        case .blockedExternal: return V.danger
        case .unknown: return V.textTertiary
        }
    }
}

private struct CountPill: View {
    let label: String
    let count: Int
    let kind: AcceptanceStatus

    var body: some View {
        HStack(spacing: V.Space.xs) {
            Image(systemName: kind.symbol).foregroundStyle(kind.color)
            Text("\(count) \(label)")
                .font(V.Font.caption)
                .foregroundStyle(V.textSecondary)
        }
    }
}
