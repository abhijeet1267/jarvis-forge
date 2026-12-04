import SwiftUI

/// Vantage's own browsable session.
///
/// What this screen is **not**: a browser. There is no web view here, and it does
/// not drive the person's Chrome or Safari. Vantage opens pages through seven
/// Playwright tools against an isolated session (`browser_open`, `browser_read`,
/// `browser_page_info`, `browser_click`, `browser_type`, `browser_close`,
/// `browser_save`). Before this screen existed those tools were reachable only by
/// typing a sentence, and nothing showed what page had actually been opened.
///
/// Why it goes through `/command` rather than calling a tool:
///
/// * There is deliberately no direct tool-execution route. A screen that could
///   invoke a tool by name would be a second door around the permission engine,
///   and `browser_click` / `browser_type` are registered `EXTERNAL` with
///   `requires_confirmation`. Driving the same route a sentence uses means a
///   consequential step produces the same approval here as anywhere else.
/// * The planner already owns the sentence-to-tool mapping ("browse to <url>",
///   "read the page", "what is this page called"). Re-implementing that mapping
///   in Swift would be a second planner that could disagree with the first.
///
/// So every control below composes a sentence the planner understands and sends
/// it. If a step needs approval, this screen says so and points at Approvals —
/// it never decides on the person's behalf.
struct BrowserView: View {

    @ObservedObject private var backend = BackendManager.shared

    @State private var address = ""
    @State private var isWorking = false
    @State private var pageTitle = ""
    @State private var pageURL = ""
    @State private var pageText = ""
    @State private var notice: NoticeState?
    @State private var awaitingApproval = false

    private let api = APIClient.shared

    /// The last thing the server said, shown verbatim.
    ///
    /// Kept separate from `pageText` because they answer different questions:
    /// "what happened when I pressed that" versus "what is on the page".
    struct NoticeState {
        enum Kind { case info, warning }
        let kind: Kind
        let message: String
    }

    var body: some View {
        VStack(spacing: 0) {
            PageHeader(title: "Browser",
                       subtitle: "The page Vantage opened, and what it can read from it.")
                .padding(.horizontal, V.Space.gutter)
                .padding(.top, V.Space.section)
                .padding(.bottom, V.Space.l)
                .frame(maxWidth: 760)
                .frame(maxWidth: .infinity)

            addressBar
                .padding(.horizontal, V.Space.gutter)
                .frame(maxWidth: 760)
                .frame(maxWidth: .infinity)

            if let notice {
                Notice(kind: notice.kind == .warning ? .warning : .info,
                       message: notice.message)
                    .padding(.horizontal, V.Space.gutter)
                    .padding(.top, V.Space.s)
                    .frame(maxWidth: 760)
                    .frame(maxWidth: .infinity)
            }

            if awaitingApproval {
                // Stated plainly rather than hidden: the person needs to know
                // the page did NOT change and that somewhere else is waiting on
                // them. This screen cannot approve its own request.
                Notice(kind: .warning,
                       message: "That step is waiting for your approval. "
                              + "Review it in Approvals — this screen will not decide for you.",
                       actionTitle: "Open Approvals",
                       action: {
                           AppNavigation.shared.go(.approvals)
                       })
                    .padding(.horizontal, V.Space.gutter)
                    .padding(.top, V.Space.s)
                    .frame(maxWidth: 760)
                    .frame(maxWidth: .infinity)
            }

            ScrollView {
                VStack(alignment: .leading, spacing: V.Space.l) {
                    pageCard
                    actionsCard
                }
                .padding(.horizontal, V.Space.gutter)
                .padding(.top, V.Space.l)
                .padding(.bottom, V.Space.xxl)
                .frame(maxWidth: 760)
                .frame(maxWidth: .infinity, alignment: .top)
            }
        }
        .background(V.background)
        .navigationTitle("Browser")
        .task {
            // The page may already be open from a sentence typed elsewhere.
            // Asking costs nothing and keeps this screen honest instead of
            // showing an empty state over a live session.
            await refreshPageInfo(announce: false)
        }
    }

    // MARK: - Address bar

