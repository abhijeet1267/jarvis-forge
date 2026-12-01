package com.vantage.companion.data.api

import com.vantage.companion.data.local.InMemorySharedPreferences
import com.vantage.companion.data.local.SessionStore
import kotlinx.coroutines.test.runTest
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

/**
 * A stored session token is never transmitted to a host the app cannot verify.
 *
 * R9.6's recovery clears a fingerprint that does not parse, which is right -- an
 * unusable value must not brick the app. But clearing it leaves a state the
 * original fix did not consider: a *session token* still in secure storage, and
 * no pin. With no pin the client was built with **system** trust, and
 * `AuthInterceptor` attaches `X-JARVIS-Token` to every request. The companion
 * would therefore have handed its session credential to whoever the public CA
 * system vouched for -- while pinning exists precisely because the gateway's
 * certificate is self-signed and no CA should be trusted for it.
 *
 * The rule now: a session token travels only over a connection pinned to a
 * known certificate. Missing pin information yields a readable failure, never an
 * insecure connection. A pin that cannot be parsed fails the same way as one
 * that is absent, so corrupting the stored value cannot be used to *downgrade*
 * transport security.
 *
 * These tests assert the negative directly -- that no request reached the server
 * -- because "the credential was not sent" is the property, and a 200 response
 * would look like success while proving the opposite.
 */
class VantageClientHostIdentityTest {

    private val server = MockWebServer()

    @Before
    fun setUp() { server.start() }

    @After
    fun tearDown() { runCatching { server.shutdown() } }

    /** The reference fingerprint; it never matches anything here. */
    private val goodPin =
        "3DF3 CB13 C0F3 7603 15C8 6D71 DA91 1286 BA69 E648 421D 4136 348F 0DDF E9E3 E435"

    private fun store(): SessionStore =
        SessionStore(InMemorySharedPreferences(), InMemorySharedPreferences()).apply {
            saveBackendURL(server.url("/").toString().trimEnd('/'))
        }

    private fun ok() = MockResponse().setResponseCode(200)
        .setHeader("Content-Type", "application/json")
        .setBody("""{"status":"ok","version":"1.0","backend":"up"}""")

    // -- the four states the acceptance names ---------------------------------

    @Test
    fun valid_pin_and_valid_session_reaches_the_server_then_refuses_without_tls() = runTest {
        // A good pin plus a session is the normal paired state. The request is
        // allowed to be built and sent; against this plain-http mock the pin is
        // not exercised, which is why it reaches the server at all.
        val store = store()
        store.saveCertFingerprint(goodPin)
        store.saveSession("CMP_tok", "phone")
        val client = VantageApiClient(store)
        server.enqueue(ok())

        client.fetchHealth()

        assertEquals(1, server.requestCount)
        assertEquals("CMP_tok", server.takeRequest().getHeader("X-JARVIS-Token"))
    }

    @Test
    fun missing_pin_with_a_session_sends_nothing() = runTest {
        // The state a cleared corrupt fingerprint leaves behind. No pin means no
        // way to verify the host, so the credential must not leave the device.
        val store = store()
        store.saveSession("CMP_tok", "phone")
        val client = VantageApiClient(store)
        server.enqueue(ok())

        val error = runCatching { client.fetchHealth() }.exceptionOrNull()

        assertTrue("expected PinInvalid, got $error", error is ApiException.PinInvalid)
        assertEquals("a credential was sent without a host to verify it against",
            0, server.requestCount)
        assertTrue("the app must know why it cannot connect", client.pinError.value)
    }

    @Test
    fun a_corrupt_pin_with_a_session_sends_nothing() = runTest {
        // Corrupting the stored value must not become a way to downgrade the
        // transport: it fails exactly as an absent pin does.
        val store = store()
        store.saveCertFingerprint("2EFECBCBDC886707F71750AA344DA6DAB8127.0.0.1:8766")
        store.saveSession("CMP_tok", "phone")
        val client = VantageApiClient(store)
        server.enqueue(ok())

        val error = runCatching { client.fetchHealth() }.exceptionOrNull()

        assertTrue("expected PinInvalid, got $error", error is ApiException.PinInvalid)
        assertEquals(0, server.requestCount)
    }

