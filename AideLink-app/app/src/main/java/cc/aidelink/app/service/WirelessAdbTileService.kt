package cc.aidelink.app.service

import android.app.PendingIntent
import android.content.Intent
import android.graphics.drawable.Icon
import android.os.Build
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import android.util.Log
import cc.aidelink.app.R
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

class WirelessAdbTileService : TileService() {
    private var serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var refreshJob: Job? = null

    override fun onStartListening() {
        super.onStartListening()
        refreshTile()
    }

    override fun onClick() {
        super.onClick()
        Log.i(TAG, "无线调试磁贴已点击，启动切换界面")
        val launch = {
            val intent = Intent(this, WirelessAdbShortcutActivity::class.java).apply {
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                val pendingIntent = PendingIntent.getActivity(
                    this,
                    1,
                    intent,
                    PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
                )
                startActivityAndCollapse(pendingIntent)
            } else {
                @Suppress("DEPRECATION")
                startActivityAndCollapse(intent)
            }
        }
        if (isLocked) unlockAndRun(launch) else launch()
    }

    private fun refreshTile() {
        refreshJob?.cancel()
        refreshJob = serviceScope.launch {
            val enabled = withContext(Dispatchers.IO) {
                WirelessAdbManager.detectStatus(applicationContext).wirelessAdbEnabled
            }
            qsTile?.apply {
                state = if (enabled) Tile.STATE_ACTIVE else Tile.STATE_INACTIVE
                label = wirelessAdbShortcutLabel(enabled)
                icon = Icon.createWithResource(
                    applicationContext,
                    if (enabled) R.drawable.ic_wireless_adb_tile_on
                    else R.drawable.ic_wireless_adb_tile_off,
                )
                contentDescription = wirelessAdbShortcutLabel(enabled)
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

    private companion object {
        const val TAG = "WirelessAdbTile"
    }
}
