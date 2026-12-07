package cc.aidelink.app.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.os.Binder
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.net.wifi.WifiManager
import android.util.Log
import androidx.core.app.NotificationCompat
import cc.aidelink.app.MainActivity
import cc.aidelink.app.R
import cc.aidelink.app.data.api.BridgeApi
import cc.aidelink.app.data.api.BridgeEventClient
import cc.aidelink.app.data.api.AuthProbe
import cc.aidelink.app.data.api.BridgeServerScope
import cc.aidelink.app.data.api.PairOutcome
import cc.aidelink.app.data.repository.BridgeServerRepository
import cc.aidelink.app.data.repository.ConnectionState
import cc.aidelink.app.data.repository.ConnectionStatus
import cc.aidelink.app.data.repository.IdeConnectionManager
import cc.aidelink.app.data.repository.ServerConfigRepository
import cc.aidelink.app.data.repository.SettingsRepository
import dagger.hilt.android.AndroidEntryPoint
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import javax.inject.Inject

/**
 * AideLink 前台保活服务
 *
 * 职责：
 *  - 启动前台通知（必须，否则 Android 8+ 杀进程）
 *  - 持有 WakeLock 防止 Doze 模式杀连接
 *  - 接收 Wake-on-LAN 请求并发送魔术包
 *  - （后续：扩展为定期 ping + 新消息通知）
 */
@AndroidEntryPoint
class ConnectionService : Service() {

    @Inject lateinit var settings: SettingsRepository
    @Inject lateinit var bridgeApi: BridgeApi
    @Inject lateinit var ideServerRepo: ServerConfigRepository
    @Inject lateinit var ideConnectionMgr: IdeConnectionManager
    @Inject lateinit var bridgeEventClient: BridgeEventClient
    @Inject lateinit var taskNotificationHandler: TaskNotificationHandler
    @Inject lateinit var bridgeServerRepo: BridgeServerRepository

    private val binder = LocalBinder()
    private var wakeLock: PowerManager.WakeLock? = null
    private var wifiLock: WifiManager.WifiLock? = null
    private val scope = CoroutineScope(Dispatchers.Main + SupervisorJob())
    private var monitorJob: Job? = null
    private var ideHealthJob: Job? = null
    private var adbPortJob: Job? = null
    private var pairingJob: Job? = null

    /** 配对凭据：按服务器作用域（scheme://host:port）分开存放，互不串用。 */
    private val pairingPrefs by lazy {
        getSharedPreferences(PREFS_PAIRING, Context.MODE_PRIVATE)
    }

    /** 上次上报给 server 的 ADB 端口，用于检测变化 */
    private var lastReportedAdbPort: Int = -1

    /** 桥接服务器是否在线 */
    private var bridgeOnline: Boolean = false

    /** 上一次连接的服务器 URL，用于检测变化 */
    private var lastServerUrl: String? = null

    private var nsdManager: NsdManager? = null
    private var discoveryListener: NsdManager.DiscoveryListener? = null
    private var connectivityManager: ConnectivityManager? = null
    private var networkCallback: ConnectivityManager.NetworkCallback? = null

    inner class LocalBinder : Binder() {
        fun getService(): ConnectionService = this@ConnectionService
    }

