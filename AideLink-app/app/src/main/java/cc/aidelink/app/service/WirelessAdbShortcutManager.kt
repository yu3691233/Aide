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

internal fun wirelessAdbShortcutLabel(enabled: Boolean): String =
    if (enabled) "关闭无线调试" else "启动无线调试"

object WirelessAdbShortcutManager {
    private const val SHORTCUT_ID = "wireless_adb_toggle"

    fun requestDesktopShortcut(context: Context, enabled: Boolean): Boolean {
        val shortcutManager = context.getSystemService(ShortcutManager::class.java)
        if (!shortcutManager.isRequestPinShortcutSupported) return false
        return shortcutManager.requestPinShortcut(
            buildShortcut(context, enabled),
            PendingIntent.getBroadcast(
                context,
                0,
                Intent("${context.packageName}.WIRELESS_ADB_SHORTCUT_ADDED")
                    .setPackage(context.packageName),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            ).intentSender,
        )
    }

    fun updateDesktopShortcut(context: Context, enabled: Boolean): Boolean {
        val shortcutManager = context.getSystemService(ShortcutManager::class.java)
        if (shortcutManager.pinnedShortcuts.none { it.id == SHORTCUT_ID }) return false
        return shortcutManager.updateShortcuts(listOf(buildShortcut(context, enabled)))
    }

    private fun buildShortcut(context: Context, enabled: Boolean): ShortcutInfo =
        ShortcutInfo.Builder(context, SHORTCUT_ID)
            .setShortLabel(wirelessAdbShortcutLabel(enabled))
            .setLongLabel(wirelessAdbShortcutLabel(enabled))
            .setIcon(
                Icon.createWithResource(
                    context,
                    if (enabled) R.drawable.ic_wireless_adb_stop else R.drawable.ic_wireless_adb_start,
                )
            )
            .setIntent(
                Intent(context, WirelessAdbShortcutActivity::class.java)
                    .setAction(Intent.ACTION_VIEW)
            )
            .build()

    fun requestQuickSettingsTile(context: Context): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return false
        context.getSystemService(StatusBarManager::class.java).requestAddTileService(
            ComponentName(context, WirelessAdbTileService::class.java),
            "启动无线调试",
            Icon.createWithResource(context, R.drawable.ic_wireless_adb_tile_off),
            context.mainExecutor,
        ) {}
        return true
    }
}
