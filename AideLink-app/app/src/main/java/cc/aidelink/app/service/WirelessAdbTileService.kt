package cc.aidelink.app.service

import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import android.os.Build
import android.widget.Toast
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

class WirelessAdbTileService : TileService() {
    private var serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var updateJob: Job? = null

    override fun onStartListening() {
        super.onStartListening()
        refreshTile()
    }

    override fun onClick() {
        super.onClick()
        updateJob?.cancel()
        updateJob = serviceScope.launch {
            qsTile?.apply {
                state = Tile.STATE_UNAVAILABLE
                updateTile()
            }
            val status = WirelessAdbManager.detectStatus(applicationContext)
            val result = if (status.wirelessAdbEnabled) {
                WirelessAdbManager.disableWirelessAdb(applicationContext)
            } else {
                WirelessAdbManager.enableWirelessAdb(applicationContext)
            }
            if (result.isFailure) {
                Toast.makeText(
                    applicationContext,
                    "无线调试操作失败：${result.exceptionOrNull()?.message ?: "未知错误"}",
                    Toast.LENGTH_LONG
                ).show()
            }
            refreshTile()
        }
    }

    private fun refreshTile() {
        updateJob?.cancel()
        updateJob = serviceScope.launch {
            val enabled = withContext(Dispatchers.IO) {
                WirelessAdbManager.detectStatus(applicationContext).wirelessAdbEnabled
            }
            qsTile?.apply {
                state = if (enabled) Tile.STATE_ACTIVE else Tile.STATE_INACTIVE
                label = "无线调试"
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    subtitle = if (enabled) "已开启" else "已关闭"
                }
                updateTile()
            }
        }
    }

    override fun onDestroy() {
        serviceScope.cancel()
        super.onDestroy()
    }
}
