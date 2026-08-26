import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from routes import misc_routes  # noqa: E402


class WebTargetCliSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state_file = Path(self.tmp.name) / "web_targets.json"
        self.path_patch = patch.object(misc_routes, "WEB_TARGETS_FILE", self.state_file)
        self.path_patch.start()
        self.addCleanup(self.path_patch.stop)
        app = Flask(__name__)
        app.register_blueprint(misc_routes.misc_bp)
        self.client = app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def test_cli_fields_persist_without_overwriting_browser_settings(self):
        payload = {
            "id": "target_jimeng_1",
            "name": "即梦账号",
            "platform_id": "jimeng",
            "launch_url": "https://jimeng.jianying.com/ai-tool/home?type=video",
            "browser_profile_directory": "Default",
            "cdp_port": 9275,
            "driver": "cli",
            "cliCommand": "jimeng",
            "cookieFile": "C:/secure/jimeng.txt",
            "model": "jimeng-video-3.5-pro",
            "remaining_credits": 88,
        }
        response = self.client.post("/api/web-targets/register", json=payload)
        self.assertEqual(200, response.status_code)
        target = response.get_json()["target"]
        self.assertEqual("cli", target["driver"])
        self.assertEqual(88, target["remaining_credits"])
        self.assertEqual(9275, target["cdp_port"])

        update = self.client.post("/api/web-targets/register", json={
            "id": "target_jimeng_1",
            "name": "即梦账号（已改名）",
            "platform_id": "jimeng",
        })
        updated = update.get_json()["target"]
        self.assertEqual("cli", updated["driver"])
        self.assertEqual("C:/secure/jimeng.txt", updated["cookieFile"])
        self.assertEqual("Default", updated["browser_profile_directory"])
        self.assertEqual(9275, updated["cdp_port"])

    def test_dreamina_free_account_defaults_to_one_generation_per_day(self):
        response = self.client.post("/api/web-targets/register", json={
            "id": "target_dreamina_free",
            "name": "Dreamina Free",
            "platform_id": "dreamina",
            "launch_url": "https://dreamina.capcut.com/ai-tool/home?type=video",
        })
        self.assertEqual(200, response.status_code)
        target = response.get_json()["target"]
        self.assertEqual(1, target["daily_generation_limit"])
        self.assertEqual("has_quota", target["quota_status"])

    def test_dreamina_account_is_unavailable_after_today_limit(self):
        from datetime import date

        misc_routes._write_web_targets([{
            "id": "target_dreamina_used",
            "name": "Dreamina Used",
            "platform_id": "dreamina",
            "daily_count": 1,
            "count_date": date.today().isoformat(),
            "quota_status": "has_quota",
        }])
        response = self.client.get("/api/web-targets")
        target = response.get_json()["targets"][0]
        self.assertEqual(1, target["daily_generation_limit"])
        self.assertEqual("no_quota", target["quota_status"])
        self.assertEqual("daily_generation_limit", target["quota_reason"])

    def test_daily_limit_resets_on_the_next_day(self):
        misc_routes._write_web_targets([{
            "id": "target_dreamina_old",
            "name": "Dreamina Old",
            "platform_id": "dreamina",
            "daily_count": 1,
            "count_date": "2026-01-01",
            "daily_generation_limit": 1,
            "quota_status": "no_quota",
            "quota_reason": "daily_generation_limit",
        }])
        response = self.client.get("/api/web-targets")
        target = response.get_json()["targets"][0]
        self.assertEqual(0, target["daily_count"])
        self.assertEqual("has_quota", target["quota_status"])
        self.assertNotIn("quota_reason", target)


if __name__ == "__main__":
    unittest.main()
