import tempfile
import time
import unittest
import sys
from pathlib import Path
from unittest.mock import patch

from flask import Flask

SERVER_DIR = Path(__file__).resolve().parents[1] / "server"
sys.path.insert(0, str(SERVER_DIR))

from routes import web_injection_command_routes as commands


class WebInjectionCommandLaneTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.queue_path = Path(self.tempdir.name) / "web_injection_commands.json"
        self.queue_patch = patch.object(commands, "QUEUE_FILE", self.queue_path)
        self.queue_patch.start()

    def tearDown(self):
        self.queue_patch.stop()
        self.tempdir.cleanup()

    def test_dispatch_does_not_replace_active_video_harvest(self):
        harvest = commands.enqueue_web_command(
            "target_1",
            action="harvest_video",
            harvest_rule={"wait_timeout_sec": 120},
        )
        dispatch = commands.enqueue_web_command("target_1", action="inject", prompt="生成视频")

        items = commands._read()
        harvest_item = next(item for item in items if item["id"] == harvest["id"])
        dispatch_item = next(item for item in items if item["id"] == dispatch["id"])
        self.assertEqual("pending", harvest_item["status"])
        self.assertEqual("pending", dispatch_item["status"])

    def test_new_harvest_replaces_only_older_harvest(self):
        old_harvest = commands.enqueue_web_command("target_1", action="harvest_video")
        dispatch = commands.enqueue_web_command("target_1", action="inject", prompt="保留我")
        new_harvest = commands.enqueue_web_command("target_1", action="harvest_video")

        items = commands._read()
        by_id = {item["id"]: item for item in items}
        self.assertEqual("failed", by_id[old_harvest["id"]]["status"])
        self.assertEqual("pending", by_id[dispatch["id"]]["status"])
        self.assertEqual("pending", by_id[new_harvest["id"]]["status"])

    def test_long_running_harvest_is_not_requeued_at_default_claim_timeout(self):
        harvest = commands.enqueue_web_command(
            "target_1",
            action="harvest_video",
            harvest_rule={"wait_timeout_sec": 120},
        )
        items = commands._read()
        items[0]["status"] = "claimed"
        items[0]["claimed_at"] = time.time() - commands._CLAIM_TIMEOUT_SEC - 1
        commands._write(items)

        app = Flask(__name__)
        with app.test_request_context(
            "/api/web-injection/next?protocol=4&target_id=target_1"
        ):
            response = commands.next_command()
            payload = response.get_json()

        self.assertIsNone(payload["command"])
        self.assertEqual("claimed", commands._read()[0]["status"])


if __name__ == "__main__":
    unittest.main()
