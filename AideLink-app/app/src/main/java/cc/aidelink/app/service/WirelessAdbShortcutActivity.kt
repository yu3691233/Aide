package cc.aidelink.app.service

import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.launch

class WirelessAdbShortcutActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        lifecycleScope.launch {
            val status = WirelessAdbManager.detectStatus(this@WirelessAdbShortcutActivity)
            val result = if (status.wirelessAdbEnabled) {
                WirelessAdbManager.disableWirelessAdb(this@WirelessAdbShortcutActivity)
            } else {
                WirelessAdbManager.enableWirelessAdb(this@WirelessAdbShortcutActivity)
            }
            val message = if (result.isSuccess) {
                if (status.wirelessAdbEnabled) "无线调试已关闭" else "无线调试已开启"
            } else {
                "操作失败：${result.exceptionOrNull()?.message ?: "未知错误"}"
            }
            Toast.makeText(this@WirelessAdbShortcutActivity, message, Toast.LENGTH_LONG).show()
            finish()
        }
    }
}
