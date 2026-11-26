import Foundation

/// One turn in a conversation.
///
/// A message is either something the person said, or something Vantage
/// answered. `meta` carries the facts about *how* the answer was produced —
/// which model answered, how long the server took, whether an action is
/// waiting for approval — so the transcript can show them without the
/// transcript text itself having to carry a status prefix.
struct ChatMessage: Identifiable, Equatable {
    enum Role: String, Equatable {
        case user
        case assistant
        /// A result of something Vantage *did* (an attachment was read, an
        /// approval was executed), not a chat answer. It renders as a compact
        /// inset row so a tool result cannot be mistaken for the model's reply.
        case tool
        case error
    }

    let id = UUID()
    /// Mutable only because a streaming answer grows in place: the deltas are
    /// the same message arriving over time, and appending a new `ChatMessage`
    /// per delta would make the transcript's identity churn on every token.
    /// Nothing else reassigns it — a finished turn is never rewritten.
    var text: String
    let role: Role
    /// The facts about how this message came to be. Empty for a user's own words.
    var meta: MessageMeta
    /// True from the first delta until the authoritative final frame arrives.
    ///
    /// Without this a streaming turn and a turn that will appear all at once look
    /// identical while it is happening: the transcript grew, and a "working on
    /// it…" row sat under it either way. The flag lets the row show that the
    /// answer is still being written, and lets the placeholder row stand down
    /// once there is real text to read.
    var isStreaming: Bool = false

    struct MessageMeta: Equatable {
        /// Who answered — e.g. "9router:ag/gemini-2.5-flash", or "rules" when
        /// the rule router answered on its own. Empty when the server did not say.
        var model: String = ""
        /// The server's own timing for the turn.
        var durationMS: Int?
        /// The action is held for a person's approval.
        var awaitingApproval: Bool = false
        /// The action was refused by the permission engine.
        var blocked: Bool = false
        /// The conversation this message belongs to.
        var sessionID: String = ""
        /// The tool names the turn ran, in order. Recorded so a turn can be judged
        /// on what it actually did rather than on a risk number: 57 LOW-risk tools
        /// mutate (open an app, add a task, open a browser page), so "risk below
        /// EXTERNAL" is not the same as "read-only".
        var tools: [String] = []
        /// The highest risk level any action declared, from `output.risk`.
        var maxActionRisk: Int = 0
        /// True when the turn ran something that is not a pure read.
        ///
        /// A tool is read-only when the backend declares it READ *and* tags it
        /// `read`. Verified against the registry: zero mutating tools satisfy both,
        /// and every mutation — including LOW-risk `open_application`, `close_app`,
        /// `browser_open`, `add_task` — fails it. An unknown tool name counts as a
        /// mutation, because the safest reading of "I do not know what this did" is
        /// not "it was harmless".
        ///
        /// **A turn with no recorded execution metadata blocks Regenerate too.**
        /// A message restored from a transcript written before tool names were kept
        /// has `tools == []` and `maxActionRisk == 0`, which is indistinguishable
        /// from a pure answer if absence is read as "nothing ran". Absence is not
        /// evidence: the conservative reading is that this turn's history is
        /// unknown, so re-asking it might replay something. `topLevelAnswer` marks
        /// the turns that were purely conversational.
        var ranSideEffect: Bool {
            if awaitingApproval || blocked { return true }
            if !metadataKnown { return true }
            for tool in tools where !Self.isReadOnly(tool) { return true }
            return maxActionRisk >= 2
        }

        /// Whether this turn recorded enough to judge it. Set on every turn this
        /// build produces; false for one restored from an older transcript.
        var metadataKnown: Bool = true

        /// Tools whose names begin this way are reads in this codebase; the
        /// registry's own tags confirm it for the ones that carry `read`.
        private static let readPrefixes = [
            "read_", "get_", "list_", "search_", "find_", "check_", "describe_",
            "inspect_", "query_", "explain_", "cite_", "compare_", "analyze_",
            "ask_question", "what_time", "browser_read", "browser_page_info",
        ]

