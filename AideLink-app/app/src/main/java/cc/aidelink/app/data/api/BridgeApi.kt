package cc.aidelink.app.data.api



import io.ktor.client.HttpClient

import io.ktor.client.call.body

import io.ktor.client.engine.okhttp.OkHttp

import io.ktor.client.plugins.HttpTimeout

import io.ktor.client.plugins.HttpResponseValidator

import io.ktor.client.plugins.HttpSend

import io.ktor.client.plugins.plugin

import io.ktor.client.plugins.contentnegotiation.ContentNegotiation

import io.ktor.client.plugins.defaultRequest

import io.ktor.client.request.delete

import io.ktor.client.request.forms.MultiPartFormDataContent

import io.ktor.client.request.forms.formData

import io.ktor.client.request.get

import io.ktor.client.request.header

import io.ktor.client.request.parameter

import io.ktor.client.request.post

import io.ktor.client.request.setBody

import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsChannel
import io.ktor.client.statement.bodyAsText
import io.ktor.client.statement.readBytes
import io.ktor.utils.io.readUTF8Line
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.flowOn
import kotlinx.serialization.encodeToString

import io.ktor.http.ContentType

import io.ktor.http.HttpHeaders

import io.ktor.http.contentType

import io.ktor.http.isSuccess

import io.ktor.serialization.kotlinx.json.json

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.put

import cc.aidelink.app.domain.model.bridge.*

data class AdbReportInfo(
    val ok: Boolean,
    val alias: String? = null,
    val ip: String = "",
    val port: Int = 0,
)

/**
 * 服务器作用域标识。
 *
 * 配对凭据（token / request_id / client_secret）必须按"精确服务器"保存：
 * scheme、host、有效端口三者都参与比较，http 与 https 视为不同服务器，
 * 换端口、换协议、换主机都不能复用上一台电脑的凭据。
 */
object BridgeServerScope {

    private val DEFAULT_PORTS = mapOf("http" to 80, "https" to 443)

    /**
     * 归一化为 scheme://host:port（host 小写、端口补齐有效默认值、忽略路径与查询）。
     * 无法解析时返回 null，调用方应视为"没有可信的服务器作用域"。
     */
    fun keyOf(rawUrl: String): String? {
        val trimmed = rawUrl.trim()
        if (trimmed.isEmpty()) return null
        val withScheme = if (trimmed.contains("://")) trimmed else "http://$trimmed"
        val uri = try {
            java.net.URI(withScheme)
        } catch (_: Exception) {
            return null
        }
        val scheme = (uri.scheme ?: "http").lowercase()
        var host = (uri.host ?: "").lowercase()
        if (host.isEmpty()) {
            // 少数形态（例如带用户信息的 URL）host 可能为空，退回 authority 解析。
            val authority = uri.authority ?: return null
            host = authority.substringAfter("@").substringBefore(":").trim('[', ']').lowercase()
        }
        if (host.isEmpty()) return null
        val port = if (uri.port > 0) uri.port else (DEFAULT_PORTS[scheme] ?: 0)
        if (port <= 0) return null
        return "$scheme://$host:$port"
    }

    /** 是否指向本机回环（"尚未配置目标"的初始状态，允许被 NSD 发现结果接管）。 */
    fun isLoopback(rawUrl: String): Boolean {
        val host = hostOf(rawUrl) ?: return false
        return host == "127.0.0.1" || host == "localhost" || host == "::1"
    }

    private fun hostOf(rawUrl: String): String? {
        val key = keyOf(rawUrl) ?: return null
        val afterScheme = key.substringAfter("://")
        return if (afterScheme.startsWith("[")) {
            afterScheme.substringAfter('[').substringBefore(']')
        } else {
            afterScheme.substringBeforeLast(':')
        }
    }
}

/**
 * 配对结果。
 *
 * - [Paired]：服务端已批准，直接拿到 token。
 * - [Pending]：申请已登记，需要按间隔继续轮询同一个 request_id。
 * - [Expired]：申请失效或密钥不匹配，需要清理 request_id 并重新生成密钥。
 * - [Failed]：网络错误或服务端其它错误（例如待批准请求过多）。
 */
sealed class PairOutcome {
    data class Paired(val token: String) : PairOutcome()
    data class Pending(val requestId: String) : PairOutcome()
    data class Expired(val reason: String) : PairOutcome()
    data class Failed(val reason: String) : PairOutcome()
}

/** 鉴权探针结果。/ping 是公开端点，不能用它判断令牌是否有效。 */
enum class AuthProbe { AUTHENTICATED, UNAUTHORIZED, UNKNOWN }

/**
 * 把 /api/pair 的状态码与响应字段映射成配对结果（纯函数，方便单测）。
 *
 * 200 → 已批准并返回 token；
 * 202 → 申请已登记，需要带上同一个 request_id 继续轮询；
 * 403 → 客户端密钥不匹配；404 → 申请不存在或已过期；
 * 其它 → 失败。
 */
internal fun pairOutcomeOf(
    status: Int,
    token: String?,
    requestId: String?,
    message: String?,
): PairOutcome = when (status) {
    200 -> if (token.isNullOrBlank()) {
        PairOutcome.Failed("HTTP 200 但没有返回 token")
    } else {
        PairOutcome.Paired(token)
    }
    202 -> if (requestId.isNullOrBlank()) {
        PairOutcome.Failed("HTTP 202 但没有返回 request_id")
    } else {
        PairOutcome.Pending(requestId)
    }
    403 -> PairOutcome.Expired(message ?: "客户端密钥不匹配")
    404 -> PairOutcome.Expired(message ?: "配对申请已失效")
    else -> PairOutcome.Failed("HTTP $status" + (message?.let { ": $it" } ?: ""))
}

/**

 * AideLink 桥接 API - 调用本机 Flask phone_chat_bridge.py

 *

 * 端点（来自 PC 桥接服务）：
 *   GET  /ping                       → 健康检查

 *   GET  /history?limit=N            → 历史消息

 *   POST /send                       → 发送消息

 *   GET  /sessions                   → IDE 会话列表

 *   GET  /clipboard                  → 剪贴板历史

 *   POST /clipboard/append           → 追加剪贴板

 *   POST /clipboard/clear            → 清空剪贴板

 *   POST /upload                     → 上传图片（multipart）

 *   GET  /screenshot/full            → 全屏截图

 *   GET  /screenshot/crop            → 框选裁剪截图

 *   POST /evolution/submit           → 提交任务给 Aide

 *   GET  /evolution/task/<id>        → 查询任务状态

 *   POST /route                      → 路由决策查询

 *   GET  /scheduler/stats            → 调度器统计

 */

