import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import media_watcher


class Rect:
    def __init__(self, left=10, top=20, right=410, bottom=80):
        self.left = left
        self.top = top
        self.right = right
        self.bottom = bottom


class ValuePattern:
    def __init__(self, value=""):
        self.Value = value

    def SetValue(self, value):
        self.Value = value


class EditControl:
    ControlTypeName = "EditControl"
    ClassName = "prompt-editor"
    Name = "Prompt"
    BoundingRectangle = Rect()

    def __init__(self):
        self.pattern = ValuePattern()

    def GetValuePattern(self):
        return self.pattern

    def SetFocus(self):
        return None

    def Click(self):
        return None


class MediaWatcherWebDispatchTests(unittest.TestCase):
    def test_extension_launch_url_replaces_repeated_target_marker(self):
        self.assertEqual(
            "https://chatgpt.com/images#view=generated&aidelink_target=target_chatgpt_profile_9",
            media_watcher._extension_launch_url(
                "https://chatgpt.com/images#aidelink_target=old&view=generated&aidelink_target=old2",
                "target_chatgpt_profile_9",
            ),
        )

    def test_open_exact_profile_skips_stale_extension_and_cdp_waits(self):
        target = {
            "id": "target_doubao_profile_12",
            "launch_url": "https://www.doubao.com/chat/",
            "account_key": "extension:stale:www.doubao.com",
            "browser_instance_id": "stale",
            "browser_user_data_dir": "C:/Chrome/User Data",
            "browser_profile_directory": "Profile 12",
            "cdp_port": 9226,
            "hwnd": 0,
        }
        fake_commands = SimpleNamespace(is_web_target_extension_live=lambda *_args, **_kwargs: False)
        fake_cdp = SimpleNamespace(
            navigate_to_url=Mock(side_effect=AssertionError("stale CDP must not delay exact-profile launch")),
        )

        with patch.dict(sys.modules, {
            "routes.web_injection_command_routes": fake_commands,
            "cdp_browser": fake_cdp,
        }), patch.object(
            media_watcher,
            "dispatch_via_web_extension",
            side_effect=AssertionError("offline extension must not be awaited"),
        ), patch.object(media_watcher, "_launch_target_browser", return_value=True) as launch:
            result = media_watcher.open_target_page(target)

        self.assertTrue(result["ok"])
        launch.assert_called_once_with(target, "target_doubao_profile_12")

    def test_open_live_extension_inspects_existing_account_without_focus_marker(self):
        target = {
            "id": "target_doubao_profile_12",
            "launch_url": "https://www.doubao.com/chat/",
            "account_key": "extension:live:www.doubao.com",
            "browser_instance_id": "live",
            "browser_user_data_dir": "C:/Chrome/User Data",
            "browser_profile_directory": "Profile 12",
        }
        fake_commands = SimpleNamespace(is_web_target_extension_live=lambda *_args, **_kwargs: True)

        with patch.dict(sys.modules, {"routes.web_injection_command_routes": fake_commands}), patch.object(
            media_watcher,
            "dispatch_via_web_extension",
            return_value={"ok": True, "details": {"focused": True}},
        ) as dispatch, patch.object(
            media_watcher,
            "_launch_target_browser",
            side_effect=AssertionError("live extension should focus the existing account tab"),
        ):
            result = media_watcher.open_target_page(target)

        self.assertTrue(result["ok"])
        dispatch.assert_called_once()
        self.assertEqual("inspect", dispatch.call_args.kwargs["action"])
        self.assertEqual("", dispatch.call_args.kwargs["prompt"])

    def test_open_live_extension_failure_does_not_spawn_duplicate_profile(self):
        target = {
            "id": "target_chatgpt_profile_9",
            "launch_url": "https://chatgpt.com/images",
            "account_key": "extension:live:chatgpt.com",
            "browser_instance_id": "live",
            "browser_user_data_dir": "C:/Chrome/User Data",
            "browser_profile_directory": "Profile 9",
        }
        fake_commands = SimpleNamespace(is_web_target_extension_live=lambda *_args, **_kwargs: True)

        with patch.dict(sys.modules, {"routes.web_injection_command_routes": fake_commands}), patch.object(
            media_watcher,
            "dispatch_via_web_extension",
            return_value={"ok": False, "error": "页面正在导航"},
        ) as dispatch, patch.object(
            media_watcher,
            "_launch_target_browser",
            side_effect=AssertionError("online extension failure must not spawn a duplicate profile"),
        ) as launch:
            result = media_watcher.open_target_page(target)

        self.assertFalse(result["ok"])
        self.assertIn("已阻止重复打开", result["error"])
        dispatch.assert_called_once()
        launch.assert_not_called()

    def test_extension_registered_short_chinese_title_matches_open_browser_page(self):
        target = {
            "id": "web_doubao",
            "name": "豆包 - 字节跳动旗下 AI 智能助手",
            "window_title": "豆包 - 字节跳动旗下 AI 智能助手",
            "launch_url": "https://www.doubao.com/chat/",
            "platform_config_id": "auto_doubao_com",
            "process_name": "",
            "hwnd": 0,
            "cdp_port": None,
        }

        self.assertIn("豆包", media_watcher._target_page_tokens(target))
        self.assertTrue(media_watcher._target_window_matches_page(
            target,
            "豆包 - 字节跳动旗下 AI 智能助手 - Google Chrome",
        ))

    def test_smart_focus_prefers_live_bound_extension_page(self):
        fake_windows = SimpleNamespace(getAllWindows=Mock(side_effect=AssertionError("native lookup should not run")))
        fake_inject = SimpleNamespace(
            activate_window=Mock(),
            _send_key_combination=Mock(),
            find_window_by_aliases=Mock(),
        )
        fake_commands = SimpleNamespace(
            is_web_target_extension_live=lambda *_args, **_kwargs: True,
        )
        target = {
            "id": "web_doubao",
            "platform_config_id": "auto_doubao_com",
            "focus_strategy": "auto",
            "focus_test_verify_text": True,
        }

        with patch.dict(sys.modules, {
            "pyautogui": SimpleNamespace(),
            "pygetwindow": fake_windows,
            "inject_to_ide": fake_inject,
            "routes.web_injection_command_routes": fake_commands,
        }), patch.object(
            media_watcher,
            "dispatch_via_web_extension",
            return_value={"ok": True, "details": {"focused": True}},
        ) as dispatch:
            result = media_watcher.test_focus_web_target(target)

        self.assertTrue(result["ok"])
        self.assertIn("Web 扩展", result["message"])
        dispatch.assert_called_once()

    def test_extension_inject_and_send_reports_dispatch_and_increments_count(self):
        responses = [
            {"ok": True, "command_id": "cmd-1"},
            {"ok": True, "status": "done", "details": {"promptInjected": True}},
        ]
        target = {"id": "web_doubao", "daily_count": 2}

        with patch.object(
            media_watcher,
            "_web_command_request",
            side_effect=responses,
        ), patch.object(
            media_watcher,
            "_increment_target_daily_count",
            return_value=3,
        ) as increment:
            result = media_watcher.dispatch_via_web_extension(
                target,
                prompt="shot prompt",
                action="inject_and_send",
                allow_auto_open=False,
            )

        self.assertTrue(result["ok"])
        self.assertIn("派发完成", result["message"])
        self.assertEqual(3, result["daily_count"])
        increment.assert_called_once_with("web_doubao")

    def test_staged_or_unconfirmed_extension_prompt_does_not_consume_daily_count(self):
        target = {"id": "dola-free", "daily_count": 0}
        for action, details in [
            ("inject", {"promptInjected": True, "image": {"verified": True}}),
            ("inject_and_send", {"promptInjected": True, "sendSuppressed": True}),
            ("inject_and_send", {"promptInjected": True, "sendConfirmed": False}),
        ]:
            with self.subTest(action=action, details=details), patch.object(
                media_watcher, "_web_command_request", side_effect=[
                    {"ok": True, "command_id": "cmd-stage"},
                    {"ok": True, "status": "done", "details": details},
                ],
            ), patch.object(media_watcher, "_increment_target_daily_count") as increment:
                result = media_watcher.dispatch_via_web_extension(
                    target, prompt="actual script", action=action, allow_auto_open=False,
                )
                self.assertTrue(result["ok"])
                self.assertEqual(0, result["daily_count"])
                increment.assert_not_called()

    def test_extension_deduplicates_same_image_content_with_different_paths(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            first = Path(temp_dir) / "shot-reference.png"
            second = Path(temp_dir) / "semantic-copy.png"
            first.write_bytes(b"same-image-content")
            second.write_bytes(b"same-image-content")
            responses = [
                {"ok": True, "command_id": "cmd-dedupe"},
                {"ok": True, "status": "done", "details": {"promptInjected": True}},
            ]
            with patch.object(media_watcher, "_web_command_request", side_effect=responses) as request, patch.object(
                media_watcher,
                "_increment_target_daily_count",
                return_value=1,
            ):
                result = media_watcher.dispatch_via_web_extension(
                    {"id": "web_doubao"},
                    prompt="shot prompt",
                    image_path=str(second),
                    image_paths=[str(first), str(second)],
                    action="inject_and_send",
                    allow_auto_open=False,
                )

        self.assertTrue(result["ok"])
        payload = request.call_args_list[0].args[1]
        self.assertEqual([str(first)], payload["image_paths"])

    def test_missing_page_mode_reports_injected_without_claiming_it_was_sent(self):
        responses = [
            {"ok": True, "command_id": "cmd-manual-send"},
            {
                "ok": True,
                "status": "done",
                "details": {
                    "promptInjected": True,
                    "sendSuppressed": True,
                    "sendSuppressedReason": "页面准备条件未满足，内容已注入但未自动发送",
                },
            },
        ]
        target = {"id": "web_enterprise", "daily_count": 0}

        with patch.object(
            media_watcher,
            "_web_command_request",
            side_effect=responses,
        ), patch.object(
            media_watcher,
            "_increment_target_daily_count",
            return_value=1,
        ):
            result = media_watcher.dispatch_via_web_extension(
                target,
                prompt="shot prompt",
                action="inject_and_send",
                allow_auto_open=False,
            )

        self.assertTrue(result["ok"])
        self.assertIn("已注入但未自动发送", result["message"])
        self.assertNotIn("派发完成", result["message"])
        self.assertTrue(result["details"]["sendSuppressed"])

    def test_missing_file_input_pastes_image_into_exact_page_then_injects_prompt(self):
        responses = [
            {"ok": True, "command_id": "cmd-with-image"},
            {"ok": True, "status": "failed", "error": "IMAGE_UPLOAD_CONTROL_UNAVAILABLE"},
            {"ok": True, "command_id": "cmd-inspect"},
            {"ok": True, "status": "done", "details": {"matched": {"tag": "div"}}},
            {"ok": True, "command_id": "cmd-prompt-only"},
            {"ok": True, "status": "done", "details": {"promptInjected": True}},
        ]
        target = {
            "id": "target_enterprise",
            "web_page_id": "page_profile_10_v248",
            "daily_count": 0,
        }
        send_key = Mock(return_value=True)
        fake_inject = SimpleNamespace(_send_key_combination=send_key)

        with patch.dict(sys.modules, {"inject_to_ide": fake_inject}), patch.object(
            media_watcher,
            "_web_command_request",
            side_effect=responses,
        ) as request, patch.object(
            media_watcher,
            "_increment_target_daily_count",
            return_value=1,
        ), patch.object(
            media_watcher,
            "set_image_to_clipboard",
            return_value=True,
        ) as clipboard, patch.object(
            media_watcher.time,
            "sleep",
        ):
            result = media_watcher.dispatch_via_web_extension(
                target,
                prompt="shot prompt",
                image_path="C:/shot.png",
                action="inject_and_send",
                allow_auto_open=False,
                generation_type="video",
            )

        self.assertTrue(result["ok"])
        self.assertTrue(result["details"]["sendSuppressed"])
        self.assertTrue(result["details"]["image"]["injected"])
        self.assertEqual("clipboard_paste", result["details"]["image"]["method"])
        self.assertIn("提示词已注入但未自动发送", result["message"])
        first_payload = request.call_args_list[0].args[1]
        inspect_payload = request.call_args_list[2].args[1]
        retry_payload = request.call_args_list[4].args[1]
        self.assertEqual("inject_and_send", first_payload["action"])
        self.assertEqual("page_profile_10_v248", first_payload["page_id"])
        self.assertEqual(["C:/shot.png"], first_payload["image_paths"])
        self.assertEqual("inspect", inspect_payload["action"])
        self.assertEqual("page_profile_10_v248", inspect_payload["page_id"])
        self.assertEqual("inject", retry_payload["action"])
        self.assertEqual("page_profile_10_v248", retry_payload["page_id"])
        self.assertEqual([], retry_payload["image_paths"])
        clipboard.assert_called_once_with("C:/shot.png")
        send_key.assert_called_once_with(0x11, 0x56)

    def test_video_generation_type_reaches_extension_queue(self):
        responses = [
            {"ok": True, "command_id": "cmd-video"},
            {"ok": True, "status": "done", "details": {"videoMode": {"clicked": True}}},
        ]
        with patch.object(media_watcher, "_web_command_request", side_effect=responses) as request:
            result = media_watcher.dispatch_via_web_extension(
                {"id": "web_doubao"},
                prompt="生成视频",
                action="inject_and_send",
                allow_auto_open=False,
                generation_type="video",
            )

        self.assertTrue(result["ok"])
        enqueue_payload = request.call_args_list[0].args[1]
        self.assertEqual("video", enqueue_payload["generation_type"])

    def test_plugin_target_without_cdp_skips_default_port_and_uses_uia(self):
        fake_window = SimpleNamespace(_hWnd=123, title="豆包 - Google Chrome")
        fake_inject = SimpleNamespace(
            activate_window=Mock(),
            _send_key_combination=Mock(),
            find_window_by_aliases=Mock(),
        )
        fake_commands = SimpleNamespace(
            is_web_target_extension_live=lambda *_args, **_kwargs: False,
        )
        fake_cdp = SimpleNamespace(
            focus_prompt=Mock(side_effect=AssertionError("unconfigured CDP must not be used")),
        )
        target = {
            "id": "web_doubao",
            "platform_config_id": "auto_doubao_com",
            "focus_strategy": "semantic",
            "window_title": "豆包",
            "cdp_port": None,
        }

        with patch.dict(sys.modules, {
            "pyautogui": SimpleNamespace(),
            "pygetwindow": SimpleNamespace(getAllWindows=lambda: [fake_window]),
            "inject_to_ide": fake_inject,
            "routes.web_injection_command_routes": fake_commands,
            "cdp_browser": fake_cdp,
        }), patch.object(
            media_watcher,
            "_resolve_platform_target_window",
            return_value=(fake_window, ""),
        ), patch.object(
            media_watcher,
            "_wait_for_target_page",
            return_value=True,
        ), patch.object(
            media_watcher,
            "dispatch_via_web_accessibility",
            return_value={"ok": True, "message": "UIA focused"},
        ) as uia, patch.object(media_watcher.time, "sleep"):
            result = media_watcher.test_focus_web_target(target)

        self.assertTrue(result["ok"])
        uia.assert_called_once()
        fake_cdp.focus_prompt.assert_not_called()

    def test_360_profile_match_accepts_only_the_saved_window_handle(self):
        def set_pid(_hwnd, pid_ptr):
            pid_ptr._obj.value = 4400

        fake_user32 = SimpleNamespace(GetWindowThreadProcessId=set_pid)
        fake_process = SimpleNamespace(
            name=lambda: "360chromex.exe",
            cmdline=lambda: ["360chromex.exe"],
        )
        fake_auto = SimpleNamespace(ControlFromHandle=Mock(side_effect=RuntimeError("no UIA title")))
        target = {
            "hwnd": 101,
            "process_name": "360chromex.exe",
            "cdp_port": 9275,
            "account_email": "account@example.com",
        }

        with patch.dict(sys.modules, {"uiautomation": fake_auto}), patch.object(
            media_watcher.ctypes,
            "windll",
            SimpleNamespace(user32=fake_user32),
        ), patch.object(media_watcher.psutil, "Process", return_value=fake_process):
            self.assertTrue(media_watcher._target_window_matches_profile(target, 101))
            self.assertFalse(media_watcher._target_window_matches_profile(target, 202))

    def test_formal_dispatch_queues_exact_target_during_transient_heartbeat_gap(self):
        fake_inject = SimpleNamespace(
            robust_copy=Mock(),
            _send_key_combination=Mock(),
            activate_window=Mock(),
            find_window_by_aliases=Mock(),
        )
        target = {
            "id": "pixverse-1",
            "platform_config_id": "pixverse",
            "platform_id": "pixverse",
            "focus_strategy": "physical",
            "process_name": "360chromex.exe",
        }
        fake_commands = SimpleNamespace(is_web_target_extension_live=lambda *_args, **_kwargs: False)

        with patch.dict(sys.modules, {
            "pyautogui": SimpleNamespace(),
            "inject_to_ide": fake_inject,
            "routes.web_injection_command_routes": fake_commands,
        }), patch.object(
            media_watcher,
            "dispatch_via_web_extension",
            return_value={"ok": False, "error": "浏览器插件等待超时"},
        ) as dispatch:
            result = media_watcher.inject_to_native_target(
                target,
                prompt="shot prompt",
                allow_native_fallback=False,
            )

        self.assertFalse(result["ok"])
        self.assertIn("浏览器插件等待超时", result["error"])
        dispatch.assert_called_once()
        self.assertEqual(dispatch.call_args.kwargs["timeout_sec"], 45.0)

    def test_multi_reference_dispatch_waits_for_upload_acknowledgement(self):
        fake_inject = SimpleNamespace(
            robust_copy=Mock(), _send_key_combination=Mock(),
            activate_window=Mock(), find_window_by_aliases=Mock(),
        )
        target = {
            "id": "dola-free", "platform_id": "dola", "platform_config_id": "dola",
            "focus_strategy": "physical",
            "process_name": "chrome.exe", "multi_reference": True,
        }
        fake_commands = SimpleNamespace(is_web_target_extension_live=lambda *_args, **_kwargs: True)
        with patch.dict(sys.modules, {
            "pyautogui": SimpleNamespace(),
            "inject_to_ide": fake_inject,
            "routes.web_injection_command_routes": fake_commands,
        }), patch.object(media_watcher, "dispatch_via_web_extension", return_value={
            "ok": False, "error": "acknowledgement pending",
        }) as dispatch:
            media_watcher.inject_to_native_target(
                target, prompt="actual script", image_paths=[f"ref-{i}.png" for i in range(5)],
                auto_send=True, allow_native_fallback=False,
            )
        self.assertEqual(dispatch.call_args.kwargs["timeout_sec"], 130.0)

    def test_extension_success_without_image_acknowledgement_is_rejected(self):
        fake_inject = SimpleNamespace(
            robust_copy=Mock(),
            _send_key_combination=Mock(),
            activate_window=Mock(),
            find_window_by_aliases=Mock(),
        )
        target = {
            "id": "pixverse-1",
            "platform_config_id": "pixverse",
            "platform_id": "pixverse",
            "focus_strategy": "physical",
            "process_name": "360chromex.exe",
        }
        fake_commands = SimpleNamespace(is_web_target_extension_live=lambda *_args, **_kwargs: True)

        with patch.dict(sys.modules, {
            "pyautogui": SimpleNamespace(),
            "inject_to_ide": fake_inject,
            "routes.web_injection_command_routes": fake_commands,
        }), patch.object(
            media_watcher,
            "dispatch_via_web_extension",
            return_value={"ok": True, "details": {}},
        ):
            result = media_watcher.inject_to_native_target(
                target,
                prompt="shot prompt",
                image_path="C:/shot.png",
                allow_native_fallback=False,
            )

        self.assertFalse(result["ok"])
        self.assertIn("未确认参考图已上传", result["error"])

    def test_missing_image_control_keeps_prompt_injected_for_manual_send(self):
        fake_inject = SimpleNamespace(
            robust_copy=Mock(),
            _send_key_combination=Mock(),
            activate_window=Mock(),
            find_window_by_aliases=Mock(),
        )
        target = {
            "id": "doubao-enterprise",
            "platform_config_id": "doubao",
            "platform_id": "doubao",
            "focus_strategy": "physical",
            "process_name": "chrome.exe",
        }
        fake_commands = SimpleNamespace(is_web_target_extension_live=lambda *_args, **_kwargs: False)
        details = {
            "promptInjected": True,
            "sendSuppressed": True,
            "image": {"requested": True, "injected": False, "skipped": True},
        }

        with patch.dict(sys.modules, {
            "pyautogui": SimpleNamespace(),
            "inject_to_ide": fake_inject,
            "routes.web_injection_command_routes": fake_commands,
        }), patch.object(
            media_watcher,
            "dispatch_via_web_extension",
            return_value={"ok": True, "message": "已注入", "details": details},
        ):
            result = media_watcher.inject_to_native_target(
                target,
                prompt="shot prompt",
                image_path="C:/shot.png",
                auto_send=True,
                allow_native_fallback=False,
            )

        self.assertTrue(result["ok"])
        self.assertTrue(result["details"]["sendSuppressed"])

    def test_profile_match_fails_closed_for_another_dreamina_profile(self):
        def set_pid(_hwnd, pid_ptr):
            pid_ptr._obj.value = 23172

        fake_user32 = SimpleNamespace(GetWindowThreadProcessId=set_pid)
        fake_process = SimpleNamespace(cmdline=lambda: [
            "chrome.exe",
            "--remote-debugging-port=9225",
            "--profile-directory=Profile 11",
        ])
        fake_auto = SimpleNamespace(ControlFromHandle=Mock(side_effect=RuntimeError("no UIA title")))
        target = {
            "browser_profile_directory": "Profile 9",
            "cdp_port": 9231,
            "account_email": "9920118@gmail.com",
        }

        with patch.dict(sys.modules, {"uiautomation": fake_auto}), patch.object(
            media_watcher.ctypes,
            "windll",
            SimpleNamespace(user32=fake_user32),
        ), patch.object(media_watcher.psutil, "Process", return_value=fake_process):
            self.assertFalse(media_watcher._target_window_matches_profile(target, 460440))
            self.assertTrue(media_watcher._target_window_matches_profile({
                **target,
                "browser_profile_directory": "Profile 11",
                "cdp_port": 9225,
            }, 460440))

    def test_launcher_uses_saved_cdp_port_and_portable_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            chrome_dir = Path(tmp) / "Chrome"
            executable = chrome_dir / "Application" / "360chromex.exe"
            executable.parent.mkdir(parents=True)
            executable.touch()
            (chrome_dir / "User Data").mkdir()
            target = {
                "browser_executable": str(executable),
                "browser_profile_directory": "Default",
                "cdp_port": 9275,
                "launch_url": "https://jimeng.jianying.com/ai-tool/home?type=video",
            }

            with patch.object(media_watcher.subprocess, "Popen") as popen:
                self.assertTrue(media_watcher._launch_target_browser(target))

        args = popen.call_args.args[0]
        self.assertIn("--remote-debugging-port=9275", args)
        self.assertIn(f"--user-data-dir={chrome_dir / 'User Data'}", args)
        self.assertIn("--profile-directory=Default", args)

    def test_launcher_loads_the_migrated_aidelink_extension(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            extension_dir = repo_root / "tools" / "aidelink-ide-extension"
            extension_dir.mkdir(parents=True)
            target = {
                "browser_executable": "browser.exe",
                "browser_profile_directory": "Profile 2",
                "launch_url": "https://example.test/",
            }

            with patch.object(media_watcher, "__file__", str(repo_root / "server" / "media_watcher.py")), patch.object(
                media_watcher.subprocess, "Popen"
            ) as popen:
                self.assertTrue(media_watcher._launch_target_browser(target))

            args = popen.call_args.args[0]
            self.assertIn(f"--load-extension={extension_dir}", args)
            self.assertIn("--profile-directory=Profile 2", args)

    def test_flow_launcher_requires_exact_profile_and_skips_extension(self):
        target = {
            "id": "flow-1",
            "platform_config_id": "flow",
            "process_name": "chrome.exe",
            "browser_executable": "C:/Chrome/chrome.exe",
            "browser_user_data_dir": "C:/Chrome/User Data",
            "browser_profile_directory": "Profile 7",
            "launch_url": "https://labs.google/fx/tools/flow/project/1",
        }
        with patch.object(media_watcher.subprocess, "Popen") as popen:
            self.assertTrue(media_watcher._launch_target_browser(target))
        args = popen.call_args.args[0]
        self.assertIn("--user-data-dir=C:/Chrome/User Data", args)
        self.assertIn("--profile-directory=Profile 7", args)
        self.assertFalse(any(value.startswith("--load-extension=") for value in args))

    def test_stale_unbound_flow_target_fails_closed(self):
        target = {
            "id": "flow-1",
            "hwnd": 999,
            "platform_config_id": "flow",
            "process_name": "chrome.exe",
        }
        with patch.dict(sys.modules, {"uiautomation": SimpleNamespace()}), patch.object(
            media_watcher,
            "_uia_browser_windows",
            return_value={},
        ), patch.object(media_watcher, "_launch_target_uia_window") as launch:
            result = media_watcher.dispatch_via_web_accessibility(
                target,
                prompt="shot prompt",
            )
        self.assertFalse(result["ok"])
        self.assertIn("错误账号", result["error"])
        launch.assert_not_called()

    def test_uia_value_write_does_not_need_global_select_all(self):
        control = EditControl()
        with patch.object(media_watcher.time, "sleep"):
            self.assertTrue(media_watcher._uia_set_prompt_value(control, "shot prompt"))
        self.assertEqual("shot prompt", control.pattern.Value)

    def test_focus_verification_rejects_page_document(self):
        control = EditControl()
        document = SimpleNamespace(
            ControlTypeName="DocumentControl",
            BoundingRectangle=Rect(),
        )
        fake_auto = SimpleNamespace(GetFocusedControl=lambda: document)
        window = SimpleNamespace(NativeWindowHandle=123)
        fake_user32 = SimpleNamespace(SetForegroundWindow=lambda _hwnd: True)
        with patch.dict(sys.modules, {"uiautomation": fake_auto}), patch.object(
            media_watcher.ctypes,
            "windll",
            SimpleNamespace(user32=fake_user32),
        ), patch.object(media_watcher.time, "sleep"):
            self.assertFalse(
                media_watcher._uia_focus_prompt_control(window, control)
            )

    def test_black_flow_client_triggers_one_refresh(self):
        send_key = Mock()
        fake_capture = SimpleNamespace(
            capture_window_winrt=lambda *_args, **_kwargs: None,
            capture_window_client=lambda *_args, **_kwargs: None,
        )
        fake_inject = SimpleNamespace(_send_key_combination=send_key)
        window = SimpleNamespace(
            NativeWindowHandle=123,
            Name="Application error: a client-side exception has occurred",
        )
        with patch.dict(
            sys.modules,
            {"capture_window": fake_capture, "inject_to_ide": fake_inject},
        ), patch.object(media_watcher.time, "sleep"):
            refreshed = media_watcher._refresh_flow_if_visually_blank(
                window,
                {"platform_config_id": "flow"},
            )
        self.assertTrue(refreshed)
        send_key.assert_called_once_with(0x74)

    def test_dispatch_uses_verified_keyboard_input(self):
        control = EditControl()
        window = SimpleNamespace(
            NativeWindowHandle=123,
            Name="Google Flow - Google Chrome",
        )
        send_key = Mock()
        fake_inject = SimpleNamespace(
            robust_copy=Mock(),
            _send_key_combination=send_key,
        )
        fake_user32 = SimpleNamespace(
            ShowWindow=lambda *_args: True,
            SetForegroundWindow=lambda *_args: True,
            GetForegroundWindow=lambda: 123,
        )
        target = {
            "id": "flow-1",
            "hwnd": 123,
            "platform_config_id": "flow",
            "process_name": "chrome.exe",
        }
        def replace_prompt(_window, edit_control, value):
            edit_control.pattern.Value = value
            return True

        with patch.dict(
            sys.modules,
            {
                "uiautomation": SimpleNamespace(),
                "inject_to_ide": fake_inject,
            },
        ), patch.object(
            media_watcher,
            "_uia_browser_windows",
            return_value={123: window},
        ), patch.object(
            media_watcher,
            "_uia_prompt_control",
            return_value=control,
        ), patch.object(
            media_watcher,
            "_refresh_flow_if_visually_blank",
            return_value=False,
        ), patch.object(
            media_watcher,
            "_uia_replace_prompt_via_keyboard",
            side_effect=replace_prompt,
        ) as replace_keyboard, patch.object(
            media_watcher,
            "_increment_target_daily_count",
            return_value=1,
        ), patch.object(
            media_watcher.ctypes,
            "windll",
            SimpleNamespace(user32=fake_user32),
        ), patch.object(media_watcher.time, "sleep"):
            result = media_watcher.dispatch_via_web_accessibility(
                target,
                prompt="shot prompt",
            )

        self.assertTrue(result["ok"])
        self.assertEqual("verified_keyboard_paste", result["details"]["prompt_write_method"])
        replace_keyboard.assert_called_once_with(window, control, "shot prompt")
        send_key.assert_not_called()

    def test_physical_dispatch_refocuses_prompt_after_image_upload(self):
        send_key = Mock()
        robust_copy = Mock()
        fake_inject = SimpleNamespace(
            robust_copy=robust_copy,
            _send_key_combination=send_key,
            activate_window=lambda _window: True,
            find_window_by_aliases=lambda *_args: None,
        )
        fake_window = SimpleNamespace(_hWnd=123, title="Dreamina - Google Chrome")
        fake_user32 = SimpleNamespace()
        focus_calls = []

        def focus_again(_target, _hwnd, *, log_prefix):
            focus_calls.append(log_prefix)
            return {"ok": True}

        target = {
            "id": "dreamina-1",
            "hwnd": 123,
            "platform_config_id": "dreamina",
            "platform_id": "dreamina",
            "focus_strategy": "auto",
            "window_title": "Dreamina",
            "process_name": "chrome.exe",
        }

        with patch.dict(
            sys.modules,
            {
                "pyautogui": SimpleNamespace(),
                "pygetwindow": SimpleNamespace(getAllWindows=lambda: [fake_window]),
                "inject_to_ide": fake_inject,
            },
        ), patch.object(
            media_watcher,
            "_find_target_focus_window",
            return_value=fake_window,
        ), patch.object(
            media_watcher,
            "_wait_for_target_page",
            return_value=True,
        ), patch.object(
            media_watcher,
            "_physical_focus_click",
            side_effect=focus_again,
        ), patch.object(
            media_watcher,
            "dispatch_via_web_accessibility",
            side_effect=AssertionError("Dreamina 带图 auto 派发不应先走 UIA"),
        ), patch.object(
            media_watcher,
            "set_image_to_clipboard",
            return_value=True,
        ), patch.object(
            media_watcher,
            "_increment_target_daily_count",
            return_value=1,
        ), patch.object(
            media_watcher.os.path,
            "exists",
            return_value=True,
        ), patch.object(
            media_watcher.time,
            "sleep",
        ), patch.object(
            media_watcher.ctypes,
            "windll",
            SimpleNamespace(user32=fake_user32),
        ):
            result = media_watcher.inject_to_native_target(
                target,
                prompt="shot prompt",
                image_path="C:/shot.png",
            )

        self.assertTrue(result["ok"])
        self.assertEqual(["INJECT", "INJECT-PROMPT"], focus_calls)
        self.assertEqual(
            [
                (0x11, 0x56),  # image paste
                (0x11, 0x41),  # replace prompt contents
                (0x11, 0x56),  # prompt paste
            ],
            [call.args for call in send_key.call_args_list],
        )
        robust_copy.assert_called_once_with("shot prompt")

    def test_jimeng_physical_dispatch_requires_prompt_readback_and_clicks_submit(self):
        send_key = Mock()
        robust_copy = Mock()
        fake_inject = SimpleNamespace(
            robust_copy=robust_copy,
            _send_key_combination=send_key,
            activate_window=lambda _window: True,
            find_window_by_aliases=lambda *_args: None,
        )
        fake_window = SimpleNamespace(_hWnd=123, title="即梦 - 360极速浏览器X")
        fake_user32 = SimpleNamespace()
        focus_click = Mock(return_value={"ok": True})
        target = {
            "id": "jimeng-1",
            "hwnd": 123,
            "platform_config_id": "jimeng",
            "platform_id": "jimeng",
            "focus_strategy": "physical",
            "window_title": "即梦",
            "process_name": "chrome.exe",
            "cdp_port": 9275,
            "launch_url": "https://jimeng.jianying.com/ai-tool/home?type=video",
            "model_web_label": "Seedance 1.0 Pro Fast",
        }
        with patch.dict(
            sys.modules,
            {
                "pyautogui": SimpleNamespace(),
                "pygetwindow": SimpleNamespace(getAllWindows=lambda: [fake_window]),
                "inject_to_ide": fake_inject,
                "cdp_browser": SimpleNamespace(
                    prepare_jimeng_video_dispatch=lambda *_args: {"ok": True},
                    upload_jimeng_references=lambda *_args: {"ok": True},
                    read_prompt_value=lambda *_args: "shot prompt",
                    click_jimeng_submit=lambda *_args: {"ok": True},
                ),
            },
        ), patch.object(
            media_watcher,
            "_find_target_focus_window",
            return_value=fake_window,
        ), patch.object(
            media_watcher,
            "_wait_for_target_page",
            return_value=True,
        ), patch.object(
            media_watcher,
            "_physical_focus_click",
            new=focus_click,
        ), patch.object(
            media_watcher,
            "set_image_to_clipboard",
            return_value=True,
        ), patch.object(
            media_watcher,
            "_increment_target_daily_count",
            return_value=1,
        ), patch.object(
            media_watcher.os.path,
            "exists",
            return_value=True,
        ), patch.object(
            media_watcher.time,
            "sleep",
        ), patch.object(
            media_watcher.ctypes,
            "windll",
            SimpleNamespace(user32=fake_user32),
        ):
            result = media_watcher.inject_to_native_target(
                target,
                prompt="shot prompt",
                image_path="C:/shot.png",
                auto_send=True,
            )

        self.assertTrue(result["ok"])
        self.assertTrue(result["details"]["prompt_readback_verified"])
        self.assertEqual("cdp_file_input", result["details"]["reference_upload_method"])
        self.assertEqual(
            ["INJECT", "INJECT-PROMPT"],
            [call.kwargs["log_prefix"] for call in focus_click.call_args_list],
        )

    def test_dreamina_auto_focus_test_uses_dispatch_coordinate_path(self):
        fake_window = SimpleNamespace(_hWnd=123, title="Dreamina - Google Chrome")
        fake_inject = SimpleNamespace(
            activate_window=Mock(),
            _send_key_combination=Mock(),
            find_window_by_aliases=Mock(),
        )
        fake_user32 = SimpleNamespace()
        focus_click = Mock(return_value={"ok": True, "coords": {"screen_x": 10, "screen_y": 20}})
        target = {
            "id": "dreamina-1",
            "hwnd": 123,
            "platform_config_id": "dreamina",
            "platform_id": "dreamina",
            "focus_strategy": "auto",
            "window_title": "Dreamina",
            "process_name": "chrome.exe",
        }

        with patch.dict(
            sys.modules,
            {
                "pyautogui": SimpleNamespace(),
                "pygetwindow": SimpleNamespace(getAllWindows=lambda: [fake_window]),
                "inject_to_ide": fake_inject,
            },
        ), patch.object(
            media_watcher,
            "_find_target_focus_window",
            return_value=fake_window,
        ), patch.object(
            media_watcher,
            "_wait_for_target_page",
            return_value=True,
        ), patch.object(
            media_watcher,
            "_physical_focus_click",
            focus_click,
        ), patch.object(
            media_watcher,
            "dispatch_via_web_accessibility",
            side_effect=AssertionError("Dreamina auto 测试不应先走 UIA"),
        ), patch.object(
            media_watcher.ctypes,
            "windll",
            SimpleNamespace(user32=fake_user32),
        ), patch.object(media_watcher.time, "sleep"):
            result = media_watcher.test_focus_web_target(target)

        self.assertTrue(result["ok"])
        focus_click.assert_called_once_with(target, 123, log_prefix="TEST-FOCUS")


if __name__ == "__main__":
    unittest.main()
