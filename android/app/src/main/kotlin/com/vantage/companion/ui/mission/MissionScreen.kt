package com.vantage.companion.ui.mission

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import com.vantage.companion.mission.MissionView
import com.vantage.companion.mission.StepView
import com.vantage.companion.ui.components.*
import com.vantage.companion.ui.theme.*

/**
 * One mission's receipt, while it runs and after it stops.
 *
 * The screen renders what the backend's receipt says and adds no claim of its
 * own. "Done and verified" appears only when the mission is terminal *and* its
 * verdict is verified -- that pairing is decided in `missionView`, not assembled
 * here from the state string, because a mission can stop without having done
 * what it promised.
 */
@Composable
fun MissionScreen(viewModel: MissionViewModel, onBack: () -> Unit) {
    val state by viewModel.state.collectAsState()

    Column(modifier = Modifier.fillMaxSize()) {
        if (state.notOurs) {
            Notice(
                kind = NoticeKind.Error,
                message = state.error ?: "This mission was not raised by this device.",
                modifier = Modifier.padding(horizontal = Space.screen, vertical = Space.s),
            )
        }

        val view = state.view
        when {
            view == null && state.isLoading -> LoadingRow("Reading the mission…")
            view == null -> Notice(
                kind = NoticeKind.Error,
                message = state.error ?: "No receipt yet.",
                modifier = Modifier.padding(horizontal = Space.screen, vertical = Space.s),
                actionTitle = "Retry",
                onAction = viewModel::retry,
            )
            else -> MissionBody(view, state.error)
        }
    }
}

@Composable
private fun MissionBody(view: MissionView, error: String?) {
    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(
            start = Space.screen, end = Space.screen,
            top = Space.s, bottom = Space.xl,
        ),
        verticalArrangement = Arrangement.spacedBy(Space.s),
    ) {
        item {
            VCard {
                Text(view.headline, style = MaterialTheme.typography.titleLarge, color = Ink)
                if (view.reason.isNotBlank()) {
                    Spacer(Modifier.height(Space.xs))
                    Text(view.reason, style = MaterialTheme.typography.bodyMedium, color = Muted)
                }
                // A transient read failure is shown beside the last good receipt
                // rather than replacing it: the mission's state did not become
                // "unknown" because one request failed.
                if (!error.isNullOrBlank()) {
                    Spacer(Modifier.height(Space.xs))
                    Text("Last update failed: $error",
                         style = MaterialTheme.typography.labelSmall, color = Bad)
                }
            }
        }

        if (view.steps.isNotEmpty()) {
            item { SectionHeader("Steps") }
            items(view.steps) { step -> StepCard(step) }
        }

        if (view.conditions.isNotEmpty()) {
            item { SectionHeader("Checks") }
            items(view.conditions) { condition ->
                Text(
                    condition,
                    style = MaterialTheme.typography.bodyMedium,
                    color = Muted,
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        }

        if (!view.keepPolling) {
            item {
                Text(
                    "This mission has finished; the screen has stopped asking for updates.",
                    style = MaterialTheme.typography.labelSmall,
                    color = Faint,
                )
            }
        }
    }
}

@Composable
private fun StepCard(step: StepView) {
    VCard(padding = Space.m) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(Modifier.weight(1f)) {
                Text(step.label, style = MaterialTheme.typography.bodyLarge, color = Ink)
                if (step.detail.isNotBlank()) {
                    Text(step.detail, style = MaterialTheme.typography.bodySmall, color = Muted)
                }
            }
            StatusPill(kind = statusKind(step.status), text = step.status.ifBlank { "pending" })
        }
    }
}

private fun statusKind(status: String): StatusKind = when (status.lowercase()) {
    "done", "verified" -> StatusKind.Connected
    "failed" -> StatusKind.Error
    "running", "pending" -> StatusKind.Pending
    else -> StatusKind.Idle
}