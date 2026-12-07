package cc.aidelink.app.data.api

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test


class BridgeEventClientTest {
    @Test
    fun `SSE device headers include normalized IP and serial`() {
        assertEquals(
            mapOf(
                "X-Device-IP" to "192.168.3.52",
                "X-Device-Serial" to "tablet-id",
            ),
            bridgeDeviceHeaders(" 192.168.3.52 ", " tablet-id "),
        )
    }

    @Test
    fun `SSE device headers omit blank identity values`() {
        val headers = bridgeDeviceHeaders(" ", null)

        assertFalse(headers.containsKey("X-Device-IP"))
        assertFalse(headers.containsKey("X-Device-Serial"))
    }

    @Test
    fun `SSE auth header carries the bearer for the connected server`() {
        assertEquals(
            mapOf("Authorization" to "Bearer token-A"),
            bridgeAuthHeaders("token-A"),
        )
    }

    @Test
    fun `SSE auth header is omitted without a usable token`() {
        assertTrue(bridgeAuthHeaders(null).isEmpty())
        assertTrue(bridgeAuthHeaders("  ").isEmpty())
    }
}