    override fun onBind(intent: Intent?): IBinder = binder

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
        taskNotificationHandler.createChannels()
        lastServerUrl = settings.getServerUrl()
        // 立即应用已保存的 URL（覆盖 DI 的硬编码默认值），使 FRP/自定义 URL 立即生效
        bridgeApi.updateBaseUrl(lastServerUrl!!)
        // SSE 是长连接，必须在启动前同步设置设备身份；否则首次连接可能永久缺少
        // X-Device-IP，经过 FRP/反向代理时服务端只能看到代理地址，无法续期真实设备心跳。
        try {
            val ip = WirelessAdbManager.currentDeviceIp(applicationContext)
            if (ip.isNotBlank()) {
                bridgeApi.deviceIp = ip
                Log.d(TAG, "Device WiFi IP: $ip")
            }
            val serial = android.provider.Settings.Secure.getString(
                contentResolver,
                android.provider.Settings.Secure.ANDROID_ID,
            )
            if (!serial.isNullOrBlank()) {
                bridgeApi.deviceSerial = serial
                Log.d(TAG, "Device serial: $serial")
            }
        } catch (e: Exception) {
            Log.w(TAG, "Device identity initialization failed: ${e.message}")
        }
        // 带 Bearer 的接口返回 401 → 清掉该服务器的令牌并重新配对。
        bridgeApi.onUnauthorized = { unauthorizedScope -> handleUnauthorized(unauthorizedScope) }
        // 临时用 URL 构造的 BridgeApi（IDE 聊天等）也按服务器作用域取令牌。
        BridgeApi.tokenProvider = { url ->
            BridgeServerScope.keyOf(url)?.let { readToken(it) }
        }
        // 凭据按服务器作用域套用：换服务器不会复用上一台电脑的令牌。
        applyServerCredentials(lastServerUrl!!)
        // 同步当前 URL 到桥接服务器列表，确保设置在重启后仍显示
        scope.launch {
            try {
                val servers = bridgeServerRepo.getAllServers()
                if (lastServerUrl!!.isNotBlank() && servers.none { it.url.trimEnd('/') == lastServerUrl!!.trimEnd('/') }) {
                    bridgeServerRepo.addServer(
                        name = "默认服务器",
                        url = lastServerUrl!!,
                        type = cc.aidelink.app.domain.model.BridgeServerType.CUSTOM
                    )
                }
            } catch (_: Exception) {}
        }
        startForeground(NOTIFICATION_ID, buildNotification(getString(R.string.notification_connecting, lastServerUrl!!)))
        acquireWakeLock()
        acquireWifiLock()
        registerNetworkCallback()
        startHealthMonitor()
        startIdeHealthMonitor()
        startAdbPortMonitor()
        autoConnectIdeServers()
        startNsdDiscovery()
        startBridgeEventStream()
        Log.d(TAG, "ConnectionService created")
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        Log.d(TAG, "ConnectionService onStartCommand")
        // 处理 Wake-on-LAN intent
        if (intent?.action == ACTION_WAKE_ON_LAN) {
            val macAddress = intent.getStringExtra(EXTRA_MAC_ADDRESS)
            if (!macAddress.isNullOrBlank()) {
                sendWakeOnLan(macAddress)
            } else {
                Log.w(TAG, "WoL intent received but mac_address is empty")
            }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        unregisterNetworkCallback()
        stopNsdDiscovery()
        stopBridgeEventStream()
        monitorJob?.cancel()
        ideHealthJob?.cancel()
        adbPortJob?.cancel()
        pairingJob?.cancel()
        scope.cancel()
        if (wakeLock?.isHeld == true) wakeLock?.release()
        if (wifiLock?.isHeld == true) wifiLock?.release()
        Log.d(TAG, "ConnectionService destroyed")
        super.onDestroy()
    }

    // ── Bridge Event Stream (SSE) ───────────────────────────

    /**
     * 启动桥接服务器 SSE 事件流，监听 IDE 任务完成通知
     */
    private fun startBridgeEventStream() {
        val url = settings.getServerUrl()
        Log.d(TAG, "Starting bridge event stream: $url")
        bridgeEventClient.start(url)
        taskNotificationHandler.startListening()
    }

    private fun stopBridgeEventStream() {
        bridgeEventClient.stop()
        taskNotificationHandler.stopListening()
    }

    /** 令牌变化后重连事件流，让 SSE 带上新的 Bearer。 */
    private fun restartBridgeEventStream() {
        scope.launch(Dispatchers.Main) {
            stopBridgeEventStream()
            startBridgeEventStream()
        }
    }

    // ── Wake-on-LAN ─────────────────────────────────────────

    fun sendWakeOnLan(macAddress: String) {
        scope.launch(Dispatchers.IO) {
            try {
                val macBytes = macAddress.replace(":", "").replace("-", "")
                    .chunked(2).map { it.toInt(16).toByte() }.toByteArray()
                if (macBytes.size != 6) {
                    Log.e(TAG, "Invalid MAC: $macAddress")
                    return@launch
                }

                val magic = ByteArray(6) { 0xFF.toByte() } + ByteArray(16 * 6) { i ->
                    macBytes[i % 6]
                }

                val broadcast = InetAddress.getByName("255.255.255.255")
                val packet = DatagramPacket(magic, magic.size, broadcast, 9)
                val socket = DatagramSocket()
                socket.broadcast = true
                socket.send(packet)
                socket.close()

                Log.d(TAG, "WoL packet sent to $macAddress")
                updateNotification(getString(R.string.notification_wake_sent))
            } catch (e: Exception) {
                Log.e(TAG, "WoL send error: ${e.message}")
            }
        }
    }

    // ── Health monitor ──────────────────────────────────────

    // ── 配对凭据（按服务器作用域） ──────────────────────────

