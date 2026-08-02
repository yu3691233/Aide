package cc.aidelink.app.data.api

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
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
}
