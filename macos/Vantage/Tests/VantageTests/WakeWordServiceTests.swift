import XCTest
@testable import Vantage

final class WakeWordServiceTests: XCTestCase {

    // MARK: - Advantage Aliases

    func testBareAdvantageTriggersAndExtractsTrailingCommand() {
        XCTAssertEqual(
            WakeWordService.extractCommandAfterWakePhrase(in: "Advantage open Safari"),
            "open Safari"
        )
        XCTAssertEqual(
            WakeWordService.extractCommandAfterWakePhrase(in: "advantage"),
            ""
        )
    }

    func testHeyAdvantageTriggersAndExtractsTrailingCommand() {
        XCTAssertEqual(
            WakeWordService.extractCommandAfterWakePhrase(in: "Hey advantage, check my battery"),
            "check my battery"
        )
        XCTAssertEqual(
            WakeWordService.extractCommandAfterWakePhrase(in: "hey advantage"),
            ""
        )
    }

    func testOkAndOkayAdvantageTriggerAndExtractTrailingCommand() {
        XCTAssertEqual(
            WakeWordService.extractCommandAfterWakePhrase(in: "Ok advantage what time is it"),
            "what time is it"
        )
        XCTAssertEqual(
            WakeWordService.extractCommandAfterWakePhrase(in: "Okay advantage, check storage"),
            "check storage"
        )
    }

    // MARK: - Existing Wake Phrases Preserved

    func testExistingHeyVantageAndHeyJarvisPreserved() {
        XCTAssertEqual(
            WakeWordService.extractCommandAfterWakePhrase(in: "Hey Vantage open Notes"),
            "open Notes"
        )
        XCTAssertEqual(
            WakeWordService.extractCommandAfterWakePhrase(in: "Hey Jarvis check storage"),
            "check storage"
        )
        XCTAssertEqual(
            WakeWordService.extractCommandAfterWakePhrase(in: "Okay Jarvis"),
            ""
        )
        XCTAssertEqual(
            WakeWordService.extractCommandAfterWakePhrase(in: "Vantage, list my schedules"),
            "list my schedules"
        )
    }

    // MARK: - False Activation & Substring Safety

    func testDisadvantageAndPluralAdvantagesDoNotTrigger() {
        XCTAssertNil(
            WakeWordService.extractCommandAfterWakePhrase(in: "that is a huge disadvantage for us")
        )
        XCTAssertNil(
            WakeWordService.extractCommandAfterWakePhrase(in: "list the advantages of Swift")
        )
        XCTAssertNil(
            WakeWordService.extractCommandAfterWakePhrase(in: "an advantaged position")
        )
        XCTAssertNil(
            WakeWordService.extractCommandAfterWakePhrase(in: "just normal conversation here")
        )
    }

    // MARK: - Stop Commands

    func testStopCommandsRecognizedForJarvisVantageAdvantageAndBareStop() {
        XCTAssertTrue(WakeWordService.isStopCommand("stop"))
        XCTAssertTrue(WakeWordService.isStopCommand("Stop."))
        XCTAssertTrue(WakeWordService.isStopCommand("Jarvis stop"))
        XCTAssertTrue(WakeWordService.isStopCommand("vantage stop!"))
        XCTAssertTrue(WakeWordService.isStopCommand("advantage stop"))
        XCTAssertFalse(WakeWordService.isStopCommand("please stop by the store"))
        XCTAssertFalse(WakeWordService.isStopCommand("open safari"))
    }

    // MARK: - Debounce Behavior

    func testDebounceBlocksDuplicateTriggerWithinCooldownAndAllowsAfter() {
        let t0 = Date(timeIntervalSince1970: 1_700_000_000)
        XCTAssertTrue(
            WakeWordService.shouldTriggerWake(now: t0, lastTrigger: .distantPast)
        )
        XCTAssertFalse(
            WakeWordService.shouldTriggerWake(now: t0.addingTimeInterval(0.5), lastTrigger: t0)
        )
        XCTAssertFalse(
            WakeWordService.shouldTriggerWake(
                now: t0.addingTimeInterval(WakeWordService.triggerDebounceInterval),
                lastTrigger: t0
            )
        )
        XCTAssertTrue(
            WakeWordService.shouldTriggerWake(
                now: t0.addingTimeInterval(WakeWordService.triggerDebounceInterval + 0.01),
                lastTrigger: t0
            )
        )
    }
}
