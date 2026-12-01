import SwiftUI

// MARK: - Wire models
//
// `/attention` answers a shape the shared `APIModels.AttentionItem` cannot
// carry: the acknowledgement key, its state, and the two counts. The shared
// model (and `APIClient.attention()`) predates acknowledgements and drops
// those fields, so this screen reads the same route through the same client
// with its own decode types rather than widening a model other screens use.
// Every field the backend can omit is optional and defaulted here.

struct AttentionCenterItem: Decodable, Identifiable {
    let kind: String?
    let surface: String?
    let title: String
    let detail: String?
    let ref: String?
    /// Stable identity for `/attention/ack` | `/attention/unack`. Absent on an
    /// item with no ref: the backend has nothing to remember, so it cannot be
    /// acknowledged, and the screen draws no button for it.
    let ack_key: String?
    /// Present only when the list was read with `include_acknowledged=true`.
    let ack_at: String?
    let ack_note: String?
    var acknowledged: Bool

    var id: String { (kind ?? "") + "|" + (ref ?? title) }

    private enum CodingKeys: String, CodingKey {
        case kind, surface, title, detail, ref
        case ack_key, acknowledged, ack_at, ack_note
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        kind = try c.decodeIfPresent(String.self, forKey: .kind)
        surface = try c.decodeIfPresent(String.self, forKey: .surface)
        title = try c.decode(String.self, forKey: .title)
        detail = try c.decodeIfPresent(String.self, forKey: .detail)
        ref = try c.decodeIfPresent(String.self, forKey: .ref)
        ack_key = try c.decodeIfPresent(String.self, forKey: .ack_key)
        ack_at = try c.decodeIfPresent(String.self, forKey: .ack_at)
        ack_note = try c.decodeIfPresent(String.self, forKey: .ack_note)
        // Older shapes and items without a ref carry no flag. Defaulting to
        // false keeps such an item shown as unacknowledged, never silently
        // hidden or falsely marked seen.
        acknowledged = try c.decodeIfPresent(Bool.self, forKey: .acknowledged) ?? false
    }
}

struct AttentionCenterResponse: Decodable {
    let count: Int?
    let acknowledged_count: Int?
    let items: [AttentionCenterItem]?
}

private struct AttentionCenterAckBody: Encodable {
    let key: String
    /// Omitted when nil: the route treats a missing note as "".
    let note: String?
}

private struct AttentionCenterAckReply: Decodable {
    let acknowledged: Bool?
    let key: String?
    let at: String?
}

private struct AttentionCenterUnackBody: Encodable {
    let key: String
}

private struct AttentionCenterUnackReply: Decodable {
    let acknowledged: Bool?
    let key: String?
    let removed: Bool?
}

// MARK: - Screen

/// Everything that needs a person right now, with the ability to say "I have
/// seen this" — and to take that back.
///
/// Acknowledging never removes a row. The backend keeps the item in the list
/// flagged as acknowledged because the source row (a failed job, an overdue
/// task) is audit evidence; this screen draws the flag, the timestamp and the
/// person's note rather than hiding the item. A failed read is never drawn as
/// an empty list, and a failed acknowledgement is never drawn as a success.
struct AttentionCenterView: View {

    @State private var items: [AttentionCenterItem] = []
    /// The backend's own totals. Nil until a read has answered, and nil again
    /// after a failed read — the screen must not restate a number it could not
    /// confirm.
    @State private var totalCount: Int?
    @State private var acknowledgedCount: Int?
    @State private var isLoading = true
    /// A refresh after the first load: the list stays readable while it works.
    @State private var isRefreshing = false
    @State private var errorMessage: String?
    /// A failed acknowledge/unacknowledge, keyed by ack key. Drawn on its row,
    /// leaving the row's server-known state untouched.
    @State private var rowErrors: [String: String] = [:]
    /// Ack keys whose write is in flight. Doubles as the double-submit guard.
    @State private var inFlight: Set<String> = []

    private let api = APIClient.shared

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            header

            if let error = errorMessage {
                ErrorBanner(message: error) { Task { await load() } }
                    .padding(.horizontal, V.Space.gutter)
                    .padding(.bottom, V.Space.s)
                    .frame(maxWidth: 700, alignment: .leading)
                    .frame(maxWidth: .infinity, alignment: .center)
            }

