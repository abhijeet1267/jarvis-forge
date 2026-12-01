import SwiftUI

/// Vantage Doctor: what actually works right now, and what to do about it.
///
/// Deliberately not a health dashboard. `/health` says what is loaded; this runs
/// probes and reports what was *observed*, using NOT_TESTED rather than PASS
/// when nothing was. The distinction is the whole point: a configured provider
/// that cannot answer and a microphone macOS never asked about both look fine to
/// a config check.
struct DoctorView: View {
    @State private var report: Report?
    @State private var isRunning = false
    @State private var error: String?
    @State private var copied = false

    private let api = APIClient.shared

    struct Report: Codable {
        let overall: String
        let checked_at: String
        let counts: [String: Int]
        let checks: [Check]
    }

    struct Check: Codable, Identifiable {
        let check_id: String
        let section: String
        let name: String
        let status: String
        let detail: String
        let action: String
        let evidence: [String: AnyCodable]

        var id: String { check_id }
    }

    /// The backend's statuses mapped onto the one pill vocabulary.
    ///
    /// One mapping for both the overall pill and every row, so the header and
    /// the list can never disagree. The rule that matters: a status the Doctor
    /// uses for "not observed" (`not_tested`, `blocked_external`, `unsupported`)
    /// is never painted as an error. It is not evidence of breakage, and
    /// showing a red triangle for a probe that has not finished is exactly the
    /// "cry wolf" the Doctor exists to avoid. An unknown status from a newer
    /// backend reads as neutral (`idle`) rather than as a failure.
    static func statusKind(_ status: String) -> StatusKind {
        switch status {
        case "pass": return .connected
        case "warning": return .pending
        case "fail", "permission_required": return .error
        case "not_tested", "blocked_external", "unsupported": return .idle
        default: return .idle
        }
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header
            Divider().overlay(V.divider)
            content
        }
        .background(V.background)
        .task { if report == nil { await run() } }
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: V.Space.s) {
            HStack(alignment: .firstTextBaseline) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Doctor").font(V.Font.pageTitle)
                    Text("Does this actually work right now?")
                        .font(V.Font.caption).foregroundStyle(V.textSecondary)
                }
                Spacer()
                if let report {
                    StatusPill(kind: DoctorView.statusKind(report.overall), text: report.overall)
                }
                Button(isRunning ? "Checking…" : "Run checks") {
                    Task { await run() }
                }
                .disabled(isRunning)
                Button(copied ? "Copied" : "Copy report") {
                    Task { await copyReport() }
                }
                .disabled(report == nil)
            }
            if let report {
                Text(summaryLine(report))
                    .font(V.Font.caption)
                    .foregroundStyle(V.textSecondary)
            }
        }
        .padding(V.Space.gutter)
    }

    @ViewBuilder
    private var content: some View {
        if let error {
            VStack(alignment: .leading, spacing: V.Space.s) {
                Text(error).font(V.Font.caption).foregroundStyle(V.danger)
                Text("The backend may be restarting. Run the checks again in a moment.")
                    .font(V.Font.caption).foregroundStyle(V.textSecondary)
            }
            .padding(V.Space.gutter)
        } else if report == nil {
            ProgressView("Running checks…").padding(V.Space.gutter)
        } else if let report {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: V.Space.m) {
                    // Order the backend already chose: worst first. A report is a
                    // request to act, so the thing to fix should not be at the
                    // bottom.
                    ForEach(report.checks) { check in
                        CheckRow(check: check)
                    }
                }
                .padding(V.Space.gutter)
            }
        }
    }

    private func summaryLine(_ report: Report) -> String {
        // The backend's own order (STATUS_ORDER), including "unsupported": a
        // status the summary skipped would be counted by the pill's overall but
        // invisible in the breakdown, so the two could disagree.
        let parts = ["fail", "permission_required", "blocked_external",
                     "warning", "not_tested", "unsupported", "pass"]
            .compactMap { key -> String? in
                guard let n = report.counts[key], n > 0 else { return nil }
                return "\(n) \(key.replacingOccurrences(of: "_", with: " "))"
            }
        return parts.isEmpty ? "no checks ran" : parts.joined(separator: " · ")
    }

    private func run() async {
        isRunning = true
        error = nil
        defer { isRunning = false }
        do {
            report = try await api.get("/diagnostics", as: Report.self)
        } catch {
            self.error = error.localizedDescription
        }
    }

    /// The report is written to hold no credential, so it is safe to paste —
    /// and the copy control says what it does rather than implying a dump.
    private func copyReport() async {
        guard let report else { return }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        guard let data = try? encoder.encode(report),
              let text = String(data: data, encoding: .utf8) else { return }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
        copied = true
        try? await Task.sleep(nanoseconds: 1_500_000_000)
        copied = false
    }
}

private struct CheckRow: View {
    let check: DoctorView.Check

    var body: some View {
        Card {
            VStack(alignment: .leading, spacing: V.Space.xs) {
                HStack(alignment: .firstTextBaseline, spacing: V.Space.s) {
                    Text(check.name).font(V.Font.cardTitle)
                    Spacer()
                    Text(check.section.uppercased())
                        .font(V.Font.mono).foregroundStyle(V.textTertiary)
                    StatusPill(kind: kind, text: check.status.replacingOccurrences(of: "_", with: " "))
                }
                if !check.detail.isEmpty {
                    Text(check.detail)
                        .font(V.Font.caption)
                        .foregroundStyle(V.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if !check.action.isEmpty {
                    // Only shown when there is something to do, so its presence
                    // is itself a signal.
                    HStack(alignment: .top, spacing: V.Space.xs) {
                        Image(systemName: "arrow.right.circle")
                            .foregroundStyle(V.accent)
                        Text(check.action)
                            .font(V.Font.caption)
                            .foregroundStyle(V.text)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
        }
    }

    private var kind: StatusKind {
        DoctorView.statusKind(check.status)
    }
}