    /**
     * 套用某个服务器作用域下的凭据。
     *
     * 令牌、request_id、client_secret 全部按 `scheme://host:port` 分别保存：
     * 换协议、换主机、换端口都拿不到上一台电脑的令牌。
     */
    private fun applyServerCredentials(serverUrl: String) {
        val serverKey = BridgeServerScope.keyOf(serverUrl)
        if (serverKey == null) {
            bridgeApi.applyCredential(null, null)
            Log.w(TAG, "server url 无法归一化，暂不配对: $serverUrl")
            return
        }
        val token = readToken(serverKey)
        bridgeApi.applyCredential(serverKey, token)
        if (token == null) {
            Log.i(TAG, "no token for $serverKey, starting pairing")
            startPairing(serverKey)
        } else {
            Log.i(TAG, "token restored for $serverKey")
        }
    }

    /**
     * 切换目标服务器：换地址的同时立刻换凭据。
     *
     * 只改地址不换凭据的话，旧服务器的令牌会在切换瞬间被发到新服务器上。
     */
    private fun switchServer(newUrl: String) {
        bridgeApi.updateBaseUrl(newUrl)
        applyServerCredentials(newUrl)
        lastServerUrl = newUrl
    }

    /**
     * 服务端判定令牌失效：清掉该服务器的令牌并重新配对。
     *
     * scope 是这次 401 实际来自哪台服务器。切换服务器后旧服务器的响应可能迟到，
     * 作用域对不上时不能动当前服务器的令牌。
     */
    private fun handleUnauthorized(unauthorizedScope: String?) {
        scope.launch(Dispatchers.Main) {
            val currentKey = BridgeServerScope.keyOf(settings.getServerUrl())
            if (unauthorizedScope == null || currentKey == null) {
                Log.w(TAG, "unauthorized without scope, ignored (current=$currentKey)")
                return@launch
            }
            if (unauthorizedScope != currentKey) {
                // 旧服务器的 401 迟到：不能清掉当前服务器的令牌。
                Log.w(TAG, "unauthorized from stale scope $unauthorizedScope, keeping $currentKey")
                return@launch
            }
            val serverKey = currentKey
            Log.w(TAG, "unauthorized for $serverKey, clearing token")
            pairingPrefs.edit().remove(credentialKey(KEY_TOKEN, serverKey)).apply()
            bridgeApi.applyCredential(null, null)
            startPairing(serverKey)
        }
    }

    /**
     * 配对轮询。
     *
     * - 间隔 4s 轮询同一个 request_id，总时长受 [PAIR_TIMEOUT_MS] 限制
     *   （服务端申请 15 分钟过期）。
     * - 目标服务器变了立即退出，不把凭据用到别的服务器上。
     * - 403/404 视为申请失效：清掉 request_id、换新的高熵密钥重新发起。
     */
    private fun startPairing(serverKey: String) {
        pairingJob?.cancel()
        pairingJob = scope.launch(Dispatchers.IO) {
            val deviceName = Build.MODEL.orEmpty().ifBlank { "Android" }
            val deviceId = bridgeApi.deviceSerial
            var secret = readSecret(serverKey)
            var requestId = readRequestId(serverKey)
            val deadline = System.currentTimeMillis() + PAIR_TIMEOUT_MS
            while (isActive && System.currentTimeMillis() < deadline) {
                val currentKey = BridgeServerScope.keyOf(settings.getServerUrl())
                if (currentKey != serverKey) {
                    Log.i(TAG, "pairing aborted: server changed ($serverKey -> $currentKey)")
                    return@launch
                }
                if (secret == null) {
                    secret = newClientSecret()
                    pairingPrefs.edit()
                        .putString(credentialKey(KEY_SECRET, serverKey), secret)
                        .apply()
                }
                val outcome = bridgeApi.pair(
                    clientSecret = secret,
                    requestId = requestId,
                    deviceName = deviceName,
                    deviceId = deviceId,
                )
                // pair() 是挂起调用：等待期间可能已经切到别的服务器，
                // 应用结果前必须再确认一次目标没变。
                if (BridgeServerScope.keyOf(settings.getServerUrl()) != serverKey) {
                    Log.i(TAG, "pairing result discarded: server changed during pairing")
                    return@launch
                }
                when (outcome) {
                    is PairOutcome.Paired -> {
                        pairingPrefs.edit()
                            .putString(credentialKey(KEY_TOKEN, serverKey), outcome.token)
                            .remove(credentialKey(KEY_REQUEST, serverKey))
                            .apply()
                        bridgeApi.applyCredential(serverKey, outcome.token)
                        Log.i(TAG, "paired with $serverKey")
                        // 令牌刚拿到，重连事件流让它带上新的 Bearer。
                        restartBridgeEventStream()
                        return@launch
                    }
                    is PairOutcome.Pending -> {
                        if (outcome.requestId != requestId) {
                            requestId = outcome.requestId
                            pairingPrefs.edit()
                                .putString(credentialKey(KEY_REQUEST, serverKey), requestId)
                                .apply()
                            Log.i(TAG, "pairing pending, request_id=$requestId")
                        }
                        delay(PAIR_POLL_INTERVAL_MS)
                    }
                    is PairOutcome.Expired -> {
                        Log.w(TAG, "pairing expired: ${outcome.reason}")
                        requestId = null
                        secret = newClientSecret()
                        pairingPrefs.edit()
                            .remove(credentialKey(KEY_REQUEST, serverKey))
                            .putString(credentialKey(KEY_SECRET, serverKey), secret)
                            .apply()
                        delay(PAIR_RETRY_DELAY_MS)
                    }
                    is PairOutcome.Failed -> {
                        Log.w(TAG, "pairing failed: ${outcome.reason}")
                        delay(PAIR_ERROR_RETRY_DELAY_MS)
                    }
                }
            }
            Log.w(TAG, "pairing stopped for $serverKey")
        }
    }

