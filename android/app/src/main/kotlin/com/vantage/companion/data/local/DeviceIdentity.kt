package com.vantage.companion.data.local

import android.content.Context
import android.os.Build
import android.provider.Settings
import java.security.MessageDigest

/**
 * The identity this phone keeps across reinstalls.
 *
 * It used to be `phone_` + a random UUID suffix, minted whenever the stored id
 * was blank -- which is every `pm clear` and every reinstall. One physical phone
 * therefore became a new device each time it was set up again, and anything the
 * Mac had queued for the previous identity could never be collected. Measured
 * 2026-11-29: one emulator produced phone_d92b954b, phone_6cbca220 and
 * phone_7bd3f751 across three pairings, with the first one's message stranded.
 *
 * The id is now derived from a value the platform keeps for the lifetime of the
 * install: `Settings.Secure.ANDROID_ID`. It survives a reinstall of this app and
 * is scoped per app-signing-key, per user, per device. What it is NOT is a
 * secret -- anyone with the value can claim it -- so it identifies a device for
 * routing purposes only and never stands in for authentication. The session
 * credential remains the thing that proves who is calling.
 *
 * Deliberately hashed rather than used raw: the raw value is a platform
 * identifier that we have no reason to transmit, and the digest is enough to
 * make the id stable and unique.
 */
object DeviceIdentity {

    /**
     * A stable id for this device, or null when the platform will not provide
     * one (in which case the caller falls back to a random id and accepts that
     * it will not survive a reinstall).
     */
    fun stableId(context: Context): String? {
        val androidId = runCatching {
            Settings.Secure.getString(context.contentResolver, Settings.Secure.ANDROID_ID)
        }.getOrNull()
        // A null, blank, or famously-broken placeholder value is not an identity.
        if (androidId.isNullOrBlank() || androidId == "9774d56d682e549c") return null
        val digest = MessageDigest.getInstance("SHA-256")
            .digest("$androidId:${context.packageName}".toByteArray())
        val hex = digest.joinToString("") { "%02x".format(it) }
        return "phone_${hex.take(8)}"
    }

    /** A human name for this device, stable enough to show in a device list. */
    fun defaultName(): String =
        listOfNotNull(Build.MANUFACTURER?.takeIf { it.isNotBlank() }, Build.MODEL)
            .joinToString(" ")
            .ifBlank { "Android" }
}