package cc.aidelink.app.data.api

import io.ktor.client.request.get
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.net.InetAddress
import java.net.ServerSocket
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference
import kotlin.concurrent.thread

/**
 * 凭据作用域的真实往返测试。
 *
 * 起两个真实本地 HTTP 服务器（A/B），跑完整的 Ktor + OkHttp 请求，
 * 验证 Bearer 只发给令牌所属的那台服务器，401 回调带上的是"实际应答的那台"。
 */
class BridgeCredentialScopeTest {

    /** 最小可用的本地 HTTP 服务器：只回一个固定状态码，并记录 Authorization。 */
    private class FakeServer(private val status: Int) {
        private val socket = ServerSocket(0, 1, InetAddress.getByName("127.0.0.1"))
        val lastAuthorization = AtomicReference<String?>(null)
        val requestCount = AtomicInteger(0)

        init {
            thread(isDaemon = true, name = "fake-server") {
                while (!socket.isClosed) {
                    try {
                        socket.accept().use { client ->
                            val reader = client.getInputStream().bufferedReader(Charsets.UTF_8)
                            reader.readLine()
                            var header: String? = reader.readLine()
                            while (header != null && header.isNotEmpty()) {
                                if (header.startsWith("Authorization:", ignoreCase = true)) {
                                    lastAuthorization.set(header.substringAfter(":").trim())
                                }
                                header = reader.readLine()
                            }
                            requestCount.incrementAndGet()
                            val body = "{}"
                            val response = buildString {
                                append("HTTP/1.1 ").append(status).append(" ").append(reasonFor(status))
                                append(CRLF).append("Content-Type: application/json")
                                append(CRLF).append("Content-Length: ").append(body.length)
                                append(CRLF).append("Connection: close").append(CRLF).append(CRLF)
                                append(body)
                            }
                            client.getOutputStream().use { out ->
                                out.write(response.toByteArray(Charsets.UTF_8))
                                out.flush()
                            }
                        }
                    } catch (_: Exception) {
                        // 连接中断时继续服务下一个请求
                    }
                }
            }
        }

        val port: Int get() = socket.localPort
        val url: String get() = "http://127.0.0.1:" + port
        val scope: String get() = BridgeServerScope.keyOf(url)!!

        fun stop() = socket.close()

        private fun reasonFor(code: Int): String = when (code) {
            200 -> "OK"
            401 -> "Unauthorized"
            else -> "Status"
        }

        private companion object {
            const val CRLF = "\r\n"
        }
    }

    @Test
    fun `bearer only reaches the server the token belongs to`() {
        val serverA = FakeServer(200)
        val serverB = FakeServer(200)
        try {
            val api = BridgeApi(serverA.url)
            api.applyCredential(serverA.scope, "token-A")

            runBlocking {
                api.client.get(serverA.url + "/ping")
                api.client.get(serverB.url + "/ping")
            }

            assertEquals("Bearer token-A", serverA.lastAuthorization.get())
            // B 是另一台服务器：不能带上 A 的令牌。
            assertNull(serverB.lastAuthorization.get())
        } finally {
            serverA.stop()
            serverB.stop()
        }
    }

    @Test
    fun `token bound to another scope is masked even on the same api instance`() {
        val serverA = FakeServer(200)
        val serverB = FakeServer(200)
        try {
            val api = BridgeApi(serverA.url)
            // 凭据属于 B，但 baseUrl 指向 A。
            api.applyCredential(serverB.scope, "token-B")

            runBlocking { api.client.get(serverA.url + "/ping") }

            assertNull(serverA.lastAuthorization.get())
            assertNull(api.tokenFor(serverA.url))
            assertEquals("token-B", api.tokenFor(serverB.url))
        } finally {
            serverA.stop()
            serverB.stop()
        }
    }

    @Test
    fun `401 reports the scope of the server that actually answered`() {
        val ok = FakeServer(200)
        val denied = FakeServer(401)
        try {
            val api = BridgeApi(ok.url)
            var reported: String? = null
            api.onUnauthorized = { scope -> reported = scope }

            runBlocking { api.client.get(denied.url + "/api/tasks") }

            // baseUrl 是 ok，401 来自 denied：回调必须报 denied 的作用域。
            assertEquals(denied.scope, reported)
        } finally {
            ok.stop()
            denied.stop()
        }
    }

    @Test
    fun `late 401 from the previous server reports the old scope`() {
        val oldServer = FakeServer(401)
        val newServer = FakeServer(200)
        try {
            val api = BridgeApi(newServer.url)
            var reported: String? = null
            api.onUnauthorized = { scope -> reported = scope }

            // 已经切到新服务器，旧服务器的 401 才姗姗来迟。
            api.applyCredential(newServer.scope, "token-new")
            runBlocking { api.client.get(oldServer.url + "/api/tasks") }

            // 回调必须带旧作用域，调用方据此判断"别清新令牌"。
            assertEquals(oldServer.scope, reported)
            assertEquals("token-new", api.tokenFor(newServer.url))
        } finally {
            oldServer.stop()
            newServer.stop()
        }
    }

    @Test
    fun `clearing credentials removes the bearer entirely`() {
        val serverA = FakeServer(200)
        try {
            val api = BridgeApi(serverA.url)
            api.applyCredential(serverA.scope, "token-A")
            assertEquals("token-A", api.tokenFor(serverA.url))

            api.applyCredential(null, null)
            assertNull(api.tokenFor(serverA.url))

            runBlocking { api.client.get(serverA.url + "/ping") }
            assertNull(serverA.lastAuthorization.get())
        } finally {
            serverA.stop()
        }
    }
}
