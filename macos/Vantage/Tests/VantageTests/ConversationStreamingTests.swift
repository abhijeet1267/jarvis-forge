import XCTest
@testable import Vantage

/// The lifecycle of a streamed answer.
///
/// These cases exist because "streaming" is a claim about what a person sees
/// while a turn is in flight, not just about frames on a socket. The failure
/// this guards against is the one the Lumina report named: a completed answer
/// split into chunks. That looks identical on the wire; what distinguishes it
/// locally is that the message carries a streaming state which is set before the
/// first delta and cleared by the authoritative final frame.
final class ConversationStreamingTests: XCTestCase {

    func testBeginStreamingMarksTheTurnAsArriving() {
        var conversation = Conversation()
        let id = conversation.beginStreaming(meta: .init())

        let message = conversation.messages.first { $0.id == id }
        XCTAssertNotNil(message)
        XCTAssertTrue(message?.isStreaming == true,
                      "a turn that has started streaming must say so, or the "
                      + "transcript cannot show that the answer is incomplete")
        XCTAssertEqual(message?.text, "")
    }

    func testDeltasAccumulateInOrderOnTheSameMessage() {
        var conversation = Conversation()
        let id = conversation.beginStreaming(meta: .init())

        XCTAssertTrue(conversation.appendStreamDelta("Hel", to: id))
        XCTAssertTrue(conversation.appendStreamDelta("lo", to: id))

        XCTAssertEqual(conversation.messages.last?.text, "Hello")
        XCTAssertEqual(conversation.messages.count, 1,
                       "each delta must grow the one message rather than adding "
                       + "a message per token")
        XCTAssertTrue(conversation.messages.last?.isStreaming == true,
                      "receiving text does not finish the turn")
    }

    func testFinalFrameReplacesTextAndClearsTheStreamingState() {
        var conversation = Conversation()
        let id = conversation.beginStreaming(meta: .init())
        _ = conversation.appendStreamDelta("Hello", to: id)

        // The server's reply is authoritative and is not concatenated.
        XCTAssertTrue(conversation.finishStream("Hello world", to: id, meta: .init(model: "m")))

        let message = conversation.messages.last
        XCTAssertEqual(message?.text, "Hello world")
        XCTAssertFalse(message?.isStreaming == true,
                       "a finished turn that still reports streaming would show "
                       + "a 'still writing' caret under a complete answer")
        XCTAssertEqual(message?.meta.model, "m")
    }

    func testADeltaForAVanishedMessageIsDroppedNotMisplaced() {
        var conversation = Conversation()
        let id = conversation.beginStreaming(meta: .init())
        conversation.messages.removeAll()

        XCTAssertFalse(conversation.appendStreamDelta("stray", to: id),
                       "a delta for a message that is no longer present must be "
                       + "rejected, so one conversation's words cannot land in another")
        XCTAssertTrue(conversation.messages.isEmpty)
    }

    func testFinishingAMissingMessageReportsFailure() {
        var conversation = Conversation()
        let id = UUID()
        XCTAssertFalse(conversation.finishStream("text", to: id, meta: .init()))
    }
}
