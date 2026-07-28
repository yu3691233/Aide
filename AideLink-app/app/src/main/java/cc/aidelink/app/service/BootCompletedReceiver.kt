package cc.aidelink.app.service

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/**
 * 开机自启 Receiver：开机完成后自动拉起 ConnectionService，确保后台保活和 SSE 连接。
 */
class BootCompletedReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED &&
            intent.action != "android.intent.action.QUICKBOOT_POWERON" &&
            intent.action != "android.intent.action.MY_PACKAGE_REPLACED") {
            return
        }
        ConnectionService.ensureStarted(context)
    }
}
