import Foundation

/// One search box over the three things a person actually looks for: a screen,
/// something they said before, and something Vantage remembered.
///
/// Design rules this type exists to enforce:
///
/// * **Screens are filtered locally.** They are a fixed enum the app already
///   holds; asking the backend to answer "which screen is called Memory" would
///   be a network round trip for data already in memory.
/// * **History and memory are asked in parallel and separately.** They are
///   different stores behind different endpoints (`/conversations/search` and
///   `/memory/search`); fusing them into one backend call would mean inventing
///   a route that does not exist.
/// * **Stale answers are dropped.** Each search carries a serial; a slower
///   earlier keystroke can never replace the results of a later one.
/// * **A failure is reported, not hidden.** If the backend is unreachable, the
///   screens section still works and the pane says history could not be read —
///   rather than showing "no results", which would be a false statement.
@MainActor
final class UniversalSearch: ObservableObject {

    struct ScreenHit: Identifiable {
        var id: String { item.rawValue }
        let item: NavItem
        let title: String
    }

    /// One matching message from `/conversations/search`.
    ///
    /// The field names are taken from a live response, not guessed: the route
    /// returns `message_id` / `created_at` / `content` and a pre-built
    /// `snippet`, and the conversation is named by `conversation_id`. A decoder
    /// that assumed `id` and `timestamp` would have failed silently for every
    /// query — the exact failure the brief calls a swallowed decode error.
    struct HistoryHit: Identifiable, Decodable {
        let messageID: String
        let conversationId: String
        let role: String
        let content: String
        let createdAt: String
        let snippet: String

        var id: String { messageID }

        enum CodingKeys: String, CodingKey {
            case messageID = "message_id"
            case conversationId = "conversation_id"
            case role
            case content
            case createdAt = "created_at"
            case snippet
        }
    }

    struct MemoryHit: Identifiable, Decodable {
        let id: String
        let content: String
        let scope: String

        enum CodingKeys: String, CodingKey {
            case id, content, scope
        }
    }

    /// A mission whose request matches.
    ///
    /// Missions have no search route, so the list is fetched and filtered here.
    /// That is deliberate rather than a shortcut: inventing a `/missions/search`
    /// would put a second, differently-behaving matcher in the backend for data
    /// the app already has to download to show the list.
    struct MissionHit: Identifiable {
        let id: String
        let request: String
        let state: String
        let verdict: String
    }

    /// A stored artifact whose name or project matches.
    struct ArtifactHit: Identifiable {
        let id: String
        let title: String
        let kind: String
    }

    private struct ConversationSearchResponse: Decodable {
        let count: Int
        let results: [HistoryHit]
        let message: String
    }

    private struct MemorySearchResponse: Decodable {
        struct Result: Decodable {
            let id: String
            let content: String
            let scope: String
        }
        let results: [Result]
    }

    @Published private(set) var screens: [ScreenHit] = []
    @Published private(set) var history: [HistoryHit] = []
    @Published private(set) var memories: [MemoryHit] = []
    @Published private(set) var missions: [MissionHit] = []
    @Published private(set) var artifacts: [ArtifactHit] = []
    /// A sentence naming what could not be searched, or nil when both stores
    /// answered. Screens never fail, so this is only about the backend.
    @Published private(set) var partialFailure: String?
    @Published private(set) var isSearching = false

    private var serial = 0
    private var task: Task<Void, Never>?

    /// Debounce window. 220 ms is long enough that ordinary typing produces one
    /// request per word rather than one per character, and short enough that
    /// results feel immediate.
    private let debounce: UInt64 = 220_000_000

    func search(_ raw: String) {
        let query = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        task?.cancel()

        screens = Self.matchScreens(query)
        guard query.count >= 2 else {
            // One character matches too much to be useful from a store; screens
            // are cheap enough to filter immediately.
            history = []
            memories = []
            missions = []
            artifacts = []
            partialFailure = nil
            isSearching = false
            return
        }

        serial += 1
        let mine = serial
        isSearching = true
        task = Task { [weak self] in
            try? await Task.sleep(nanoseconds: self?.debounce ?? 0)
            if Task.isCancelled { return }
            await self?.perform(query, serial: mine)
        }
    }

