package com.vantage.companion.ui.mission

import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.vantage.companion.data.api.ApiException
import com.vantage.companion.data.api.VantageApiClient
import com.vantage.companion.mission.MissionReceipt
import com.vantage.companion.mission.MissionView
import com.vantage.companion.mission.missionView
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

data class MissionUiState(
    val isLoading: Boolean = true,
    val view: MissionView? = null,
    val missionId: String = "",
    val error: String? = null,
    /** True once the last read refused: the mission is not this device's. */
    val notOurs: Boolean = false,
)

/**
 * Watches one mission's receipt.
 *
 * The polling is deliberately bounded. A mission that has finished will not
 * change again, so the loop stops when [MissionView.keepPolling] goes false --
 * an idle screen that keeps asking is a battery and a battery of requests for a
 * question already answered. It also stops on a refusal, because retrying a 403
 * cannot turn it into a 200.
 */
class MissionViewModel(
    private val api: VantageApiClient,
    private val missionId: String,
) : ViewModel() {

    private val _state = MutableStateFlow(MissionUiState(missionId = missionId))
    val state: StateFlow<MissionUiState> = _state.asStateFlow()

    private var pollJob: Job? = null

    init {
        start()
    }

    fun start() {
        if (pollJob?.isActive == true) return
        pollJob = viewModelScope.launch(Dispatchers.IO) {
            var attempts = 0
            while (attempts < MAX_POLLS) {
                attempts++
                val ok = refreshOnce()
                val view = _state.value.view
                // Nothing left to ask about, or a refusal that will not change.
                if (!ok || view == null || !view.keepPolling) return@launch
                delay(POLL_INTERVAL_MS)
            }
        }
    }

    fun retry() {
        _state.value = _state.value.copy(error = null, notOurs = false)
        start()
    }

    private suspend fun refreshOnce(): Boolean {
        return try {
            val receipt: MissionReceipt = api.fetchMission(missionId)
            _state.value = MissionUiState(
                isLoading = false, view = missionView(receipt), missionId = missionId,
            )
            true
        } catch (e: ApiException.Forbidden) {
            // The backend says this mission was not raised by this device. That
            // is a fact about the request, not a transient failure, so polling
            // stops and the screen says what happened rather than retrying.
            _state.value = MissionUiState(
                isLoading = false, missionId = missionId, notOurs = true,
                error = e.reason,
            )
            false
        } catch (e: Exception) {
            // A network hiccup is worth another look; a terminal state is not.
            // Any other failure is reported beside the last good receipt and
            // polling continues, because a single failed read does not mean the
            // mission stopped.
            _state.value = _state.value.copy(
                isLoading = false, error = e.message ?: "Could not reach the Mac.",
            )
            true
        }
    }

    class Factory(
        private val api: VantageApiClient,
        private val missionId: String,
    ) : ViewModelProvider.Factory {
        @Suppress("UNCHECKED_CAST")
        override fun <T : ViewModel> create(modelClass: Class<T>): T =
            MissionViewModel(api, missionId) as T
    }

    companion object {
        /** How often a live mission is re-read. */
        const val POLL_INTERVAL_MS = 2_000L
        /**
         * A backstop, not the normal exit: a mission that never reaches a
         * terminal state must not keep a screen polling forever. Ten minutes at
         * the interval above is far past any mission this build runs.
         */
        const val MAX_POLLS = 300
    }
}