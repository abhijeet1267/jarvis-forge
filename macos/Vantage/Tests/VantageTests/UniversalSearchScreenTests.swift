import XCTest
@testable import Vantage

/// The palette must let a person discover where they can go without already
/// knowing the screen's name — the gap the release review named. These pin the
/// empty-query behaviour and the word-prefix match, so a future change cannot
/// quietly regress the palette to "type the exact title or see nothing".
final class UniversalSearchScreenTests: XCTestCase {

    func testAnEmptyQueryShowsThePrimaryDestinations() {
        let hits = UniversalSearch.matchScreens("")
        XCTAssertGreaterThanOrEqual(hits.count, 9,
                                   "an empty palette should offer the main places")
        let items = Set(hits.map(\.item))
        XCTAssertTrue(items.contains(.home))
        XCTAssertTrue(items.contains(.missions))
        XCTAssertTrue(items.contains(.settings))
    }

    func testAWordPrefixFindsAScreenWithoutTheWholeTitle() {
        let hits = UniversalSearch.matchScreens("dev")
        XCTAssertTrue(hits.contains { $0.item == .developerTeam },
                      "\"dev\" should find Developer Studio/Team")
    }

    func testAnExactTitleFindsItsScreen() {
        let hits = UniversalSearch.matchScreens("data studio")
        XCTAssertTrue(hits.contains { $0.item == .dataStudio })
    }

    func testAQueryThatMatchesNothingReturnsNoScreens() {
        let hits = UniversalSearch.matchScreens("zzzz-no-such-screen")
        XCTAssertTrue(hits.isEmpty)
    }
}