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

data class DevicesUiState(
    val isLoading: Boolean = true,
    val devices: List<DeviceInfo> = emptyList(),
    val isPairing: Boolean = false,
    val pairingResult: String? = null,
    val error: String? = null,
    /** Messages the Mac queued for this phone, newest collect. */
    val messages: List<DeviceMessage> = emptyList(),
    /** True once a collect has run, so "nothing queued" is distinct from
     *  "not asked yet". */
    val hasCollected: Boolean = false,
    /** What the last collect said the channel holds. */
    val outboxStatus: JsonObject? = null,
)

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
     * phone's own items. It is called from `refresh()` too, so merely opening
     * the Devices screen is enough for a queued message to arrive -- there is no
     * background service, and the call happens only while the screen is up.
     */
    fun collectMessages(context: android.content.Context? = null) {
        viewModelScope.launch(Dispatchers.IO) {
            try {
                val report = context?.let { DeviceTelemetry.report(it) } ?: emptyMap()
                val response = api.collectDeviceMessages(report)
                _state.value = _state.value.copy(
                    messages = response.items,
                    outboxStatus = response.status,
                    hasCollected = true,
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

    /** Say that a message was actually displayed. */
    fun acknowledgeMessage(messageId: String) {
        viewModelScope.launch(Dispatchers.IO) {
            try {
                val response = api.acknowledgeDeviceMessage(messageId)
                _state.value = _state.value.copy(
                    messages = _state.value.messages.filterNot { it.messageId == messageId },
                    outboxStatus = response.status,
                )
            } catch (e: Exception) {
                _state.value = _state.value.copy(
                    error = e.message ?: "Could not acknowledge that message",
                )
            }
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