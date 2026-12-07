"""No desktop capture or persistent crop writes: exercise the snapshot guard."""
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))
from routes import screenshot_routes


class MobileCropGuardTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.register_blueprint(screenshot_routes.screenshot_bp)
        self.client = app.test_client()
        self.monitor = {"name": "mock-monitor", "left": 0, "top": 0, "right": 1920, "bottom": 1080}
        self.window = {"left": 50, "top": 60, "right": 1000, "bottom": 700}
        self.engine = Mock()
        self.engine.get_all_monitors.return_value = [self.monitor]
        self.engine.set_crop_config.return_value = {"left": 10}
        self.patches = [
            patch.object(screenshot_routes, "_get_screenshot_utils", return_value=self.engine),
            patch.object(screenshot_routes, "_target_window_payload", side_effect=lambda _target: self.window),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)
        self.body = {"target": "codex", "expected_monitor": dict(self.monitor), "left": 10,
                     "calib_width": 640, "calib_height": 400}

    def test_matching_snapshot_saves_to_confirmed_monitor(self):
        response = self.client.post("/screenshot/crop-config", json=self.body)
        self.assertEqual(response.status_code, 200)
        args, kwargs = self.engine.set_crop_config.call_args
        self.assertEqual(args, ("codex", 10, 0, 0, 0, "mock-monitor"))
        self.assertEqual(kwargs["calib_width"], 640)
        self.assertIsNone(kwargs["focus_input_enabled"])
        self.assertIsNone(kwargs["input_region"])

    def test_window_moved_blocks_write(self):
        self.window = {"left": 2000, "top": 0, "right": 3000, "bottom": 700}
        self.assertEqual(self.client.post("/screenshot/crop-config", json=self.body).status_code, 409)
        self.engine.set_crop_config.assert_not_called()

    def test_monitor_renamed_or_geometry_changed_blocks_write(self):
        for key, value in [("name", "mock-other"), ("right", 1800)]:
            with self.subTest(key=key):
                old = self.monitor[key]
                self.monitor[key] = value
                self.assertEqual(self.client.post("/screenshot/crop-config", json=self.body).status_code, 409)
                self.monitor[key] = old
        self.engine.set_crop_config.assert_not_called()

    def test_window_missing_blocks_write(self):
        self.window = None
        self.assertEqual(self.client.post("/screenshot/crop-config", json=self.body).status_code, 409)
        self.engine.set_crop_config.assert_not_called()

    def test_malformed_snapshot_blocks_write(self):
        self.body["expected_monitor"] = "mock-monitor"
        self.assertEqual(self.client.post("/screenshot/crop-config", json=self.body).status_code, 409)
        self.engine.set_crop_config.assert_not_called()

    def test_legacy_request_remains_compatible(self):
        del self.body["expected_monitor"]
        with patch.object(screenshot_routes, "_preferred_monitor_for_target", return_value="legacy-monitor"):
            self.assertEqual(self.client.post("/screenshot/crop-config", json=self.body).status_code, 200)
        self.assertEqual(self.engine.set_crop_config.call_args.args[-1], "legacy-monitor")

    def test_full_preview_distinguishes_capture_from_desktop_fallback(self):
        capture = types.ModuleType("capture_window")
        capture.capture_window_winrt = Mock(return_value=object())
        capture.capture_window_client = Mock(return_value=None)
        self.engine._find_target_window.return_value = types.SimpleNamespace(_hWnd=1)
        self.engine._get_primary_monitor_bbox.return_value = None
        self.engine._get_window_rect.return_value = None
        with patch.dict(sys.modules, {"capture_window": capture}), \
             patch.object(screenshot_routes.ctypes, "windll", types.SimpleNamespace(user32=types.SimpleNamespace(IsIconic=lambda _hwnd: 0)), create=True), \
             patch.object(screenshot_routes, "_capture_to_jpeg", return_value=b"jpeg"):
            response = self.client.get("/screenshot/full?target=codex")
            self.assertEqual(response.headers["X-Capture-Source"], "window")
            capture.capture_window_winrt.return_value = None
            response = self.client.get("/screenshot/full?target=codex")
            self.assertEqual(response.headers["X-Capture-Source"], "monitor")
            self.assertEqual(response.headers["X-Window-Found"], "true")


if __name__ == "__main__":
    unittest.main()