    private fun credentialKey(prefix: String, serverKey: String): String =
        prefix + "_" + sha256Hex(serverKey).take(16)

    private fun sha256Hex(value: String): String {
        val digest = java.security.MessageDigest.getInstance("SHA-256")
        return digest.digest(value.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }
    }

    /** 令牌：legacy 的 lan_unlocked 不是有效令牌，不能当作已配对。 */
    private fun readToken(serverKey: String): String? {
        val stored = pairingPrefs.getString(credentialKey(KEY_TOKEN, serverKey), null)?.trim()
        if (stored.isNullOrEmpty() || stored == LEGACY_UNLOCKED_TOKEN) return null
        return stored
    }

    private fun readRequestId(serverKey: String): String? =
        pairingPrefs.getString(credentialKey(KEY_REQUEST, serverKey), null)?.trim()
            ?.takeIf { it.isNotEmpty() }

    private fun readSecret(serverKey: String): String? =
        pairingPrefs.getString(credentialKey(KEY_SECRET, serverKey), null)?.trim()
            ?.takeIf { it.isNotEmpty() }

    /** 新的高熵客户端密钥（256 bit 随机）。 */
    private fun newClientSecret(): String {
        val bytes = ByteArray(32)
        java.security.SecureRandom().nextBytes(bytes)
        return bytes.joinToString("") { "%02x".format(it) }
    }

    private fun startHealthMonitor() {
        monitorJob?.cancel()
        monitorJob = scope.launch {
            // 用 Flow 监听服务器 URL 变化，立即响应切换
            launch {
                settings.serverUrlFlow.collect { currentUrl ->
                    if (currentUrl != lastServerUrl) {
                        Log.i(TAG, "Server URL changed: $lastServerUrl -> $currentUrl, updating bridgeApi")
                        bridgeOnline = false
                        ConnectionState.setConnecting(true)
                        updateNotification(getString(R.string.notification_connecting, currentUrl))
                        // 换服务器 → 换凭据，绝不沿用上一台电脑的令牌。
                        switchServer(currentUrl)
                        // 重启 SSE 连接
                        stopBridgeEventStream()
                        startBridgeEventStream()
                    }
                }
            }

            // 健康检查循环
            while (true) {
                runCatching { bridgeApi.ping() }
                    .onSuccess { ok ->
                        if (bridgeOnline != ok) {
                            bridgeOnline = ok
                            ConnectionState.setOnline(ok)
                            Log.d(TAG, "Bridge online status changed: $ok")
                            // 连接成功时记录网段→IP 映射
                            if (ok) {
                                try {
                                    val url = settings.getServerUrlRaw()
                                    val host = url?.substringAfter("://")?.substringBefore(":")?.substringBefore("/")
                                    if (!host.isNullOrBlank()) {
                                        cc.aidelink.app.data.repository.SubnetHistory.remember(this@ConnectionService, host)
                                    }
                                } catch (_: Exception) {}
                                // bridge 刚上线时强制上报一次 ADB 端口
                                launch(Dispatchers.IO) { reportAdbPortIfNeeded(force = true) }
                                // ping 是公开端点，ping 通不代表鉴权通过：
                                // 用带 Bearer 的接口探一次，401 才说明令牌失效。
                                if (bridgeApi.authToken != null) {
                                    launch(Dispatchers.IO) {
                                        if (bridgeApi.probeAuth() == AuthProbe.UNAUTHORIZED) {
                                            handleUnauthorized(
                                                BridgeServerScope.keyOf(settings.getServerUrl())
                                            )
                                        }
                                    }
                                }
                            }
                        }
                    }
                    .onFailure {
                        if (bridgeOnline) {
                            Log.d(TAG, "Bridge went offline")
                            bridgeOnline = false
                            ConnectionState.setOnline(false)
                            // 主服务器失联，尝试切换到 FRP 服务器
                            launch { tryFrpFailover() }
                        } else {
                            ConnectionState.setOnline(false)
                        }
                    }
                updateNotificationWithStatus()
                // 离线时快速探测（5s），上线后放松（30s）
                val interval = if (bridgeOnline) HEALTH_CHECK_INTERVAL_MS else HEALTH_CHECK_FAST_INTERVAL_MS
                delay(interval)
            }
        }
    }

