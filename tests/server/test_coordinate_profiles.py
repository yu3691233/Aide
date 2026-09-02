import sys
import unittest
from pathlib import Path
from unittest.mock import patch


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

import media_watcher


class CoordinateProfileTests(unittest.TestCase):
    def test_margin_is_scaled_from_calibration_geometry(self):
        target = {
            "coord_mode_x": "margin", "coord_mode_y": "margin", "offset_x": 240, "offset_y": 120,
            "margin_edge_x": "right", "margin_edge_y": "bottom",
            "coordinate_profiles": {"monitor_a": {"client_width": 1920, "client_height": 1080,
                "offset_x": 240, "offset_y": 120, "coord_mode_x": "margin", "coord_mode_y": "margin",
                "margin_edge_x": "right", "margin_edge_y": "bottom"}},
        }
        with patch.object(media_watcher, "_monitor_coordinate_key", return_value="monitor_a"):
            result = media_watcher._scaled_coordinate_settings(target, 123, 1280, 720)
        self.assertEqual(160, round(result["offset_x_scaled"]))
        self.assertEqual(80, round(result["offset_y_scaled"]))
        self.assertEqual("right", result["margin_edge_x"])

    def test_current_monitor_profile_wins_over_legacy_base_fields(self):
        target = {"coord_mode_x": "margin", "offset_x": 400,
                  "coordinate_profiles": {"monitor_a": {"coord_mode_x": "margin", "offset_x": 240, "client_width": 1920},
                                           "monitor_b": {"coord_mode_x": "margin", "offset_x": 100, "client_width": 1280}}}
        with patch.object(media_watcher, "_monitor_coordinate_key", return_value="monitor_b"):
            result = media_watcher._scaled_coordinate_settings(target, 123, 1280, 720)
        self.assertEqual(100, round(result["offset_x_scaled"]))

    def test_legacy_target_without_reference_keeps_pixel_margin(self):
        result = media_watcher._scaled_coordinate_settings({"coord_mode_x": "margin", "offset_x": 180}, 123, 2560, 1440)
        self.assertEqual(180, round(result["offset_x_scaled"]))

    def test_lower_percent_coordinate_uses_bottom_anchor_when_window_shrinks(self):
        target = {"coord_mode_y": "percent", "pct_y": 0.88,
                  "coordinate_reference": {"client_height": 1000},
                  "coordinate_profiles": {"monitor_a": {"coord_mode_y": "percent", "pct_y": 0.88, "client_height": 1000}}}
        with patch.object(media_watcher, "_monitor_coordinate_key", return_value="monitor_a"):
            result = media_watcher._scaled_coordinate_settings(target, 123, 1600, 700)
        self.assertEqual("bottom", result["percent_anchor_y"])
        self.assertEqual(580, round(700 - result["anchor_offset_y_scaled"]))

    def test_target_page_matching_does_not_accept_same_browser_wrong_page(self):
        target = {"name": "Google Flow", "window_title": "Google Flow - Google Chrome",
                  "platform_config_id": "flow", "launch_url": "https://labs.google/fx/tools/flow"}
        self.assertTrue(media_watcher._target_window_matches_page(target, "Google Flow - Google Chrome"))
        self.assertFalse(media_watcher._target_window_matches_page(target, "YouTube - Google Chrome"))

    def test_upper_percent_coordinate_uses_top_anchor_when_window_shrinks(self):
        target = {"coord_mode_y": "percent", "pct_y": 0.12,
                  "coordinate_profiles": {"monitor_a": {"coord_mode_y": "percent", "pct_y": 0.12, "client_height": 1000}}}
        with patch.object(media_watcher, "_monitor_coordinate_key", return_value="monitor_a"):
            result = media_watcher._scaled_coordinate_settings(target, 123, 1600, 600)
        self.assertEqual("top", result["percent_anchor_y"])
        self.assertEqual(120, round(result["anchor_offset_y_scaled"]))

    def test_reference_monitor_profile_wins_over_tiny_legacy_default(self):
        target = {
            "coord_mode_y": "margin",
            "coordinate_reference": {"monitor_key": "monitor_real"},
            "coordinate_profiles": {
                "default": {"client_width": 237, "client_height": 39, "offset_y": 360},
                "monitor_real": {"client_width": 3840, "client_height": 2088, "offset_y": 530},
            },
        }
        with patch.object(media_watcher, "_monitor_coordinate_key", return_value="unknown"):
            profile = media_watcher._coordinate_profile_for(target, 123)
        self.assertEqual(530, profile["offset_y"])
        self.assertEqual(3840, profile["client_width"])

    def test_open_target_page_binds_account_id_for_extension_commands(self):
        target = {
            "id": "target_dreamina_account_1",
            "launch_url": "https://dreamina.capcut.com/ai-tool/home?type=video&workspace=0",
            "browser_user_data_dir": "C:/Chrome/User Data",
            "browser_profile_directory": "Profile 1",
            "hwnd": 0,
        }
        with patch.object(media_watcher, "_launch_target_browser", return_value=True) as launch:
            result = media_watcher.open_target_page(target)
        self.assertTrue(result["ok"])
        self.assertIn("aidelink_target=target_dreamina_account_1", result["url"])
        launch.assert_called_once_with(target, "target_dreamina_account_1")


if __name__ == "__main__":
    unittest.main()