            content
        }
        .background(V.background)
        .navigationTitle("Attention")
        .task { await load() }
        .refreshable { await load() }
    }

    // MARK: Header

    private var header: some View {
        PageHeader(
            title: "Attention",
            subtitle: "What Vantage needs you for, gathered from the sources that "
                + "own it. Acknowledging records that you have seen a row; it does "
                + "not remove it or change the record behind it."
        ) {
            HStack(spacing: V.Space.s) {
                if let totalCount {
                    StatusPill(kind: totalCount == 0 ? .connected : .pending,
                               text: "\(totalCount) total")
                }
                if let acknowledgedCount {
                    StatusPill(kind: .idle, text: "\(acknowledgedCount) acknowledged")
                }
                if isRefreshing { ProgressView().controlSize(.small) }
                Button {
                    Task { await load() }
                } label: {
                    Label("Refresh", systemImage: "arrow.clockwise")
                }
                .buttonStyle(VSecondaryButtonStyle())
                .disabled(isLoading || isRefreshing || !inFlight.isEmpty)
            }
        }
        .padding(.horizontal, V.Space.gutter)
        .padding(.top, V.Space.section)
        .padding(.bottom, V.Space.l)
        .frame(maxWidth: 700, alignment: .leading)
        .frame(maxWidth: .infinity, alignment: .center)
    }

    // MARK: States

    @ViewBuilder
    private var content: some View {
        if isLoading && items.isEmpty {
            Spacer()
            LoadingRow(text: "Checking what needs attention…")
                .frame(maxWidth: .infinity)
            Spacer()
        } else if items.isEmpty {
            Spacer()
            if errorMessage != nil {
                // A failed read is not an empty list. "Nothing needs you" is a
                // claim about the backend, and this screen did not get an
                // answer — the banner above names the actual failure.
                EmptyState(
                    symbol: "questionmark.circle",
                    title: "Could not check",
                    message: "The attention list could not be read, so this is not an empty list.",
                    actionTitle: "Try again",
                    action: { Task { await load() } })
            } else {
                EmptyState(
                    symbol: "checkmark.circle",
                    title: "Nothing needs you",
                    message: "No failed runs, paused work, overdue tasks, or due reminders right now.")
            }
            Spacer()
        } else {
            ScrollView {
                LazyVStack(spacing: V.Space.m) {
                    ForEach(items) { item in
                        row(item)
                    }
                }
                .padding(.horizontal, V.Space.gutter)
                .padding(.bottom, V.Space.section)
                .frame(maxWidth: 700, alignment: .leading)
                .frame(maxWidth: .infinity, alignment: .center)
            }
        }
    }

    // MARK: Row

    @ViewBuilder
    private func row(_ item: AttentionCenterItem) -> some View {
        let key = item.ack_key
        let busy = key.map { inFlight.contains($0) } ?? false

        Card(tone: item.acknowledged ? .plain : .warning) {
            VStack(alignment: .leading, spacing: V.Space.s) {
                HStack(alignment: .firstTextBaseline, spacing: V.Space.s) {
                    Image(systemName: item.acknowledged
                          ? "checkmark.circle" : "exclamationmark.triangle.fill")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(item.acknowledged ? V.textTertiary : V.warning)
                    Text(item.title)
                        .font(V.Font.cardTitle)
                        .foregroundStyle(V.text)
                        .fixedSize(horizontal: false, vertical: true)
                    Spacer(minLength: V.Space.s)
                    if item.acknowledged {
                        StatusPill(kind: .idle, text: "Acknowledged")
                    } else {
                        StatusPill(kind: .pending, text: "Needs you")
                    }
                }

                if let detail = item.detail, !detail.isEmpty {
                    Text(detail)
                        .font(V.Font.message)
                        .foregroundStyle(V.textSecondary)
                        .fixedSize(horizontal: false, vertical: true)
                }

                if item.acknowledged {
                    // The marker carries the backend's timestamp when it has
                    // one. An unreadable stamp is shown verbatim rather than
                    // replaced with an invented time.
                    if let at = item.ack_at, !at.isEmpty {
                        Text("Acknowledged \(timestampText(at))")
                            .font(V.Font.caption)
                            .foregroundStyle(V.textTertiary)
                    }
                    if let note = item.ack_note, !note.isEmpty {
                        Text("Note: \(note)")
                            .font(V.Font.caption)
                            .foregroundStyle(V.textTertiary)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }

                HStack(alignment: .firstTextBaseline, spacing: V.Space.s) {
                    if let kind = item.kind, !kind.isEmpty {
                        Text(kind)
                            .font(V.Font.mono)
                            .foregroundStyle(V.textTertiary)
                    }
                    if let ref = item.ref, !ref.isEmpty {
                        Text(ref)
                            .font(V.Font.mono)
                            .foregroundStyle(V.textTertiary)
                    }
                    Spacer(minLength: V.Space.s)

                    if item.surface != nil || item.ref != nil {
                        Button("Open") {
                            openAttention(surface: item.surface ?? "", ref: item.ref ?? "")
                        }
                        .buttonStyle(VQuietButtonStyle())
                        .help("Open where this item can be resolved")
                    }

                    if let key {
                        if item.acknowledged {
                            Button {
                                Task { await unacknowledge(key: key) }
                            } label: {
                                if busy {
                                    ProgressView().controlSize(.small)
                                } else {
                                    Text("Unacknowledge")
                                }
                            }
                            .buttonStyle(VQuietButtonStyle())
                            .disabled(busy)
                            .help("Remove your acknowledgement so this row counts as needing you again")
                        } else {
                            Button {
                                Task { await acknowledge(key: key) }
                            } label: {
                                if busy {
                                    ProgressView().controlSize(.small)
                                } else {
                                    Text("Acknowledge")
                                }
                            }
                            .buttonStyle(VPrimaryButtonStyle())
                            .disabled(busy)
                            .help("Record that you have seen this. The item stays in the list.")
                        }
                    }
                }

                if let key, let failure = rowErrors[key] {
                    Notice(kind: .error, message: failure)
                }
            }
        }
    }

    // MARK: Loading & writing

    private func load() async {
        if items.isEmpty {
            isLoading = true
        } else {
            isRefreshing = true
        }
        errorMessage = nil
        defer {
            isLoading = false
            isRefreshing = false
        }
        do {
            // `include_acknowledged` only adds the ack timestamp/note to
            // already-acknowledged items; it filters nothing out. Without it
            // the backend answers with the list alone and no "when".
            let response = try await api.get("/attention?include_acknowledged=true",
                                             as: AttentionCenterResponse.self)
            items = response.items ?? []
            totalCount = response.count
            acknowledgedCount = response.acknowledged_count
            rowErrors = [:]
        } catch {
            // A stale list must not survive a failed read: those rows are
            // claims this load could not confirm, and the counts are numbers
            // it could not check. The empty branch above distinguishes this
            // failure from a genuinely empty list.
            errorMessage = error.localizedDescription
            items = []
            totalCount = nil
            acknowledgedCount = nil
        }
    }

    /// Record one acknowledgement. Only the server's answer changes what the
    /// screen says: on success the list is re-read, so the row, its timestamp
    /// and both counts come from the backend rather than from this method's
    /// optimism. On failure the error is drawn on its own row and the row's
    /// state is left exactly as the last read reported it.
    private func acknowledge(key: String) async {
        guard !inFlight.contains(key) else { return }
        inFlight.insert(key)
        rowErrors[key] = nil
        defer { inFlight.remove(key) }
        do {
            _ = try await api.post("/attention/ack",
                                   body: AttentionCenterAckBody(key: key, note: nil),
                                   as: AttentionCenterAckReply.self)
            await load()
        } catch {
            rowErrors[key] = error.localizedDescription
        }
    }

    private func unacknowledge(key: String) async {
        guard !inFlight.contains(key) else { return }
        inFlight.insert(key)
        rowErrors[key] = nil
        defer { inFlight.remove(key) }
        do {
            _ = try await api.post("/attention/unack",
                                   body: AttentionCenterUnackBody(key: key),
                                   as: AttentionCenterUnackReply.self)
            await load()
        } catch {
            rowErrors[key] = error.localizedDescription
        }
    }

    // MARK: Navigation

    /// The same routing TodayView uses for the same items, through the app's
    /// one router (`AppNavigation.shared`, which `V.navigate` wraps). TodayView
    /// owns that helper privately, so this mirrors its mapping rather than
    /// growing a second way to change screens.
    private func openAttention(surface: String, ref: String) {
        switch surface {
        case "work":
            AppNavigation.shared.go(.work)
        case "flows":
            AppNavigation.shared.go(.flows)
        default:
            AppNavigation.shared.go(.activity)
        }
    }

    // MARK: Formatting

    /// The backend sends ISO-8601 with an offset, often with microseconds. If
    /// no parser accepts it, the original string is shown — an unreadable
    /// timestamp displayed as-is is honest; a made-up one is not.
    private func timestampText(_ iso: String) -> String {
        let attempts: [ISO8601DateFormatter.Options] = [
            [.withInternetDateTime, .withFractionalSeconds],
            [.withInternetDateTime],
        ]
        for options in attempts {
            let formatter = ISO8601DateFormatter()
            formatter.formatOptions = options
            if let date = formatter.date(from: iso) {
                return Self.stampFormatter.string(from: date)
            }
        }
        return iso
    }

    private static let stampFormatter: DateFormatter = {
        let formatter = DateFormatter()
        formatter.dateStyle = .medium
        formatter.timeStyle = .short
        return formatter
    }()
}
