package cc.aidelink.app.service

import org.junit.Assert.assertEquals
import org.junit.Test

class WirelessAdbShortcutManagerTest {
    @Test
    fun shortcutLabelDescribesTheNextAction() {
        assertEquals("启动无线调试", wirelessAdbShortcutLabel(false))
        assertEquals("关闭无线调试", wirelessAdbShortcutLabel(true))
    }

    @Test
    fun clipboardTextContainsReusableConnectionDetails() {
        assertEquals(
            """AideLink 无线 ADB 设备信息
别名: 手机
设备: 192.168.1.31:5555
连接命令: adb connect 192.168.1.31:5555
AideLink 服务端: http://192.168.1.37:5000""",
            buildWirelessAdbClipboardText(
                alias = "手机",
                ip = "192.168.1.31",
                port = 5555,
                serverAddress = "http://192.168.1.37:5000",
            ),
        )
    }
}
