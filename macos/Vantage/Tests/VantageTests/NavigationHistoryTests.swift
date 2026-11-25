import XCTest
@testable import Vantage

/// The Back/Forward stack, tested as behaviour rather than as an array.
///
/// These cases exist because each one is a way the control can look broken to a
/// person even though the code "works": a duplicate entry makes Back appear to
/// do nothing, a cleared stack makes Forward vanish, and a bounded stack that
/// drops the newest entry loses the place you were trying to return to.
@MainActor
final class NavigationHistoryTests: XCTestCase {

    func testStartsAtHomeWithNoHistory() {
        let history = NavigationHistory(initial: .home)
        XCTAssertEqual(history.current.destination, .home)
        XCTAssertFalse(history.canGoBack)
        XCTAssertFalse(history.canGoForward)
    }

    func testNavigatingRecordsThePreviousLocation() {
        let history = NavigationHistory(initial: .home)
        XCTAssertTrue(history.navigate(to: NavLocation(destination: .memory)))

        XCTAssertEqual(history.current.destination, .memory)
        XCTAssertTrue(history.canGoBack)
        XCTAssertFalse(history.canGoForward)

        let back = history.goBack()
        XCTAssertEqual(back?.destination, .home)
        XCTAssertEqual(history.current.destination, .home)
        XCTAssertFalse(history.canGoBack)
        XCTAssertTrue(history.canGoForward)
    }

    /// The defect this prevents: clicking the row you are already on pushes a
    /// duplicate, so the first Back press appears to do nothing.
    func testNavigatingToTheCurrentLocationIsNotRecorded() {
        let history = NavigationHistory(initial: .home)
        XCTAssertFalse(history.navigate(to: NavLocation(destination: .home)))
        XCTAssertFalse(history.canGoBack)
    }

    func testTwoVisitsToTheSameScreenAreDifferentLocations() {
        let history = NavigationHistory(initial: .home)
        history.navigate(to: NavLocation(destination: .missions, missionID: "A"))
        history.navigate(to: NavLocation(destination: .missions, missionID: "B"))

        XCTAssertEqual(history.current.missionID, "B")
        XCTAssertEqual(history.goBack()?.missionID, "A",
                       "Back must return to mission A, not to the list")
        XCTAssertEqual(history.goBack()?.destination, .home)
    }

    func testANewNavigationClearsForward() {
        let history = NavigationHistory(initial: .home)
        history.navigate(to: NavLocation(destination: .memory))
        history.goBack()
        XCTAssertTrue(history.canGoForward)

        history.navigate(to: NavLocation(destination: .research))
        XCTAssertFalse(history.canGoForward,
                       "a fresh move invalidates the forward branch, as in a browser")
    }

    func testGoingBackPastTheStartReturnsNilAndDoesNotChangeCurrent() {
        let history = NavigationHistory(initial: .home)
        XCTAssertNil(history.goBack())
        XCTAssertEqual(history.current.destination, .home)
    }

    func testGoingForwardPastTheEndReturnsNil() {
        let history = NavigationHistory(initial: .home)
        history.navigate(to: NavLocation(destination: .memory))
        XCTAssertNil(history.goForward())
        XCTAssertEqual(history.current.destination, .memory)
    }

    /// A long session must not grow an unbounded array. Only the *oldest*
    /// entries are dropped, so the recent path stays intact.
    func testHistoryIsBounded() {
        let history = NavigationHistory(initial: .home)
        let destinations = NavItem.allCases
        for i in 0..<120 {
            history.navigate(to: NavLocation(destination: destinations[i % destinations.count]))
        }
        var depth = 0
        while history.goBack() != nil { depth += 1 }
        XCTAssertLessThanOrEqual(depth, 50)
        XCTAssertGreaterThan(depth, 0)
    }

    /// Back then Forward then Back again must land in the same places — the
    /// round trip is where an off-by-one in the two stacks shows up.
    func testRoundTripIsStable() {
        let history = NavigationHistory(initial: .home)
        history.navigate(to: NavLocation(destination: .memory))
        history.navigate(to: NavLocation(destination: .research))

        XCTAssertEqual(history.goBack()?.destination, .memory)
        XCTAssertEqual(history.goBack()?.destination, .home)
        XCTAssertEqual(history.goForward()?.destination, .memory)
        XCTAssertEqual(history.goForward()?.destination, .research)
        XCTAssertFalse(history.canGoForward)
    }

    /// A payload that only exists on one visit must survive the round trip: this
    /// is what makes "Back to the conversation that stated this memory" land on
    /// the conversation rather than the Memory Centre.
    func testPayloadsSurviveBackAndForward() {
        let history = NavigationHistory(initial: .home)
        history.navigate(to: NavLocation(destination: .artifacts, artifactID: "art-1"))
        history.navigate(to: NavLocation(destination: .command))

        XCTAssertEqual(history.goBack()?.artifactID, "art-1")
        XCTAssertEqual(history.goForward()?.destination, .command)
    }
}

/// The toolbar's connection sentence. Each state must be distinguishable in the
/// UI, and "connected" must never be shown for a state that has not proven an
/// authenticated link.
@MainActor
final class ConnectionPresentationTests: XCTestCase {

    func testRunningReadsConnected() {
        let p = ConnectionPresentation(state: .running, stale: false)
        XCTAssertEqual(p.label, "Connected")
    }

    func testStaleRunningReadsRestartNeededNotConnected() {
        let p = ConnectionPresentation(state: .running, stale: true)
        XCTAssertNotEqual(p.label, "Connected")
        XCTAssertEqual(p.label, "Restart needed")
    }

    func testStoppedAndErrorAndUnknownAreAllDistinct() {
        let labels = [
            ConnectionPresentation(state: .stopped(reason: "not running"), stale: false).label,
            ConnectionPresentation(state: .error("token rejected"), stale: false).label,
            ConnectionPresentation(state: .unknown, stale: false).label,
            ConnectionPresentation(state: .checking, stale: false).label,
        ]
        XCTAssertEqual(Set(labels).count, labels.count,
                       "a person cannot tell two states apart if they read the same")
        XCTAssertFalse(labels.contains("Connected"))
    }

    func testErrorHelpCarriesTheActualReason() {
        let p = ConnectionPresentation(state: .error("token rejected"), stale: false)
        XCTAssertEqual(p.help, "token rejected")
    }
}