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
            "focus_strategy": "auto",
            "window_title": "即梦",
            "process_name": "360chromex.exe",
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