    /**
     * 主服务器 ping 失败时，遍历已保存的服务器列表，找到 FRP 类型的服务器并切换过去。
     */
    private suspend fun tryFrpFailover() {
        try {
            val currentUrl = settings.getServerUrlRaw()
            val servers = bridgeServerRepo.getAllServers()
            val frpServer = servers.firstOrNull {
                (it.serverType == cc.aidelink.app.domain.model.BridgeServerType.FRP || it.serverType == cc.aidelink.app.domain.model.BridgeServerType.CLOUDFLARE)
                    && it.url != currentUrl
            } ?: return
            Log.i(TAG, "LAN server unreachable, switching to FRP: ${frpServer.url}")
            settings.setServerUrl(frpServer.url)
            switchServer(frpServer.url)
        } catch (e: Exception) {
            Log.e(TAG, "FRP failover error: ${e.message}")
        }
    }

    // ── ADB 端口监控（非 root 设备端口变化主动上报） ────────

    /**
     * 定期检测当前 ADB 端口，端口变化时主动上报给 server。
     *
     * 非 root 设备的无线调试端口是系统随机分配的 TLS 端口，会在 adbd 重启 /
     * 切换无线调试 / 设备重启时变化。仅靠用户手动刷新设置页或 server 下发命令
     * 应答来上报端口太滞后，server 持有的端口会陈旧导致托盘重连失败。
     */
    private fun startAdbPortMonitor() {
        adbPortJob?.cancel()
        adbPortJob = scope.launch(Dispatchers.IO) {
            // 启动后延迟 5 秒再首次检测，避免与 onCreate 中的其他初始化竞争
            delay(5_000)
            while (true) {
                reportAdbPortIfNeeded()
                delay(ADB_PORT_CHECK_INTERVAL_MS)
            }
        }
    }

    /**
     * 检测当前 ADB 端口，与上次上报的不同则推送给 server。
     * @param force true 时即使端口未变也强制上报（用于网络恢复/bridge 上线等场景）
     */
    private suspend fun reportAdbPortIfNeeded(force: Boolean = false) {
        try {
            val status = WirelessAdbManager.detectStatus(applicationContext)
            val port = status.adbPort
            val ip = status.deviceIp
            if (ip.isBlank() || port <= 0) return
            if (!force && port == lastReportedAdbPort) return
            val ok = bridgeApi.reportAdbStatus(ip, port, true)
            if (ok) {
                lastReportedAdbPort = port
                Log.d(TAG, "ADB port reported: $ip:$port (force=$force, root=${status.hasRoot})")
            }
        } catch (e: Exception) {
            Log.w(TAG, "ADB port report failed: ${e.message}")
        }
    }

    // ── IDE 服务器健康检查 ──────────────────────────────────

    /**
     * 定期检查 IDE 服务器健康状态
     * - 对已 CONNECTED 的服务器做健康检查，失败则断开
     * - 对 autoConnect=true 且 DISCONNECTED 的服务器尝试连接
     */
    private fun startIdeHealthMonitor() {
        ideHealthJob?.cancel()
        ideHealthJob = scope.launch {
            while (true) {
                try {
                    val servers = ideServerRepo.getServers()
                    val states = ideConnectionMgr.connectionStates.value

                    for (server in servers) {
                        val status = states[server.id]
                        when {
                            // 已连接的服务器做健康检查
                            status == ConnectionStatus.CONNECTED -> {
                                val healthy = ideConnectionMgr.healthCheck(server)
                                if (!healthy) {
                                    Log.w(TAG, "IDE health check failed for ${server.displayName}, disconnecting")
                                    ideConnectionMgr.disconnect(server.id)
                                }
                            }
                            // autoConnect 且已断开的服务器尝试连接
                            server.autoConnect && (status == null || status == ConnectionStatus.DISCONNECTED) -> {
                                Log.d(TAG, "Auto-connecting IDE server: ${server.displayName}")
                                ideConnectionMgr.connect(server.id, server)
                            }
                        }
                    }
                } catch (e: Exception) {
                    Log.e(TAG, "IDE health monitor error: ${e.message}")
                }
                updateNotificationWithStatus()
                delay(HEALTH_CHECK_INTERVAL_MS)
            }
        }
    }