        static func isReadOnly(_ tool: String) -> Bool {
            let name = tool.lowercased()
            guard !name.isEmpty else { return false }
            return readPrefixes.contains { name.hasPrefix($0) }
        }

        /// Whether a *model* answered, as opposed to the rule router or a
        /// lookup.
        ///
        /// The server's `model_used` is "rules" when the answer came from the
        /// deterministic path — including the Wikipedia fallback it uses when
        /// no provider is configured. That fallback can return an article
        /// about a different subject from the one that was asked about, so
        /// "rules" is not the same as "a model answered this".
        var isModelAnswer: Bool {
            let label = model.lowercased()
            return !label.isEmpty && label != "rules" && label != "none"
        }

        /// What long-term memory this turn actually used. Nil when the server
        /// did not report one (a rule-routed answer), which is different from a
        /// model turn that recalled nothing — see `MemoryContextSummary`.
        var memory: APIModels.MemoryContextSummary?

        var isEmpty: Bool {
            model.isEmpty && durationMS == nil && !awaitingApproval && !blocked
                && memory == nil
        }
    }
}

/// A conversation: an ordered list of turns, and the id that scopes them.
///
/// The session id is the whole point. The backend mints a fresh `SESS-` id for
/// every request that arrives without one, so a surface that does not send a
/// session gets a brand new conversation on every message — and a follow-up
/// like "explain the second part" has nothing to refer to. The server echoes
/// the session it used back in its response, so a surface can adopt it.
///
/// Starting a new conversation is a deliberate act: `startNewConversation()`
/// clears the transcript *and* the session id, so the next message begins a
/// new thread rather than appending to the old one.
struct Conversation {
    private(set) var messages: [ChatMessage] = []
    private(set) var sessionID: String?

    /// The session to send with the next message, if there is one.
    var outgoingSessionID: String? { sessionID }

    var isEmpty: Bool { messages.isEmpty }

    /// Add the person's own turn.
    mutating func appendUser(_ text: String) {
        messages.append(ChatMessage(text: text, role: .user, meta: .init()))
    }

    /// Add Vantage's answer.
    mutating func appendAssistant(_ text: String, meta: ChatMessage.MessageMeta) {
        messages.append(ChatMessage(text: text, role: .assistant, meta: meta))
    }

    /// Add a failure as a turn of its own, so the conversation does not lose
    /// its shape when a request fails.
    mutating func appendError(_ text: String) {
        messages.append(ChatMessage(text: text, role: .error, meta: .init()))
    }

    /// Add a turn that is not a chat reply — an attachment's result, say.
    ///
    /// It goes into the same transcript because it happened in the same
    /// conversation, and a result the person cannot see is a result they
    /// cannot trust.
    mutating func append(_ text: String, role: ChatMessage.Role, meta: ChatMessage.MessageMeta = .init()) {
        messages.append(ChatMessage(text: text, role: role, meta: meta))
    }

    /// Begin a streaming answer. Returns the id of the message the deltas will
    /// grow, so every later delta targets *that* turn even if something else is
    /// appended in between.
    ///
    /// Starting empty rather than with a placeholder is deliberate: a sentence
    /// like "Thinking…" written into the message would be indistinguishable
    /// from model output to every later reader, and it would have to be removed
    /// from the persisted text. An empty assistant turn renders as a typing
    /// indicator and becomes real text on the first delta.
    mutating func beginStreaming(meta: ChatMessage.MessageMeta) -> UUID {
        var message = ChatMessage(text: "", role: .assistant, meta: meta)
        message.isStreaming = true
        messages.append(message)
        return message.id
    }

    /// Append a provider delta to a streaming turn.
    ///
    /// A delta for an id that is no longer present (the conversation was
    /// replaced, or the person started a new one mid-answer) is dropped rather
    /// than appended somewhere else — that is what keeps conversation A's words
    /// out of conversation B. Returns whether the delta landed.
    @discardableResult
    mutating func appendStreamDelta(_ text: String, to id: UUID) -> Bool {
        guard let index = messages.firstIndex(where: { $0.id == id }) else { return false }
        messages[index].text += text
        return true
    }

