package cc.aidelink.app.service

import org.junit.Assert.assertEquals
import org.junit.Test

class WirelessAdbShortcutManagerTest {
    @Test
    fun shortcutLabelDescribesTheNextAction() {
        assertEquals("启动无线调试", wirelessAdbShortcutLabel(false))
        assertEquals("关闭无线调试", wirelessAdbShortcutLabel(true))
    }
}
