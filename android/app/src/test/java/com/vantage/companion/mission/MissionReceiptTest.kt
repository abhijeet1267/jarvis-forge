package com.vantage.companion.mission

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * The receipt screen's two claims, kept apart:
 *
 *  * **Finished** -- the mission will not move again, so polling stops.
 *  * **Succeeded** -- finished *and* the verdict says verified.
 *
 * These are not the same claim, and the cases where they come apart are the
 * ones worth testing: a mission that completed with an unverified condition, a
 * mission that half ran, a denial, a stale state that has not terminalised.
 */
class MissionReceiptTest {

    private fun receipt(
        state: String,
        verdict: String = "",
        terminal: Boolean = false,
        steps: List<MissionStep> = emptyList(),
        conditions: List<MissionCondition> = emptyList(),
        reason: String = "",
    ) = MissionReceipt(
        missionId = "MIS-1", state = state, verdict = verdict, isTerminal = terminal,
        steps = steps, conditions = conditions, reason = reason,
    )

    @Test
    fun `a running mission keeps polling and is not done`() {
        val view = missionView(receipt(Phase.RUNNING))
        assertTrue(view.keepPolling)
        assertFalse(view.succeeded)
        assertFalse(view.failed)
    }

    @Test
    fun `a completed verified mission stops polling and reads as done`() {
        val view = missionView(receipt(Phase.COMPLETED, verdict = "verified"))
        assertFalse("a finished mission must not keep asking", view.keepPolling)
        assertTrue(view.succeeded)
        assertEquals("Done and verified", view.headline)
    }

    @Test
    fun `completed is not verified -- the state alone must not claim success`() {
        // The failure this guards: the backend's state field says the mission
        // stopped; only the verdict says it did what it promised.
        val view = missionView(receipt(Phase.COMPLETED, verdict = "unknown"))
        assertFalse(view.keepPolling)
        assertFalse(view.succeeded)
        assertTrue(view.failed)
        assertEquals("Finished, not verified", view.headline)
    }

    @Test
    fun `partly done is a failure, not a success`() {
        val view = missionView(receipt(Phase.PARTIALLY_COMPLETED, verdict = "unknown"))
        assertTrue(view.failed)
        assertFalse(view.succeeded)
        assertEquals("Partly done", view.headline)
    }

    @Test
    fun `a denied mission is blocked and names its reason`() {
        val view = missionView(
            receipt(Phase.BLOCKED, reason = "step S2 was denied, so the plan did not run"),
        )
        assertEquals("Stopped -- needs attention", view.headline)
        assertEquals("step S2 was denied, so the plan did not run", view.reason)
        // Blocked is a stopped mission, not a finished one: it can be resumed
        // by a deliberate act, so the screen keeps watching it.
        assertTrue(view.keepPolling)
    }

    @Test
    fun `awaiting approval says so and keeps polling`() {
        val view = missionView(receipt(Phase.AWAITING_APPROVAL))
        assertEquals("Waiting for approval", view.headline)
        assertTrue(view.keepPolling)
    }

    @Test
    fun `a running mission names the step it is on`() {
        val view = missionView(
            receipt(
                Phase.RUNNING,
                steps = listOf(
                    MissionStep("S1", title = "Open TextEdit", tool = "open_application", status = "done"),
                    MissionStep("S2", title = "Create a document", tool = "desktop_shortcut", status = "running"),
                ),
            ),
        )
        assertEquals("Working: Create a document", view.headline)
    }

    @Test
    fun `a cancelled mission is terminal and not a failure`() {
        val view = missionView(receipt(Phase.CANCELLED))
        assertFalse(view.keepPolling)
        assertFalse(view.succeeded)
        assertFalse("cancelling is not failing", view.failed)
        assertEquals("Cancelled", view.headline)
    }

    @Test
    fun `conditions render with their status`() {
        val view = missionView(
            receipt(
                Phase.COMPLETED,
                verdict = "verified",
                conditions = listOf(
                    MissionCondition("C1", statement = "the note holds the text", status = "verified"),
                ),
            ),
        )
        assertEquals(listOf("the note holds the text -- verified"), view.conditions)
    }

    @Test
    fun `a receipt with an unknown state is queued, not invented into a terminal one`() {
        val view = missionView(receipt("some_future_state"))
        assertEquals("Queued", view.headline)
        assertTrue(view.keepPolling)
        assertFalse(view.succeeded)
    }

    @Test
    fun `the wire decoder tolerates fields the receipt projection does not send`() {
        // (operator console, or a later backend) carries more. Decoding must not
        // fail on the fields a handset is not sent.
        val wire = """
            {"mission_id":"MIS-9","state":"completed","verdict":"verified",
             "is_terminal":true,"intent":{"capabilities":["x"]},"plan_revision":3,
             "steps":[{"step_id":"S1","status":"done","params":{"path":"/secret"}}]}
        """.trimIndent()
        val decoded = MissionJson.decodeFromString(MissionReceipt.serializer(), wire)
        assertEquals("MIS-9", decoded.missionId)
        assertTrue(missionView(decoded).succeeded)
        assertEquals("S1", decoded.steps.single().stepId)
    }

    @Test
    fun `a real backend receipt decodes`() {
        // Captured from a live backend (`GET /missions/MIS-...`), trimmed. The
        // field that broke this before was `condition_summary`: the backend sends
        // an object of counts, and declaring it a String made every real receipt
        // fail to decode -- so the screen offered "Retry" for a mission that was
        // there. A hand-written fixture that omits it would not have caught that,
        // which is why this one carries the real shape.
        val wire = """
            {"mission_id":"MIS-19133130b965",
             "request":"Create a temporary TextEdit note containing x",
             "outcome":"Create a temporary TextEdit note containing x",
             "state":"awaiting_approval","scope":{"origin_device":"phone_96754562",
             "origin_surface":"mobile"},
             "conditions":[{"condition_id":"C1","statement":"TextEdit holds exactly the requested text",
                            "status":"pending","evidence":[],"observation":"",
                            "verifier":{"kind":"desktop_text","application":"TextEdit"}}],
             "steps":[{"step_id":"S1","title":"Open TextEdit","tool":"open_application",
                       "params":{},"status":"done","detail":"ok","satisfies":"",
                       "idempotency_key":"","depends_on":[]}],
             "created_at":1795891912.056501,"updated_at":1795891912.056501,
             "evidence":[],"reason":"step S2 needs approval","recovery_attempts":0,
             "version":1,"plan_revision":0,"intent":null,"is_terminal":false,
             "condition_summary":{"verified":0,"failed":0,"unknown":0,"pending":1},
             "verdict":"unknown","graph_errors":[]}
        """.trimIndent()
        val decoded = MissionJson.decodeFromString(MissionReceipt.serializer(), wire)
        val view = missionView(decoded)
        assertEquals("Waiting for approval", view.headline)
        assertEquals(1, decoded.conditionSummary["pending"])
        assertFalse(view.succeeded)
    }
}