class BridgeApi(

    var baseUrl: String,

    /**
     * 当前令牌。
     *
     * 请通过 [applyCredential] 设置：令牌必须和它的服务器作用域绑定，
     * 否则 [tokenFor] 不会把它发出去。
     */
    var authToken: String? = null,
) {

    var deviceIp: String? = null

    var deviceSerial: String? = null

    /**
     * 服务端返回 401 时回调，带上"这次请求实际打到哪个服务器作用域"。
     *
     * /ping 是公开端点，ping 成功不代表鉴权通过；只有带 Bearer 的接口
     * 返回 401 才能说明当前令牌已失效。切换服务器后旧服务器的 401 可能迟到，
     * 调用方要靠这个作用域判断该不该清令牌。
     */
    var onUnauthorized: ((String?) -> Unit)? = null

    /**
     * 当前令牌所属的服务器作用域。
     *
     * null 表示令牌没有绑定作用域（不可用）：只有作用域与实际请求 URL
     * 一致时才会带上 Bearer，避免把 A 的令牌发到 B。
     */
    @Volatile
    var authScope: String? = null
        private set

    /**
     * 套用某台服务器的凭据：令牌和它的作用域一起设置。
     *
     * scope 为空或 token 为空表示清除凭据。
     */
    fun applyCredential(scope: String?, token: String?) {
        if (scope.isNullOrEmpty() || token.isNullOrBlank()) {
            authToken = null
            authScope = null
        } else {
            authToken = token
            authScope = scope
        }
    }

    /**
     * 取某个实际请求 URL 对应的令牌。
     *
     * 作用域对不上就返回 null：请求按未鉴权处理，而不是带上别的服务器的令牌。
     */
    fun tokenFor(url: String): String? {
        val scope = BridgeServerScope.keyOf(url) ?: return null
        val token = authToken
        if (token != null && authScope == scope) return token
        // 本实例没有绑定凭据，或凭据属于别的服务器
        //（例如用 URL 临时创建的实例）：
        // 按实际 URL 查该服务器保存的令牌，作用域不一致时同样不给。
        return tokenProvider?.invoke(url)
    }

    /** 上报一次未授权（独立 SSE 客户端等走不到 Ktor 校验插件的调用方使用）。 */
    fun reportUnauthorized(scope: String?) {
        onUnauthorized?.invoke(scope)
    }
    private fun normalizeWindowsPath(path: String): String = path.trim().replace('/', '\\')
    private val json = Json {
        ignoreUnknownKeys = true

        isLenient = true

        encodeDefaults = true

    }



    val client: HttpClient = HttpClient(OkHttp) {

        install(ContentNegotiation) {

            json(json)

        }

        install(HttpTimeout) {

            requestTimeoutMillis = 45_000

            connectTimeoutMillis = 5_000

            socketTimeoutMillis = 45_000

        }

        // 401 统一检测：expectSuccess = false 时自定义校验同样会执行。
        HttpResponseValidator {
            validateResponse { response ->
                if (response.status.value == 401) {
                    // 带上这次请求实际打到的服务器作用域：
                    // 切换服务器后旧服务器的 401 迟到时，调用方能识别出来。
                    val scope = BridgeServerScope.keyOf(response.call.request.url.toString())
                    onUnauthorized?.invoke(scope)
                }
            }
        }

        defaultRequest {

            contentType(ContentType.Application.Json)

            deviceIp?.let { header("X-Device-IP", it) }

            deviceSerial?.let { header("X-Device-Serial", it) }

        }

        expectSuccess = false

    }

    init {
        // 凭据按"实际请求 URL"决定，而不是 baseUrl：
        // 事件流探测备选地址、切换瞬间仍在飞的旧子 API，真正去的地址可能不是 baseUrl。
        // 只有实际地址与令牌作用域一致时才带 Bearer，否则按未鉴权处理。
        client.plugin(HttpSend).intercept { request ->
            request.headers.remove(HttpHeaders.Authorization)
            tokenFor(request.url.toString())?.let {
                request.headers.append(HttpHeaders.Authorization, "Bearer $it")
            }
            execute(request)
        }
    }



    // 子 API 实例：构造时固定了 baseUrl，切换服务器时必须整体重建，
    // 否则旧的子 API 会把当前服务器的令牌发到上一台电脑上。

    private var messageApi = BridgeMessageApi(client, baseUrl)

    private var screenshotApi = BridgeScreenshotApi(client, baseUrl)

    private var taskApi = BridgeTaskApi(client, baseUrl)

    private var settingsApi = BridgeSettingsApi(client, baseUrl)

    private var projectApi = BridgeProjectApi(client, baseUrl)

    private var uiLocatorApi = BridgeUiLocatorApi(client, baseUrl)

    private var screenApi = BridgeScreenApi(client, baseUrl)

    private var ideApi = BridgeIdeApi(client, baseUrl)

    private var mimoApi = BridgeMimoApi(client, baseUrl)

    private var ocWebApi = BridgeOcWebApi(client, baseUrl)

    private var appApi = BridgeAppApi(client, baseUrl)



    fun updateBaseUrl(newUrl: String) {
        if (newUrl == baseUrl) return
        this.baseUrl = newUrl
        refreshSubApis()
    }

    private fun refreshSubApis() {
        messageApi = BridgeMessageApi(client, baseUrl)
        screenshotApi = BridgeScreenshotApi(client, baseUrl)
        taskApi = BridgeTaskApi(client, baseUrl)
        settingsApi = BridgeSettingsApi(client, baseUrl)
        projectApi = BridgeProjectApi(client, baseUrl)
        uiLocatorApi = BridgeUiLocatorApi(client, baseUrl)
        screenApi = BridgeScreenApi(client, baseUrl)
        ideApi = BridgeIdeApi(client, baseUrl)
        mimoApi = BridgeMimoApi(client, baseUrl)
        ocWebApi = BridgeOcWebApi(client, baseUrl)
        appApi = BridgeAppApi(client, baseUrl)
    }



    // ─── 健康检查 ─────────────────────────────────────────────



    suspend fun ping(): Boolean = runCatching {

        val r = client.get("$baseUrl/ping")

        r.status.isSuccess()

    }.getOrDefault(false)



    suspend fun ping(url: String): Boolean = runCatching {

        val r = client.get("${url.trimEnd('/')}/ping")

        r.status.isSuccess()

    }.getOrDefault(false)



    // ─── 消息 ─────────────────────────────────────────────────



    suspend fun fetchHistory(limit: Int = 50): List<ChatMessage> {

        return try {

            val resp = client.get("$baseUrl/history") {

                parameter("limit", limit)

            }

            if (!resp.status.isSuccess()) return emptyList()

            runCatching {

                json.decodeFromString(

                    kotlinx.serialization.builtins.ListSerializer(ChatMessage.serializer()),

                    resp.bodyAsText()

                )

            }.getOrDefault(emptyList())

        } catch (e: Exception) {

            emptyList()

        }

    }



    suspend fun send(
        text: String,
        target: String = "auto",
        imagePath: String? = null,

        taskId: String? = null,
    ): SendResponse = try {
        val resp = client.post("$baseUrl/send") {
            setBody(SendRequest(text = text, target = target, image = imagePath, task_id = taskId))
        }
        val raw = resp.bodyAsText()
        runCatching {
            json.decodeFromString(SendResponse.serializer(), raw)
        }.getOrElse { SendResponse(ok = resp.status.isSuccess(), raw = raw) }
    } catch (e: Exception) {
        SendResponse(ok = false, raw = e.message ?: "Network error")
    }

    /**
     * 与电脑端配对。
     *
     * 服务端契约（server/pairing_auth.py）：
     *  - 200：已批准，返回 token。
     *  - 202：申请已登记，返回 request_id，需要按间隔继续轮询。
     *  - 403：客户端密钥不匹配。
     *  - 404：申请不存在或已过期。
     *
     * client_secret 由手机端本地生成并持久化（高熵随机值），
     * 绝不使用 device_id 之类的可推导值；服务端在 202 里回传的
     * client_secret 一律忽略。
     */
    suspend fun pair(
        clientSecret: String,
        requestId: String? = null,
        deviceName: String? = null,
        deviceId: String? = null,
    ): PairOutcome = try {
        val response = client.post("${baseUrl.trimEnd('/')}/api/pair") {
            contentType(ContentType.Application.Json)
            header("X-Pairing-Secret", clientSecret)
            requestId?.takeIf { it.isNotBlank() }?.let { header("X-Request-ID", it) }
            deviceName?.takeIf { it.isNotBlank() }?.let { header("X-Device-Name", it) }
            deviceId?.takeIf { it.isNotBlank() }?.let { header("X-Device-Serial", it) }
            setBody(buildJsonObject {
                put("client_secret", clientSecret)
                requestId?.takeIf { it.isNotBlank() }?.let { put("request_id", it) }
                deviceName?.takeIf { it.isNotBlank() }?.let { put("device_name", it) }
                deviceId?.takeIf { it.isNotBlank() }?.let { put("device_id", it) }
            }.toString())
        }
        val status = response.status.value
        val payload = runCatching {
            json.parseToJsonElement(response.bodyAsText()).jsonObject
        }.getOrNull()
        pairOutcomeOf(
            status = status,
            token = payload?.get("token")?.jsonPrimitive?.contentOrNull?.trim(),
            requestId = payload?.get("request_id")?.jsonPrimitive?.contentOrNull?.trim(),
            message = payload?.get("message")?.jsonPrimitive?.contentOrNull,
        )
    } catch (e: Exception) {
        PairOutcome.Failed(e.message ?: "网络错误")
    }

    /**
     * 鉴权探针。
     *
     * /ping 是公开端点，ping 成功只能证明"服务器活着"，不能证明令牌有效。
     * 这里用需要 Bearer 的 /app/version 判断：401 才是真正的"令牌失效"。
     */
    suspend fun probeAuth(): AuthProbe = try {
        val resp = client.get("${baseUrl.trimEnd('/')}/app/version")
        when (resp.status.value) {
            200, 204 -> AuthProbe.AUTHENTICATED
            401 -> AuthProbe.UNAUTHORIZED
            else -> AuthProbe.UNKNOWN
        }
    } catch (_: Exception) {
        AuthProbe.UNKNOWN
    }

    /**
     * 流式发送消息，返回 SSE 事件流。
     * 每个事件是 map：{"type": "delta"|"thinking"|"done"|"error", "content": "..."}
     * 使用 HttpURLConnection 确保真流式读取，避免 OkHttp/Ktor 缓冲整个响应。
     */
    fun sendStream(
        text: String,
        target: String = "auto",
        imagePath: String? = null,
    ): kotlinx.coroutines.flow.Flow<Map<String, Any?>> = kotlinx.coroutines.flow.flow {
        var conn: java.net.HttpURLConnection? = null
        try {
            val url = java.net.URL("$baseUrl/send/stream")
            conn = (url.openConnection() as java.net.HttpURLConnection).apply {
                requestMethod = "POST"
                connectTimeout = 10_000
                readTimeout = 120_000
                doOutput = true
                setRequestProperty("Content-Type", "application/json")
                // 按实际请求 URL 取令牌：作用域对不上就不带 Bearer。
                tokenFor(url.toString())?.let { setRequestProperty("Authorization", "Bearer $it") }
                deviceIp?.let { setRequestProperty("X-Device-IP", it) }
                deviceSerial?.let { setRequestProperty("X-Device-Serial", it) }
            }
            // 发送请求体
            val bodyJson = json.encodeToString(SendRequest.serializer(), SendRequest(text = text, target = target, image = imagePath))
            conn.outputStream.use { it.write(bodyJson.toByteArray(Charsets.UTF_8)) }

            val responseCode = conn.responseCode
            if (responseCode == 401) {
                // SSE 走原生 HttpURLConnection，不会经过 Ktor 的 401 校验插件。
                reportUnauthorized(BridgeServerScope.keyOf(url.toString()))
                emit(mapOf("type" to "error", "error" to "HTTP 401 未授权，需要重新配对"))
                return@flow
            }
            if (responseCode !in 200..299) {
                emit(mapOf("type" to "error", "error" to "HTTP $responseCode"))
                return@flow
            }

            // 逐行流式读取 SSE
            val reader = java.io.BufferedReader(java.io.InputStreamReader(conn.inputStream, Charsets.UTF_8))
            var buffer = StringBuilder()
            while (true) {
                val line = reader.readLine() ?: break
                if (line.isEmpty()) {
                    // 空行 = SSE block 分隔符
                    val block = buffer.toString().trim()
                    buffer = StringBuilder()
                    if (block.startsWith("data: ")) {
                        val jsonStr = block.removePrefix("data: ").trim()
                        if (jsonStr.isNotEmpty() && jsonStr != "[DONE]") {
                            runCatching {
                                val obj = json.parseToJsonElement(jsonStr).jsonObject
                                val map = mutableMapOf<String, Any?>()
                                obj.forEach { (k, v) ->
                                    map[k] = when {
                                        v is kotlinx.serialization.json.JsonPrimitive -> v.contentOrNull
                                        else -> null
                                    }
                                }
                                emit(map)
                            }
                        }
                    }
                } else {
                    if (buffer.isNotEmpty()) buffer.append('\n')
                    buffer.append(line)
                }
            }
            // 处理最后一个未以空行结尾的 block
            val block = buffer.toString().trim()
            if (block.startsWith("data: ")) {
                val jsonStr = block.removePrefix("data: ").trim()
                if (jsonStr.isNotEmpty() && jsonStr != "[DONE]") {
                    runCatching {
                        val obj = json.parseToJsonElement(jsonStr).jsonObject
                        val map = mutableMapOf<String, Any?>()
                        obj.forEach { (k, v) ->
                            map[k] = when {
                                v is kotlinx.serialization.json.JsonPrimitive -> v.contentOrNull
                                else -> null
                            }
                        }
                        emit(map)
                    }
                }
            }
        } catch (e: Exception) {
            emit(mapOf("type" to "error", "error" to (e.message ?: "网络错误")))
        } finally {
            conn?.disconnect()
        }
    }.flowOn(Dispatchers.IO)



    // ─── 会话 ─────────────────────────────────────────────────



    suspend fun fetchSessions(): List<IdeSession> {

        return try {

            val resp = client.get("$baseUrl/sessions")

            if (!resp.status.isSuccess()) return emptyList()

            runCatching {

                json.decodeFromString(

                    kotlinx.serialization.builtins.ListSerializer(IdeSession.serializer()),

                    resp.bodyAsText()

                )

            }.getOrDefault(emptyList())

        } catch (e: Exception) {

            emptyList()

        }

    }



    // ─── 剪贴板 ───────────────────────────────────────────────



    suspend fun fetchClipboard(): List<ClipboardItem> {

        return try {

            val resp = client.get("$baseUrl/clipboard")

            if (!resp.status.isSuccess()) return emptyList()

            runCatching {

                json.decodeFromString(

                    kotlinx.serialization.builtins.ListSerializer(ClipboardItem.serializer()),

                    resp.bodyAsText()

                )

            }.getOrDefault(emptyList())

        } catch (e: Exception) {

            emptyList()

        }

    }



    suspend fun appendClipboard(text: String): Boolean = try {

        val resp = client.post("$baseUrl/clipboard/append") {

            setBody(ClipboardAppendRequest(text = text))

        }

        resp.status.isSuccess()

    } catch (e: Exception) {

        false

    }



    suspend fun clearClipboard(): Boolean = try {

        val resp = client.post("$baseUrl/clipboard/clear")

        resp.status.isSuccess()

    } catch (e: Exception) {

        false

    }


    suspend fun togglePinClipboard(idOrText: String): Boolean = try {
        val resp = client.post("$baseUrl/clipboard/pin") {
            setBody(mapOf("id" to idOrText))
            contentType(io.ktor.http.ContentType.Application.Json)
        }
        resp.status.isSuccess()
    } catch (e: Exception) {
        false
    }

    suspend fun cleanClipboardHistory(action: String = "rule_clean", maxDays: Int = 0): Boolean = try {
        val resp = client.post("$baseUrl/clipboard/clean") {
            setBody(mapOf("action" to action, "max_days" to maxDays))
            contentType(io.ktor.http.ContentType.Application.Json)
        }
        resp.status.isSuccess()
    } catch (e: Exception) {
        false
    }


    // ─── IDE 租约管理 ─────────────────────────────────────────────



    /**

     * 释放IDE租约（解锁）

     * @param ide IDE名称（如 "opencode", "mimocode"）

     * @return 是否成功

     */

    suspend fun ideRelease(ide: String): Boolean = runCatching {

        val resp = client.post("$baseUrl/ide/$ide/release") {

            setBody("{}")

        }

        resp.status.isSuccess()

    }.getOrDefault(false)



    // ─── 上传 ─────────────────────────────────────────────────



    suspend fun uploadImage(filePath: String, filename: String, toClipboard: Boolean = false): UploadResponse = try {

        val resp = client.post("$baseUrl/upload") {

            setBody(

                MultiPartFormDataContent(

                    formData {

                        append("file", java.io.File(filePath).readBytes(), io.ktor.http.Headers.build {

                            append(HttpHeaders.ContentType, ContentType.Application.OctetStream.toString())
                            append(HttpHeaders.ContentDisposition, "filename=\"$filename\"")

                        })

                        if (toClipboard) {

                            append("to_clipboard", "true")

                        }

                    }

                )

            )

        }

        val raw = resp.bodyAsText()

        runCatching {

            json.decodeFromString(UploadResponse.serializer(), raw)

        }.getOrElse { UploadResponse(ok = resp.status.isSuccess(), raw = raw) }

    } catch (e: Exception) {

        UploadResponse(ok = false, raw = e.message ?: "Network error")

    }



    // ─── 截图 ─────────────────────────────────────────────────



    suspend fun screenshotFull(target: String? = null, monitor: String? = null, fullMonitor: Boolean = false): ByteArray? {

        return try {

            val resp: HttpResponse = client.get("$baseUrl/screenshot/full") {

                target?.let { parameter("target", it) }

                monitor?.let { parameter("monitor", it) }

                if (fullMonitor) {

                    parameter("full_monitor", "true")

                }

            }

            if (!resp.status.isSuccess()) null else resp.readBytes()

        } catch (e: Exception) {

            null

        }

    }



    suspend fun screenshotFullWithStatus(target: String? = null, monitor: String? = null, fullMonitor: Boolean = false): Pair<ByteArray?, Boolean> {

        return try {

            val resp: HttpResponse = client.get("$baseUrl/screenshot/full") {

                target?.let { parameter("target", it) }

                monitor?.let { parameter("monitor", it) }

                if (fullMonitor) {

                    parameter("full_monitor", "true")

                }

            }

            val bytes = if (!resp.status.isSuccess()) null else resp.readBytes()

            val windowFound = resp.headers["X-Window-Found"] == "true"

            Pair(bytes, windowFound)

        } catch (e: Exception) {

            Pair(null, false)

        }

    }



    suspend fun screenshotCrop(

        x: Int,

        y: Int,

        width: Int,

        height: Int,

        target: String? = null,

    ): ByteArray? {

        return try {

            val resp = client.get("$baseUrl/screenshot/crop") {

                parameter("x", x); parameter("y", y)

                parameter("w", width); parameter("h", height)

                target?.let { parameter("target", it) }

            }

            if (!resp.status.isSuccess()) null else resp.readBytes()

        } catch (e: Exception) {

            null

        }

    }



    suspend fun screenshotCropByConfig(target: String, monitor: String? = null): ByteArray? {
        return try {
            val resp = client.get("$baseUrl/screenshot/crop") {
                parameter("target", target)
                monitor?.let { parameter("monitor", it) }
            }
            if (!resp.status.isSuccess()) null else resp.readBytes()
        } catch (e: Exception) {
            null
        }
    }
    suspend fun focusTargetInput(target: String): Boolean = try {

        val resp = client.post("$baseUrl/window/focus-input") {

            contentType(ContentType.Application.Json)

            setBody(mapOf("target" to target))

        }

        resp.status.isSuccess()

    } catch (e: Exception) {

        false

    }



    suspend fun focusTargetWindow(target: String): Boolean = try {

        val resp = client.post("$baseUrl/window/focus") {

            contentType(ContentType.Application.Json)

            setBody(mapOf("target" to target))

        }

        resp.status.isSuccess()

    } catch (e: Exception) {

        false

    }



    suspend fun maximizeTargetWindow(target: String): Boolean = try {

        val resp = client.post("$baseUrl/window/maximize") {

            contentType(ContentType.Application.Json)

            setBody(mapOf("target" to target))

        }

        resp.status.isSuccess()

    } catch (e: Exception) {

        false

    }



    suspend fun fetchTargetWindowInfo(target: String): WindowInfo? {

        return try {

            val resp = client.get("$baseUrl/window/info") {

                parameter("target", target)

            }

            if (!resp.status.isSuccess()) return null

            runCatching {

                json.decodeFromString(WindowInfoResponse.serializer(), resp.bodyAsText()).window

            }.getOrNull()

        } catch (e: Exception) {

            null

        }

    }



    suspend fun fetchCropConfigs(): Map<String, CropConfig> {

        return try {

            val resp = client.get("$baseUrl/screenshot/crop") {

                parameter("action", "config")

            }

            if (!resp.status.isSuccess()) return emptyMap()

            runCatching {

                json.decodeFromString<Map<String, CropConfig>>(resp.bodyAsText())

            }.getOrDefault(emptyMap())

        } catch (e: Exception) {

            emptyMap()

        }

    }



    suspend fun fetchMonitors(): List<MonitorInfo> {

        return try {

            val resp = client.get("$baseUrl/screenshot/crop") {

                parameter("action", "monitors")

            }

            if (!resp.status.isSuccess()) return emptyList()

            runCatching {

                json.decodeFromString(MonitorsResponse.serializer(), resp.bodyAsText()).monitors

            }.getOrDefault(emptyList())

        } catch (e: Exception) {

            emptyList()

        }

    }



    suspend fun fetchActiveCropConfig(target: String, monitor: String? = null): CropConfig? {

        return try {

            val resp = client.get("$baseUrl/screenshot/crop") {

                parameter("action", "active_config")

                parameter("target", target)

                monitor?.let { parameter("monitor", it) }

            }

            if (!resp.status.isSuccess()) return null
            val body = resp.bodyAsText()
            runCatching {
                json.decodeFromString<ActiveCropConfigResponse>(body).config
            }.onFailure {
                android.util.Log.e("AideLinkCalibration", "crop config parse failed", it)
            }.getOrNull()
        } catch (e: Exception) {

            null

        }

    }



    suspend fun saveCropConfig(

        target: String,

        left: Int,

        right: Int,

        top: Int,

        bottom: Int,

        monitor: String? = null,

        dialogPosition: String? = null,

        calibWidth: Int? = null,

        calibHeight: Int? = null,
        focusInputEnabled: Boolean? = null,
        inputPoint: cc.aidelink.app.domain.model.bridge.InputPoint? = null,
    ): Boolean = try {

        val resp = client.post("$baseUrl/screenshot/crop") {

            contentType(ContentType.Application.Json)

            setBody(CropSaveRequest(target, left, right, top, bottom, monitor, dialogPosition, calibWidth, calibHeight, focusInputEnabled, inputPoint))
        }

        resp.status.isSuccess()

    } catch (e: Exception) {

        false

    }



    // ─── Aide（进化引擎）─────────────────────────────────────



    suspend fun submitAideLinkTask(

        message: String,

        taskType: String = "code",

        async: Boolean = false,

    ): AideLinkTaskResponse = try {

        val resp = client.post("$baseUrl/evolution/submit") {

            setBody(

                AideLinkSubmitRequest(

                    message = message,

                    task_type = taskType,

                    async = async,

                )

            )

        }

        val raw = resp.bodyAsText()

        runCatching {

            json.decodeFromString(AideLinkTaskResponse.serializer(), raw)

        }.getOrElse { AideLinkTaskResponse(ok = resp.status.isSuccess(), raw = raw) }

    } catch (e: Exception) {

        AideLinkTaskResponse(ok = false, raw = e.message ?: "Network error")

    }



    suspend fun queryAideLinkTask(taskId: String): String = try {

        val resp = client.get("$baseUrl/evolution/task/$taskId")

        resp.bodyAsText()

    } catch (e: Exception) {

        ""

    }



    // ─── 调度器统计 ───────────────────────────────────────────



    suspend fun schedulerStats(): String = try {

        val resp = client.get("$baseUrl/scheduler/stats")

        resp.bodyAsText()

    } catch (e: Exception) {

        ""

    }



    // ─── 获取可用模型列表 ─────────────────────────────────────

    suspend fun fetchActiveModels(): List<ActiveModel> {
        return try {
            val resp = client.get("$baseUrl/api/active-models")
            if (!resp.status.isSuccess()) return emptyList()
            runCatching {
                json.decodeFromString(ActiveModelsResponse.serializer(), resp.bodyAsText()).models
            }.getOrDefault(emptyList())
        } catch (e: Exception) {
            emptyList()
        }
    }

    // ─── Codex 额度 ────────────────────────────────────────────

    suspend fun fetchCodexQuota(force: Boolean = false): CodexQuotaResponse {
        return try {
            val resp = client.get("$baseUrl/api/codex/quota") {
                if (force) parameter("force", "1")
            }
            if (!resp.status.isSuccess()) return CodexQuotaResponse()
            runCatching {
                json.decodeFromString(CodexQuotaResponse.serializer(), resp.bodyAsText())
            }.getOrDefault(CodexQuotaResponse())
        } catch (e: Exception) {
            CodexQuotaResponse()
        }
    }



    // ─── 桌面 IDE 管理 ─────────────────────────────────────



    suspend fun fetchDesktopIdes(): List<DesktopIde> {

        return try {

            val resp = client.get("$baseUrl/api/desktop-ides")

            if (!resp.status.isSuccess()) return emptyList()

            runCatching {

                json.decodeFromString(DesktopIdesResponse.serializer(), resp.bodyAsText()).ides

            }.getOrDefault(emptyList())

        } catch (e: Exception) {

            emptyList()

        }

    }



    suspend fun scanIdes(): List<DesktopIde> {

        return try {

            val resp = client.post("$baseUrl/api/scan-ides")

            if (!resp.status.isSuccess()) return emptyList()

            runCatching {

                json.decodeFromString(DesktopIdesResponse.serializer(), resp.bodyAsText()).ides

            }.getOrDefault(emptyList())

        } catch (e: Exception) {

            emptyList()

        }

    }



    suspend fun browsePath(title: String = "选择 IDE 可执行文件", startDir: String? = null): String? {

        return try {

            val body = buildJsonObject {

                put("title", title)

                if (!startDir.isNullOrBlank()) put("start_dir", startDir)

            }

            val resp = client.post("$baseUrl/api/browse-path") {

                contentType(ContentType.Application.Json)

                setBody(body.toString())

            }

            if (!resp.status.isSuccess()) return null

            val text = resp.bodyAsText()

            val obj = runCatching { Json.parseToJsonElement(text).jsonObject }.getOrNull() ?: return null

            if (obj["ok"]?.toString()?.trim('"') == "true") {

                obj["path"]?.toString()?.trim('"')

            } else null

        } catch (e: Exception) {

            null

        }

    }



    suspend fun saveManualIde(ide: DesktopIde): Boolean = try {

        val body = buildJsonObject {

            put("key", ide.key)

            put("name", ide.name)

            put("path", ide.path)

        }

        val resp = client.post("$baseUrl/api/manual-ides") {

            contentType(ContentType.Application.Json)

            setBody(body.toString())

        }

        resp.status.isSuccess()

    } catch (e: Exception) {

        false

    }



    suspend fun removeManualIde(key: String): Boolean = try {

        val body = buildJsonObject {

            put("key", key)

        }

        val resp = client.delete("$baseUrl/api/manual-ides") {

            contentType(ContentType.Application.Json)

            setBody(body.toString())

        }

        resp.status.isSuccess()

    } catch (e: Exception) {

        false

    }



    // ─── Aide MiMoCode 启停 ──────────────────────────────────



    suspend fun fetchMimoStatus(): MimoStatusResponse? {

        return try {

            val resp = client.get("$baseUrl/xiaomengling/mimo/status")

            if (!resp.status.isSuccess()) return null

            runCatching {

                json.decodeFromString(MimoStatusResponse.serializer(), resp.bodyAsText())

            }.getOrNull()

        } catch (e: Exception) {

            null

        }

    }



    suspend fun startMimo(): Boolean = try {

        val resp = client.post("$baseUrl/xiaomengling/mimo/start")

        resp.status.isSuccess()

    } catch (e: Exception) {

        false

    }



    suspend fun stopMimo(): Boolean = try {

        val resp = client.post("$baseUrl/xiaomengling/mimo/stop")

        resp.status.isSuccess()

    } catch (e: Exception) {

        false

    }



    // ─── Aide 模型列表 ──────────────────────────────────────



    suspend fun fetchMimoModels(): MimoModelsEnvelope {

        return try {

            val resp = client.get("$baseUrl/xiaomengling/models")

            if (!resp.status.isSuccess()) return MimoModelsEnvelope()

            runCatching {

                json.decodeFromString<MimoModelsEnvelope>(resp.bodyAsText())

            }.getOrDefault(MimoModelsEnvelope())

        } catch (e: Exception) {

            MimoModelsEnvelope()

        }

    }



    suspend fun setMimoModel(modelId: String, providerId: String = ""): Boolean = try {

        val resp = client.post("$baseUrl/xiaomengling/models/set") {

            contentType(ContentType.Application.Json)

            setBody("""{"model_id":"$modelId","provider_id":"$providerId"}""")

        }

        resp.status.isSuccess()

    } catch (e: Exception) {

        false

    }



    suspend fun fetchMimoWebUrl(): MimoWebUrlResponse {

        return try {

            val resp = client.get("$baseUrl/xiaomengling/mimo/weburl")

            if (!resp.status.isSuccess()) return MimoWebUrlResponse()

            runCatching {

                json.decodeFromString<MimoWebUrlResponse>(resp.bodyAsText())

            }.getOrDefault(MimoWebUrlResponse())

        } catch (e: Exception) {

            MimoWebUrlResponse()

        }

    }



    suspend fun createNewSession(): NewSessionResponse {

        return try {

            val resp = client.post("$baseUrl/xiaomengling/session/new")

            if (!resp.status.isSuccess()) return NewSessionResponse()

            runCatching {

                json.decodeFromString<NewSessionResponse>(resp.bodyAsText())

            }.getOrDefault(NewSessionResponse())

        } catch (e: Exception) {

            NewSessionResponse()

        }

    }



    // ─── 手机设置双向同步 ─────────────────────────────────────



    suspend fun fetchSettings(): SettingsPayload? {
        return try {
            val resp = client.get("$baseUrl/settings")
            if (!resp.status.isSuccess()) return null
            runCatching {
                json.decodeFromString(SettingsEnvelope.serializer(), resp.bodyAsText()).settings
            }.getOrNull()
        } catch (e: Exception) {
            null
        }
    }

    /** 拉取桥接服务通过可选隧道暴露的公网访问地址，供 App 直连 */
    suspend fun fetchFrpPublicUrl(): String? {
        return try {
            val resp = client.get("$baseUrl/api/frp/status")
            if (!resp.status.isSuccess()) return null
            val obj = json.parseToJsonElement(resp.bodyAsText()).jsonObject
            obj["public_url"]?.jsonPrimitive?.contentOrNull?.takeIf { it.isNotBlank() }
        } catch (e: Exception) {
            null
        }
    }



    suspend fun patchSetting(key: String, value: kotlinx.serialization.json.JsonElement): Boolean = try {

        val payload = kotlinx.serialization.json.JsonObject(mapOf(key to value))

        val resp = client.post("$baseUrl/settings") {

            contentType(ContentType.Application.Json)

            setBody(payload)

        }

        resp.status.isSuccess()

    } catch (e: Exception) {

        false

    }



    suspend fun patchSetting(body: kotlinx.serialization.json.JsonObject): Boolean = try {

        val resp = client.post("$baseUrl/settings") {

            contentType(ContentType.Application.Json)

            setBody(body)

        }

        resp.status.isSuccess()

    } catch (e: Exception) {

        false

    }



    // ─── OC Web 服务管理 ─────────────────────────────────────────



    suspend fun getOcWebStatus(): OcWebStatus = try {

        val resp = client.get("$baseUrl/api/oc-web/status")

        if (!resp.status.isSuccess()) OcWebStatus()

        else runCatching { json.decodeFromString<OcWebStatus>(resp.bodyAsText()) }.getOrDefault(OcWebStatus())

    } catch (e: Exception) {

        OcWebStatus()

    }



    suspend fun startOcWeb(): OcWebActionResult = try {

        val resp = client.post("$baseUrl/api/oc-web/start")

        runCatching { json.decodeFromString<OcWebActionResult>(resp.bodyAsText()) }

            .getOrDefault(OcWebActionResult(ok = false, error = "解析失败"))

    } catch (e: Exception) {

        OcWebActionResult(ok = false, error = e.message)

    }



    suspend fun stopOcWeb(): OcWebActionResult = try {

        val resp = client.post("$baseUrl/api/oc-web/stop")

        runCatching { json.decodeFromString<OcWebActionResult>(resp.bodyAsText()) }

            .getOrDefault(OcWebActionResult(ok = false, error = "解析失败"))

    } catch (e: Exception) {

        OcWebActionResult(ok = false, error = e.message)

    }



    suspend fun getOcWebLatestReply(): OcWebLatestReply = try {

        val resp = client.get("$baseUrl/api/oc-web/latest-reply")

        if (!resp.status.isSuccess()) OcWebLatestReply()

        else runCatching { json.decodeFromString<OcWebLatestReply>(resp.bodyAsText()) }.getOrDefault(OcWebLatestReply())

    } catch (e: Exception) {

        OcWebLatestReply()

    }



    // ─── 项目管理 ───────────────────────────────────────────



    @kotlinx.serialization.Serializable

    data class AndroidApkInfo(
        val path: String = "",
        val name: String = "",
        val module: String = "",
        val variant: String = "",
        val application_id: String = "",
        val modified_at: Long = 0,
        val size: Long = 0,
    )

    @kotlinx.serialization.Serializable
    data class AndroidProjectInfo(
        val is_android: Boolean = false,
        val android_roots: List<String> = emptyList(),
        val apks: List<AndroidApkInfo> = emptyList(),
        val primary_apk: String = "",
    )

    @kotlinx.serialization.Serializable
    data class ProjectInfo(
        val path: String = "",
        val name: String = "",
        val last_used: String = "",
        val capabilities: List<String> = emptyList(),
        val preferred_surface: String = "general",
        val android: AndroidProjectInfo = AndroidProjectInfo(),
    )


    @kotlinx.serialization.Serializable

    data class ProjectsResponse(val projects: List<ProjectInfo> = emptyList(), val current_project: String = "")



    suspend fun getProjects(): ProjectsResponse = try {

        val resp = client.get("$baseUrl/api/projects")

        if (!resp.status.isSuccess()) ProjectsResponse()

        else runCatching { json.decodeFromString<ProjectsResponse>(resp.bodyAsText()) }.getOrDefault(ProjectsResponse())

    } catch (e: Exception) { ProjectsResponse() }



    suspend fun selectProject(path: String): Boolean = try {

        val resp = client.post("$baseUrl/api/projects/select") {

            contentType(ContentType.Application.Json)

            setBody(buildJsonObject { put("path", normalizeWindowsPath(path)) }.toString())
        }

        resp.status.isSuccess()

    } catch (e: Exception) { false }



    suspend fun deleteProject(idx: Int): Boolean = try {
        val resp = client.delete("$baseUrl/api/projects/$idx")
        resp.status.isSuccess() && runCatching {
            json.parseToJsonElement(resp.bodyAsText()).jsonObject["ok"]?.jsonPrimitive?.booleanOrNull == true
        }.getOrDefault(false)
    } catch (e: Exception) { false }

    suspend fun scanAndroidProject(path: String): Boolean = try {
        val resp = client.post("$baseUrl/api/projects/android/scan") {
            contentType(ContentType.Application.Json)
            setBody(buildJsonObject { put("path", path) }.toString())
        }
        resp.status.isSuccess()
    } catch (e: Exception) { false }

    suspend fun browseProjectFolder(startDir: String = ""): String? = try {
        val resp = client.post("$baseUrl/api/browse-folder") {
            contentType(ContentType.Application.Json)
            setBody(buildJsonObject { if (startDir.isNotBlank()) put("start_dir", startDir) }.toString())
        }
        if (!resp.status.isSuccess()) null
        else Json.parseToJsonElement(resp.bodyAsText()).jsonObject["path"]?.jsonPrimitive?.contentOrNull
    } catch (e: Exception) { null }

    // ─── 屏幕控制 ───────────────────────────────────────────



    suspend fun wakeScreen(): WakeResult = try {

        val resp = client.post("$baseUrl/screen/wake")

        if (!resp.status.isSuccess()) {

            WakeResult(ok = false, reason = "HTTP ${resp.status.value}")

        } else {

            runCatching {

                Json.decodeFromString<WakeResult>(resp.bodyAsText())

            }.getOrDefault(WakeResult(ok = true))

        }

    } catch (e: Exception) {

        WakeResult(ok = false, reason = e.message)

    }



    suspend fun ensureScreenUnlocked(): WakeResult = try {
        val resp = client.post("$baseUrl/screen/ensure-unlocked")
        if (!resp.status.isSuccess()) {
            WakeResult(ok = false, reason = "HTTP ${resp.status.value}")
        } else {
            runCatching {
                Json.decodeFromString<WakeResult>(resp.bodyAsText())
            }.getOrDefault(WakeResult(ok = true))
        }
    } catch (e: Exception) {
        WakeResult(ok = false, reason = e.message)
    }

    suspend fun turnOffMonitor(): WakeResult = try {
        val resp = client.post("$baseUrl/screen/off")
        if (!resp.status.isSuccess()) {
            WakeResult(ok = false, reason = "HTTP ${resp.status.value}")
        } else {
            runCatching {
                Json.decodeFromString<WakeResult>(resp.bodyAsText())
            }.getOrDefault(WakeResult(ok = true))
        }
    } catch (e: Exception) {
        WakeResult(ok = false, reason = e.message)
    }



    // ─── IDE 远程启动/停止 ─────────────────────────────────────



    suspend fun startIde(ide: String): Boolean = try {
        val resp = client.post("$baseUrl/ide/$ide/start")

        resp.status.isSuccess()

    } catch (e: Exception) {

        false

    }



    suspend fun stopIde(ide: String): Boolean = try {
        val resp = client.post("$baseUrl/ide/$ide/stop")
        resp.status.isSuccess()
    } catch (e: Exception) {

        false
    }

    suspend fun openIdeProject(ide: String, path: String): Boolean = try {
        val resp = client.post("$baseUrl/ide/$ide/open-project") {
            contentType(ContentType.Application.Json)
            setBody(buildJsonObject { put("path", normalizeWindowsPath(path)) }.toString())
        }
        resp.status.isSuccess()
    } catch (e: Exception) {
        false
    }

    suspend fun updateIdeProfile(ide: String): Boolean = try {
        val resp = client.post("$baseUrl/api/ide-profiles/$ide/update") {
            contentType(ContentType.Application.Json)
            setBody("{}")
        }
        resp.status.isSuccess()
    } catch (e: Exception) {
        false
    }

    suspend fun getIdeHistory(ide: String): List<IdeHistorySession> = try {
        val resp = client.get("$baseUrl/ide/$ide/sessions")
        if (!resp.status.isSuccess()) emptyList()
        else json.decodeFromString<IdeHistoryResponse>(resp.bodyAsText()).sessions
    } catch (e: Exception) {
        emptyList()
    }

    suspend fun openIdeHistory(ide: String, threadId: String): Boolean = try {
        val resp = client.post("$baseUrl/ide/$ide/sessions/$threadId/open")
        resp.status.isSuccess()
    } catch (e: Exception) {
        false
    }

    suspend fun getDesktopIdes(): List<DesktopIde> = try {
        val resp = client.get("$baseUrl/api/desktop-ides")

        if (!resp.status.isSuccess()) emptyList()

        else runCatching {

            val body = resp.bodyAsText()

            json.decodeFromString<DesktopIdesResponse>(body).ides
        }.getOrNull() ?: emptyList()

    } catch (e: Exception) {

        emptyList()

    }



    suspend fun getIdeProcesses(): List<DesktopIde> = try {

        val resp = client.get("$baseUrl/ide/processes")

        if (!resp.status.isSuccess()) emptyList()

        else runCatching {

            val body = resp.bodyAsText()

            json.decodeFromString<IdeProcessesResponse>(body).ides
        }.getOrNull() ?: emptyList()

    } catch (e: Exception) {

        emptyList()

    }



    suspend fun getScreenStatus(): ScreenStatus = try {

        val resp = client.get("$baseUrl/screen/status")

        if (!resp.status.isSuccess()) ScreenStatus()

        else runCatching {

            Json.decodeFromString<ScreenStatus>(resp.bodyAsText())

        }.getOrDefault(ScreenStatus())

    } catch (e: Exception) {

        ScreenStatus()

    }



    suspend fun setScreenSettings(autoSkipLock: Boolean): Boolean = try {

        val resp = client.post("$baseUrl/screen/settings") {

            contentType(ContentType.Application.Json)

            setBody("""{"auto_skip_lock": $autoSkipLock}""")

        }

        resp.status.isSuccess()

    } catch (e: Exception) {

        false

    }



    // ─── 项目地图 ─────────────────────────────────────────────



    suspend fun fetchProjectMap(onlyVisible: Boolean = false): ProjectMapResponse {

        return try {

            val resp = client.get("$baseUrl/project-map") {

                parameter("only_visible", onlyVisible)

            }

            if (!resp.status.isSuccess()) return ProjectMapResponse()

            runCatching {

                json.decodeFromString<ProjectMapResponse>(resp.bodyAsText())

            }.getOrDefault(ProjectMapResponse())

        } catch (e: Exception) {

            ProjectMapResponse()

        }

    }



    suspend fun scanProjectMap(onlyVisible: Boolean = false): ProjectMapResponse {

        return try {

            val resp = client.post("$baseUrl/project-map/scan") {

                parameter("only_visible", onlyVisible)

            }

            if (!resp.status.isSuccess()) return ProjectMapResponse()

            runCatching {

                json.decodeFromString<ProjectMapResponse>(resp.bodyAsText())

            }.getOrDefault(ProjectMapResponse())

        } catch (e: Exception) {

            ProjectMapResponse()

        }

    }



    suspend fun injectClipboard(target: String): Boolean = try {
        val resp = client.post("$baseUrl/inject-clipboard") {
            setBody(buildJsonObject { put("target", target) })
        }
        resp.status.isSuccess() && runCatching {
            json.parseToJsonElement(resp.bodyAsText()).jsonObject["ok"]?.jsonPrimitive?.booleanOrNull == true
        }.getOrDefault(false)
    } catch (e: Exception) {
        false

    }



    suspend fun captureUiLocator(deviceIp: String? = null): UiLocatorCaptureResponse {
        return try {
            val resp = client.post("$baseUrl/ui-locator/capture") {
                contentType(ContentType.Application.Json)
                setBody(if (deviceIp.isNullOrBlank()) "{}" else "{\"ip\":\"$deviceIp\"}")
            }
            val raw = resp.bodyAsText()

            runCatching {

                json.decodeFromString<UiLocatorCaptureResponse>(raw)

            }.getOrDefault(UiLocatorCaptureResponse(error = "HTTP ${resp.status.value}: $raw"))

        } catch (e: Exception) {

            UiLocatorCaptureResponse(error = e.message ?: "Network error")

        }

    }



    suspend fun locateUiElement(x: Int, y: Int, width: Int, height: Int): UiLocatorLocateResponse {

        return try {

            val resp = client.post("$baseUrl/ui-locator/locate") {

                setBody(UiLocatorLocateRequest(x, y, width, height))

            }

            if (!resp.status.isSuccess()) return UiLocatorLocateResponse(error = "HTTP ${resp.status.value}")

            runCatching {

                json.decodeFromString<UiLocatorLocateResponse>(resp.bodyAsText())

            }.getOrDefault(UiLocatorLocateResponse(error = "Decode failed"))

        } catch (e: Exception) {

            UiLocatorLocateResponse(error = e.message ?: "Network error")

        }

    }



    suspend fun lockProjectFeature(

        nodeId: String,

        nodeName: String,

        file: String,

        symbol: String,

        version: String,

        description: String,

    ): ProjectLockResponse {

        return try {

            val resp = client.post("$baseUrl/project-map/lock") {

                setBody(ProjectLockRequest(nodeId, nodeName, file, symbol, version, description))

            }

            if (!resp.status.isSuccess()) return ProjectLockResponse(error = "HTTP ${resp.status.value}")

            runCatching {

                json.decodeFromString<ProjectLockResponse>(resp.bodyAsText())

            }.getOrDefault(ProjectLockResponse(error = "Decode failed"))

        } catch (e: Exception) {

            ProjectLockResponse(error = e.message ?: "Network error")

        }

    }



    suspend fun patchSetting(key: String, value: Any): Boolean = when (value) {

        is Boolean -> patchSetting(key, kotlinx.serialization.json.JsonPrimitive(value))

        is Int -> patchSetting(key, kotlinx.serialization.json.JsonPrimitive(value))

        is Long -> patchSetting(key, kotlinx.serialization.json.JsonPrimitive(value))

        is String -> patchSetting(key, kotlinx.serialization.json.JsonPrimitive(value))

        else -> false

    }



    suspend fun reportAdbStatusDetails(ip: String, port: Int, enabled: Boolean): AdbReportInfo = try {
        val body = buildJsonObject {
            put("ip", ip)
            put("port", port)
            put("enabled", enabled)
            deviceSerial?.let { put("device_id", it) }
            put("model", android.os.Build.MODEL.orEmpty())
            put("brand", android.os.Build.BRAND.orEmpty())
        }
        val resp = client.post("$baseUrl/api/adb/report") {
            contentType(ContentType.Application.Json)
            setBody(body.toString())
        }
        val raw = resp.bodyAsText()
        val payload = runCatching { json.parseToJsonElement(raw).jsonObject }.getOrNull()
        AdbReportInfo(
            ok = resp.status.isSuccess() && payload?.get("ok")?.jsonPrimitive?.booleanOrNull != false,
            alias = payload?.get("alias")?.jsonPrimitive?.contentOrNull,
            ip = payload?.get("ip")?.jsonPrimitive?.contentOrNull ?: ip,
            port = payload?.get("port")?.jsonPrimitive?.contentOrNull?.toIntOrNull() ?: port,
        )
    } catch (e: Exception) {
        AdbReportInfo(ok = false, ip = ip, port = port)
    }

    suspend fun reportAdbStatus(ip: String, port: Int, enabled: Boolean): Boolean =
        reportAdbStatusDetails(ip, port, enabled).ok


    // ─── App 更新 ─────────────────────────────────────────────



    suspend fun fetchAppVersion(): AppVersionResponse {

        return try {

            val resp = client.get("$baseUrl/app/version")

            if (!resp.status.isSuccess()) {

                return AppVersionResponse(ok = false, error = "HTTP ${resp.status.value}")

            }

            runCatching {

                json.decodeFromString<AppVersionResponse>(resp.bodyAsText())

            }.getOrDefault(AppVersionResponse(ok = false, error = "JSON 解析失败"))

        } catch (e: Exception) {

            AppVersionResponse(ok = false, error = e.message ?: "网络错误")

        }

    }

    suspend fun capturePhoneScreenshot(): ByteArray? {
        return uiLocatorApi.captureScreenshot(deviceIp)
    }

    suspend fun ensureAdb(ip: String, port: Int): Boolean = try {
        val resp = client.post("$baseUrl/api/adb/ensure") {
            setBody("{\"ip\":\"$ip\",\"port\":$port,\"auto_enable\":false}")
            contentType(ContentType.Application.Json)
        }
        resp.status.isSuccess()
    } catch (_: Exception) {
        false
    }

    suspend fun grantOverlayPermission(ip: String, port: Int): Boolean = try {
        val resp = client.post("$baseUrl/api/adb/grant-overlay") {
            setBody("{\"ip\":\"$ip\",\"port\":$port}")
            contentType(ContentType.Application.Json)
        }
        resp.status.isSuccess()
    } catch (_: Exception) {
        false
    }

    suspend fun forceStopIde(ide: String): Boolean = try {
        val resp = client.post("$baseUrl/api/stop-ide") {
            contentType(ContentType.Application.Json)
            setBody(buildJsonObject { put("key", ide) }.toString())
        }
        resp.status.isSuccess()
    } catch (e: Exception) { false }

    suspend fun installMcp(ide: String): Boolean = ideApi.installMcp(ide)
    suspend fun autoBindIdeWindow(ide: String): Boolean = ideApi.autoBindWindow(ide)

    suspend fun moveAndMaximizeForCalibration(ide: String, monitor: String): Boolean = try {
        // 使用 BridgeApi 当前连接地址，避免子 API 在切换电脑后仍持有初始化时的旧 baseUrl。
        val resp = client.post("${baseUrl.trimEnd('/')}/api/calibrate-maximize") {
            setBody(kotlinx.serialization.json.buildJsonObject {
                put("key", ide)
                put("monitor_name", monitor)
                put("prepare_only", true)
            })
            contentType(ContentType.Application.Json)
        }
        val responseText = resp.bodyAsText()
        if (!resp.status.isSuccess()) {
            false
        } else {
            val body = json.parseToJsonElement(responseText).jsonObject
            body["success"]?.jsonPrimitive?.booleanOrNull == true
        }
    } catch (e: Exception) {
        android.util.Log.e("AideLinkCalibration", "move request failed", e)
        false
    }

    suspend fun autoSuggestCalibration(
        ide: String,
        mode: String = "both",
    ): AutoCalibrateSuggestionResponse? = try {
        val resp = client.post("${baseUrl.trimEnd('/')}/api/calibrate/auto-suggest") {
            setBody(kotlinx.serialization.json.buildJsonObject {
                put("key", ide)
                put("mode", mode)
            })
            contentType(ContentType.Application.Json)
        }
        val responseText = resp.bodyAsText()
        if (!resp.status.isSuccess()) {
            null
        } else {
            json.decodeFromString<AutoCalibrateSuggestionResponse>(responseText)
        }
    } catch (e: Exception) {
        android.util.Log.e("AideLinkCalibration", "autoSuggestCalibration failed", e)
        null
    }

    suspend fun adbSelfInstall(port: Int = 0): AdbInstallResponse {
        return try {
            val body = buildJsonObject {
                deviceIp?.let { put("ip", it) }
                if (port > 0) put("port", port)
            }
            val resp = client.post("$baseUrl/api/adb/self-install") {
                contentType(io.ktor.http.ContentType.Application.Json)
                setBody(body.toString())
            }
            if (!resp.status.isSuccess()) {
                return AdbInstallResponse(ok = false, error = "HTTP ${resp.status.value}")
            }
            runCatching {
                json.decodeFromString<AdbInstallResponse>(resp.bodyAsText())
            }.getOrDefault(AdbInstallResponse(ok = false, error = "JSON 解析失败"))
        } catch (e: Exception) {
            AdbInstallResponse(ok = false, error = e.message ?: "网络错误")
        }
    }

    suspend fun adbProjectInstall(projectPath: String, apkPath: String, port: Int = 0): AdbInstallResponse {
        return try {
            val body = buildJsonObject {
                deviceIp?.let { put("ip", it) }
                if (port > 0) put("port", port)
                put("project_path", projectPath)
                if (apkPath.isNotBlank()) put("apk_path", apkPath)
            }
            val resp = client.post("$baseUrl/api/adb/project-install") {
                contentType(io.ktor.http.ContentType.Application.Json)
                setBody(body.toString())
            }
            runCatching {
                json.decodeFromString<AdbInstallResponse>(resp.bodyAsText())
            }.getOrDefault(AdbInstallResponse(ok = false, error = "响应解析失败"))
        } catch (e: Exception) {
            AdbInstallResponse(ok = false, error = e.message ?: "网络错误")
        }
    }

    suspend fun restartServer(): Boolean {
        return try {
            val resp = client.post("$baseUrl/api/manager/restart")
            resp.status.isSuccess()
        } catch (_: Exception) {
            false
        }
    }

    // ─── 任务管理 ─────────────────────────────────────────────



    suspend fun fetchTasks(targetIde: String? = null, status: String? = null, limit: Int? = null, project: String? = null): List<AideTask> {

        return try {

            val resp = client.get("$baseUrl/api/tasks") {

                targetIde?.let { parameter("target_ide", it) }

                status?.let { parameter("status", it) }

                limit?.let { parameter("limit", it) }
                project?.let { parameter("project", it) }

            }

            if (!resp.status.isSuccess()) return emptyList()

            val text = resp.bodyAsText()

            runCatching {

                val obj = json.parseToJsonElement(text) as? kotlinx.serialization.json.JsonObject

                val tasks = obj?.get("tasks") as? kotlinx.serialization.json.JsonArray

                tasks?.map { json.decodeFromString<AideTask>(it.toString()) } ?: emptyList()

            }.getOrDefault(emptyList())

        } catch (e: Exception) {

            emptyList()

        }

    }



    suspend fun createTask(
        text: String,
        title: String? = null,
        targetIde: String? = null,
        autoDispatch: Boolean = false,
        surface: String? = null,
    ): Boolean {
        return try {

            val body = buildJsonObject {
                put("text", text)
                title?.let { put("title", it) }
                targetIde?.let { put("target_ide", it) }
                put("auto_dispatch", autoDispatch)
                surface?.takeIf { it.isNotBlank() }?.let { put("surface", it) }
                put("app_version", cc.aidelink.app.BuildConfig.VERSION_NAME)
            }
            val resp = client.post("$baseUrl/api/tasks/create") {

                contentType(ContentType.Application.Json)

                setBody(body.toString())

            }

            resp.status.isSuccess()

        } catch (e: Exception) {

            false

        }

    }



    suspend fun editTask(taskId: String, message: String): Boolean {

        return try {

            val body = buildJsonObject {
                put("task_id", taskId)
                put("message", message)
            }
            val resp = client.post("$baseUrl/api/tasks/edit") {

                contentType(ContentType.Application.Json)

                setBody(body.toString())

            }

            if (!resp.status.isSuccess()) return false
            val payload = runCatching { json.parseToJsonElement(resp.bodyAsText()).jsonObject }.getOrNull()
            payload?.get("ok")?.jsonPrimitive?.contentOrNull?.toBooleanStrictOrNull()
                ?: payload?.get("success")?.jsonPrimitive?.contentOrNull?.toBooleanStrictOrNull()
                ?: true

        } catch (e: Exception) {

            false

        }

    }



    suspend fun sendTaskFeedback(taskId: String, feedback: String): Boolean {

        return try {

            val body = buildJsonObject {
                put("task_id", taskId)
                put("feedback", feedback)
            }
            val resp = client.post("$baseUrl/api/tasks/feedback") {

                contentType(ContentType.Application.Json)

                setBody(body.toString())

            }

            resp.status.isSuccess()

        } catch (e: Exception) {

            false

        }

    }



    suspend fun enableUsbTcpip(): Boolean {
        return try {

            val resp = client.post("$baseUrl/api/adb/usb_tcpip") {

                contentType(ContentType.Application.Json)

                setBody("{}")

            }

            resp.status.isSuccess()

        } catch (e: Exception) {

            false

        }

    }



    suspend fun reportWirelessResult(
        ip: String,
        port: Int,
        ok: Boolean,
        error: String? = null,
        method: String? = null,
        requestId: String? = null,
        targetIp: String? = null,
    ): Boolean {
        return try {
            val body = buildJsonObject {
                put("ip", ip)
                put("port", port)
                put("ok", ok)
                put("error", error ?: "")
                if (method != null) put("method", method)
                if (!requestId.isNullOrBlank()) put("request_id", requestId)
                if (!targetIp.isNullOrBlank()) put("target_ip", targetIp)
            }
            val resp = client.post("$baseUrl/api/adb/wireless-result") {
                contentType(ContentType.Application.Json)
                setBody(body)
            }
            resp.status.isSuccess()
        } catch (e: Exception) {
            android.util.Log.e("BridgeApi", "reportWirelessResult failed: ${e.javaClass.simpleName}: ${e.message}", e)
            false
        }
    }



    suspend fun completeTask(taskId: String): Boolean {

        return try {

            val resp = client.post("$baseUrl/api/tasks/$taskId/complete") {

                contentType(ContentType.Application.Json)

                setBody("{}")

            }

            resp.status.isSuccess()

        } catch (e: Exception) {

            false

        }

    }



    suspend fun confirmTask(taskId: String): Boolean {

        return try {

            val resp = client.post("$baseUrl/api/tasks/$taskId/confirm") {

                contentType(ContentType.Application.Json)

                setBody("{}")

            }

            resp.status.isSuccess()

        } catch (e: Exception) {

            false

        }

    }



    suspend fun failTask(taskId: String, error: String = "手动标记失败"): Boolean {

        return try {

            val body = buildJsonObject {

                put("error", error)

            }

            val resp = client.post("$baseUrl/api/tasks/$taskId/fail") {

                contentType(ContentType.Application.Json)

                setBody(body.toString())

            }

            resp.status.isSuccess()

        } catch (e: Exception) {

            false

        }

    }



    suspend fun deleteTask(taskId: String): Boolean {

        return try {

            val resp = client.delete("$baseUrl/api/tasks/$taskId")

            resp.status.isSuccess()

        } catch (e: Exception) {

            false

        }

    }



    suspend fun assignTask(taskId: String, targetIde: String): Boolean {

        return try {

            val body = buildJsonObject {

                put("target_ide", targetIde)

                put("auto_dispatch", true)

            }

            val resp = client.post("$baseUrl/api/tasks/$taskId/assign") {

                contentType(ContentType.Application.Json)

                setBody(body.toString())

            }

            resp.status.isSuccess()

        } catch (e: Exception) {

            false

        }

    }



    suspend fun dispatchTasks(taskIds: List<String>, targetIde: String): Boolean {

        return try {

            val jsonBody = buildString {

                append("{")

                append("\"target_ide\":\"$targetIde\",")

                append("\"task_ids\":[")

                append(taskIds.joinToString(",") { "\"$it\"" })

                append("]")

                append("}")

            }

            val resp = client.post("$baseUrl/api/tasks/dispatch") {

                contentType(ContentType.Application.Json)

                setBody(jsonBody)

            }

            resp.status.isSuccess()

        } catch (e: Exception) {

            false

        }

    }



    suspend fun predictPrompts(
        file: String,

        name: String,

        desc: String,

        category: String,

        userReq: String,

        lineStart: String? = null,

        lineEnd: String? = null,

    ): PromptPredictResponse {

        return try {

            val body = buildJsonObject {

                put("file", file)

                put("name", name)

                put("desc", desc)

                put("category", category)

                put("user_req", userReq)

                lineStart?.let { put("line_start", it) }

                lineEnd?.let { put("line_end", it) }

            }

            val resp = client.post("$baseUrl/api/prompt/predict") {

                contentType(ContentType.Application.Json)

                setBody(body.toString())

            }

            if (!resp.status.isSuccess()) {

                PromptPredictResponse(success = false, message = "HTTP ${resp.status.value}")

            } else {

                json.decodeFromString<PromptPredictResponse>(resp.bodyAsText())

            }

        } catch (e: Exception) {

            PromptPredictResponse(success = false, message = e.message)

        }

    }

    suspend fun composePrompt(
        platform: String,
        componentName: String,
        userText: String,
        taskType: String = "auto",
        location: String = "",
        image: String? = null,
    ): PromptComposeResponse {
        return try {
            val body = buildJsonObject {
                put("task_type", taskType)
                put("user_text", userText)
                put("component", buildJsonObject {
                    put("platform", platform)
                    put("name", componentName)
                    put("location", location)
                })
                image?.let { put("image", it) }
            }
            val resp = client.post("$baseUrl/api/prompt/compose") {
                contentType(ContentType.Application.Json)
                setBody(body.toString())
            }
            if (!resp.status.isSuccess()) {
                PromptComposeResponse(message = "HTTP ${resp.status.value}")
            } else {
                json.decodeFromString<PromptComposeResponse>(resp.bodyAsText())
            }
        } catch (e: Exception) {
            PromptComposeResponse(message = e.message)
        }
    }

    companion object {
        /**
         * 按服务器地址查已保存的令牌。
         *
         * 有些界面会用 URL 临时 new 一个 BridgeApi（没有自己的令牌状态），
         * 由连接服务注入这个查询函数，让它们也能带上该服务器正确的 Bearer，
         * 同时保证不会拿到别的服务器的令牌。
         */
        @Volatile
        var tokenProvider: ((String) -> String?)? = null
    }
}




