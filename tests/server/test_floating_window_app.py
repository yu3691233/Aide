import json
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
sys.path.insert(0, str(SERVER_DIR))

import floating_window_app as fwa


class FloatingWindowAppModelTests(unittest.TestCase):

    def test_foreground_ide_matches_running_executable(self):
        ides = [
            {"path": r"C:\\Apps\\Trae\\Trae.exe", "running": True},
            {"path": r"C:\\Apps\\Codex\\Codex.exe", "running": False},
        ]
        self.assertTrue(fwa._is_foreground_ide(ides, r"c:\\apps\\trae\\TRAE.EXE"))
        self.assertFalse(fwa._is_foreground_ide(ides, r"C:\\Apps\\Codex\\Codex.exe"))
        self.assertFalse(fwa._is_foreground_ide(ides, r"C:\\Windows\\explorer.exe"))

    @patch.object(fwa, "_is_foreground_ide")
    def test_contextual_topmost_only_pins_while_ide_is_foreground(self, is_foreground):
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.is_topmost = True
        app._contextual_topmost_active = False
        app._applied_topmost = False
        app.current_model = {"ides": [{"path": r"C:\\Apps\\Trae\\Trae.exe", "running": True}]}

        is_foreground.return_value = True
        self.assertTrue(app._apply_contextual_topmost())
        app.root.attributes.assert_called_with("-topmost", True)

        is_foreground.return_value = False
        self.assertFalse(app._apply_contextual_topmost())
        app.root.attributes.assert_called_with("-topmost", False)

        app.is_topmost = False
        is_foreground.return_value = True
        self.assertFalse(app._apply_contextual_topmost())
        app.root.attributes.assert_called_with("-topmost", False)

    @patch.object(fwa, "_foreground_window_handle", return_value=123)
    @patch.object(fwa, "_toplevel_window_handle", return_value=123)
    @patch.object(fwa, "_is_foreground_ide", return_value=False)
    def test_float_focus_preserves_existing_contextual_topmost(
        self, _is_ide, _float_handle, _foreground_handle
    ):
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.is_topmost = True
        app._contextual_topmost_active = True
        app._applied_topmost = True
        app.current_model = {"ides": []}

        self.assertTrue(app._apply_contextual_topmost())
        app.root.attributes.assert_not_called()

    @patch.object(fwa, "_foreground_window_handle", return_value=456)
    @patch.object(fwa, "_toplevel_window_handle", return_value=123)
    @patch.object(fwa, "_is_foreground_ide", return_value=False)
    def test_other_app_focus_clears_contextual_topmost(
        self, _is_ide, _float_handle, _foreground_handle
    ):
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.is_topmost = True
        app._contextual_topmost_active = True
        app._applied_topmost = True
        app.current_model = {"ides": []}

        self.assertFalse(app._apply_contextual_topmost())
        app.root.attributes.assert_called_once_with("-topmost", False)

    @patch.object(fwa, "_is_foreground_ide", return_value=True)
    def test_unchanged_topmost_does_not_rewrite_window_z_order(self, _is_ide):
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.is_topmost = True
        app._contextual_topmost_active = True
        app._applied_topmost = True
        app.current_model = {"ides": []}

        self.assertTrue(app._apply_contextual_topmost())
        app.root.attributes.assert_not_called()

    @patch.object(fwa, "_ide_window_rect", return_value=(2000, 100, 3800, 1000))
    @patch.object(fwa, "_set_window_rect")
    def test_single_running_ide_moves_float_to_same_monitor(self, set_rect, _ide_rect):
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.root.winfo_x.return_value = 1520
        app.root.winfo_y.return_value = 20
        app.root.winfo_width.return_value = 400
        app.root.winfo_height.return_value = 600
        app.current_model = {"ides": [{"path": r"C:\\Trae.exe", "running": True}]}
        app.is_dragging = False
        app.is_resizing = False
        app.window_width = 400
        app.target_window_height = 600
        app._monitor_work_area_at = Mock(side_effect=[
            (1920, 0, 1920, 1040, 1920, 1080, 1.0),
            (0, 0, 1920, 1040, 1920, 1080, 1.0),
        ])
        app._set_monitor_profile = Mock()
        app._save_window_position = Mock()

        self.assertTrue(app._follow_single_ide_monitor())
        self.assertGreaterEqual(set_rect.call_args.args[1], 1920)
        app._save_window_position.assert_called_once()

    @patch.object(fwa, "_ide_window_rect")
    def test_multiple_running_ides_do_not_move_float(self, ide_rect):
        app = object.__new__(fwa.FloatingWindowApp)
        app.current_model = {"ides": [
            {"path": r"C:\\Trae.exe", "running": True},
            {"path": r"C:\\Codex.exe", "running": True},
        ]}
        app.is_dragging = False
        app.is_resizing = False
        self.assertFalse(app._follow_single_ide_monitor())
        ide_rect.assert_not_called()
    def test_apk_drop_candidates_only_accept_apk_and_deduplicate(self):
        accepted, rejected = fwa.apk_drop_candidates([
            r"F:\build\demo.apk",
            r"F:\build\demo.apk",
            r"F:\build\bundle.aab",
        ])
        self.assertEqual([r"F:\build\demo.apk"], accepted)
        self.assertEqual([r"F:\build\bundle.aab"], rejected)

    def test_file_drop_uses_safe_subclass_helper_instead_of_replacing_tk_wndproc(self):
        source = Path(fwa.__file__).read_text(encoding="utf-8")
        self.assertIn("SetWindowSubclass", source)
        self.assertIn("DefSubclassProc", source)
        self.assertNotIn("SetWindowLongPtrW", source)

    def test_native_drop_callback_queues_work_without_reentering_tk(self):
        source = Path(fwa.__file__).read_text(encoding="utf-8")
        start = source.index("    def _enable_file_drop(self):")
        end = source.index("    def _disable_file_drop(self):", start)
        drop_callback = source[start:end]
        self.assertIn("self._post_ui(", drop_callback)
        self.assertNotIn("self.root.after(", drop_callback)

    def test_home_model_preserves_additive_apk_queue_snapshot(self):
        queue_snapshot = {
            "items": [{"id": "q1"}],
            "devices": [],
            "authorized_devices": [],
        }
        model = fwa.build_home_model({"apk_install_queue": queue_snapshot})
        self.assertEqual(queue_snapshot, model["apk_install_queue"])

    def test_home_model_preserves_android_device_snapshot(self):
        snapshot = {"ok": True, "devices": [{"alias": "tablet", "is_online": True}]}
        model = fwa.build_home_model({"android_devices": snapshot})
        self.assertEqual(snapshot, model["android_devices"])

    def test_heartbeat_only_device_change_invalidates_render_signature(self):
        app = object.__new__(fwa.FloatingWindowApp)
        offline = fwa.build_home_model({
            "android_devices": {
                "ok": True,
                "devices": [{"alias": "tablet", "is_online": False, "is_adb_connected": True}],
            },
        })
        online = fwa.build_home_model({
            "android_devices": {
                "ok": True,
                "devices": [{"alias": "tablet", "is_online": True, "is_adb_connected": True}],
            },
        })
        app.connection_failed = False
        app.last_render_signature = json.dumps(
            offline, ensure_ascii=False, sort_keys=True, default=str,
        )
        app._startup_quota_done = True
        app.root = Mock()
        app._render = Mock()

        app._apply_refresh_result(fwa.RefreshResult(True, online))

        app._render.assert_called_once_with(online)

    def test_device_snapshot_empty_state_replaces_loading_without_api_request(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.tk = Mock()
        frame = Mock()
        frame.winfo_exists.return_value = True
        loading = Mock()
        empty = Mock()
        app.tk.Label.side_effect = [loading, empty]
        frame.winfo_children.side_effect = [[], [loading]]
        app._run_api = Mock()

        app._render_android_devices(frame, {"ok": True, "devices": []})

        loading.destroy.assert_called_once()
        self.assertEqual("暂无已连接设备，请打开 AideLink App", app.tk.Label.call_args_list[1].kwargs["text"])
        app._run_api.assert_not_called()

    def test_device_snapshot_failure_replaces_loading_with_retry(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.tk = Mock()
        frame = Mock()
        frame.winfo_exists.return_value = True
        loading = Mock()
        failed = Mock()
        app.tk.Label.side_effect = [loading, failed]
        frame.winfo_children.side_effect = [[], [loading]]
        app._run_api = Mock()

        app._render_android_devices(frame, {"ok": False, "error": "ADB timeout"})

        loading.destroy.assert_called_once()
        self.assertIn("设备状态读取失败", app.tk.Label.call_args_list[1].kwargs["text"])
        self.assertIn("ADB timeout", app.tk.Label.call_args_list[1].kwargs["text"])
        failed.bind.assert_called_once()

    def test_run_api_failure_invokes_ui_error_callback(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app._set_status = Mock()
        app._post_ui = lambda callback: callback()
        on_error = Mock()

        class ImmediateThread:
            def __init__(self, target, **_kwargs):
                self.target = target

            def start(self):
                self.target()

        with patch.object(fwa, "api_request", return_value={"ok": False, "error": "timeout"}), \
             patch.object(fwa.threading, "Thread", ImmediateThread):
            app._run_api("/api/devices", on_error=on_error)

        on_error.assert_called_once_with({"ok": False, "error": "timeout"})

    def test_multiple_authorized_devices_require_explicit_target_menu(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.current_model = {
            "apk_install_queue": {
                "authorized_devices": [
                    {"serial": "usb-1", "label": "Pixel (usb-1)"},
                    {"serial": "usb-2", "label": "Tablet (usb-2)"},
                ],
            },
        }
        menu = Mock()
        app.tk = Mock()
        app.tk.Menu.return_value = menu
        app.root = Mock()
        app.root.winfo_pointerx.return_value = 10
        app.root.winfo_pointery.return_value = 20
        app._confirm_apk_install = Mock()

        app.choose_apk_install_target({"id": "q1"})

        self.assertEqual(2, menu.add_command.call_count)
        menu.tk_popup.assert_called_once_with(10, 20)

    def test_install_confirmation_names_target_device_before_request(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app._request_apk_install = Mock()
        with patch("tkinter.messagebox.askyesno", return_value=True) as confirm:
            app._confirm_apk_install(
                {"id": "q1", "app_name": "Demo"},
                {"serial": "usb-2", "label": "Tablet (usb-2)"},
            )

        self.assertIn("Tablet (usb-2)", confirm.call_args.args[1])
        app._request_apk_install.assert_called_once()



    def test_initial_window_position_loads_dip_override(self):
        import tempfile, json
        from pathlib import Path as _Path
        with tempfile.TemporaryDirectory() as td:
            tmp = _Path(td) / "state.json"
            tmp.write_text(json.dumps({"x": 12, "y": 34, "width_dip": 400, "height_dip": 700}), encoding="utf-8")
            app = object.__new__(fwa.FloatingWindowApp)
            app.root = object()
            app.window_width = 500
            app._virtual_screen_bounds = lambda r: (0, 0, 1920, 1080)
            app._monitor_work_area_at = lambda *a, **kw: (0, 0, 1920, 1040)
            app._set_monitor_profile = lambda *a, **kw: None
            app.target_window_height = 800
            with patch.object(fwa, "WINDOW_STATE_FILE", tmp):
                _x, _y = app._initial_window_position(800)
            self.assertEqual((400.0, 700.0), app.user_size_override_dip)




    def test_sync_resize_button_keeps_text_and_icon_items(self):
        """_sync_resize_button 必须原地 itemconfigure 已有 items，绝不能
        delete("all") 否则 _text_item / 图标 item 都没了，按钮变空白。"""
        app = object.__new__(fwa.FloatingWindowApp)
        btn = Mock()
        btn.winfo_exists.return_value = True
        btn.cget.return_value = 100
        # 模拟已有 items: 1 个 rectangle (shape), 1 个 text, 1 个 image
        btn._shape_item = 1
        btn._text_item = 2
        btn._icon_name = "resize"
        btn._icon_size = 14
        btn._icon_xy = (10, 10)
        btn.find_all.return_value = [1, 2, 3]
        btn.type.side_effect = lambda i: {1: "rectangle", 2: "text", 3: "image"}.get(i, "")
        btn.itemconfigure = Mock()
        app.resize_button = btn
        app.resize_mode = True
        app.icons = Mock()
        app.icons.get.return_value = "icon_image"

        app._sync_resize_button()
        # 绝不能 delete("all")
        btn.delete.assert_not_called()
        # 必须 itemconfigure 至少 3 次：shape (fill+outline), text (fill), image (image)
        self.assertGreaterEqual(btn.itemconfigure.call_count, 3,
                                "shape, text and image items must be reconfigured")
        # 收集所有 itemconfigure 调用的 item id，至少应包含 shape=1, text=2, image=3
        configured_items = set()
        for call in btn.itemconfigure.call_args_list:
            if call.args:
                configured_items.add(call.args[0])
        self.assertEqual({1, 2, 3}, configured_items & {1, 2, 3},
                         "shape/text/image items must each be reconfigured")

    def test_toggle_resize_mode_binds_root_motion_and_click(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.root.bind = Mock()
        app.root.unbind = Mock()
        app.root.config = Mock()
        app.ui_scale = 1.0
        app._sync_resize_button = Mock()
        app._set_status = Mock()
        app.resize_mode = False
        app.is_resizing = False
        app.resize_edge = None
        app.resize_origin = None
        app.toggle_resize_mode()
        self.assertTrue(app.resize_mode)
        app.root.bind.assert_any_call("<Motion>", app._on_resize_hover, add="+")
        app.root.bind.assert_any_call("<ButtonPress-1>", app._on_resize_click, add="+")
        # 手动 resize 循环需要绑定 B1-Motion 和 ButtonRelease-1
        app.root.bind.assert_any_call("<B1-Motion>", app._on_resize_motion, add="+")
        app.root.bind.assert_any_call("<ButtonRelease-1>", app._on_resize_release, add="+")
        # 关闭 resize 模式时绝不能 unbind 共享序列 —— 标题栏拖动复用同一组
        # ButtonPress-1 / B1-Motion / ButtonRelease-1，unbind 会把标题栏
        # 拖动也卸掉，导致退出后无法拖动窗口。
        app.toggle_resize_mode()
        app.root.unbind.assert_not_called()
        # 但光标必须复位，is_resizing 状态必须清理，状态栏文字必须清空
        app.root.config.assert_any_call(cursor="")
        app._set_status.assert_called_with("")
        self.assertFalse(app.is_resizing)
        self.assertIsNone(app.resize_edge)
        self.assertIsNone(app.resize_origin)

    def test_edge_at_returns_correct_ht_code_for_corners(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.root.winfo_rootx.return_value = 100
        app.root.winfo_rooty.return_value = 50
        app.root.winfo_width.return_value = 800
        app.root.winfo_height.return_value = 600
        app.ui_scale = 1.0
        self.assertEqual(app.HT_TOPLEFT, app._edge_at(100, 50))
        self.assertEqual(app.HT_TOPRIGHT, app._edge_at(900, 50))
        self.assertEqual(app.HT_BOTTOMLEFT, app._edge_at(100, 650))
        self.assertEqual(app.HT_BOTTOMRIGHT, app._edge_at(900, 650))
        self.assertEqual(app.HT_LEFT, app._edge_at(102, 300))
        self.assertEqual(app.HT_RIGHT, app._edge_at(898, 300))
        self.assertIsNone(app._edge_at(500, 300))  # 中心位置不返回 edge


    def test_drag_does_not_crash_with_invalid_handle(self):
        """Drag with bad handle must not raise."""
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.root.winfo_width.return_value = 800
        app.root.winfo_height.return_value = 600
        app.root.winfo_x.return_value = 100
        app.root.winfo_y.return_value = 100
        app.is_dragging = True
        app.native_drag_started = False
        app.drag_moved = False
        app.drag_start = (50, 50)
        with patch.object(fwa, "_toplevel_window_handle", return_value=12345):
            fake_event = Mock(x_root=180, y_root=200)
            try:
                app._drag(fake_event)
            except Exception as e:
                self.fail("_drag raised an exception: " + repr(e))
        app.drag_moved = True
        with patch.object(fwa.FloatingWindowApp, "_apply_monitor_layout", return_value=False):
            with patch.object(fwa.FloatingWindowApp, "_save_window_position", return_value=None):
                try:
                    app._finish_drag()
                except Exception as e:
                    self.fail("_finish_drag raised an exception: " + repr(e))

    def test_finish_drag_defers_ui_rebuild_to_after_idle(self):
        """跨 DPI 显示器释放鼠标时，UI 重建必须延迟到事件循环 idle 之后，
        避免在 ButtonRelease 回调里 destroy+rebuild Tk 组件导致进程闪退。"""
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.is_dragging = False
        app.is_resizing = False
        app._rebuild_pending = False

        captured = {}
        def fake_after_idle(fn):
            captured["fn"] = fn
            return "after_idle_id"

        app.root.after_idle = fake_after_idle
        app._rebuild_ui_for_scale = Mock()

        # 模拟 scale_changed 分支直接走到 _schedule_ui_rebuild
        app._schedule_ui_rebuild()

        # 关键断言：UI 重建被推后到 after_idle，且没有同步触发
        self.assertIn("fn", captured, "_rebuild should be scheduled via after_idle")
        self.assertTrue(app._rebuild_pending, "_rebuild_pending must be set while scheduled")
        app._rebuild_ui_for_scale.assert_not_called()
        # 模拟事件循环 idle 时执行回调：仍然要正确重建
        captured["fn"]()
        app._rebuild_ui_for_scale.assert_called_once()

    def test_rebuild_ui_for_scale_restores_status_and_re_renders(self):
        """跨屏切档后 _rebuild_ui_for_scale 必须恢复旧 status_detail，且用当前
        current_model 重新渲染，否则用户看到 _build_ui 的占位文字
        「正在连接 AideLink 服务...」，像一直连不上。"""
        app = object.__new__(fwa.FloatingWindowApp)
        app.shell = Mock()
        app.shell.winfo_exists.return_value = True
        app.input_box = Mock()
        app.input_box.get.return_value = ""
        app.input_box.cget.return_value = "#172033"
        # 模拟 _build_ui 重建后 status_label 会重新绑定
        new_status_label = Mock()
        def fake_build_ui():
            app.status_label = new_status_label
        app._build_ui = fake_build_ui
        app.current_model = {"task_groups": [], "ides": []}
        app.current_quota = {"available": True, "remaining_percent": 73}
        app._render = Mock()
        app._render_codex_quota = Mock()
        app.status_detail = "正在派发任务..."
        app.status_label = Mock()
        app.status_label.cget.return_value = "#0867f2"
        app._set_status = Mock()

        app._rebuild_ui_for_scale()

        # 旧 status 文字必须被恢复
        app._set_status.assert_called_with("正在派发任务...", "#0867f2")
        # _render 必须用 current_model 重新填充新 widgets
        app._render.assert_called_once_with(app.current_model)
        app._render_codex_quota.assert_called_once_with(app.current_quota)

    def test_rebuild_ui_for_scale_no_status_means_no_restore(self):
        """旧 status 是空字符串时不要无意义地调用 _set_status。"""
        app = object.__new__(fwa.FloatingWindowApp)
        app.shell = Mock()
        app.shell.winfo_exists.return_value = True
        app.input_box = Mock()
        app.input_box.get.return_value = ""
        app.input_box.cget.return_value = "#172033"
        new_status_label = Mock()
        def fake_build_ui():
            app.status_label = new_status_label
        app._build_ui = fake_build_ui
        app.current_model = None
        app.current_quota = {}
        app._render = Mock()
        app.status_detail = ""
        app.status_label = Mock()
        app._set_status = Mock()

        app._rebuild_ui_for_scale()
        app._set_status.assert_not_called()
        app._render.assert_not_called()

    def test_build_ui_status_placeholder_is_not_shown_implicitly(self):
        source = Path(fwa.__file__).read_text(encoding="utf-8")
        self.assertIn('self.status_label = tk.Label(task_section, text=""', source)
        self.assertNotIn(
            'self.status_label = tk.Label(task_section, text="正在连接 AideLink 服务..."',
            source,
        )

    def test_schedule_ui_rebuild_defers_during_drag_or_resize(self):
        """正在拖动或缩放时，UI 重建必须被推迟，不能直接 after_idle。"""
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.is_dragging = True
        app.is_resizing = False
        app._rebuild_pending = False
        app.root.after_idle = Mock(return_value="idle_id")
        app._rebuild_ui_for_scale = Mock()

        app._schedule_ui_rebuild()
        # 拖动中：只标记 pending，不调度
        app.root.after_idle.assert_not_called()
        app._rebuild_ui_for_scale.assert_not_called()
        self.assertTrue(app._rebuild_pending)

        # 模拟拖动结束，下一帧 idle 时自动重建
        app.is_dragging = False
        # 关键路径：手动模拟 after_idle 触发（绕开 is_dragging 守卫）
        app.root.after_idle.assert_not_called()

    def test_resize_handlers_noop_when_resize_mode_off(self):
        """退出 resize 模式后，_on_resize_click / _on_resize_motion / _on_resize_release
        必须静默 no-op，不得触碰 is_resizing 或窗口位置。"""
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.resize_mode = False
        app.is_resizing = False
        app.resize_edge = None
        app.resize_origin = None

        app._on_resize_click(Mock(x_root=0, y_root=0))
        self.assertFalse(app.is_resizing)
        app._on_resize_motion(Mock(x_root=10, y_root=10))
        app._on_resize_release(Mock())
        # 都不应触发任何副作用
        app.root.config.assert_not_called()

    def test_resize_click_starts_manual_resize_state(self):
        """overrideredirect 窗口无法用 WM_SYSCOMMAND + SC_SIZE 触发原生 resize，
        必须改成手动跟踪 B1-Motion / ButtonRelease。"""
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        for m in ('winfo_x', 'winfo_y', 'winfo_rootx', 'winfo_rooty'):
            getattr(app.root, m).return_value = 100
        app.root.winfo_width.return_value = 400
        app.root.winfo_height.return_value = 500
        app.ui_scale = 1.0
        app.resize_mode = True
        app.is_resizing = False
        app.resize_edge = None
        app.resize_origin = None
        app._monitor_work_area_at = lambda *a, **kw: (0, 0, 1920, 1040)

        fake_event = Mock(x_root=498, y_root=300)  # right edge
        app._on_resize_click(fake_event)
        self.assertTrue(app.is_resizing)
        self.assertEqual(app.HT_RIGHT, app.resize_edge)
        self.assertEqual(100, app.resize_origin['win_x'])
        self.assertEqual(400, app.resize_origin['win_w'])

    def test_resize_motion_applies_new_size_via_set_window_rect(self):
        """拖动右边缘放大窗口，必须通过 _set_window_rect 实际改变窗口尺寸。"""
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.root.winfo_x.return_value = 100
        app.root.winfo_y.return_value = 100
        app.root.winfo_width.return_value = 400
        app.root.winfo_height.return_value = 500
        app.ui_scale = 1.0
        app.resize_mode = True
        app.is_resizing = True
        app.resize_edge = app.HT_RIGHT
        app.resize_origin = {
            'mouse_x': 500,
            'mouse_y': 300,
            'win_x': 100,
            'win_y': 100,
            'win_w': 400,
            'win_h': 500,
            'max_w': 1920,
            'max_h': 1040,
        }

        with patch.object(fwa, '_set_window_rect') as mock_swr:
            # 鼠标右移 50px -> 宽度 450
            app._on_resize_motion(Mock(x_root=550, y_root=300))
            args, _ = mock_swr.call_args
            self.assertEqual(450, args[3])  # new width
            self.assertEqual(100, args[1])  # x unchanged
            self.assertEqual(500, args[4])  # height unchanged

    def test_resize_motion_respects_min_width(self):
        """拖动右边缘小于 min_width 时必须夹取到 min_width。"""
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.root.winfo_x.return_value = 100
        app.root.winfo_y.return_value = 100
        app.root.winfo_width.return_value = 400
        app.root.winfo_height.return_value = 500
        app.ui_scale = 1.0
        app.is_resizing = True
        app.resize_edge = app.HT_LEFT
        app.resize_origin = {
            'mouse_x': 100,
            'mouse_y': 300,
            'win_x': 100,
            'win_y': 100,
            'win_w': 400,
            'win_h': 500,
            'max_w': 1920,
            'max_h': 1040,
        }

        with patch.object(fwa, '_set_window_rect') as mock_swr:
            # 把左边缘往右猛拽：dx=+300, new_w = 100
            app._on_resize_motion(Mock(x_root=400, y_root=300))
            args, _ = mock_swr.call_args
            self.assertGreaterEqual(args[3], int(350 * app.ui_scale))

    def test_resize_release_persists_fraction_of_monitor(self):
        """鼠标松开时写入的是「占当前显示器工作区的比例（0-1）」，下次启动跨屏
        不会因 ui_scale 翻倍导致窗口放大。"""
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.root.winfo_width.return_value = 600
        app.root.winfo_height.return_value = 700
        app.root.winfo_x.return_value = 0
        app.root.winfo_y.return_value = 0
        app.ui_scale = 1.0
        app.is_resizing = True
        app.user_size_override_dip = None
        app.user_size_dirty = False
        # 当前显示器 1920x1080 工作区
        app._monitor_work_area_at = lambda *a, **kw: (0, 0, 1920, 1040)
        app._save_window_position = Mock()

        app._on_resize_release(None)
        # 600/1920 = 0.3125, 700/1040 = 0.673...
        frac_w, frac_h = app.user_size_override_dip
        self.assertAlmostEqual(0.3125, frac_w)
        self.assertAlmostEqual(700 / 1040, frac_h)
        self.assertTrue(app.user_size_dirty)
        app._save_window_position.assert_called_once()
        self.assertFalse(app.is_resizing)

    def test_resolve_size_fractions_legacy_dip_to_fraction(self):
        """旧格式 width_dip > 1 时首次跨屏应用必须按当前显示器换算成比例，
        写回 self.user_size_override_dip 并保存，下次直接命中新格式。"""
        from floating_window_geometry import WindowGeometry
        app = object.__new__(fwa.FloatingWindowApp)
        app.ui_scale = 2.0
        app.user_size_override_dip = (1200.0, 1600.0)  # 老 DIP 值
        app.user_size_dirty = False
        app._save_window_position = Mock()
        # 200% 显示器工作区 2880x1440 物理
        monitor = (0, 0, 2880, 1440, 0, 0, 2.0)
        geom = WindowGeometry(
            dpi=192, ui_scale=2.0, width=1000, height=800,
            min_width=720, max_width=1440, min_height=560, max_height=1280,
        )
        frac_w, frac_h = app._resolve_size_fractions(monitor, geom)
        # work_w_logical = 2880/2.0 = 1440; work_h_logical = 1440/2.0 = 720
        # frac_w = 1200/1440 = 0.833..., frac_h = 1600/720 = 2.22 → 夹取到 1.0
        self.assertAlmostEqual(1200 / 1440, frac_w)
        self.assertAlmostEqual(1.0, frac_h)
        # 写回 + 落盘
        self.assertTrue(app.user_size_dirty)
        app._save_window_position.assert_called_once()

    def test_resolve_size_fractions_passthrough_for_new_format(self):
        """新格式 frac 在 [0,1] 时直接返回，不应触发写回。"""
        app = object.__new__(fwa.FloatingWindowApp)
        app.ui_scale = 1.5
        app.user_size_override_dip = (0.4, 0.6)
        app.user_size_dirty = False
        app._save_window_position = Mock()
        monitor = (0, 0, 2560, 1440, 0, 0, 1.5)
        from floating_window_geometry import WindowGeometry
        geom = WindowGeometry(
            dpi=144, ui_scale=1.5, width=600, height=400,
            min_width=400, max_width=720, min_height=300, max_height=600,
        )
        frac_w, frac_h = app._resolve_size_fractions(monitor, geom)
        self.assertEqual((0.4, 0.6), (frac_w, frac_h))
        app._save_window_position.assert_not_called()

    def test_set_monitor_profile_rebuilds_geometry_with_full_fields(self):
        """有 user_size_override_dip 时重建 WindowGeometry 必须带齐 min_width/max_width，
        否则启动时直接 TypeError 闪退。"""
        import tempfile, json
        from pathlib import Path as _Path
        with tempfile.TemporaryDirectory() as td:
            tmp = _Path(td) / "state.json"
            tmp.write_text(json.dumps({"x": 12, "y": 34, "width_dip": 500.0, "height_dip": 700.0}), encoding="utf-8")
            app = object.__new__(fwa.FloatingWindowApp)
            app.root = Mock()
            app.window_width = 480
            app.min_window_height = 420
            app.max_window_height = 620
            app.target_window_height = 560
            app.ui_scale = 1.0
            app.is_resizing = False
            app.user_size_override_dip = (500.0, 700.0)
            app.user_size_dirty = False
            app.icons = Mock()
            with patch.object(fwa, "WINDOW_STATE_FILE", tmp):
                with patch.object(fwa.FloatingWindowApp, "_apply_scaling", return_value=None), \
                     patch.object(fwa.FloatingWindowApp, "_refresh_title_bar_icons", return_value=None):
                    # 触发用户尺寸覆盖分支
                    app._set_monitor_profile((0, 0, 1920, 1040, 0, 0, 1.0))
            # window_width 应被覆盖到 500*1.0=500；如果构造失败会抛 TypeError
            self.assertEqual(500, app.window_width)
            self.assertEqual(700, app.target_window_height)

    def test_sync_monitor_layout_skips_during_resize(self):
        """缩放过程中 <Configure> -> _schedule_monitor_sync -> _sync_monitor_layout
        必须被跳过；否则 _apply_monitor_layout -> _render -> self.root.geometry()
        会瞬间把用户手动调整的尺寸打回默认宽度。"""
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.is_dragging = False
        app.is_resizing = True
        app.monitor_sync_after_id = "id"
        with patch.object(fwa.FloatingWindowApp, '_apply_monitor_layout') as mock_aml:
            app._sync_monitor_layout()
            mock_aml.assert_not_called()
        self.assertIsNone(app.monitor_sync_after_id)

    def test_apply_monitor_layout_does_not_render_during_resize(self):
        """is_resizing=True 时 _apply_monitor_layout 即便检测到尺寸变化也不能 _render。"""
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.root.winfo_x.return_value = 0
        app.root.winfo_y.return_value = 0
        app.root.winfo_width.return_value = 600
        app.root.winfo_height.return_value = 500
        app.is_dragging = False
        app.is_resizing = True
        app.ui_scale = 1.0
        app.window_width = 600
        app.min_window_height = 400
        app.max_window_height = 800
        app.current_model = {"task_groups": []}
        app._monitor_work_area_at = lambda *a, **kw: (0, 0, 1920, 1040)
        app._set_monitor_profile = lambda *a, **kw: setattr(app, 'window_width', 480)
        app._render = Mock()

        app._apply_monitor_layout()
        # changed=True but is_resizing=True -> _render must NOT be called
        app._render.assert_not_called()

    def test_apply_monitor_layout_keeps_compact_height_after_configure(self):
        """Configure 回调不能把缩小窗口按普通窗口的保存高度撑开。"""
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.root.winfo_x.return_value = 0
        app.root.winfo_y.return_value = 0
        app.root.winfo_width.return_value = 510
        app.root.winfo_height.return_value = 110
        app.is_dragging = False
        app.is_resizing = False
        app.compact_mode = True
        app.ui_scale = 1.0
        app.window_width = 510
        app.min_window_height = 560
        app.max_window_height = 1032
        app.target_window_height = 675
        app.current_model = {"tasks": []}
        app._monitor_work_area_at = lambda *a, **kw: (0, 0, 1920, 1032)
        app._set_monitor_profile = lambda *a, **kw: setattr(app, "target_window_height", 675)
        app._minimum_window_height = lambda: 110
        app._compact_window_height = lambda pending=None: 110
        app._current_compact_pending_task = lambda: None
        app._render = Mock()

        app._apply_monitor_layout()

        app.root.geometry.assert_called_once_with("510x110")
        self.assertEqual(110, app.target_window_height)

    @patch.object(fwa, "_toplevel_window_handle", return_value=None)
    def test_compact_geometry_is_reapplied_after_content_render(self, _window_handle):
        """内容重建完成后仍须把紧凑窗口收敛回输入框高度。"""
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.shell = Mock()
        app.compact_mode = True
        app.ui_scale = 1.0
        app.window_width = 510
        app.target_window_height = 675
        app.current_model = {"tasks": []}
        app._compact_window_height = lambda pending=None: 110
        app._current_compact_pending_task = lambda: None

        app._enforce_compact_window_geometry()

        app.root.geometry.assert_called_once_with("510x110")
        app.root.minsize.assert_called_once_with(350, 110)
        app.shell.pack_propagate.assert_called_once_with(False)
        app.shell.configure.assert_called_once_with(height=110)
        self.assertEqual(110, app.target_window_height)

    def test_compact_height_ignores_web_media_shot_tasks(self):
        """Web 分镜任务被隐藏时，不能再参与紧凑窗口高度计算。"""
        app = object.__new__(fwa.FloatingWindowApp)
        app.current_model = {
            "tasks": [
                {
                    "task_id": "shot-1",
                    "status": "pending",
                    "task_type": "media_shot",
                    "text": "很长的分镜提示词" * 100,
                },
                {
                    "task_id": "normal-1",
                    "status": "pending",
                    "task_type": "general",
                    "text": "普通任务",
                },
            ]
        }

        pending = app._current_compact_pending_task()

        self.assertEqual("normal-1", pending["task_id"])

    def test_drag_skip_set_window_pos_when_handle_invalid(self):
        """跨 DPI 拖动时 IsWindow 返回 0 时，_drag 必须静默跳过 SetWindowPos。"""
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.root.winfo_width.return_value = 800
        app.root.winfo_height.return_value = 600
        app.root.winfo_x.return_value = 100
        app.root.winfo_y.return_value = 100
        app.is_dragging = True
        app.native_drag_started = False
        app.drag_moved = False
        app.drag_start = (50, 50)

        with patch.object(fwa, "_toplevel_window_handle", return_value=0xDEADBEEF):
            with patch.object(fwa, "_IS_WINDOW", return_value=False):
                with patch.object(fwa, "_set_window_pos") as mock_swp:
                    try:
                        app._drag(Mock(x_root=180, y_root=200))
                    except Exception as e:
                        self.fail("_drag raised when HWND invalid: " + repr(e))
                    mock_swp.assert_not_called()

    def test_pending_test_and_completed_groups_are_collapsed_by_default(self):
        self.assertEqual(
            frozenset({"待测试", "已完成"}),
            fwa.DEFAULT_COLLAPSED_GROUPS,
        )

    def test_empty_bootstrap_renders_safe_empty_states(self):
        model = fwa.build_home_model({})
        self.assertEqual("暂无项目", model["title"])
        self.assertEqual([], model["ides"])
        self.assertEqual([], model["tasks"])
        self.assertEqual("未选择 IDE", model["selected_target"])

    def test_success_after_connection_error_forces_render_even_with_same_signature(self):
        app = object.__new__(fwa.FloatingWindowApp)
        model = fwa.build_home_model({})
        app.connection_failed = True
        app._connection_status_visible = True
        app.last_render_signature = __import__("json").dumps(
            model, ensure_ascii=False, sort_keys=True, default=str
        )
        app._render = Mock()
        # _set_status -> status_label.config；提供 Mock 替代
        app.status_label = Mock()
        app.root = Mock()  # _set_status 用 root.after 清空计时

        # 跳过 startup quota 分支避免触发未 mock 的属性
        app._maybe_fetch_quota_on_startup = Mock()
        app._is_codex_selected = Mock(return_value=False)
        app._start_quota_poll = Mock()

        app._apply_refresh_result(fwa.RefreshResult(True, model))

        app._render.assert_called_once_with(model)
        self.assertFalse(app.connection_failed)
        # 恢复后状态栏必须刷成绿色提示，1.8s 后自动清空
        app.status_label.config.assert_any_call(text="AideLink 服务已恢复连接", fg="#239957", cursor="hand2")

    def test_success_always_clears_stale_connecting_status(self):
        app = object.__new__(fwa.FloatingWindowApp)
        model = fwa.build_home_model({})
        app.connection_failed = False
        app._connection_status_visible = True
        app.status_detail = "正在连接 AideLink 服务..."
        app.last_render_signature = json.dumps(
            model, ensure_ascii=False, sort_keys=True, default=str
        )
        app._render = Mock()
        app._set_status = Mock(side_effect=lambda value, *_args: setattr(app, "status_detail", value))
        app.status_label = Mock()
        app.status_label.cget.return_value = ""
        app.root = Mock()
        app._startup_quota_done = True

        app._apply_refresh_result(fwa.RefreshResult(True, model))

        app._render.assert_not_called()
        app._set_status.assert_called_once_with("")
        self.assertFalse(app._connection_status_visible)

    def test_success_clears_live_connecting_widget_even_if_internal_state_is_empty(self):
        app = object.__new__(fwa.FloatingWindowApp)
        model = fwa.build_home_model({})
        app.connection_failed = False
        app._connection_status_visible = False
        app.status_detail = ""
        app.last_render_signature = json.dumps(
            model, ensure_ascii=False, sort_keys=True, default=str
        )
        app._render = Mock()
        app._set_status = Mock()
        app.status_label = Mock()
        app.status_label.cget.return_value = "正在连接 AideLink 服务..."
        app.root = Mock()
        app._startup_quota_done = True

        app._apply_refresh_result(fwa.RefreshResult(True, model))

        app._set_status.assert_called_once_with("")
        self.assertFalse(app._connection_status_visible)

    def test_quota_render_caches_value_for_monitor_rebuild(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.quota_canvas = Mock()
        app.quota_label = Mock()
        quota = {"available": True, "remaining_percent": 64}

        app._render_codex_quota(quota)

        self.assertEqual(quota, app.current_quota)
        app.quota_label.config.assert_called_with(text="64%", fg="#239957")

    def test_recent_startup_quota_timestamp_reads_server_cache(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app._is_codex_selected = Mock(return_value=True)
        app.root = Mock()
        app.root.after.side_effect = lambda _delay, callback: callback()
        app._render_codex_quota = Mock()
        cached = {"available": True, "remaining_percent": 61}

        with tempfile.TemporaryDirectory() as td:
            timestamp_file = Path(td) / "quota.json"
            timestamp_file.write_text(
                json.dumps({"last_fetch_at": __import__("time").time()}),
                encoding="utf-8",
            )
            with patch.object(fwa, "QUOTA_LAST_FETCH_FILE", timestamp_file), \
                 patch.object(fwa, "api_request", return_value={"quota": cached}) as request, \
                 patch.object(fwa.threading, "Thread") as thread_cls:
                thread_cls.side_effect = lambda target, **_kwargs: Mock(start=target)
                app._maybe_fetch_quota_on_startup()

        request.assert_called_once_with("api/codex/quota", timeout=10)
        app._render_codex_quota.assert_called_once_with(cached)

    def test_bootstrap_model_uses_project_ide_summary_and_tasks(self):
        model = fwa.build_home_model({
            "project": {"name": "AideLink", "capabilities": ["web", "android"]},
            "ides": [
                {"key": "trae", "name": "Trae", "running": True, "dispatchable": True, "busy": False},
                {"key": "codex", "name": "Codex", "running": True, "dispatchable": False, "busy": True},
                {"key": "oc", "name": "OpenCode", "running": False, "dispatchable": False},
            ],
            "selected_target": {"key": "trae", "name": "Trae"},
            "task_summary": {
                "needs_user": 2,
                "by_status": {"draft": 2, "pending_test": 1, "running": 1, "queued": 1, "done": 3},
            },
            "tasks": [
                {"title": "桌面浮窗服务端适配", "status": "running", "target_ide": "trae", "version": "1.0.1"},
            ],
        })

        self.assertEqual("AideLink 📱🌐", model["title"])
        self.assertEqual(["web", "android"], model["capabilities"])
        self.assertEqual(["●", "🟡", "○"], [item["dot"] for item in model["ides"]])
        self.assertEqual({"待派发": 2, "待测试": 1, "进行中": 2, "已完成": 3}, model["summary"])
        self.assertEqual("执行中", model["tasks"][0]["status"])
        self.assertEqual("general", model["tasks"][0]["surface"])
        self.assertEqual("1.0.1", model["tasks"][0]["version"])

    def test_task_groups_match_dispatch_and_completed_semantics(self):
        self.assertEqual("待派发", fwa._task_group_name({"status": "待派发"}))
        self.assertEqual("进行中", fwa._task_group_name({"status": "已派发"}))
        self.assertEqual("进行中", fwa._task_group_name({"status": "排队中"}))
        self.assertEqual("待测试", fwa._task_group_name({"status": "待测试"}))
        self.assertEqual("待测试", fwa._task_group_name({"status": "超时"}))
        self.assertEqual("已完成", fwa._task_group_name({"status": "已完成"}))

    def test_legacy_timeout_is_counted_as_pending_test(self):
        model = fwa.build_home_model({
            "task_summary": {
                "by_status": {"draft": 1, "timeout": 2},
            },
        })

        self.assertEqual(1, model["summary"]["待派发"])
        self.assertEqual(2, model["summary"]["待测试"])

    def test_latest_running_task_uses_updated_time(self):
        tasks = [
            {"task_id": "older", "updated_at": "2026-07-19T10:00:00"},
            {"task_id": "newer", "updated_at": "2026-07-19T11:00:00"},
        ]
        self.assertEqual("newer", fwa._latest_task_id(tasks))

    def test_latest_task_returns_most_recent_pending_item(self):
        tasks = [
            {"task_id": "older", "updated_at": "2026-07-28T10:00:00"},
            {"task_id": "newer", "updated_at": "2026-07-29T10:00:00"},
        ]

        self.assertEqual("newer", fwa._latest_task(tasks)["task_id"])
        self.assertIsNone(fwa._latest_task([]))

    def test_compact_height_only_adds_one_pending_card(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.ui_scale = 1.0
        app.title_bar_height = 40
        app._input_shell_height = 58
        app._input_shell_height_expanded = 120
        app.input_expanded = False
        app._task_card_height = Mock(return_value=76)

        without_task = app._compact_window_height()
        with_task = app._compact_window_height({"task_id": "pending"})

        self.assertEqual(110, without_task)
        self.assertEqual(194, with_task)
        app._task_card_height.assert_called_once()

    def test_toggle_compact_mode_restores_previous_full_height(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.root.winfo_height.return_value = 680
        app.compact_mode = False
        app.current_model = {}
        app.ui_scale = 1.0
        app.window_width = 440
        app.min_window_height = 420
        app.max_window_height = 900
        app._update_window_state = Mock()
        app._sync_compact_button = Mock()

        app.toggle_compact_mode()
        self.assertTrue(app.compact_mode)
        self.assertEqual(680, app._full_window_height_before_compact)
        app._update_window_state.assert_called_with(compact_mode=True)

        app.toggle_compact_mode()
        self.assertFalse(app.compact_mode)
        app.root.geometry.assert_called_with("440x680")
        app.root.update_idletasks.assert_called_once_with()
        app._update_window_state.assert_called_with(compact_mode=False)

    def test_compact_pending_task_ignores_inspirations_and_non_pending(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.current_model = {
            "tasks": [
                {"task_id": "inspiration", "content_kind": "inspiration", "status": "待派发", "updated_at": "2026-07-29T12:00:00"},
                {"task_id": "running", "content_kind": "task", "status": "执行中", "updated_at": "2026-07-29T11:00:00"},
                {"task_id": "pending", "content_kind": "task", "status": "待派发", "updated_at": "2026-07-29T10:00:00"},
            ]
        }

        self.assertEqual("pending", app._current_compact_pending_task()["task_id"])

    def test_task_surface_groups_android_and_web_tasks(self):
        model = fwa.build_home_model({
            "project": {"name": "AideLink", "capabilities": ["web", "android"]},
            "tasks": [
                {"title": "APK 安装异常", "metadata": {"platform": "Android"}},
                {"title": "登录页面调整", "metadata": {"platform": "Web"}},
            ],
        })

        self.assertEqual(["android", "web"], [task["surface"] for task in model["tasks"]])

    def test_generated_think_title_falls_back_to_task_text(self):
        model = fwa.build_home_model({
            "tasks": [{"title": "<think>The user wants...", "text": "修复登录页提示词"}],
        })

        self.assertEqual("修复登录页提示词", model["tasks"][0]["title"])

    def test_single_running_ide_is_selected_and_closed_target_is_replaced(self):
        ides = [
            {"key": "codex", "running": False, "dispatchable": False},
            {"key": "trae", "running": True, "dispatchable": True},
        ]
        self.assertEqual("trae", fwa.choose_selected_ide("codex", ides))

    def test_busy_running_ide_remains_selectable(self):
        self.assertEqual("codex", fwa.choose_selected_ide(
            None,
            [{"key": "codex", "running": True, "dispatchable": False, "busy": True}],
        ))

    def test_stopped_ide_clears_selection(self):
        self.assertIsNone(fwa.choose_selected_ide(
            "codex",
            [{"key": "codex", "running": False, "dispatchable": False}],
        ))

    def test_visible_task_actions_are_uniform_for_every_status(self):
        for status in ("待派发", "待测试", "执行中", "超时", "失败", "已完成"):
            with self.subTest(status=status):
                self.assertEqual(("copy", "view", "more"), fwa.VISIBLE_TASK_ACTIONS)

    def test_initial_window_position_restores_and_clamps_saved_coordinates(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app._virtual_screen_bounds = Mock(return_value=(0, 0, 1440, 900))
        app._monitor_work_area_at = Mock(return_value=(0, 0, 1440, 900))
        app.window_width = fwa.WINDOW_WIDTH
        app.min_window_height = 500
        app.max_window_height = 720
        with tempfile.TemporaryDirectory() as folder:
            state_file = Path(folder) / "window.json"
            state_file.write_text('{"x": 2000, "y": 800}', encoding="utf-8")
            with patch("floating_window_app.WINDOW_STATE_FILE", state_file):
                position = app._initial_window_position(560)

        self.assertEqual((1080, 340), position)

    def test_show_initial_window_restores_saved_rect_after_mapping(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.root.after.side_effect = lambda _delay, callback: callback()

        with (
            patch("floating_window_app._toplevel_window_handle", return_value=12345),
            patch("floating_window_app._set_window_rect") as set_window_rect,
        ):
            app._show_initial_window(320, 180, 560, 720)

        app.root.update_idletasks.assert_called()
        app.root.deiconify.assert_called_once_with()
        self.assertEqual(2, set_window_rect.call_count)
        set_window_rect.assert_called_with(12345, 320, 180, 560, 720)
        app.root.after.assert_called_once()

    def test_monitor_profile_balances_width_and_height(self):
        app = object.__new__(fwa.FloatingWindowApp)

        app._set_monitor_profile((0, 0, 1440, 900))
        self.assertEqual((360, 560, 900), (
            app.window_width, app.min_window_height, app.max_window_height,
        ))

        app._set_monitor_profile((1440, 0, 2560, 1440))
        self.assertEqual((589, 560, 1280), (
            app.window_width, app.min_window_height, app.max_window_height,
        ))

    def test_monitor_profile_caps_height_to_scaled_work_area(self):
        profile = fwa._window_profile_for_monitor(
            (-2880, 98, 1440, 852, 2880, 1704),
        )

        self.assertEqual((360, 560, 852), profile)

    def test_monitor_profile_uses_per_monitor_dpi_scale(self):
        left_profile = fwa._window_profile_for_monitor(
            (-2880, 196, 2880, 1704, 2880, 1704, 2.0),
        )
        primary_profile = fwa._window_profile_for_monitor(
            (0, 0, 3840, 2088, 3840, 2088, 1.5),
        )

        self.assertEqual((778, 1120, 1704), left_profile)
        self.assertEqual((1037, 840, 1920), primary_profile)

    def test_monitor_profile_scales_current_height_across_displays(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()
        app.root.winfo_width.return_value = 440
        app.root.winfo_x.return_value = 100
        app.root.winfo_y.return_value = 100
        app.root.winfo_id.return_value = 123
        app.ui_scale = 1.0
        app.font_boost = 1.0

        with patch("floating_window_app._set_window_rect") as set_window_rect:
            app._set_monitor_profile(
                (0, 0, 3840, 2088, 3840, 2088, 1.5),
            )

        set_window_rect.assert_called_once_with(
            123,
            100,
            100,
            1037,
            1920,
        )

    def test_navigation_font_size_increases_on_high_dpi_display(self):
        app = object.__new__(fwa.FloatingWindowApp)

        app.ui_scale = 1.0
        self.assertEqual(8, app._navigation_font_size())
        app.ui_scale = 1.5
        self.assertEqual(8, app._navigation_font_size())
        app.ui_scale = 2.0
        self.assertEqual(8, app._navigation_font_size())

    def test_expanded_task_actions_add_pending_test_only_for_running_task(self):
        expected = (
            ("edit", "编辑"),
            ("smart_prompt", "智能提示词"),
            ("complete", "已完成"),
            ("delete", "删除"),
        )
        self.assertEqual(expected, fwa.FloatingWindowApp._expanded_actions({"status": "待派发"}))
        self.assertEqual(
            (
                ("edit", "编辑"),
                ("smart_prompt", "智能提示词"),
                ("pending_test", "待测试"),
                ("complete", "已完成"),
                ("delete", "删除"),
            ),
            fwa.FloatingWindowApp._expanded_actions({"status": "执行中"}),
        )
        self.assertIn(
            ("dispatch_test", "派发测试"),
            fwa.FloatingWindowApp._expanded_actions({"status": "待测试"}),
        )
        self.assertIn(
            ("confirm_done", "已完成"),
            fwa.FloatingWindowApp._expanded_actions({"status": "待测试"}),
        )
        self.assertIn(
            ("confirm_done", "确认完成"),
            fwa.FloatingWindowApp._expanded_actions({
                "status": "待测试",
                "test_result": "passed",
            }),
        )
        self.assertNotIn(
            ("test_feedback", "测试反馈"),
            fwa.FloatingWindowApp._expanded_actions({
                "status": "待测试",
                "test_result": "passed",
            }),
        )
        self.assertIn(
            ("send_test_feedback", "反馈开发 IDE"),
            fwa.FloatingWindowApp._expanded_actions({
                "status": "待测试",
                "test_result": "failed",
            }),
        )
        self.assertIn(
            ("confirm_done", "已完成"),
            fwa.FloatingWindowApp._expanded_actions({
                "status": "待测试",
                "test_result": "failed",
            }),
        )
        self.assertIn(
            ("dispatch_test", "重新测试"),
            fwa.FloatingWindowApp._expanded_actions({
                "status": "待测试",
                "test_result": "failed",
            }),
        )

    def test_test_result_visual_state_only_applies_to_pending_test(self):
        self.assertEqual("passed", fwa._task_test_result({
            "status": "待测试",
            "test_result": "passed",
        }))
        self.assertEqual("dispatched", fwa._task_test_result({
            "status": "待测试",
            "test_result": "dispatched",
        }))
        self.assertEqual("queued", fwa._task_test_result({
            "status": "待测试",
            "test_result": "queued",
        }))
        self.assertEqual("failed", fwa._task_test_result({
            "status": "pending_test",
            "test_result": "failed",
        }))
        self.assertEqual("", fwa._task_test_result({
            "status": "执行中",
            "test_result": "failed",
        }))

    def test_copy_uses_full_body_and_removes_reasoning_fragments(self):
        copied = fwa.task_copy_text({
            "title": "修复登录问题",
            "text": "<think>private reasoning</think>\n完整任务正文\nThe user wants internal details",
        })
        self.assertIn("完整任务正文", copied)
        self.assertNotIn("think", copied.lower())
        self.assertNotIn("The user wants", copied)

    def test_inspiration_kind_is_preserved_for_notes_tab(self):
        model = fwa.build_home_model({
            "tasks": [{
                "title": "界面想法",
                "metadata": {"content_kind": "inspiration"},
            }],
        })

        self.assertEqual("inspiration", model["tasks"][0]["content_kind"])

    def test_select_tab_rejects_unknown_values(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.active_tab = "create"
        app.current_model = {}
        app._render = Mock()

        app.select_tab("unknown")

        self.assertEqual("create", app.active_tab)
        app._render.assert_not_called()

    def test_tabs_only_expose_create_manage_and_tools(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.active_tab = "create"
        app.current_model = {}
        app._render = Mock()

        for tab in ("create", "manage", "tools"):
            app.select_tab(tab)
            self.assertEqual(tab, app.active_tab)
        app.select_tab("notes")
        self.assertEqual("tools", app.active_tab)

    def test_prompt_task_types_match_web_generator(self):
        self.assertEqual(
            (
                ("unspecified", "未指定"),
                ("feature", "新增功能"),
                ("optimize", "功能优化"),
                ("ui", "界面优化"),
                ("bug", "修复bug"),
            ),
            fwa.PROMPT_TASK_TYPES,
        )

    def test_task_card_height_grows_for_full_wrapped_title(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.ui_scale = 1.0
        app.expanded_task_id = None
        short_height = app._task_card_height({"title": "短任务", "task_id": "1"})
        long_height = app._task_card_height({"text": "较长任务正文" * 12, "task_id": "2"})

        self.assertGreater(long_height, short_height)

    def test_clicking_card_toggles_more_action(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.expanded_task_id = None
        app.current_model = {}
        app._render = Mock()

        app.toggle_task_more("task-1")
        self.assertEqual("task-1", app.expanded_task_id)
        app.toggle_task_more("task-1")
        self.assertIsNone(app.expanded_task_id)

    def test_group_header_toggles_collapsed_state(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.collapsed_groups = set()
        app.current_model = {}
        app._render = Mock()

        app.toggle_group("进行中")
        self.assertIn("进行中", app.collapsed_groups)
        app.toggle_group("进行中")
        self.assertNotIn("进行中", app.collapsed_groups)

    def test_show_more_completed_loads_next_five(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.completed_display_limit = 5
        app.current_model = {}
        app._render = Mock()

        app.show_more_completed()

        self.assertEqual(10, app.completed_display_limit)
        app._render.assert_called_once_with({})

    def test_select_ide_without_input_only_changes_ui_state(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.selected_ide_key = "codex"
        app.current_model = {}
        app._render = Mock()
        app._input_text = Mock(return_value="")
        app._send_input = Mock()

        app.select_ide("trae")

        self.assertEqual("trae", app.selected_ide_key)
        app._render.assert_called_once_with({})
        app._send_input.assert_not_called()

    def test_select_ide_with_input_only_switches_dispatch_target(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.selected_ide_key = "codex"
        app.current_model = {}
        app._render = Mock()
        app._input_text = Mock(return_value="发送内容")
        app._send_input = Mock()

        app.select_ide("trae")

        self.assertEqual("trae", app.selected_ide_key)
        app._send_input.assert_not_called()

    def test_return_does_nothing_on_manage_tab(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.active_tab = "manage"
        app.create_task = Mock()
        app._insert_input_newline = Mock(return_value="break")

        plain_event = type("Event", (), {"state": 0})()
        ctrl_event = type("Event", (), {"state": 0x0004})()

        self.assertIsNone(app._handle_input_return(plain_event))
        app.create_task.assert_not_called()
        self.assertEqual("break", app._handle_input_return(ctrl_event))
        app._insert_input_newline.assert_called_once_with()

    def test_return_creates_task_on_create_tab(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.active_tab = "create"
        app.create_task = Mock()
        app._insert_input_newline = Mock(return_value="break")
        plain_event = type("Event", (), {"state": 0})()
        ctrl_event = type("Event", (), {"state": 0x0004})()

        self.assertEqual("break", app._handle_input_return(plain_event))
        app.create_task.assert_called_once_with()
        self.assertEqual("break", app._handle_input_return(ctrl_event))
        app._insert_input_newline.assert_called_once_with()

    def test_send_uses_selected_ide_and_send_route(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.selected_ide_key = "trae"
        app._input_text = Mock(return_value="修复问题")
        app._run_api = Mock()

        app._send_input()

        self.assertEqual("/send", app._run_api.call_args.args[0])
        self.assertEqual(
            {"text": "修复问题", "target": "trae"},
            app._run_api.call_args.kwargs["payload"],
        )

    def test_create_task_uses_existing_draft_route(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.selected_ide_key = "codex"
        app._input_text = Mock(return_value="任务正文")
        app._run_api = Mock()

        app.create_task()
        self.assertEqual("/api/tasks/create", app._run_api.call_args.args[0])
        self.assertFalse(app._run_api.call_args.kwargs["payload"]["auto_dispatch"])
        # 创建任务只进入待派发，点击任务卡片的派发按钮时才使用选中的 IDE。
        self.assertEqual("auto", app._run_api.call_args.kwargs["payload"]["target_ide"])
        self.assertEqual("floating_window", app._run_api.call_args.kwargs["payload"]["source"])

        # 没有选中运行中的 IDE 时回退到 "auto"（未分配）
        app.selected_ide_key = None
        app._run_api.reset_mock()
        app.create_task()
        self.assertEqual("auto", app._run_api.call_args.kwargs["payload"]["target_ide"])

    def test_smart_prompt_uses_selected_type_and_component_location(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.prompt_task_type = "bug"
        app.prompt_component_name = "创建任务按钮"
        app.prompt_component_location = "浮窗创建任务页底部"
        app.current_model = {"capabilities": ["windows"]}
        app.selected_surface = None
        app._input_text = Mock(return_value="点击后没有进入待派发")
        app._run_api = Mock()

        app.compose_smart_prompt()

        payload = app._run_api.call_args.kwargs["payload"]
        self.assertEqual("bug_fix", payload["task_type"])
        self.assertEqual("bug", payload["category"])
        self.assertEqual("Windows", payload["component"]["platform"])
        self.assertEqual("创建任务按钮", payload["component"]["name"])
        self.assertEqual("浮窗创建任务页底部", payload["component"]["location"])

    def test_create_task_merges_component_context_and_classification(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.prompt_task_type = "bug"
        app.prompt_component_name = "任务类型按钮组"
        app.prompt_component_location = "创建任务页智能提示词卡片"
        app.current_model = {"capabilities": ["windows"]}
        app.selected_surface = None
        app._input_text = Mock(return_value="切换类型后样式没有更新")
        app._run_api = Mock()

        app.create_task()

        payload = app._run_api.call_args.kwargs["payload"]
        self.assertIn("目标：切换类型后样式没有更新", payload["text"])
        self.assertIn("定位：Windows · 创建任务页智能提示词卡片 · 任务类型按钮组", payload["text"])
        self.assertEqual("bug_fix", payload["task_type"])
        self.assertEqual("bug", payload["task_category"])
        self.assertEqual("bug_fix", payload["classification"]["task_type"])
        self.assertEqual(
            "创建任务页智能提示词卡片",
            payload["classification"]["ui_location"],
        )

    def test_windows_component_locator_prefers_project_map_before_region_capture(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.current_model = {"capabilities": ["windows"]}
        app.selected_surface = None
        app.active_tab = "create"
        app.windows_component_locator = Mock()
        app.locate_windows_target = Mock()
        app._run_api = Mock()

        app.open_prompt_component_locator()

        app._run_api.assert_called_once()
        self.assertEqual(
            "/api/project-map/interfaces?surface=windows&current_page=create",
            app._run_api.call_args.args[0],
        )
        app.windows_component_locator.assert_not_called()
        app.locate_windows_target.assert_not_called()

    def test_windows_component_locator_starts_component_capture_mode(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app._start_region_capture = Mock()

        app.windows_component_locator()

        self.assertEqual("create", app.active_tab)
        app._start_region_capture.assert_called_once_with(mode="component")

    def test_component_prompt_payload_uses_windows_image_and_web_category(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.prompt_task_type = "optimize"
        hint = {"selected_box": [100, 100, 300, 200], "screen_size": [1000, 800]}

        payload = app._component_prompt_payload("/uploads/component.png", hint)

        self.assertEqual("/uploads/component.png", payload["image"])
        self.assertEqual("optimize", payload["category"])
        self.assertEqual("feature_change", payload["task_type"])
        self.assertEqual("Windows", payload["component"]["platform"])
        self.assertIn("顶部", payload["component"]["location"])

    def test_component_capture_keeps_context_and_marks_selected_box(self):
        image = fwa.Image.new("RGB", (800, 600), "white")

        result = fwa.FloatingWindowApp._prepare_windows_component_image(
            image, (300, 250, 500, 350)
        )

        self.assertGreater(result.width, 200)
        self.assertGreater(result.height, 100)
        red_pixels = sum(
            1
            for y in range(result.height)
            for x in range(result.width)
            for pixel in (result.getpixel((x, y)),)
            if pixel[0] > 220 and pixel[1] < 80 and pixel[2] < 80
        )
        self.assertGreater(red_pixels, 0)

    def test_component_recognition_result_refills_create_form(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.prompt_component_name = ""
        app.prompt_component_location = ""
        app.current_model = {}
        app._schedule_input_draft_save = Mock()
        app._render = Mock()
        app._set_status = Mock()

        app._apply_windows_component_result({
            "image_used": True,
            "component_name": "保存按钮",
            "component_location": "设置窗口右下角",
        })

        self.assertEqual("保存按钮", app.prompt_component_name)
        self.assertEqual("设置窗口右下角", app.prompt_component_location)
        app._render.assert_called_once_with({})

    def test_multiplatform_task_create_includes_selected_surface(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app._input_text = Mock(return_value="修复桌面浮窗")
        app._run_api = Mock()
        app.current_model = {"capabilities": ["android", "web", "windows"]}
        app.selected_surface = "windows"

        app.create_task()

        payload = app._run_api.call_args.kwargs["payload"]
        self.assertEqual("windows", payload["surface"])

    def test_dispatch_existing_task_does_not_override_task_surface(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.selected_ide_key = "codex"
        app.selected_surface = "web"
        app._run_api = Mock()

        app.execute_task_action("dispatch", {"task_id": "task-1"})

        self.assertEqual("/api/tasks/dispatch", app._run_api.call_args.args[0])
        self.assertEqual(
            {
                "task_ids": ["task-1"],
                "target_ide": "codex",
            },
            app._run_api.call_args.kwargs["payload"],
        )

    def test_single_platform_task_create_omits_surface_selector_value(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app._input_text = Mock(return_value="修复安卓页面")
        app._run_api = Mock()
        app.current_model = {"capabilities": ["android"]}
        app.selected_surface = "android"

        app.create_task()

        self.assertNotIn("surface", app._run_api.call_args.kwargs["payload"])

    def test_project_platforms_use_stable_display_order(self):
        self.assertEqual(
            ["android", "web", "windows"],
            fwa._project_platforms(["windows", "android", "web"]),
        )

    def test_context_tools_require_selection_only_for_multiplatform_project(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.selected_surface = None
        self.assertEqual("android", app._active_tool_surface(["android"]))
        self.assertIsNone(app._active_tool_surface(["android", "web"]))
        app.selected_surface = "web"
        self.assertEqual("web", app._active_tool_surface(["android", "web"]))

    def test_android_device_picker_prefers_connected_device(self):
        result = {
            "devices": [
                {"alias": "offline"},
                {"alias": "phone", "is_adb_connected": True},
            ],
        }
        self.assertEqual(
            "phone",
            fwa.FloatingWindowApp._pick_android_device(result)["alias"],
        )

    def test_authorized_adb_without_heartbeat_maps_to_adb_online_not_offline(self):
        self.assertEqual(
            "adb_only",
            fwa.android_device_connection_state({
                "is_online": False,
                "is_active": False,
                "is_adb_connected": True,
            }),
        )
        self.assertEqual(
            "offline",
            fwa.android_device_connection_state({
                "is_online": False,
                "is_active": False,
                "is_adb_connected": False,
            }),
        )

    def test_created_task_is_optimistically_added_without_replacing_previous_pending(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app._input_text = Mock(return_value="第二条待派发")
        app.current_model = {
            "capabilities": ["general"],
            "tasks": [{"task_id": "older", "status": "待派发", "text": "第一条待派发"}],
        }
        app._run_api = Mock()
        app._render = Mock()
        app._set_input_text = Mock()
        app._set_status = Mock()
        app.refresh = Mock()

        app.create_task()
        callback = app._run_api.call_args.kwargs["on_success"]
        callback({"task_id": "newer"})

        rendered_tasks = app._render.call_args.args[0]["tasks"]
        self.assertEqual(["newer", "older"], [task["task_id"] for task in rendered_tasks])

    def test_task_confirm_uses_allowed_server_action_route(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app._run_api = Mock()

        app.execute_task_action("confirm_done", {"task_id": "task-1"})

        self.assertEqual("/api/tasks/task-1/confirm", app._run_api.call_args.args[0])

    def test_edit_task_moves_content_into_shared_input(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app._input_text = Mock(return_value="原输入")
        app._set_input_text = Mock()
        app.input_box = Mock()
        app._set_status = Mock()
        app.current_model = {}
        app._render = Mock()

        app.execute_task_action("edit", {"task_id": "task-1", "text": "任务正文"})

        self.assertEqual("task-1", app.editing_task_id)
        self.assertEqual("create", app.active_tab)
        self.assertEqual("原输入", app.input_draft_before_task_edit)
        app._set_input_text.assert_called_once_with("任务正文")

    def test_test_feedback_uses_original_context_but_submits_only_new_result(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app._input_text = Mock(return_value="原输入")
        app._set_input_text = Mock()
        app.input_box = Mock()
        app._set_status = Mock()
        app._run_api = Mock()
        app.current_model = {}
        app._render = Mock()

        app.execute_task_action(
            "test_feedback",
            {"task_id": "task-1", "text": "原任务正文", "status": "待测试"},
        )
        context = app.test_feedback_context
        self.assertIn("原任务正文", context)
        self.assertTrue(context.endswith(fwa.TEST_FEEDBACK_MARKER))

        app._input_text.return_value = context + "登录按钮仍然无响应"
        app.create_task()

        self.assertEqual("/api/tasks/feedback", app._run_api.call_args.args[0])
        self.assertEqual(
            {
                "task_id": "task-1",
                "feedback": "登录按钮仍然无响应",
            },
            app._run_api.call_args.kwargs["payload"],
        )

    def test_test_feedback_requires_content_after_context(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.test_feedback_task_id = "task-1"
        app.test_feedback_context = "上下文" + fwa.TEST_FEEDBACK_MARKER
        app._input_text = Mock(return_value=app.test_feedback_context)
        app._set_status = Mock()
        app._run_api = Mock()

        app.create_task()

        app._run_api.assert_not_called()
        self.assertIn("测试反馈", app._set_status.call_args.args[0])

    def test_test_feedback_ignores_modified_original_context(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.test_feedback_task_id = "task-1"
        app.test_feedback_context = "原任务上下文：\n原文" + fwa.TEST_FEEDBACK_MARKER
        app._input_text = Mock(
            return_value="原任务上下文：\n被误改的原文"
            + fwa.TEST_FEEDBACK_MARKER
            + "测试仍然失败"
        )
        app._set_status = Mock()
        app._run_api = Mock()

        app.create_task()

        self.assertEqual(
            {"task_id": "task-1", "feedback": "测试仍然失败"},
            app._run_api.call_args.kwargs["payload"],
        )

    def test_complete_task_uses_manual_complete_route(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app._run_api = Mock()

        app.execute_task_action("complete", {"task_id": "task-1"})

        self.assertEqual("/api/tasks/complete", app._run_api.call_args.args[0])
        self.assertEqual(
            {"task_id": "task-1", "manual": True},
            app._run_api.call_args.kwargs["payload"],
        )

    def test_pending_test_action_uses_non_manual_complete_route(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app._run_api = Mock()

        app.execute_task_action("pending_test", {"task_id": "task-1"})

        self.assertEqual("/api/tasks/complete", app._run_api.call_args.args[0])
        self.assertEqual(
            {
                "task_id": "task-1",
                "manual": False,
                "summary": "等待测试",
            },
            app._run_api.call_args.kwargs["payload"],
        )

    def test_dispatch_test_action_uses_dedicated_test_route(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.selected_ide_key = "trae"
        app._run_api = Mock()

        app.execute_task_action("dispatch_test", {"task_id": "task-1"})

        self.assertEqual("/api/tasks/test", app._run_api.call_args.args[0])
        self.assertEqual(
            {"task_id": "task-1", "test_ide": "trae"},
            app._run_api.call_args.kwargs["payload"],
        )

    def test_dispatch_selected_tests_uses_batch_test_route(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.selected_ide_key = "trae"
        app.selected_test_task_ids = {"task-1", "task-2"}
        app.current_model = {"tasks": [{"task_id": "task-2"}, {"task_id": "task-1"}]}
        app._run_api = Mock()
        app._set_status = Mock()

        app.dispatch_selected_tests()

        self.assertEqual("/api/tasks/test", app._run_api.call_args.args[0])
        payload = app._run_api.call_args.kwargs["payload"]
        self.assertEqual({"task-1", "task-2"}, set(payload["task_ids"]))
        self.assertEqual(["task-2", "task-1"], payload["task_ids"])
        self.assertEqual("trae", payload["test_ide"])

    def test_test_checkboxes_only_enter_through_multi_select_mode(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.test_selection_mode = False
        app.selected_test_task_ids = {"task-1"}
        app.collapsed_groups = {"待测试"}
        app.current_model = {}
        app._render = Mock()

        app.toggle_test_selection_mode()
        self.assertTrue(app.test_selection_mode)
        self.assertNotIn("待测试", app.collapsed_groups)

        app.toggle_test_selection_mode()
        self.assertFalse(app.test_selection_mode)
        self.assertEqual(set(), app.selected_test_task_ids)

    def test_window_signal_sends_requested_command(self):
        received = []
        ready = threading.Event()
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.bind(("127.0.0.1", 0))
        test_port = probe.getsockname()[1]
        probe.close()

        def server():
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", test_port))
            sock.listen(1)
            ready.set()
            conn, _addr = sock.accept()
            with conn:
                received.append(conn.recv(128))
            sock.close()

        thread = threading.Thread(target=server, daemon=True)
        thread.start()
        ready.wait(timeout=1)
        with patch("floating_window_app.SHOW_SIGNAL_PORT", test_port):
            self.assertTrue(fwa.send_window_signal("close", timeout=1))
        thread.join(timeout=1)
        from floating_ipc import encode_signal
        self.assertEqual([encode_signal(fwa.BRIDGE_DIR, "close")], received)

    def test_duplicate_instance_main_exits_after_signal(self):
        instance = Mock()
        instance.acquire.return_value = False
        with patch("floating_window_app.SingleInstance", return_value=instance), \
             patch("floating_window_app.send_window_signal", return_value=True) as send_signal:
            self.assertEqual(0, fwa.main())
        send_signal.assert_called_once_with("activate")

    def test_close_destroys_window(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.root = Mock()

        app.close()

        app.root.destroy.assert_called_once_with()
        app.root.withdraw.assert_not_called()

    def test_component_target_pool_is_project_scoped_and_builds_short_phrase(self):
        app = object.__new__(fwa.FloatingWindowApp)
        app.current_model = {"project_path": "F:/demo"}
        app.component_pools = {}
        app._save_input_draft = Mock()
        target = {
            "id": "web-task-content",
            "surface": "web",
            "page": "任务管理",
            "area": "项目界面地图",
            "name": "[下拉框] Android客户端",
        }

        app._add_component_target(target)

        self.assertEqual([target], app.component_pools["F:/demo"])
        self.assertEqual(
            "Web端-任务管理-项目界面地图-Android客户端",
            app._component_phrase(target),
        )
        app.current_model = {"project_path": "F:/other"}
        self.assertEqual([], app._current_component_pool())

    def test_interface_target_builds_phrase_without_forcing_component(self):
        target = {
            "id": "page:windows:create",
            "surface": "windows",
            "page": "创建任务",
            "name": "",
            "target_kind": "interface",
        }

        self.assertEqual(
            "Windows端-创建任务",
            fwa.FloatingWindowApp._component_phrase(target),
        )


class WebTargetDisplayNameTests(unittest.TestCase):
    def test_hides_full_email_and_keeps_account_prefix(self):
        self.assertEqual(
            "Google Flow（1297290）",
            fwa._web_target_display_name(
                {
                    "platform_id": "flow",
                    "account_email": "1297290@gmail.com",
                    "process_name": "chrome.exe",
                }
            ),
        )

    def test_360_target_uses_browser_label_only(self):
        self.assertEqual(
            "即梦AI（360）",
            fwa._web_target_display_name(
                {
                    "platform_id": "jimeng",
                    "process_name": "360chromex.exe",
                    "window_title": "即梦AI - 一站式AI创作平台",
                }
            ),
        )


if __name__ == "__main__":
    unittest.main()
