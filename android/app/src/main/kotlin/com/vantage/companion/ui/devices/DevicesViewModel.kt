package com.vantage.companion.ui.devices

import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.viewModelScope
import com.vantage.companion.data.api.*
import com.vantage.companion.data.local.SessionStore
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonPrimitive

/**
 * The channel's own counts, read from the `status` object a collect or
 * acknowledge returns.
 *
 * Collect only hands out *undelivered* items, so an item delivered earlier and
 * not yet marked seen is missing from the list while the backend still counts
 * it under `delivered_unacknowledged`. The screen shows these counts so its
 * numbers can never contradict the backend's.
 *
 * [known] is false when the response carried no `status` (an older backend, or
 * a failed call): the counts must then be shown as absent, never as zeros.
 */
data class OutboxCounts(
    val queued: Int = 0,
    val deliveredUnacknowledged: Int = 0,
    val acknowledged: Int = 0,
    val known: Boolean = false,
) {
    companion object {
        fun from(status: JsonObject?): OutboxCounts {
            if (status == null) return OutboxCounts()
            fun count(key: String): Int? =
                runCatching { status[key]?.jsonPrimitive?.intOrNull }.getOrNull()
            val queued = count("queued") ?: return OutboxCounts()
            return OutboxCounts(
                queued = queued,
                deliveredUnacknowledged = count("delivered_unacknowledged") ?: 0,
                acknowledged = count("acknowledged") ?: 0,
                known = true,
            )
        }
    }
}

data class DevicesUiState(
    val isLoading: Boolean = true,
    val devices: List<DeviceInfo> = emptyList(),
    val isPairing: Boolean = false,
    val pairingResult: String? = null,
    val error: String? = null,
    /** Messages the Mac queued for this phone: the newest collect's items
     *  merged with earlier ones the channel still counts. */
    val messages: List<DeviceMessage> = emptyList(),
    /** True once a collect has run, so "nothing queued" is distinct from
     *  "not asked yet". */
    val hasCollected: Boolean = false,
    /** What the last collect said the channel holds. */
    val outboxStatus: JsonObject? = null,
    /** Ids whose acknowledge call is in flight, so a card cannot be tapped
     *  twice while the first call is unanswered. */
    val acknowledgingIds: Set<String> = emptySet(),
) {
    /** The backend's counts, or [OutboxCounts.known] false when it sent none. */
    val counts: OutboxCounts get() = OutboxCounts.from(outboxStatus)
}

