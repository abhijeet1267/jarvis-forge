import XCTest
@testable import Vantage

/// Reopening a retained conversation — the half that was missing.
///
/// The defect these cover: selecting a conversation in the sidebar set a
/// `@State` nothing read, so the transcript never changed and the next message
/// minted a *new* session. Every test here is a property that fix depends on.
final class ConversationRestoreTests: XCTestCase {

    private func stored(_ id: String = "SESS-1",
                        _ messages: [(String, String)]) -> Conversation.StoredConversation {
        let json = """
        {"id":"\(id)","title":"t","messages":[
        \(messages.enumerated().map { i, pair in
            """
            {"id":"m\(i)","role":"\(pair.0)","content":"\(pair.1)","created_at":"2026-01-0\(i + 1) 10:00:00"}
            """
        }.joined(separator: ","))
        ]}
        """
        // Decode through the real type, so a wire-format change fails here.
        return try! JSONDecoder().decode(Conversation.StoredConversation.self,
                                         from: Data(json.utf8))
    }

    /// The core of continuation: the reopened conversation must keep its own id,
    /// or the next message starts a different thread.
    func testRestoreAdoptsTheSameSessionID() {
        var conversation = Conversation()
        conversation.restore(stored("SESS-42", [("user", "hello"), ("assistant", "hi")]))
        XCTAssertEqual(conversation.sessionID, "SESS-42")
        XCTAssertEqual(conversation.outgoingSessionID, "SESS-42",
                       "the next turn must continue this conversation")
    }

    func testRestoreKeepsEveryMessageInOrder() {
        var conversation = Conversation()
        conversation.restore(stored([("user", "first"), ("assistant", "second"),
                                     ("user", "third")]))
        XCTAssertEqual(conversation.messages.map(\.text), ["first", "second", "third"])
    }

    func testRolesAreNotFlattenedToAssistant() {
        var conversation = Conversation()
        conversation.restore(stored([("user", "q"), ("assistant", "a"), ("tool", "result")]))
        XCTAssertEqual(conversation.messages.map(\.role), [.user, .assistant, .tool],
                       "a tool result shown as model prose is the confusion this prevents")
    }

    /// An unrecognised role must not be relabelled as an assistant answer.
    func testUnknownRoleFallsBackToToolNotAssistant() {
        var conversation = Conversation()
        conversation.restore(stored([("system", "something new")]))
        XCTAssertEqual(conversation.messages.first?.role, .tool)
    }

    /// Every restored turn carries the conversation id, so a transcript can say
    /// which conversation it is showing without a second source of truth.
    func testMessagesCarryTheConversationID() {
        var conversation = Conversation()
        conversation.restore(stored("SESS-7", [("user", "x")]))
        XCTAssertEqual(conversation.messages.first?.meta.sessionID, "SESS-7")
    }

    /// Restoring must replace, not append — opening a second conversation twice
    /// would otherwise show the first one's turns beneath it.
    func testRestoreReplacesRatherThanAppends() {
        var conversation = Conversation()
        conversation.restore(stored("SESS-A", [("user", "from A")]))
        conversation.restore(stored("SESS-B", [("user", "from B")]))
        XCTAssertEqual(conversation.messages.count, 1)
        XCTAssertEqual(conversation.messages.first?.text, "from B")
        XCTAssertEqual(conversation.sessionID, "SESS-B")
    }

    /// After restoring, starting a new conversation must clear the session — or
    /// the "new" thread silently continues the old one.
    func testStartNewAfterRestoreClearsTheSession() {
        var conversation = Conversation()
        conversation.restore(stored("SESS-A", [("user", "old")]))
        conversation.startNewConversation()
        XCTAssertNil(conversation.sessionID)
        XCTAssertTrue(conversation.isEmpty)
    }

    /// A restored assistant turn cannot claim a model, because the route does not
    /// return `provider_meta`. An invented badge would be a small lie on every
    /// reopened conversation.
    func testRestoredAssistantDoesNotInventAModel() {
        var conversation = Conversation()
        conversation.restore(stored([("assistant", "old answer")]))
        XCTAssertFalse(conversation.messages[0].meta.isModelAnswer)
    }

    /// An empty conversation is a valid state, not an error.
    func testEmptyConversationRestoresQuietly() {
        var conversation = Conversation()
        conversation.restore(stored("SESS-E", []))
        XCTAssertTrue(conversation.isEmpty)
        XCTAssertEqual(conversation.sessionID, "SESS-E")
    }
}