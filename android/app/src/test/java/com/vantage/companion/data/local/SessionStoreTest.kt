package com.vantage.companion.data.local

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * SessionStore behavior on the JVM (in-memory preference backends). Pins the
 * security-relevant behavior: the session token is the credential and must be
 * cleared on sign-out / 401; the fingerprint is identity, not secret.
 */
class SessionStoreTest {

    private fun store() = SessionStore(InMemorySharedPreferences(), InMemorySharedPreferences())

    @Test
    fun starts_with_no_session() {
        val store = store()
        assertNull(store.sessionToken())
        assertFalse(store.hasSession.value)
    }

    @Test
    fun save_session_makes_has_session_true() {
        val store = store()
        store.saveSession("CMP_abc", "phone")
        assertEquals("CMP_abc", store.sessionToken())
        assertTrue(store.hasSession.value)
        assertEquals("phone", store.surface())
    }

    @Test
    fun sign_out_clears_the_token_and_surface() {
        val store = store()
        store.saveSession("CMP_abc", "phone")
        store.saveCertFingerprint("3DF3 CB13")
        store.signOut()
        assertNull(store.sessionToken())
        assertFalse(store.hasSession.value)
        assertEquals("", store.surface())
    }

    @Test
    fun clear_all_wipes_everything() {
        val store = store()
        store.saveSession("CMP_abc", "phone")
        store.saveBackendURL("https://192.168.1.50:8766")
        store.saveDeviceIdentity("phone_1", "Test")
        store.saveCertFingerprint("3DF3 CB13")
        store.clearAll()
        assertNull(store.sessionToken())
        assertEquals("", store.backendUrl.value)
        assertEquals("", store.deviceId.value)
        assertNull(store.certFingerprint())
    }

    @Test
    fun fingerprint_round_trips_and_blank_is_absent() {
        val store = store()
        assertNull(store.certFingerprint())
        store.saveCertFingerprint(GOOD)
        assertEquals(GOOD, store.certFingerprint())
    }

    /**
     * R9.6: a malformed stored fingerprint must not be usable, and must not
     * survive to fail the next launch too.
     *
     * Measured 2026-11-28 on the eg34 emulator: a mistyped pairing field stored
     * a 47-character string, and every later launch died while the application
     * object was being created — the trust manager validates in its constructor
     * and `VantageApiClient` builds one from this value. `pm clear` was the only
     * recovery. Reading it as "no fingerprint" is what lets the app start and
     * show the pairing screen.
     */
    @Test
    fun a_malformed_stored_fingerprint_reads_as_absent() {
        val plain = InMemorySharedPreferences()
        val store = SessionStore(InMemorySharedPreferences(), plain)
        store.saveCertFingerprint("2EFECBCBDC886707F71750AA344DA6DAB8127.0.0.1:8766")
        assertNull(store.certFingerprint())
        // And it is cleared, not merely ignored, so the bad value is not read
        // again on every future launch.
        assertFalse(plain.contains("cert_fingerprint"))
    }

    @Test
    fun a_person_typed_fingerprint_is_normalized() {
        val store = store()
        // Lowercase, colon-separated: what a QR scanner or someone reading the
        // certificate may hand over. Still a valid pin, so it must survive.
        store.saveCertFingerprint(GOOD.replace(" ", ":").lowercase())
        assertEquals(GOOD, store.certFingerprint())
    }

    @Test
    fun device_identity_is_stable_until_saved_again() {
        val store = store()
        store.saveDeviceIdentity("phone_1", "Pixel")
        assertEquals("phone_1", store.deviceId.value)
        assertEquals("Pixel", store.deviceName())
    }

    private companion object {
        /** A real 64-hex fingerprint in the backend's display format. */
        const val GOOD = "3DF3 CB13 C0F3 7603 15C8 6D71 DA91 1286 " +
            "BA69 E648 421D 4136 348F 0DDF E9E3 E435"
    }
}