    private func perform(_ query: String, serial mine: Int) async {
        async let conversations = fetchHistory(query)
        async let remembered = fetchMemory(query)
        async let scheduled = fetchMissions(query)
        async let produced = fetchArtifacts(query)
        let (historyResult, memoryResult, missionResult, artifactResult) =
            await (conversations, remembered, scheduled, produced)

        // A later keystroke has already superseded this one.
        guard mine == serial else { return }

        switch historyResult {
        case .success(let hits): history = hits; partialFailure = nil
        case .failure:
            history = []
            partialFailure = "Conversation history could not be searched — the backend did not answer."
        }

        switch memoryResult {
        case .success(let hits): memories = hits
        case .failure:
            memories = []
            // History may already have set the message; do not overwrite a more
            // specific one with a vaguer sentence.
            if partialFailure == nil {
                partialFailure = "Memory could not be searched — the backend did not answer."
            }
        }

        // Missions and artifacts are listed and filtered locally. Their failures
        // leave the previous hits in place: a failed *refresh* is not evidence
        // that nothing matched, and clearing them mid-keystroke would make
        // results flicker away for a reason the person cannot see.
        if case .success(let hits) = missionResult { missions = hits }
        if case .success(let hits) = artifactResult { artifacts = hits }

        isSearching = false
    }

    /// The missions list, filtered by request text.
    private func fetchMissions(_ query: String) async -> Result<[MissionHit], Error> {
        do {
            let reply: APIModels.MissionList =
                try await APIClient.shared.get("/missions?limit=50")
            let lowered = query.lowercased()
            let hits = reply.missions
                .filter { $0.request.lowercased().contains(lowered) }
                .prefix(6)
                .map { MissionHit(id: $0.mission_id, request: $0.request,
                                  state: $0.state, verdict: $0.verdict) }
            return .success(Array(hits))
        } catch {
            return .failure(error)
        }
    }

    /// The artifact list, filtered by title.
    private func fetchArtifacts(_ query: String) async -> Result<[ArtifactHit], Error> {
        do {
            let reply: APIModels.DesignAssetList =
                try await APIClient.shared.get("/design/assets")
            let lowered = query.lowercased()
            let hits = reply.assets
                .filter { asset in
                    asset.title.lowercased().contains(lowered)
                        || asset.kind.lowercased().contains(lowered)
                }
                .prefix(6)
                .map { ArtifactHit(id: $0.asset_id, title: $0.title, kind: $0.kind) }
            return .success(Array(hits))
        } catch {
            return .failure(error)
        }
    }

    private func fetchHistory(_ query: String) async -> Result<[HistoryHit], Error> {
        let encoded = query.addingPercentEncoding(
            withAllowedCharacters: .urlQueryAllowed) ?? query
        do {
            let reply: ConversationSearchResponse =
                try await APIClient.shared.get("/conversations/search?q=\(encoded)&limit=20")
            return .success(reply.results)
        } catch {
            return .failure(error)
        }
    }

    private func fetchMemory(_ query: String) async -> Result<[MemoryHit], Error> {
        let encoded = query.addingPercentEncoding(
            withAllowedCharacters: .urlQueryAllowed) ?? query
        do {
            let reply: MemorySearchResponse =
                try await APIClient.shared.get("/memory/search?q=\(encoded)&limit=10")
            return .success(reply.results.map {
                MemoryHit(id: $0.id, content: $0.content, scope: $0.scope)
            })
        } catch {
            return .failure(error)
        }
    }

    /// Screens whose title or group a person might type. Matching is on the
    /// visible title only — matching hidden identifiers would produce hits the
    /// user cannot see the reason for.
    static func matchScreens(_ query: String) -> [ScreenHit] {
        // An empty query shows a browsable set of primary destinations rather
        // than nothing: the palette should let a person discover where they can
        // go without already knowing the screen's name.
        guard !query.isEmpty else {
            let primaries: [NavItem] = [.home, .command, .missions, .developerTeam,
                                        .research, .dataStudio, .devices,
                                        .approvals, .settings]
            return primaries.map { ScreenHit(item: $0, title: $0.title) }
        }
        let lowered = query.lowercased()
        // Match the title, and also the title's words so "dev" finds "Developer
        // Studio" without typing the whole phrase.
        return NavItem.allCases
            .filter { item in
                let title = item.title.lowercased()
                return title.contains(lowered)
                    || title.split(separator: " ").contains { $0.hasPrefix(lowered) }
            }
            .prefix(10)
            .map { ScreenHit(item: $0, title: $0.title) }
    }

    func clear() {
        task?.cancel()
        serial += 1
        screens = []
        history = []
        memories = []
        missions = []
        artifacts = []
        partialFailure = nil
        isSearching = false
    }
}