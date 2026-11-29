package com.vantage.companion.ui.devices

import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.BatteryManager
import android.os.Build

/**
 * What this phone actually knows about itself, for the Mac to read.
 *
 * Everything here comes from a platform API. A value the platform will not give
 * up is simply absent from the map rather than defaulted, because the backend
 * treats an absent key as "not reported" and a zero as a real flat battery --
 * conflating those would make a phone with no battery API look dead.
 */
object DeviceTelemetry {

    fun report(context: Context): Map<String, String> {
        val out = mutableMapOf<String, String>()

        out["model"] = listOfNotNull(
            Build.MANUFACTURER?.takeIf { it.isNotBlank() },
            Build.MODEL?.takeIf { it.isNotBlank() },
        ).joinToString(" ").ifBlank { "Unknown" }
        out["android_version"] = Build.VERSION.RELEASE ?: ""
        out["sdk"] = Build.VERSION.SDK_INT.toString()

        // ACTION_BATTERY_CHANGED is a sticky broadcast: reading it returns the
        // current state without registering a receiver or waking anything.
        runCatching {
            val intent = context.registerReceiver(
                null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
            if (intent != null) {
                batteryReport(intent)?.let { out.putAll(it) }
            }
        }

        return out
    }

    /**
     * Battery facts from a battery intent, or null when the intent carries no
     * usable level.
     *
     * Split out from [report] so it can be exercised with a synthetic intent:
     * the arithmetic (percent from level/scale, charging from status) is the
     * part worth testing, and it needs no device to be right.
     */
    fun batteryReport(intent: Intent): Map<String, String>? {
        val level = intent.getIntExtra(BatteryManager.EXTRA_LEVEL, -1)
        val scale = intent.getIntExtra(BatteryManager.EXTRA_SCALE, -1)
        if (level < 0 || scale <= 0) return null
        val status = intent.getIntExtra(BatteryManager.EXTRA_STATUS, -1)
        return mapOf(
            "battery" to (level.toDouble() / scale).toString(),
            "charging" to (
                status == BatteryManager.BATTERY_STATUS_CHARGING ||
                    status == BatteryManager.BATTERY_STATUS_FULL
                ).toString(),
        )
    }
}