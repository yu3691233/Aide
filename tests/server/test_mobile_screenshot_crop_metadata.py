import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from routes import screenshot_routes


class _Image:
    size = (1200, 800)
    width = 1200
    height = 800

    def crop(self, _box):
        return self


class _ScreenshotEngine:
    def __init__(self):
        self.image = _Image()

    def _find_target_window(self, _target):
        return types.SimpleNamespace(_hWnd=1)

    def get_monitor_for_window(self, _hwnd):
        return "primary"

    def get_crop_config(self, _target, _monitor):
        return {}

    def _adjust_crop_margins(self, _config, _width, _height):
        return (0, 0, 0, 0)

    def _scale_for_phone(self, image):
        return image

    def _encode_jpeg(self, _image):
        return b"jpeg"

    def _get_primary_monitor_bbox(self):
        return None

    def safe_grab_screen(self, **_kwargs):
        return self.image


class ScreenshotCropMetadataTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.register_blueprint(screenshot_routes.screenshot_bp)
        self.engine = _ScreenshotEngine()
        self.capture_window = types.ModuleType("capture_window")
        self.capture_window.capture_window_winrt = lambda *_args, **_kwargs: self.engine.image
        self.capture_window.capture_window_client = lambda *_args, **_kwargs: None
        self.user32 = types.SimpleNamespace(IsIconic=lambda _hwnd: 0)
        self.windll = types.SimpleNamespace(user32=self.user32)
        self.patches = [
            patch.object(screenshot_routes, "_get_screenshot_utils", return_value=self.engine),
            patch.object(screenshot_routes.ctypes, "windll", self.windll, create=True),
            patch.dict(sys.modules, {"capture_window": self.capture_window}),
        ]
        for item in self.patches:
            item.start()
        self.addCleanup(self._stop_patches)

    def _stop_patches(self):
        for item in reversed(self.patches):
            item.stop()

    def test_saved_crop_response_marks_successful_window_capture(self):
        response = self.app.test_client().get("/screenshot/crop?target=codex")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("X-Window-Found"), "true")
        self.assertEqual(response.data, b"jpeg")

    def test_desktop_fallback_is_marked_as_not_a_window_capture(self):
        self.capture_window.capture_window_winrt = lambda *_args, **_kwargs: None
        self.capture_window.capture_window_client = lambda *_args, **_kwargs: None

        response = self.app.test_client().get("/screenshot/crop?target=codex")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers.get("X-Window-Found"), "false")


if __name__ == "__main__":
    unittest.main()
