"""ADB 依赖状态检测：只做路径判定，不启动 ADB、不执行设备命令。"""

import os
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
sys.path.insert(0, str(SERVER_DIR))

import network_utils  # noqa: E402
from network_utils import adb_available, get_adb_status, resolve_adb_path  # noqa: E402


class AdbAvailabilityTests(unittest.TestCase):
    def test_missing_adb_is_reported_as_unavailable(self):
        with patch.dict(os.environ, {"AIDELINK_ADB_PATH": ""}), patch.object(
            network_utils.shutil, "which", return_value=None
        ):
            self.assertFalse(adb_available())
            status = get_adb_status()

        self.assertFalse(status["available"])
        self.assertEqual(status["source"], "missing")
        self.assertIn("APK", status["detail"])
        self.assertIn("局域网", status["detail"])

    def test_adb_on_path_is_reported_as_available(self):
        with patch.dict(os.environ, {"AIDELINK_ADB_PATH": ""}), patch.object(
            network_utils.shutil, "which", return_value=r"C:\platform-tools\adb.exe"
        ), patch.object(network_utils, "_is_executable_file", return_value=True):
            self.assertTrue(adb_available())
            status = get_adb_status()

        self.assertTrue(status["available"])
        self.assertEqual(status["source"], "path")

    def test_custom_adb_path_wins_over_path_lookup(self):
        custom = r"D:\custom\adb.exe"
        with patch.dict(os.environ, {"AIDELINK_ADB_PATH": custom}), patch.object(
            network_utils.shutil, "which", return_value=None
        ), patch.object(network_utils, "_is_executable_file", return_value=True):
            path, source = resolve_adb_path()
            self.assertTrue(adb_available())

        self.assertEqual(source, "custom")
        self.assertEqual(path, custom)

    def test_missing_custom_path_falls_back_to_path_lookup(self):
        with patch.dict(os.environ, {"AIDELINK_ADB_PATH": r"D:\missing\adb.exe"}), patch.object(
            network_utils.shutil, "which", return_value=None
        ):
            path, source = resolve_adb_path()

        self.assertEqual(source, "missing")
        self.assertEqual(path, "")

    def test_non_executable_custom_path_is_ignored(self):
        with patch.dict(os.environ, {"AIDELINK_ADB_PATH": r"D:\custom\notes.txt"}), patch.object(
            network_utils.shutil, "which", return_value=None
        ), patch.object(network_utils, "_is_executable_file", return_value=False):
            self.assertFalse(adb_available())

    def test_detection_never_runs_adb(self):
        with patch.dict(os.environ, {"AIDELINK_ADB_PATH": ""}), patch.object(
            network_utils.shutil, "which", return_value=None
        ), patch.object(network_utils.subprocess, "run") as run, patch.object(
            network_utils.subprocess, "Popen"
        ) as popen:
            self.assertFalse(adb_available())
            get_adb_status()

        run.assert_not_called()
        popen.assert_not_called()

    def test_status_detail_leaks_no_path_or_address(self):
        with patch.dict(os.environ, {"AIDELINK_ADB_PATH": ""}), patch.object(
            network_utils.shutil, "which", return_value=None
        ):
            detail = get_adb_status()["detail"]

        self.assertNotIn("\\", detail)
        self.assertNotIn("/", detail)
        self.assertIsNone(re.search(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", detail))
        self.assertNotIn("AIDELINK_ADB_PATH", detail)


class DeviceSnapshotAdbFieldTests(unittest.TestCase):
    """设备快照新增 adb_available 字段，devices/aliases 既有字段保持不变。"""

    ALIASES = {
        "手机": {
            "ip": "192.168.1.20",
            "ips": [],
            "port": 5555,
            "model": "Pixel 7",
            "brand": "Google",
            "serial": "SN-001",
        }
    }

    def _snapshot(self, adb_on_path):
        from routes import device_routes

        which_result = r"C:\platform-tools\adb.exe" if adb_on_path else None
        with patch.object(device_routes, "_load_device_aliases", return_value=dict(self.ALIASES)), patch.object(
            device_routes, "_get_connected_devices", return_value={}
        ), patch.object(device_routes, "_run_adb", side_effect=FileNotFoundError("adb missing")), patch.dict(
            os.environ, {"AIDELINK_ADB_PATH": ""}
        ), patch.object(
            network_utils.shutil, "which", return_value=which_result
        ), patch.object(
            network_utils, "_is_executable_file", return_value=adb_on_path
        ):
            return device_routes.get_device_snapshot()

    def test_snapshot_reports_missing_adb_without_losing_fields(self):
        snapshot = self._snapshot(adb_on_path=False)

        self.assertFalse(snapshot["adb_available"])
        self.assertTrue(snapshot["adb_note"])
        self.assertEqual(snapshot["aliases"], self.ALIASES)
        self.assertEqual(len(snapshot["devices"]), 1)
        entry = snapshot["devices"][0]
        for key in (
            "device_id", "ip", "online_ip", "adb_port", "alias", "serial",
            "model", "brand", "is_adb_connected", "is_online", "is_active",
            "ip_changed", "ips", "last_active",
        ):
            self.assertIn(key, entry)
        self.assertEqual(entry["alias"], "手机")
        self.assertEqual(entry["model"], "Pixel 7")

    def test_snapshot_reports_available_adb(self):
        snapshot = self._snapshot(adb_on_path=True)

        self.assertTrue(snapshot["adb_available"])
        self.assertEqual(snapshot["aliases"], self.ALIASES)

    def test_flask_route_exposes_adb_field(self):
        from flask import Flask
        from routes import device_routes

        app = Flask(__name__)
        app.register_blueprint(device_routes.device_bp)

        with patch.object(device_routes, "_load_device_aliases", return_value=dict(self.ALIASES)), patch.object(
            device_routes, "_get_connected_devices", return_value={}
        ), patch.object(device_routes, "_run_adb", side_effect=FileNotFoundError("adb missing")), patch.dict(
            os.environ, {"AIDELINK_ADB_PATH": ""}
        ), patch.object(
            network_utils.shutil, "which", return_value=None
        ):
            response = app.test_client().get("/api/devices")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertIn("adb_available", payload)
        self.assertFalse(payload["adb_available"])
        self.assertIn("adb_note", payload)
        self.assertIn("devices", payload)
        self.assertIn("aliases", payload)
        self.assertEqual(payload["aliases"], self.ALIASES)

    def test_alias_route_exposes_adb_field_and_keeps_legacy_fields(self):
        from flask import Flask
        from routes import device_routes

        app = Flask(__name__)
        app.register_blueprint(device_routes.device_bp)

        with patch.object(device_routes, "_load_device_aliases", return_value=dict(self.ALIASES)), patch.object(
            device_routes, "_get_connected_devices", return_value={}
        ), patch.dict(
            os.environ, {"AIDELINK_ADB_PATH": ""}
        ), patch.object(
            network_utils.shutil, "which", return_value=None
        ):
            response = app.test_client().get("/api/device/手机")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertFalse(payload["adb_available"])
        self.assertTrue(payload["adb_note"])
        # 既有字段保持不变。
        for key in ("ok", "alias", "ip", "port", "serial", "model", "brand", "is_connected", "adb_command"):
            self.assertIn(key, payload)
        self.assertEqual(payload["alias"], "手机")
        self.assertEqual(payload["ip"], "192.168.1.20")


class MobileWebIsolationTests(unittest.TestCase):
    """手机网页版与普通 App 的局域网链路不受 ADB 提示影响。"""

    def test_mobile_template_does_not_load_desktop_config_js(self):
        mobile_html = (SERVER_DIR / "templates" / "mobile.html").read_text(encoding="utf-8")
        dashboard_html = (SERVER_DIR / "templates" / "dashboard.html").read_text(encoding="utf-8")

        self.assertNotIn("config.js", mobile_html)
        self.assertIn("config.js", dashboard_html)

    def test_mobile_static_assets_have_no_adb_dependency_fields(self):
        mobile_dir = SERVER_DIR / "static" / "mobile"
        offenders = []
        for path in sorted(mobile_dir.rglob("*.js")):
            if "adb_available" in path.read_text(encoding="utf-8"):
                offenders.append(path.name)
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