    /// Close a streaming turn with the authoritative final text.
    ///
    /// The final frame is the server's own `reply` — the same string it stored.
    /// Replacing rather than appending is what stops a provider's last delta and
    /// the final text from doubling part of the answer, and it means the
    /// transcript ends up byte-identical to what a non-streaming turn produces.
    @discardableResult
    mutating func finishStream(_ text: String, to id: UUID,
                               meta: ChatMessage.MessageMeta) -> Bool {
        guard let index = messages.firstIndex(where: { $0.id == id }) else { return false }
        messages[index].text = text
        messages[index].meta = meta
        // Cleared here and nowhere else, so a turn cannot be left looking like
        // it is still arriving after the server has stated the answer.
        messages[index].isStreaming = false
        return true
    }

    /// Drop the last turn, when it is a failure that is about to be retried.
    ///
    /// A retry must not repeat the question in the transcript, but it must not
    /// hide the failure either — so the failed turn is removed only when it is
    /// the very last one and is about to be replaced by a new attempt.
    mutating func removeLastIfError() {
        if messages.last?.role == .error {
            messages.removeLast()
        }
    }

    /// Adopt the session the server says this turn belongs to.
    ///
    /// Only adopted when the server actually named one. A response without a
    /// session id must not clear a session that is working, or the next turn
    /// would start a new conversation and lose the history.
    mutating func adoptSession(_ id: String?) {
        if let id, !id.isEmpty {
            sessionID = id
        }
    }

    /// Begin a new conversation.
    ///
    /// The session id is cleared, not just the messages: the next message must
    /// not be threaded onto the conversation that just ended.
    mutating func startNewConversation() {
        messages.removeAll()
        sessionID = nil
    }

    // MARK: - Restoring a retained conversation

    /// One stored turn, as `/conversations/{id}` returns it.
    ///
    /// The field names are from a live response: `created_at`, not `timestamp`,
    /// and there is no `provider_meta`, so a restored assistant turn cannot
    /// claim which model produced it. That is deliberate — inventing a model
    /// badge for an old answer would be a small lie shown on every reopened
    /// conversation.
    struct StoredMessage: Decodable {
        let id: String
        let role: String
        let content: String
        let createdAt: String

        enum CodingKeys: String, CodingKey {
            case id, role, content
            case createdAt = "created_at"
        }
    }

    struct StoredConversation: Decodable {
        let id: String
        let title: String
        let messages: [StoredMessage]
    }

    /// Reopen a conversation that the backend already holds.
    ///
    /// This is the whole of "continue a previous conversation": the same session
    /// id is adopted, so the next message threads onto *this* conversation
    /// instead of minting a new one — and the stored turns are shown in their
    /// original order so the person can see what was already said.
    ///
    /// Roles the transcript renders as person/assistant are mapped; a stored
    /// `tool` or `error` turn keeps its own role rather than being relabelled as
    /// an assistant answer, because a tool result shown as model prose is the
    /// one confusion this transcript exists to prevent.
    mutating func restore(_ stored: StoredConversation) {
        messages = stored.messages.compactMap { m in
            guard let role = ChatMessage.Role(rawValue: m.role) else {
                // An unknown role is not silently relabelled: it is shown as a
                // tool result, which is the neutral presentation.
                return ChatMessage(text: m.content, role: .tool,
                                   meta: .init(metadataKnown: false))
            }
            // A restored turn has no recorded execution metadata: the rows the
            // backend keeps are the text, not which tools ran. Marking it unknown
            // is what stops a restored turn from being treated as a pure answer and
            // regenerated — re-asking it could replay an effect this build has no
            // record of. Only turns produced by *this* run carry a real tool list.
            return ChatMessage(text: m.content, role: role,
                               meta: .init(sessionID: stored.id, metadataKnown: false))
        }
        sessionID = stored.id
    }
}
