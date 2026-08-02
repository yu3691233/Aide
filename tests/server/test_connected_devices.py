import sys
import unittest
from pathlib import Path
from unittest.mock import patch


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
sys.path.insert(0, str(SERVER_DIR))

import connected_devices
from routes.misc_routes import _refresh_connected_devices


class ConnectedDeviceAliasTests(unittest.TestCase):
    def setUp(self):
        connected_devices._connected_devices.clear()
        connected_devices._app_heartbeats.clear()

    def tearDown(self):
        connected_devices._connected_devices.clear()
        connected_devices._app_heartbeats.clear()

    def test_only_sse_heartbeat_marks_app_online(self):
        connected_devices.track_ip("192.168.3.52")
        self.assertEqual({}, connected_devices.get_app_heartbeats())

        connected_devices.track_app_heartbeat("192.168.3.52")

        self.assertIn("192.168.3.52", connected_devices.get_app_heartbeats())

    def test_sse_refresh_tracks_reported_device_ip_not_proxy_address(self):
        with patch("connected_devices.update_device_alias"):
            _refresh_connected_devices("10.0.0.8", "192.168.3.52")

        self.assertIn("192.168.3.52", connected_devices.get_app_heartbeats())
        self.assertNotIn("10.0.0.8", connected_devices.get_app_heartbeats())

    def test_unique_model_updates_alias_when_ip_changes(self):
        aliases = {
            "手机": {"model": "22061218C", "ip": "192.168.3.31", "ips": ["192.168.3.31"]},
            "平板": {"model": "25079RPDCC", "ip": "192.168.3.52", "ips": ["192.168.3.52"]},
        }
        with patch("device_manager.load_device_aliases", return_value=aliases), \
             patch("device_manager.add_alias_ip") as add_alias_ip:
            alias = connected_devices.update_device_alias(
                "192.168.1.31", device_model="22061218C", port=5555
            )
        self.assertEqual("手机", alias)
        add_alias_ip.assert_called_once_with("手机", "192.168.1.31", port=5555)

    def test_duplicate_model_does_not_guess_alias(self):
        aliases = {
            "手机A": {"model": "same", "ip": "192.168.1.10", "ips": []},
            "手机B": {"model": "same", "ip": "192.168.1.11", "ips": []},
        }
        with patch("device_manager.load_device_aliases", return_value=aliases), \
             patch("device_manager.add_alias_ip") as add_alias_ip:
            alias = connected_devices.update_device_alias(
                "192.168.2.10", device_model="same", port=5555
            )
        self.assertIsNone(alias)
        add_alias_ip.assert_not_called()


if __name__ == "__main__":
    unittest.main()
