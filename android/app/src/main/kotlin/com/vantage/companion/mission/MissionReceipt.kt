package com.vantage.companion.mission

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

/**
 * One mission, as the backend's companion receipt reports it.
 *
 * The field set matches the backend's allow-list projection
 * (`_companion_dump`) and deliberately not its full internal record: the
 * authorization intent, the plan revision, recovery bookkeeping and each step's
 * raw tool arguments are not sent to a handset, so a client that decoded them
 * would be decoding fields that will not be there.
 *
 * Every field except the ids is optional with a default. A receipt is rendered
 * while a mission is still moving; a field that has not been filled in yet is a
 * state to show, not a decode failure to crash the screen with -- the same rule
 * the rest of the client's wire models follow.
 */
@Serializable
data class MissionReceipt(
    @SerialName("mission_id") val missionId: String,
    val request: String = "",
    val outcome: String = "",
    val state: String = "",
    val reason: String = "",
    val verdict: String = "",
    /**
     * Counts per condition status, not a sentence.
     *
     * The backend's `condition_summary()` returns an object like
     * `{"verified": 1, "pending": 0, ...}`. Declaring this as a String made
     * every decode of a real receipt fail, so the screen offered "Retry" for a
     * mission that had loaded perfectly well.
     */
    @SerialName("condition_summary") val conditionSummary: Map<String, Int> = emptyMap(),
    @SerialName("is_terminal") val isTerminal: Boolean = false,
    /**
     * Unix seconds, as the backend stores them.
     *
     * A Double, not a String: the backend sends `1795891912.056501`, and typing
     * these as text failed the decode with "Expected quotation mark, but had 1".
     * The screen does not render them yet, so nothing formats them -- when it
     * does, this is the value to format, not a pre-rendered label from the wire.
     */
    @SerialName("created_at") val createdAt: Double = 0.0,
    @SerialName("updated_at") val updatedAt: Double = 0.0,
    val steps: List<MissionStep> = emptyList(),
    val conditions: List<MissionCondition> = emptyList(),
    val evidence: List<String> = emptyList(),
)

@Serializable
data class MissionStep(
    @SerialName("step_id") val stepId: String,
    val title: String = "",
    val tool: String = "",
    val status: String = "",
    val detail: String = "",
)

@Serializable
data class MissionCondition(
    @SerialName("condition_id") val conditionId: String,
    val statement: String = "",
    val status: String = "",
    val observation: String = "",
)

/** The decoder production uses. Unknown keys are tolerated, as elsewhere. */
val MissionJson: Json = Json {
    ignoreUnknownKeys = true
    encodeDefaults = true
    coerceInputValues = true
}

/**
 * What the receipt screen shows, derived once from a receipt.
 *
 * This is the part that has to be right, and it is separated from the Compose
 * screen so it can be tested without a device: a receipt that reports
 * "verified" while a step failed, or that reads as finished while the mission
 * is still running, is the failure the whole read-back exists to prevent.
 */
data class MissionView(
    /** The headline: one of the [Phase] labels. */
    val headline: String,
    /** What each step is doing, in order. */
    val steps: List<StepView>,
    /** The condition lines, e.g. "the note holds the text -- verified". */
    val conditions: List<String>,
    /** Whether the screen should keep asking for updates. */
    val keepPolling: Boolean,
    /** True only when the mission is finished and its verdict is verified. */
    val succeeded: Boolean,
    /** True when the mission stopped without doing what it promised. */
    val failed: Boolean,
    /** Why it stopped, for the cases that have a reason worth showing. */
    val reason: String,
)

data class StepView(
    val stepId: String,
    val label: String,
    val status: String,
    val detail: String,
)

/** The states a mission can be in, as the backend names them. */
object Phase {
    const val DRAFT = "draft"
    const val PLANNED = "planned"
    const val AWAITING_APPROVAL = "awaiting_approval"
    const val RUNNING = "running"
    const val VERIFYING = "verifying"
    const val PAUSED = "paused"
    const val BLOCKED = "blocked"
    const val RECOVERING = "recovering"
    const val COMPLETED = "completed"
    const val FAILED = "failed"
    const val CANCELLED = "cancelled"
    const val PARTIALLY_COMPLETED = "partially_completed"
}

/**
 * The receipt as the screen renders it.
 *
 * The two claims kept strictly apart:
 *
 *  * **Finished** is `is_terminal`/the terminal state -- the mission will not
 *    move again. Polling stops here.
 *  * **Succeeded** is finished *and* the verdict says verified. A mission can
 *    finish having done only part of what it promised, and "completed" in the
 *    state field is not the same claim as "verified" in the verdict.
 *
 * Conflating them is how a screen says "done" about work that half happened, so
 * they are computed separately and the success flag requires both.
 */
fun missionView(receipt: MissionReceipt): MissionView {
    val raw = receipt.state.lowercase()
    val phase = raw.ifBlank { Phase.DRAFT }
    val terminal = receipt.isTerminal || phase in TERMINAL_STATES
    val verified = receipt.verdict.equals("verified", ignoreCase = true)

    val headline = when {
        phase == Phase.AWAITING_APPROVAL -> "Waiting for approval"
        phase == Phase.BLOCKED -> "Stopped -- needs attention"
        phase == Phase.PAUSED -> "Paused"
        phase == Phase.RECOVERING -> "Recovering"
        phase == Phase.RUNNING || phase == Phase.VERIFYING ->
            currentStep(receipt)?.let { step ->
                "Working: " + step.title.ifBlank { step.tool.ifBlank { step.stepId } }
            } ?: "Working"
        phase == Phase.CANCELLED -> "Cancelled"
        phase == Phase.FAILED -> "Failed"
        phase == Phase.PARTIALLY_COMPLETED -> "Partly done"
        terminal && verified -> "Done and verified"
        terminal -> "Finished, not verified"
        else -> "Queued"
    }

    return MissionView(
        headline = headline,
        steps = receipt.steps.map { step ->
            val label = step.title.ifBlank { step.tool.ifBlank { step.stepId } }
            StepView(step.stepId, label, step.status, step.detail)
        },
        conditions = receipt.conditions.map { condition ->
            val status = condition.status.ifBlank { "pending" }
            "${condition.statement} -- $status"
        },
        // A finished mission has nothing left to ask about; a running one is
        // re-read until it does. This is what stops an idle screen from
        // polling forever.
        keepPolling = !terminal,
        succeeded = terminal && verified,
        failed = terminal && !verified && phase != Phase.CANCELLED,
        reason = receipt.reason,
    )
}

private val TERMINAL_STATES = setOf(
    Phase.COMPLETED, Phase.FAILED, Phase.CANCELLED, Phase.PARTIALLY_COMPLETED,
)

/** The step that is running now: the first one not yet done. */
private fun currentStep(receipt: MissionReceipt): MissionStep? =
    receipt.steps.firstOrNull { it.status.lowercase() !in DONE_STATES }

private val DONE_STATES = setOf("done", "skipped", "failed")