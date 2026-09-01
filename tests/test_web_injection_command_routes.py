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
        commands._TARGET_POLLS.clear()
        commands._PAGE_POLLS.clear()

    def tearDown(self):
        commands._TARGET_POLLS.clear()
        commands._PAGE_POLLS.clear()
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

    def test_page_command_is_claimed_only_by_the_exact_protocol_five_tab(self):
        command = commands.enqueue_web_command(
            "target_1",
            action="harvest_video",
            page_id="page-a",
        )
        app = Flask(__name__)

        with app.test_request_context(
            "/api/web-injection/next?protocol=5&page_id=page-b&target_id=target_1"
        ):
            self.assertIsNone(commands.next_command().get_json()["command"])

        with app.test_request_context(
            "/api/web-injection/next?protocol=5&page_id=page-a&target_id=target_1"
        ):
            claimed = commands.next_command().get_json()["command"]

        self.assertEqual(command["id"], claimed["id"])
        self.assertEqual("page-a", claimed["page_id"])

    def test_open_pages_reports_only_live_supported_protocol_five_tabs(self):
        app = Flask(__name__)
        with app.test_request_context(
            "/api/web-injection/next?protocol=5&page_id=page-pixverse"
            "&page_url=https%3A%2F%2Fapp.pixverse.ai%2Fcreate"
            "&page_title=PixVerse%20Create"
        ):
            commands.next_command()
        with app.test_request_context(
            "/api/web-injection/next?protocol=4&page_id=page-old"
            "&page_url=https%3A%2F%2Fapp.pixverse.ai%2Fcreate"
        ):
            commands.next_command()

        pages = commands.list_open_extension_pages()

        self.assertEqual(1, len(pages))
        self.assertEqual("page-pixverse", pages[0]["page_id"])
        self.assertEqual("pixverse", pages[0]["platform_id"])

    def test_protocol_five_result_accepts_command_id_alias(self):
        command = commands.enqueue_web_command("target_1", action="focus")
        app = Flask(__name__)
        with app.test_request_context(
            "/api/web-injection/result",
            method="POST",
            json={"command_id": command["id"], "ok": True, "details": {"focused": True}},
        ):
            response = commands.command_result()

        self.assertTrue(response.get_json()["ok"])
        saved = next(item for item in commands._read() if item["id"] == command["id"])
        self.assertEqual("done", saved["status"])
        self.assertTrue(saved["details"]["focused"])

    def test_generation_type_is_preserved_for_extension_mode_switch(self):
        command = commands.enqueue_web_command(
            "target_doubao",
            action="inject_and_send",
            prompt="生成视频",
            generation_type="VIDEO",
            requested_duration_sec=8,
            page_prepare={
                "configured": True,
                "enabled": True,
                "mode_label": "视频生成",
                "wait_ms": 1200,
                "duration_mode": "text",
                "duration_template": "{seconds}秒",
            },
        )

        self.assertEqual("video", command["generation_type"])
        self.assertEqual(8, command["requested_duration_sec"])
        self.assertEqual("视频生成", command["page_prepare"]["mode_label"])
        self.assertEqual("video", commands._read()[0]["generation_type"])


if __name__ == "__main__":
    unittest.main()
