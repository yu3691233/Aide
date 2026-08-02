import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
sys.path.insert(0, str(SERVER_DIR))

from routes.floating_window_routes import floating_window_bp


class FloatingWindowApkQueueRouteTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.register_blueprint(floating_window_bp)
        self.client = app.test_client()

    def test_add_apk_is_additive_local_api(self):
        item = {"id": "q1", "app_name": "Demo"}
        with patch("apk_install_queue.add_apk", return_value=item) as add:
            response = self.client.post(
                "/api/floating-window/apk-queue",
                json={"path": r"F:\build\demo.apk"},
            )
        self.assertEqual(201, response.status_code)
        self.assertEqual(item, response.get_json()["item"])
        add.assert_called_once_with(r"F:\build\demo.apk")

    def test_install_surfaces_update_confirmation_as_conflict(self):
        confirmation = {
            "ok": False,
            "requires_update_confirmation": True,
            "message": "将执行覆盖更新",
        }
        with patch("apk_install_queue.install_item", return_value=confirmation):
            response = self.client.post(
                "/api/floating-window/apk-queue/q1/install",
                json={"target_device": "usb-1"},
            )
        self.assertEqual(409, response.status_code)
        self.assertTrue(response.get_json()["requires_update_confirmation"])

    def test_queue_rejects_non_local_clients(self):
        response = self.client.get(
            "/api/floating-window/apk-queue",
            environ_base={"REMOTE_ADDR": "192.168.1.10"},
        )
        self.assertEqual(403, response.status_code)
        self.assertIn("仅允许本机", response.get_json()["error"])


if __name__ == "__main__":
    unittest.main()
