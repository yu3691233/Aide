import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from routes import web_platform_rule_routes  # noqa: E402


class WebPlatformRuleRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.rules_file = Path(self.tmp.name) / "web_platform_rules.json"
        self.path_patch = patch.object(web_platform_rule_routes, "PLATFORM_RULES_FILE", self.rules_file)
        self.path_patch.start()
        self.addCleanup(self.path_patch.stop)
        app = Flask(__name__)
        app.register_blueprint(web_platform_rule_routes.web_platform_rule_bp)
        self.client = app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def test_get_exposes_builtin_defaults_without_creating_state(self):
        response = self.client.get("/api/web-platform-rules")
        self.assertEqual(200, response.status_code)
        self.assertEqual("video_src", response.get_json()["rules"]["dreamina"]["mode"])
        self.assertEqual("server", response.get_json()["rules"]["jimeng"]["fetch_mode"])
        self.assertEqual("browser_download", response.get_json()["rules"]["flow"]["fetch_mode"])
        self.assertFalse(self.rules_file.exists())

    def test_save_normalizes_rule_and_roundtrips_platform_scope(self):
        response = self.client.post("/api/web-platform-rules/save", json={
            "platform_id": "dreamina",
            "mode": "video_src",
            "video_selectors": "video.result\nvideo.result",
            "resource_url_patterns": ["/video/", "  /video/  "],
            "wait_timeout_sec": 99999,
            "video_url_attribute": "invalid",
        })
        self.assertEqual(200, response.status_code)
        rule = response.get_json()["rule"]
        self.assertEqual(["video.result"], rule["video_selectors"])
        self.assertEqual(["/video/"], rule["resource_url_patterns"])
        self.assertEqual(3600, rule["wait_timeout_sec"])
        self.assertEqual("currentSrc", rule["video_url_attribute"])

        readback = self.client.get("/api/web-platform-rules").get_json()["rules"]["dreamina"]
        self.assertEqual("video_src", readback["mode"])
        self.assertEqual(["video.result"], readback["video_selectors"])


if __name__ == "__main__":
    unittest.main()
