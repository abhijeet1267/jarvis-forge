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
        let (historyResult, memoryResult) = await (conversations, remembered)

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

        isSearching = false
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
        guard !query.isEmpty else { return [] }
        let lowered = query.lowercased()
        return NavItem.allCases
            .filter { $0.title.lowercased().contains(lowered) }
            .prefix(8)
            .map { ScreenHit(item: $0, title: $0.title) }
    }

    func clear() {
        task?.cancel()
        serial += 1
        screens = []
        history = []
        memories = []
        partialFailure = nil
        isSearching = false
    }
}