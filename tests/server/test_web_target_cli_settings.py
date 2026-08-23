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


if __name__ == "__main__":
    unittest.main()
