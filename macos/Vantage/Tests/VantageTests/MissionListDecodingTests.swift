import XCTest
@testable import Vantage

/// A mission list must decode whatever legal shapes a step's params hold.
///
/// Reproduced 2026-11-29 against a real backend: Mission Control showed
/// "Unexpected response format: /missions: missions.Index 0.steps.Index 1."
/// while a mission sat waiting for approval. The step at fault was S2 of a
/// scratch-note mission, whose params are `{"modifiers": ["cmd"], "key": "n",
/// "expect_app": "TextEdit"}`. `modifiers` is a list -- the modifier keys a
/// shortcut presses -- and `ParamValue`'s fallback claimed to keep such a value
/// "as text rather than failing the whole mission list over it", but its
/// `JSONValue` only ever decoded a `String`, so the array threw. One legal
/// param blinded the screen the approval had to be given on.
final class MissionListDecodingTests: XCTestCase {

    private func decode(_ json: String) throws -> APIModels.MissionList {
        try JSONDecoder().decode(APIModels.MissionList.self,
                                 from: Data(json.utf8))
    }

    /// The exact shape the backend sent: a shortcut step with an array param.
    private let liveMissionJSON = """
    {"missions": [{
      "mission_id": "MIS-ee106c84ef4f",
      "request": "create a scratch note in TextEdit containing NATIVE APPROVAL ACCEPTANCE",
      "outcome": "create a scratch note in TextEdit",
      "state": "awaiting_approval",
      "parked_confirmation": "CONF-87b97748a81758506e6289171820cee8",
      "steps": [
        {"step_id": "S1", "title": "Open TextEdit so a document can exist",
         "status": "done", "detail": "[outcome: succeeded] TextEdit was already open.",
         "tool": "open_application", "params": {"app": "TextEdit"},
         "depends_on": []},
        {"step_id": "S2", "title": "Create a new blank document",
         "status": "pending", "detail": "awaiting approval",
         "tool": "desktop_shortcut",
         "params": {"modifiers": ["cmd"], "key": "n", "expect_app": "TextEdit"},
         "depends_on": ["S1"]}
      ]
    }]}
    """

    func testAShortcutStepWithAnArrayParamDecodes() throws {
        let list = try decode(liveMissionJSON)
        XCTAssertEqual(list.missions.count, 1)
        let mission = try XCTUnwrap(list.missions.first)
        XCTAssertEqual(mission.mission_id, "MIS-ee106c84ef4f")
        XCTAssertEqual(mission.steps.count, 2)
    }

    func testTheParkedConfirmationSurvivesDecoding() throws {
        let mission = try XCTUnwrap(try decode(liveMissionJSON).missions.first)
        XCTAssertEqual(mission.parked_confirmation,
                       "CONF-87b97748a81758506e6289171820cee8")
    }

    func testAnArrayParamIsKeptAsReadableText() throws {
        let mission = try XCTUnwrap(try decode(liveMissionJSON).missions.first)
        let params = try XCTUnwrap(mission.steps[1].params)
        // It must not disappear: the row shows what the step will press.
        let modifiers = try XCTUnwrap(params["modifiers"])
        XCTAssertEqual(modifiers.text, "[cmd]")
        XCTAssertEqual(params["key"]?.text, "n")
    }

    func testNestedObjectsAndBooleansAlsoDecode() throws {
        let json = """
        {"missions": [{"mission_id": "MIS-1", "state": "pending", "steps": [
          {"step_id": "S1", "title": "t", "status": "pending",
           "tool": "x", "params": {"nested": {"a": 1, "b": null},
                                   "flag": true, "count": 3}}
        ]}]}
        """
        let mission = try XCTUnwrap(try decode(json).missions.first)
        let params = try XCTUnwrap(mission.steps.first?.params)
        XCTAssertEqual(params["flag"]?.text, "true")
        XCTAssertEqual(params["count"]?.text, "3")
        XCTAssertEqual(params["nested"]?.text, "{a: 1, b: }")
    }

    func testAStepWithoutParamsStillDecodes() throws {
        let json = """
        {"missions": [{"mission_id": "MIS-1", "state": "pending", "steps": [
          {"step_id": "S1", "title": "t", "status": "pending", "tool": "x"}
        ]}]}
        """
        let mission = try XCTUnwrap(try decode(json).missions.first)
        XCTAssertNil(mission.steps.first?.params)
    }
}