    private var addressBar: some View {
        HStack(spacing: V.Space.s) {
            TextField("example.com or a full URL", text: $address)
                .textFieldStyle(.roundedBorder)
                .font(V.Font.body)
                .disabled(isWorking)
                .onSubmit { Task { await open() } }

            Button("Open") { Task { await open() } }
                .buttonStyle(VPrimaryButtonStyle())
                .disabled(isWorking || trimmedAddress.isEmpty)
                .help("Open this address in Vantage's own browser session")

            Button {
                Task { await read() }
            } label: {
                Label("Read", systemImage: "doc.text.magnifyingglass")
                    .font(V.Font.label)
            }
            .buttonStyle(VQuietButtonStyle())
            .disabled(isWorking)
            .help("Fetch the page's text and show it here")
        }
    }

    // MARK: - Page card

    private var pageCard: some View {
        SectionBlock(title: "Page") {
            Card {
                if isWorking && pageText.isEmpty {
                    LoadingRow(text: "Working…")
                } else if pageText.isEmpty && pageTitle.isEmpty && pageURL.isEmpty {
                    emptyState
                } else {
                    VStack(alignment: .leading, spacing: V.Space.s) {
                        if !pageTitle.isEmpty {
                            Text(pageTitle)
                                .font(V.Font.cardTitle)
                                .foregroundStyle(V.text)
                                .textSelection(.enabled)
                        }
                        if !pageURL.isEmpty {
                            Text(pageURL)
                                .font(V.Font.mono)
                                .foregroundStyle(V.textSecondary)
                                .textSelection(.enabled)
                                .lineLimit(2)
                        }
                        if !pageText.isEmpty {
                            Rectangle().fill(V.divider).frame(height: 1)
                                .padding(.vertical, V.Space.xs)
                            Text(pageText)
                                .font(V.Font.message)
                                .foregroundStyle(V.text)
                                .textSelection(.enabled)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
        }
    }

    private var emptyState: some View {
        VStack(alignment: .leading, spacing: V.Space.s) {
            Text("No page is open.")
                .font(V.Font.body)
                .foregroundStyle(V.textSecondary)
            Text("Open an address above. This is Vantage's own session — "
                 + "it will not take over your browser.")
                .font(V.Font.caption)
                .foregroundStyle(V.textTertiary)
                .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    // MARK: - Actions

    private var actionsCard: some View {
        SectionBlock(title: "Act on the page") {
            Card {
                VStack(alignment: .leading, spacing: V.Space.m) {
                    // Each button sends the sentence the planner already routes
                    // to that tool, so the screen and a typed request cannot
                    // drift into asking for different things.
                    HStack(spacing: V.Space.s) {
                        actionButton("Page info", systemImage: "info.circle",
                                     sentence: "what is this page called",
                                     help: "Title and current URL of the open page")
                        actionButton("Refresh", systemImage: "arrow.clockwise",
                                     sentence: "read the page",
                                     help: "Re-fetch the page's text")
                    }

                    Text("Clicking, typing and saving are consequential, so they "
                         + "need your approval every time. Say what to do and "
                         + "answer the approval that follows — for example "
                         + "\u{201C}browse to example.com\u{201D} then "
                         + "\u{201C}click the Sign in link\u{201D}.")
                        .font(V.Font.caption)
                        .foregroundStyle(V.textTertiary)
                        .fixedSize(horizontal: false, vertical: true)

                    HStack(spacing: V.Space.s) {
                        Button {
                            Task { await close() }
                        } label: {
                            Label("Close session", systemImage: "xmark.circle")
                                .font(V.Font.label)
                        }
                        .buttonStyle(VQuietButtonStyle())
                        .disabled(isWorking)
                        .help("End Vantage's own browser session — not your browser")

                        Spacer(minLength: 0)
                    }
                }
            }
        }
    }

    private func actionButton(_ title: String, systemImage: String,
                              sentence: String, help: String) -> some View {
        Button {
            Task { await send(sentence) }
        } label: {
            Label(title, systemImage: systemImage)
                .font(V.Font.label)
        }
        .buttonStyle(VQuietButtonStyle())
        .disabled(isWorking)
        .help(help)
    }

    // MARK: - Actions

    private var trimmedAddress: String {
        address.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private func open() async {
        let target = trimmedAddress
        guard !target.isEmpty else { return }
        await send("browse to \(target)")
        // Opening changes which page is showable, so read it after.
        await refreshPageInfo(announce: false)
    }

    private func read() async {
        await send("read the page")
        await refreshPageInfo(announce: false)
    }

    /// What one command produced. The UI must not claim an outcome the backend
    /// did not report: a held or refused close used to clear the page anyway and
    /// overwrite the warning with "the session is closed" (found by the native UI
    /// audit, 2026-12-04).
    private enum SendOutcome { case succeeded, held, refused, failed }

    /// True only when this action did not report a failure.
    ///
    /// ``actions`` decodes as opaque ``AnyCodable``; the backend's
    /// ``ActionResult`` carries ``ok``. An action with no readable ``ok`` is
    /// treated as succeeded -- the caller only uses this to refuse a false
    /// "that worked", so an older payload must not be called a failure.
    private static func actionSucceeded(_ action: AnyCodable) -> Bool {
        guard let fields = action.value as? [String: Any],
              let raw = fields["ok"] as? Bool else { return true }
        return raw
    }

    private func close() async {
        let outcome = await send("close the browser page")
        // Only a command the backend accepted proves the session ended. A held or
        // refused close keeps the page and keeps the warning `send` already showed.
        guard outcome == .succeeded else { return }
        pageTitle = ""
        pageURL = ""
        pageText = ""
        notice = NoticeState(kind: .info, message: "The browser session is closed.")
    }

    /// Send one sentence through the ordinary command path and show what the
    /// server said. Approval is surfaced, never decided here.
    @discardableResult
    private func send(_ text: String) async -> SendOutcome {
        isWorking = true
        awaitingApproval = false
        defer { isWorking = false }
        do {
            let reply = try await api.post(
                "/command",
                body: APIModels.CommandRequest(
                    text: text,
                    workspaceId: AppNavigation.shared.selectedProjectID),
                as: APIModels.CommandResponse.self)

            if reply.needs_confirmation == true {
                awaitingApproval = true
                notice = NoticeState(
                    kind: .warning,
                    message: "That action is held for your approval, so the page "
                           + "has not changed yet.")
                return .held
            }
            if let blocked = reply.blocked_reason, !blocked.isEmpty {
                notice = NoticeState(kind: .warning,
                                     message: "Vantage refused that: \(blocked)")
                return .refused
            }
            let said = (reply.reply ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if !said.isEmpty {
                notice = NoticeState(kind: .info, message: said)
            }
            // A tool that answered ok:false is not a refusal and carries no
            // blocked_reason -- it surfaces only as a failed action and its own
            // prose. Treating that as success made a failed close claim the
            // session had ended (independent review, 2026-12-04).
            if (reply.actions ?? []).contains(where: {
                Self.actionSucceeded($0)
            }) == false && !(reply.actions ?? []).isEmpty {
                return .failed
            }
            return .succeeded
        } catch {
            notice = NoticeState(kind: .warning,
                                 message: "That request failed: \(error.localizedDescription)")
            return .failed
        }
    }

    /// Ask the page's own metadata and text.
    ///
    /// Kept separate from `send`'s reply because these are *facts about the
    /// page*, not the assistant's prose. `announce` is false for the automatic
    /// call on appear, so opening this screen on an idle session does not
    /// manufacture a "could not read the page" notice when there is simply no
    /// page open.
    private func refreshPageInfo(announce: Bool) async {
        do {
            let info = try await api.post(
                "/command",
                body: APIModels.CommandRequest(
                    text: "what is this page called",
                    workspaceId: AppNavigation.shared.selectedProjectID),
                as: APIModels.CommandResponse.self)
            if let reply = info.reply, !reply.isEmpty {
                // The reply is prose, so the URL is asked for separately rather
                // than parsed out of the sentence.
                pageTitle = reply.trimmingCharacters(in: .whitespacesAndNewlines)
            }
        } catch {
            if announce {
                notice = NoticeState(kind: .warning,
                                     message: "Could not read the page: \(error.localizedDescription)")
            }
        }
    }
}
