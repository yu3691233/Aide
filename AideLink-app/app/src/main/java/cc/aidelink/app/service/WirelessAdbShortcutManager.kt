package cc.aidelink.app.service

import android.app.PendingIntent
import android.app.StatusBarManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.ShortcutInfo
import android.content.pm.ShortcutManager
import android.graphics.drawable.Icon
import android.os.Build
import cc.aidelink.app.R

object WirelessAdbShortcutManager {
    private const val SHORTCUT_ID = "wireless_adb_toggle"

    fun requestDesktopShortcut(context: Context): Boolean {
        val shortcutManager = context.getSystemService(ShortcutManager::class.java)
        if (!shortcutManager.isRequestPinShortcutSupported) return false

        val shortcut = ShortcutInfo.Builder(context, SHORTCUT_ID)
            .setShortLabel("无线调试")
            .setLongLabel("切换无线调试")
            .setIcon(Icon.createWithResource(context, R.drawable.ic_wireless_adb))
            .setIntent(
                Intent(context, WirelessAdbShortcutActivity::class.java)
                    .setAction(Intent.ACTION_VIEW)
            )
            .build()
        val callback = PendingIntent.getBroadcast(
            context,
            0,
            Intent("${context.packageName}.WIRELESS_ADB_SHORTCUT_ADDED").setPackage(context.packageName),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        return shortcutManager.requestPinShortcut(shortcut, callback.intentSender)
    }

    fun requestQuickSettingsTile(context: Context): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return false
        val statusBarManager = context.getSystemService(StatusBarManager::class.java)
        statusBarManager.requestAddTileService(
            ComponentName(context, WirelessAdbTileService::class.java),
            "无线调试",
            Icon.createWithResource(context, R.drawable.ic_wireless_adb),
            context.mainExecutor
        ) {}
        return true
    }
}
