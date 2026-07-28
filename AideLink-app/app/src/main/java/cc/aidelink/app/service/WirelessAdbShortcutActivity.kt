package cc.aidelink.app.service

import android.content.ComponentName
import android.os.Bundle
import android.service.quicksettings.TileService
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Wifi
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.lifecycleScope
import cc.aidelink.app.data.api.BridgeApi
import cc.aidelink.app.data.repository.SettingsRepository
import cc.aidelink.app.ui.theme.AideLinkTheme
import dagger.hilt.android.AndroidEntryPoint
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import javax.inject.Inject

internal fun buildWirelessAdbClipboardText(
    alias: String,
    ip: String,
    port: Int,
    serverAddress: String,
): String = """AideLink 无线 ADB 设备信息
别名: $alias
设备: $ip:$port
连接命令: adb connect $ip:$port
AideLink 服务端: $serverAddress"""

@AndroidEntryPoint
class WirelessAdbShortcutActivity : ComponentActivity() {
    @Inject lateinit var bridgeApi: BridgeApi
    @Inject lateinit var settingsRepository: SettingsRepository

    private var uiModel by mutableStateOf(ToggleUiModel())

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        ConnectionService.ensureStarted(this)
        setContent {
            AideLinkTheme { WirelessAdbToggleScreen(uiModel) }
        }
        lifecycleScope.launch { toggleWirelessAdb() }
    }

    private suspend fun toggleWirelessAdb() {
        val serverAddress = settingsRepository.getServerUrl()
            .ifBlank { bridgeApi.baseUrl }
            .trimEnd('/')
        bridgeApi.updateBaseUrl(serverAddress)
        uiModel = uiModel.copy(serverAddress = serverAddress)
        val status = WirelessAdbManager.detectStatus(this)
        val wasEnabled = status.wirelessAdbEnabled
        uiModel = uiModel.copy(
            phase = if (wasEnabled) TogglePhase.DISABLING else TogglePhase.ENABLING,
            deviceAddress = formatDeviceAddress(status.deviceIp, status.adbPort),
        )

        if (wasEnabled) {
            val result = WirelessAdbManager.disableWirelessAdb(this)
            if (result.isSuccess) {
                val report = bridgeApi.reportAdbStatusDetails(status.deviceIp, 0, false)
                finishSuccessfulToggle(
                    enabledNow = false,
                    alias = report.alias,
                    ip = status.deviceIp,
                    port = 0,
                    serverAddress = serverAddress,
                )
            } else {
                finishFailedToggle(result.exceptionOrNull()?.message)
            }
            return
        }

        val result = WirelessAdbManager.enableWirelessAdb(this)
        val connection = result.getOrNull()
        if (connection == null) {
            finishFailedToggle(result.exceptionOrNull()?.message)
            return
        }
        val report = bridgeApi.reportAdbStatusDetails(
            connection.ip,
            connection.port,
            true,
        )
        val alias = report.alias?.takeIf { it.isNotBlank() } ?: "未设置"
        val clipboardText = buildWirelessAdbClipboardText(
            alias = alias,
            ip = connection.ip,
            port = connection.port,
            serverAddress = serverAddress,
        )
        val clipboardCopied = bridgeApi.appendClipboard(clipboardText)
        finishSuccessfulToggle(
            enabledNow = true,
            alias = alias,
            ip = connection.ip,
            port = connection.port,
            serverAddress = serverAddress,
            clipboardCopied = clipboardCopied,
        )
    }

    private suspend fun finishSuccessfulToggle(
        enabledNow: Boolean,
        alias: String?,
        ip: String,
        port: Int,
        serverAddress: String,
        clipboardCopied: Boolean? = null,
    ) {
        WirelessAdbShortcutManager.updateDesktopShortcut(this, enabledNow)
        TileService.requestListeningState(
            this,
            ComponentName(this, WirelessAdbTileService::class.java),
        )
        uiModel = ToggleUiModel(
            phase = if (enabledNow) TogglePhase.ENABLED else TogglePhase.DISABLED,
            alias = alias?.takeIf { it.isNotBlank() } ?: "未设置",
            deviceAddress = formatDeviceAddress(ip, port),
            serverAddress = serverAddress,
            clipboardCopied = clipboardCopied,
        )
        delay(if (enabledNow) 3000 else 1800)
        finish()
    }

    private suspend fun finishFailedToggle(message: String?) {
        uiModel = uiModel.copy(
            phase = TogglePhase.FAILED,
            error = message ?: "未知错误",
        )
        delay(3000)
        finish()
    }
}