class DevicesViewModel(
    private val api: VantageApiClient,
    private val store: SessionStore,
) : ViewModel() {

    private val _state = MutableStateFlow(DevicesUiState())
    val state: StateFlow<DevicesUiState> = _state.asStateFlow()

    init {
        refresh()
    }

    fun refresh() {
        viewModelScope.launch(Dispatchers.IO) {
            _state.value = _state.value.copy(isLoading = true)
            try {
                val devices = api.fetchDevices()
                _state.value = _state.value.copy(
                    devices = devices,
                    isLoading = false,
                    error = null,
                )
            } catch (e: Exception) {
                _state.value = _state.value.copy(
                    isLoading = false,
                    error = e.message ?: "Could not load devices",
                )
            }
        }
    }

    fun requestPairing() {
        val deviceId = store.deviceId.value
        val deviceName = store.deviceName()
        if (deviceId.isBlank() || deviceName.isBlank()) {
            _state.value = _state.value.copy(error = "Device identity not set")
            return
        }

        viewModelScope.launch(Dispatchers.IO) {
            _state.value = _state.value.copy(isPairing = true)
            try {
                val result = api.requestPairing(deviceId, deviceName)
                _state.value = _state.value.copy(
                    isPairing = false,
                    pairingResult = result.pairingId ?: "Pairing requested",
                    error = null,
                )
                refresh()
            } catch (e: Exception) {
                _state.value = _state.value.copy(
                    isPairing = false,
                    error = e.message ?: "Pairing request failed",
                )
            }
        }
    }

    fun clearError() {
        _state.value = _state.value.copy(error = null)
    }

    /**
     * Drain this phone's queue of messages the Mac sent.
     *
     * The device id is the session's, not the body's, so this reads only this
     * phone's own items. It is called from the Devices screen each time it
     * opens, so merely opening the screen is enough for a queued message to
     * arrive -- there is no background service, and the call happens only while
     * the screen is up.
     *
     * The response's items are *merged*, not substituted: collect only returns
     * not-yet-delivered items, so replacing the list would make every item
     * delivered earlier vanish on the next poll while the backend still counts
     * it as `delivered_unacknowledged`. The screen would show fewer messages
     * than the channel says exist. The item count is capped by the backend's
     * own counts, so what is rendered never exceeds what it reports.
     */
    fun collectMessages(context: android.content.Context? = null) {
        viewModelScope.launch(Dispatchers.IO) {
            try {
                val report = context?.let { DeviceTelemetry.report(it) } ?: emptyMap()
                val response = api.collectDeviceMessages(report)
                _state.value = _state.value.copy(
                    messages = mergeCollected(_state.value.messages, response),
                    outboxStatus = response.status,
                    hasCollected = true,
                    error = null,
                )
            } catch (e: Exception) {
                // A failed collect must not blank a screen that is otherwise
                // fine: keep what is known and say the channel did not answer.
                _state.value = _state.value.copy(
                    hasCollected = true,
                    error = e.message ?: "Could not check for messages",
                )
            }
        }
    }

    /**
     * Ask again for messages that were delivered but never marked seen.
     *
     * They are not re-delivered by the backend (it would be the same bytes
     * twice), so this clears them locally and collects once. The channel then
     * hands them over as its undelivered items, which is what makes them
     * recoverable after a lost list -- and it acknowledges nothing: seen is
     * still only what the person marked.
     */
    fun resyncUndeliveredMessages(context: android.content.Context? = null) {
        _state.value = _state.value.copy(
            messages = _state.value.messages.filterNot { !it.acknowledged },
        )
        collectMessages(context)
    }

    /** Say that a message was actually displayed. */
    fun acknowledgeMessage(messageId: String) {
        // Already being acknowledged: a second tap must not stack a second
        // call whose failure would surface the same error again.
        if (messageId in _state.value.acknowledgingIds) return
        _state.value = _state.value.copy(
            acknowledgingIds = _state.value.acknowledgingIds + messageId,
        )
        viewModelScope.launch(Dispatchers.IO) {
            try {
                val response = api.acknowledgeDeviceMessage(messageId)
                _state.value = _state.value.copy(
                    messages = _state.value.messages.filterNot { it.messageId == messageId },
                    outboxStatus = response.status,
                    acknowledgingIds = _state.value.acknowledgingIds - messageId,
                    error = null,
                )
            } catch (e: ApiException.BadStatus) {
                if (e.code != 404) {
                    _state.value = _state.value.copy(
                        acknowledgingIds = _state.value.acknowledgingIds - messageId,
                        error = e.message ?: "Could not acknowledge that message",
                    )
                    return@launch
                }
                // 404 means the backend holds no such message for this device:
                // another collect already removed it, or it was acked twice.
                // The item is not there, so removing it locally is the honest
                // state, and it is not an error the person has to dismiss.
                _state.value = _state.value.copy(
                    messages = _state.value.messages.filterNot { it.messageId == messageId },
                    acknowledgingIds = _state.value.acknowledgingIds - messageId,
                )
            } catch (e: Exception) {
                _state.value = _state.value.copy(
                    acknowledgingIds = _state.value.acknowledgingIds - messageId,
                    error = e.message ?: "Could not acknowledge that message",
                )
            }
        }
    }

    private companion object {
        /**
         * New collected items first, then the previously shown items the
         * backend still counts. The `status` counts are the cap: when the
         * channel says fewer items are live than the merge produced, the oldest
         * local copies are dropped, so what is rendered never exceeds what the
         * backend reports.
         */
        fun mergeCollected(
            previous: List<DeviceMessage>,
            response: DeviceCollectResponse,
        ): List<DeviceMessage> {
            val collectedIds = response.items.map { it.messageId }.toSet()
            val collected = response.items.map { it.copy(delivered = true) }
            val kept = previous.filter { it.messageId !in collectedIds }
            val live = OutboxCounts.from(response.status)
            if (!live.known) return collected + kept
            val budget = live.deliveredUnacknowledged + live.queued - collected.size
            return collected + kept.take(budget.coerceAtLeast(0))
        }
    }

    class Factory(
        private val api: VantageApiClient,
        private val store: SessionStore,
    ) : ViewModelProvider.Factory {
        @Suppress("UNCHECKED_CAST")
        override fun <T : ViewModel> create(modelClass: Class<T>): T =
            DevicesViewModel(api, store) as T
    }
}