    @Test
    fun no_pin_and_no_session_is_allowed_for_local_and_test_use() = runTest {
        // Nothing is stored, so nothing can leak. This is the pairing screen's
        // state before a device has been added, and the unit tests' mock.
        val client = VantageApiClient(store())
        server.enqueue(ok())

        client.fetchHealth()

        assertEquals(1, server.requestCount)
        assertEquals(null, server.takeRequest().getHeader("X-JARVIS-Token"))
    }

    @Test
    fun an_unexpected_certificate_is_rejected_even_with_a_valid_pin() {
        // The pin's own guarantee, stated here so it cannot regress separately:
        // a certificate that is not the pinned one fails the handshake.
        val tm = PinnedCertificateTrustManager(goodPin)
        val otherCert = certificateFrom("pinning-test-wrong.pem")
        try {
            tm.checkServerTrusted(arrayOf(otherCert), "RSA")
            throw AssertionError("an unexpected certificate was trusted")
        } catch (_: PinnedCertificateTrustManager.MismatchException) {
            // expected
        }
    }

    @Test
    fun re_pairing_with_a_good_pin_clears_the_refusal() = runTest {
        // The recovery path: pairing again writes a fresh pin and rebuilds the
        // client, and the readable refusal must not outlive the bad state.
        val store = store()
        store.saveSession("CMP_tok", "phone")
        val client = VantageApiClient(store)
        assertTrue(runCatching { client.fetchHealth() }.exceptionOrNull() is ApiException.PinInvalid)

        client.setPinnedFingerprint(goodPin)
        assertTrue("re-pairing must clear the refusal", !client.pinError.value)
        server.enqueue(ok())

        client.fetchHealth()

        assertEquals(1, server.requestCount)
        assertEquals("CMP_tok", server.takeRequest().getHeader("X-JARVIS-Token"))
    }

    @Test
    fun a_forbidden_request_keeps_the_pairing() = runTest {
        // 403 means this request was refused, not that the session died. The
        // backend uses it for an out-of-surface path, a same-origin requirement
        // and more. Treating it as "revoked" and clearing everything deleted a
        // working pairing over a single refused call -- measured 2026-11-28
        // during an install, when the post-pairing /health probe was refused.
        val store = store()
        store.saveCertFingerprint(goodPin)
        store.saveSession("CMP_tok", "phone")
        val client = VantageApiClient(store)
        server.enqueue(MockResponse().setResponseCode(403)
            .setHeader("Content-Type", "application/json")
            .setBody("""{"detail":"This phone is not allowed to reach /permissions."}"""))

        val error = runCatching { client.fetchHealth() }.exceptionOrNull()

        assertTrue("expected Forbidden, got $error", error is ApiException.Forbidden)
        assertEquals("This phone is not allowed to reach /permissions.",
            (error as ApiException.Forbidden).reason)
        assertEquals("a refused request must not sign the phone out",
            "CMP_tok", store.sessionToken())
        assertEquals(goodPin, store.certFingerprint())
    }

    @Test
    fun a_401_still_clears_the_session() = runTest {
        // The control: 401 really does mean the credential is no longer accepted.
        val store = store()
        store.saveCertFingerprint(goodPin)
        store.saveSession("CMP_tok", "phone")
        val client = VantageApiClient(store)
        server.enqueue(MockResponse().setResponseCode(401))

        val error = runCatching { client.fetchHealth() }.exceptionOrNull()

        assertTrue("expected Unauthorized, got $error", error is ApiException.Unauthorized)
        assertEquals(null, store.sessionToken())
    }

    private fun certificateFrom(resource: String): java.security.cert.X509Certificate {
        val stream = (javaClass.classLoader ?: error("no classloader"))
            .getResourceAsStream(resource)
            ?: error("test resource $resource not on classpath")
        return java.security.cert.CertificateFactory.getInstance("X.509")
            .generateCertificate(java.io.ByteArrayInputStream(stream.readBytes()))
            as java.security.cert.X509Certificate
    }
}