private fun formatDeviceAddress(ip: String, port: Int): String = when {
    ip.isBlank() -> "检测中"
    port > 0 -> "$ip:$port"
    else -> "$ip（ADB 已关闭）"
}

private enum class TogglePhase {
    DETECTING, ENABLING, DISABLING, ENABLED, DISABLED, FAILED
}

private data class ToggleUiModel(
    val phase: TogglePhase = TogglePhase.DETECTING,
    val alias: String = "识别中",
    val deviceAddress: String = "检测中",
    val serverAddress: String = "读取中",
    val clipboardCopied: Boolean? = null,
    val error: String? = null,
)

@Composable
private fun WirelessAdbToggleScreen(model: ToggleUiModel) {
    val state = model.phase
    val isWorking = state == TogglePhase.DETECTING ||
        state == TogglePhase.ENABLING || state == TogglePhase.DISABLING
    val accent = when (state) {
        TogglePhase.DISABLING, TogglePhase.DISABLED -> Color(0xFFE05252)
        TogglePhase.FAILED -> MaterialTheme.colorScheme.error
        else -> Color(0xFF2E9D62)
    }
    val transition = rememberInfiniteTransition(label = "wirelessAdbPulse")
    val pulse by transition.animateFloat(
        initialValue = 0.92f,
        targetValue = 1.08f,
        animationSpec = infiniteRepeatable(tween(650), RepeatMode.Reverse),
        label = "wirelessAdbPulseScale",
    )
    val title = when (state) {
        TogglePhase.DETECTING -> "正在检测无线调试"
        TogglePhase.ENABLING -> "正在启动无线调试"
        TogglePhase.DISABLING -> "正在关闭无线调试"
        TogglePhase.ENABLED -> "无线调试已启动"
        TogglePhase.DISABLED -> "无线调试已关闭"
        TogglePhase.FAILED -> "无线调试切换失败"
    }

    Surface(modifier = Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Column(
            modifier = Modifier.fillMaxSize().padding(horizontal = 24.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.Center,
        ) {
            Box(
                modifier = Modifier
                    .size(104.dp)
                    .scale(if (isWorking) pulse else 1f)
                    .background(accent.copy(alpha = 0.14f), CircleShape),
                contentAlignment = Alignment.Center,
            ) {
                if (isWorking) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(94.dp),
                        color = accent,
                        strokeWidth = 5.dp,
                    )
                }
                AnimatedContent(targetState = state, label = "wirelessAdbStateIcon") { current ->
                    Icon(
                        imageVector = when (current) {
                            TogglePhase.ENABLED, TogglePhase.DISABLED -> Icons.Default.Check
                            TogglePhase.FAILED -> Icons.Default.Close
                            else -> Icons.Default.Wifi
                        },
                        contentDescription = null,
                        modifier = Modifier.size(48.dp),
                        tint = accent,
                    )
                }
            }
            Spacer(modifier = Modifier.height(20.dp))
            Text(title, style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
            Spacer(modifier = Modifier.height(16.dp))
            Card(
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(16.dp),
                colors = CardDefaults.cardColors(
                    containerColor = MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.55f)
                ),
            ) {
                Column(modifier = Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    InfoRow("设备别名", model.alias)
                    InfoRow("设备 IP:端口", model.deviceAddress)
                    InfoRow("AideLink 服务端", model.serverAddress)
                    when (model.clipboardCopied) {
                        true -> InfoRow("Windows 剪贴板", "已复制，可直接粘贴给 IDE", accent)
                        false -> InfoRow("Windows 剪贴板", "同步失败，请确认服务端在线", MaterialTheme.colorScheme.error)
                        null -> Unit
                    }
                }
            }
            Spacer(modifier = Modifier.height(12.dp))
            Text(
                model.error?.let { "失败原因：$it" }
                    ?: if (isWorking) "请稍候，不要重复点击" else "快捷方式和状态栏状态已同步",
                style = MaterialTheme.typography.bodyMedium,
                color = if (model.error != null) MaterialTheme.colorScheme.error
                else MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

@Composable
private fun InfoRow(label: String, value: String, valueColor: Color = MaterialTheme.colorScheme.onSurface) {
    Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
        Text(label, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(
            value,
            modifier = Modifier.padding(start = 16.dp),
            style = MaterialTheme.typography.bodyMedium,
            fontWeight = FontWeight.Medium,
            color = valueColor,
        )
    }
}
