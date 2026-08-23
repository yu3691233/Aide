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


if __name__ == "__main__":
    unittest.main()