    /**
     * 服务启动时自动连接 autoConnect=true 的 IDE 服务器
     */
    private fun autoConnectIdeServers() {
        scope.launch {
            try {
                val servers = ideServerRepo.getServers()
                for (server in servers) {
                    if (server.autoConnect) {
                        Log.d(TAG, "Auto-connecting IDE server on start: ${server.displayName}")
                        ideConnectionMgr.connect(server.id, server)
                    }
                }
            } catch (e: Exception) {
                Log.e(TAG, "Auto-connect IDE servers error: ${e.message}")
            }
        }
    }

    // ── Notification helpers ────────────────────────────────

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                getString(R.string.notification_channel_connection),
                NotificationManager.IMPORTANCE_LOW,
            ).apply {
                description = getString(R.string.notification_channel_connection_desc)
                setShowBadge(false)
            }
            getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        }
    }

    private fun buildNotification(text: String): Notification {
        val intent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val pendingIntent = PendingIntent.getActivity(
            this, 0, intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val floatIntent = Intent(this, UiLocatorService::class.java)
        val floatPendingIntent = PendingIntent.getService(
            this, 1, floatIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle("AideLink")
            .setContentText(text)
            .setSmallIcon(android.R.drawable.stat_notify_sync_noanim)
            .setContentIntent(pendingIntent)
            .setOngoing(true)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .addAction(
                android.R.drawable.ic_menu_compass,
                "开启悬浮窗",
                floatPendingIntent
            )
            .build()
    }

    private fun updateNotification(text: String) {
        getSystemService(NotificationManager::class.java)
            .notify(NOTIFICATION_ID, buildNotification(text))
    }

    /**
     * 根据桥接和 IDE 服务器状态更新通知文本
     * 格式："AideLink: 桥接已连接 | 2 个 IDE 在线"
     */
    private fun updateNotificationWithStatus() {
        scope.launch(Dispatchers.IO) {
            val bridgePart = if (bridgeOnline) {
                getString(R.string.notification_bridge_connected)
            } else {
                getString(R.string.notification_bridge_disconnected)
            }
            val onlineCount = try {
                val url = java.net.URL("${settings.getServerUrl()}/ide/processes")
                val conn = url.openConnection() as java.net.HttpURLConnection
                conn.connectTimeout = 3000
                conn.readTimeout = 3000
                val body = conn.inputStream.bufferedReader().readText()
                conn.disconnect()
                val parsed = kotlinx.serialization.json.Json.parseToJsonElement(body)
                val ides = parsed.jsonObject["ides"]?.jsonArray ?: emptyList()
                ides.count {
                    it.jsonObject["running"]?.jsonPrimitive?.booleanOrNull == true
                }
            } catch (e: Exception) {
                ideConnectionMgr.connectionStates.value.count { it.value == ConnectionStatus.CONNECTED }
            }
            val idePart = getString(R.string.notification_ide_servers_online, onlineCount)
            val text = getString(R.string.notification_status_format, bridgePart, idePart)
            withContext(Dispatchers.Main) {
                updateNotification(text)
            }
        }
    }

    private fun acquireWakeLock() {
        val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
        wakeLock = pm.newWakeLock(
            PowerManager.PARTIAL_WAKE_LOCK,
            "aidelink::connection_wakelock",
        ).apply { acquire() }  // 无超时，靠 onDestroy 释放
    }

    private fun acquireWifiLock() {
        val wifiManager = applicationContext.getSystemService(Context.WIFI_SERVICE) as WifiManager
        wifiLock = wifiManager.createWifiLock(WifiManager.WIFI_MODE_FULL_HIGH_PERF, "aidelink::wifi_lock")
        wifiLock?.acquire()
        Log.d(TAG, "WifiLock acquired (HIGH_PERF)")
    }

    private fun startNsdDiscovery() {
        try {
            nsdManager = getSystemService(Context.NSD_SERVICE) as NsdManager
            discoveryListener = object : NsdManager.DiscoveryListener {
                override fun onStartDiscoveryFailed(serviceType: String?, errorCode: Int) {
                    Log.e(TAG, "NSD Start Discovery Failed: $errorCode")
                    nsdManager?.stopServiceDiscovery(this)
                }

                override fun onStopDiscoveryFailed(serviceType: String?, errorCode: Int) {
                    Log.e(TAG, "NSD Stop Discovery Failed: $errorCode")
                    nsdManager?.stopServiceDiscovery(this)
                }

                override fun onDiscoveryStarted(serviceType: String?) {
                    Log.d(TAG, "NSD Discovery Started")
                }

                override fun onDiscoveryStopped(serviceType: String?) {
                    Log.d(TAG, "NSD Discovery Stopped")
                }

                override fun onServiceFound(serviceInfo: NsdServiceInfo?) {
                    Log.d(TAG, "NSD Service Found: ${serviceInfo?.serviceName}")
                    val type = serviceInfo?.serviceType ?: ""
                    if (type.contains("_aidelink._tcp")) {
                        nsdManager?.resolveService(serviceInfo, object : NsdManager.ResolveListener {
                            override fun onResolveFailed(serviceInfo: NsdServiceInfo?, errorCode: Int) {
                                Log.e(TAG, "NSD Resolve Failed: $errorCode")
                            }

                            override fun onServiceResolved(resolvedServiceInfo: NsdServiceInfo?) {
                                val host = resolvedServiceInfo?.host?.hostAddress
                                val port = resolvedServiceInfo?.port ?: 5000
                                if (host != null) {
                                    val newUrl = "http://$host:$port"
                                    scope.launch(Dispatchers.Main) {
                                        val currentUrl = settings.getServerUrl()
                                        // 已经配置好的目标不能被 NSD 静默改写；
                                        // 只有"还没配置"（空值或回环默认）才允许接管。
                                        if (currentUrl.isNotBlank() && !BridgeServerScope.isLoopback(currentUrl)) {
                                            Log.i(TAG, "NSD found $newUrl, ignored (keeping $currentUrl)")
                                            return@launch
                                        }
                                        if (currentUrl != newUrl) {
                                            Log.i(TAG, "NSD Auto-discovered AideLink PC at: $newUrl")
                                            settings.setServerUrl(newUrl)
                                            // 同步更新地址与凭据，避免健康检查重复触发
                                            switchServer(newUrl)
                                            updateNotification(getString(R.string.notification_connecting, newUrl))
                                        }
                                    }
                                }
                            }
                        })
                    }
                }

                override fun onServiceLost(serviceInfo: NsdServiceInfo?) {
                    Log.d(TAG, "NSD Service Lost: ${serviceInfo?.serviceName}")
                }
            }

            nsdManager?.discoverServices(
                "_aidelink._tcp",
                NsdManager.PROTOCOL_DNS_SD,
                discoveryListener
            )
        } catch (e: Exception) {
            Log.e(TAG, "Error starting NSD discovery: ${e.message}")
        }
    }

    private fun stopNsdDiscovery() {
        try {
            if (nsdManager != null && discoveryListener != null) {
                nsdManager?.stopServiceDiscovery(discoveryListener)
            }
        } catch (e: Exception) {
            Log.e(TAG, "Error stopping NSD discovery: ${e.message}")
        } finally {
            nsdManager = null
            discoveryListener = null
        }
    }

    private fun registerNetworkCallback() {
        try {
            connectivityManager = getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
            networkCallback = object : ConnectivityManager.NetworkCallback() {
                override fun onAvailable(network: Network) {
                    Log.d(TAG, "Network available, trying smart reconnect")
                    scope.launch(Dispatchers.Main) {
                        stopNsdDiscovery()
                        smartReconnect()
                    }
                    // 网络恢复后强制上报 ADB 端口（IP 可能变了）
                    scope.launch(Dispatchers.IO) {
                        delay(3_000)
                        reportAdbPortIfNeeded(force = true)
                    }
                }

                override fun onLost(network: Network) {
                    Log.d(TAG, "Network lost, stopping NSD discovery")
                    scope.launch(Dispatchers.Main) {
                        stopNsdDiscovery()
                    }
                }
            }

            val request = NetworkRequest.Builder()
                .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
                .build()
            connectivityManager?.registerNetworkCallback(request, networkCallback!!)
            Log.d(TAG, "Network callback registered")
        } catch (e: Exception) {
            Log.e(TAG, "Error registering network callback: ${e.message}")
        }
    }

    /**
     * 智能重连：网段匹配 → FRP → mDNS 扫描
     * 1. 检测当前网段，查找历史记录中匹配的 LAN IP
     * 2. 尝试连接该 IP（短超时 2 秒）
     * 3. 失败则尝试 FRP 服务器
     * 4. 都失败则启动 mDNS 扫描
     */
    private suspend fun smartReconnect() {
        // 1. 查找当前网段的历史 IP
        val lanIp = cc.aidelink.app.data.repository.SubnetHistory.lookupForCurrentSubnet(this)
        if (lanIp != null) {
            Log.i(TAG, "Smart reconnect: found LAN IP $lanIp for current subnet")
            val testUrl = "http://$lanIp:5000"
            val reachable = try {
                val resp = bridgeApi.ping(testUrl)
                resp
            } catch (_: Exception) { false }

            if (reachable) {
                Log.i(TAG, "Smart reconnect: LAN $testUrl reachable, switching")
                settings.setServerUrl(testUrl)
                switchServer(testUrl)
                cc.aidelink.app.data.repository.SubnetHistory.remember(this, lanIp)
                return
            }
            Log.d(TAG, "Smart reconnect: LAN $testUrl unreachable")
        }

        // 2. 尝试 FRP
        try {
            val servers = bridgeServerRepo.getAllServers()
            val frpServer = servers.firstOrNull {
                it.serverType == cc.aidelink.app.domain.model.BridgeServerType.FRP || it.serverType == cc.aidelink.app.domain.model.BridgeServerType.CLOUDFLARE
            }
            if (frpServer != null) {
                Log.i(TAG, "Smart reconnect: trying FRP ${frpServer.url}")
                val reachable = try {
                    bridgeApi.ping(frpServer.url)
                } catch (_: Exception) { false }
                if (reachable) {
                    Log.i(TAG, "Smart reconnect: FRP reachable, switching")
                    settings.setServerUrl(frpServer.url)
                    switchServer(frpServer.url)
                    return
                }
            }
        } catch (e: Exception) {
            Log.e(TAG, "Smart reconnect: FRP error: ${e.message}")
        }

        // 3. 回退到 mDNS 扫描
        Log.i(TAG, "Smart reconnect: falling back to NSD discovery")
        startNsdDiscovery()
    }

    private fun unregisterNetworkCallback() {
        try {
            if (connectivityManager != null && networkCallback != null) {
                connectivityManager?.unregisterNetworkCallback(networkCallback!!)
            }
        } catch (e: Exception) {
            Log.e(TAG, "Error unregistering network callback: ${e.message}")
        } finally {
            connectivityManager = null
            networkCallback = null
        }
    }

    companion object {
        private const val TAG = "ConnectionService"
        private const val CHANNEL_ID = "aidelink_connection_channel"
        private const val NOTIFICATION_ID = 1001
        private const val HEALTH_CHECK_INTERVAL_MS = 30_000L
        private const val HEALTH_CHECK_FAST_INTERVAL_MS = 5_000L
        private const val ADB_PORT_CHECK_INTERVAL_MS = 180_000L
        private const val PREFS_PAIRING = "aidelink_pairing"
        private const val KEY_TOKEN = "token"
        private const val KEY_REQUEST = "request"
        private const val KEY_SECRET = "secret"

        /** 旧版本遗留的"解锁"标记，服务端明确不认，不能当令牌用。 */
        private const val LEGACY_UNLOCKED_TOKEN = "lan_unlocked"

        /** 配对轮询间隔与总时长（服务端申请 15 分钟过期，这里留出余量）。 */
        private const val PAIR_POLL_INTERVAL_MS = 4_000L
        private const val PAIR_RETRY_DELAY_MS = 2_000L
        private const val PAIR_ERROR_RETRY_DELAY_MS = 5_000L
        private const val PAIR_TIMEOUT_MS = 600_000L
        const val ACTION_WAKE_ON_LAN = "ACTION_WAKE_ON_LAN"
        const val EXTRA_MAC_ADDRESS = "mac_address"

        /**
         * 确保 AideLink 的前台连接服务运行。
         *
         * 所有能独立启动进程的入口（主界面、开机广播、桌面快捷方式、快速设置磁贴）
         * 都必须调用这里，避免只完成局部动作却没有恢复服务端心跳。
         */
        fun ensureStarted(context: Context): Intent {
            val appContext = context.applicationContext
            val intent = Intent(appContext, ConnectionService::class.java)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                appContext.startForegroundService(intent)
            } else {
                appContext.startService(intent)
            }
            return intent
        }
    }
}
