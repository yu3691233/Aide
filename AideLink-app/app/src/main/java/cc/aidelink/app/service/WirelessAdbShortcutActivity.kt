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
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Wifi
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
import cc.aidelink.app.ui.theme.AideLinkTheme
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

class WirelessAdbShortcutActivity : ComponentActivity() {
    private var uiState by mutableStateOf(ToggleUiState.DETECTING)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // 桌面快捷方式和快速设置磁贴都可能在 App 进程未运行时进入这里。
        // 先恢复 AideLink 的 SSE/心跳连接，再切换无线 ADB，确保 PC 能获取最新 IP/端口。
        ConnectionService.ensureStarted(this)
        setContent {
            AideLinkTheme {
                WirelessAdbToggleScreen(uiState)
            }
        }
        lifecycleScope.launch { toggleWirelessAdb() }
    }

    private suspend fun toggleWirelessAdb() {
        val status = WirelessAdbManager.detectStatus(this)
        val wasEnabled = status.wirelessAdbEnabled
        uiState = if (wasEnabled) ToggleUiState.DISABLING else ToggleUiState.ENABLING
        val result = if (wasEnabled) {
            WirelessAdbManager.disableWirelessAdb(this)
        } else {
            WirelessAdbManager.enableWirelessAdb(this)
        }
        if (result.isSuccess) {
            val enabledNow = !wasEnabled
            WirelessAdbShortcutManager.updateDesktopShortcut(this, enabledNow)
            TileService.requestListeningState(
                this,
                ComponentName(this, WirelessAdbTileService::class.java),
            )
            uiState = if (enabledNow) ToggleUiState.ENABLED else ToggleUiState.DISABLED
            delay(1200)
        } else {
            uiState = ToggleUiState.FAILED
            delay(2500)
        }
        finish()
    }
}

private enum class ToggleUiState {
    DETECTING, ENABLING, DISABLING, ENABLED, DISABLED, FAILED
}

@Composable
private fun WirelessAdbToggleScreen(state: ToggleUiState) {
    val isWorking = state == ToggleUiState.DETECTING ||
        state == ToggleUiState.ENABLING || state == ToggleUiState.DISABLING
    val accent = when (state) {
        ToggleUiState.DISABLING, ToggleUiState.DISABLED -> Color(0xFFE05252)
        ToggleUiState.FAILED -> MaterialTheme.colorScheme.error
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
        ToggleUiState.DETECTING -> "正在检测无线调试"
        ToggleUiState.ENABLING -> "正在启动无线调试"
        ToggleUiState.DISABLING -> "正在关闭无线调试"
        ToggleUiState.ENABLED -> "无线调试已启动"
        ToggleUiState.DISABLED -> "无线调试已关闭"
        ToggleUiState.FAILED -> "无线调试切换失败"
    }

    Surface(modifier = Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Column(
            modifier = Modifier.fillMaxSize(),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.Center,
        ) {
            Box(
                modifier = Modifier
                    .size(116.dp)
                    .scale(if (isWorking) pulse else 1f)
                    .background(accent.copy(alpha = 0.14f), CircleShape),
                contentAlignment = Alignment.Center,
            ) {
                if (isWorking) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(104.dp),
                        color = accent,
                        strokeWidth = 5.dp,
                    )
                }
                AnimatedContent(targetState = state, label = "wirelessAdbStateIcon") { current ->
                    Icon(
                        imageVector = when (current) {
                            ToggleUiState.ENABLED, ToggleUiState.DISABLED -> Icons.Default.Check
                            ToggleUiState.FAILED -> Icons.Default.Close
                            else -> Icons.Default.Wifi
                        },
                        contentDescription = null,
                        modifier = Modifier.size(52.dp),
                        tint = accent,
                    )
                }
            }
            Spacer(modifier = Modifier.height(24.dp))
            Text(title, style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
            Spacer(modifier = Modifier.height(8.dp))
            Text(
                if (isWorking) "请稍候，不要重复点击" else "桌面快捷方式和状态栏状态已同步",
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}
