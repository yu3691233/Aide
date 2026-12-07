package cc.aidelink.app.data.api

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 配对相关纯逻辑单测：服务器作用域归一化 + /api/pair 状态映射。
 */
class BridgePairingTest {

    // ── 服务器作用域 ───────────────────────────────────────────

    @Test
    fun `scope keeps scheme host and effective port`() {
        assertEquals("http://192.168.1.10:5000", BridgeServerScope.keyOf("http://192.168.1.10:5000"))
        assertEquals("http://192.168.1.10:80", BridgeServerScope.keyOf("http://192.168.1.10"))
        assertEquals("https://192.168.1.10:443", BridgeServerScope.keyOf("https://192.168.1.10"))
    }

    @Test
    fun `http and https on the same host are different servers`() {
        assertNotEquals(
            BridgeServerScope.keyOf("http://pc.local:5000"),
            BridgeServerScope.keyOf("https://pc.local:5000"),
        )
    }

    @Test
    fun `different port is a different server`() {
        assertNotEquals(
            BridgeServerScope.keyOf("http://pc.local:5000"),
            BridgeServerScope.keyOf("http://pc.local:5001"),
        )
    }

    @Test
    fun `host case trailing slash and path do not change the scope`() {
        val expected = BridgeServerScope.keyOf("http://pc.local:5000")
        assertEquals(expected, BridgeServerScope.keyOf("http://PC.local:5000"))
        assertEquals(expected, BridgeServerScope.keyOf("http://pc.local:5000/"))
        assertEquals(expected, BridgeServerScope.keyOf("http://pc.local:5000/mobile"))
        assertEquals(expected, BridgeServerScope.keyOf("  http://pc.local:5000  "))
    }

    @Test
    fun `missing scheme is treated as http`() {
        assertEquals("http://pc.local:5000", BridgeServerScope.keyOf("pc.local:5000"))
    }

    @Test
    fun `blank and broken urls have no scope`() {
        assertNull(BridgeServerScope.keyOf(""))
        assertNull(BridgeServerScope.keyOf("   "))
        assertNull(BridgeServerScope.keyOf("http://"))
    }

    @Test
    fun `only loopback is treated as an unconfigured default`() {
        assertTrue(BridgeServerScope.isLoopback("http://127.0.0.1:5000"))
        assertTrue(BridgeServerScope.isLoopback("http://localhost:5000"))
        assertTrue(BridgeServerScope.isLoopback("http://127.0.0.1:5000/"))
        assertTrue(!BridgeServerScope.isLoopback("http://192.168.1.10:5000"))
        assertTrue(!BridgeServerScope.isLoopback("https://pc.local:443"))
    }

    // ── /api/pair 状态映射 ─────────────────────────────────────

    @Test
    fun `200 means paired and carries the token`() {
        val outcome = pairOutcomeOf(status = 200, token = "tok-123", requestId = null, message = null)
        assertEquals(PairOutcome.Paired("tok-123"), outcome)
    }

    @Test
    fun `202 means pending and carries the request id`() {
        val outcome = pairOutcomeOf(status = 202, token = null, requestId = "req-1", message = null)
        assertEquals(PairOutcome.Pending("req-1"), outcome)
    }

    @Test
    fun `403 and 404 are expired and need a fresh request`() {
        val forbidden = pairOutcomeOf(status = 403, token = null, requestId = null, message = "客户端密钥不匹配")
        assertTrue(forbidden is PairOutcome.Expired)
        val missing = pairOutcomeOf(status = 404, token = null, requestId = null, message = "配对申请已失效")
        assertTrue(missing is PairOutcome.Expired)
    }

    @Test
    fun `missing token or request id is a failure not a silent success`() {
        assertTrue(pairOutcomeOf(status = 200, token = null, requestId = null, message = null) is PairOutcome.Failed)
        assertTrue(pairOutcomeOf(status = 200, token = "  ", requestId = null, message = null) is PairOutcome.Failed)
        assertTrue(pairOutcomeOf(status = 202, token = null, requestId = null, message = null) is PairOutcome.Failed)
    }

    @Test
    fun `other status codes are failures with the server message`() {
        val outcome = pairOutcomeOf(status = 429, token = null, requestId = null, message = "待批准请求过多")
        assertTrue(outcome is PairOutcome.Failed)
        assertTrue((outcome as PairOutcome.Failed).reason.contains("429"))
        assertTrue(outcome.reason.contains("待批准请求过多"))
    }
}
