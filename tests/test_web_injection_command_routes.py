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

    def test_dispatch_does_not_replace_active_image_harvest(self):
        harvest = commands.enqueue_web_command(
            "target_1",
            action="harvest_image",
            harvest_rule={"wait_timeout_sec": 120},
        )
        dispatch = commands.enqueue_web_command("target_1", action="inject", prompt="生成图片")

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

    def test_enqueue_route_replaces_stale_page_id_with_target_live_page(self):
        app = Flask(__name__)
        with app.test_request_context(
            "/api/web-injection/next?protocol=5&page_id=page-live&target_id=target_1"
            "&page_url=https%3A%2F%2Fwww.dola.com%2Fchat"
        ):
            commands.next_command()
        commands._PAGE_POLLS["page-old-extension"] = {
            "target_id": "target_1",
            "protocol": 5,
            "extension_version": "2.5.4",
            "seen_at": time.time() + 1,
            "page_url": "https://www.dola.com/chat",
        }
        commands._PAGE_POLLS["page-live"]["extension_version"] = "2.5.5"

        with app.test_request_context(
            "/api/web-injection/enqueue",
            method="POST",
            json={
                "target_id": "target_1",
                "page_id": "page-stale",
                "action": "inject",
                "prompt": "测试提示词",
            },
        ):
            response = commands.enqueue_command_route()

        self.assertTrue(response.get_json()["ok"])
        saved = commands._read()[0]
        self.assertEqual("page-live", saved["page_id"])

    def test_enqueue_route_drops_offline_page_id_for_auto_open_recovery(self):
        app = Flask(__name__)
        with app.test_request_context(
            "/api/web-injection/enqueue",
            method="POST",
            json={
                "target_id": "target_1",
                "page_id": "stale-extension-session:860288449",
                "action": "inspect",
                "generation_type": "image",
            },
        ):
            response = commands.enqueue_command_route()

        self.assertTrue(response.get_json()["ok"])
        saved = commands._read()[0]
        self.assertEqual("", saved["page_id"])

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

    def test_open_pages_includes_the_chatgpt_images_workspace(self):
        app = Flask(__name__)
        with app.test_request_context(
            "/api/web-injection/next?protocol=5&page_id=page-chatgpt"
            "&target_id=target_chatgpt_profile_9"
            "&page_url=https%3A%2F%2Fchatgpt.com%2Fimages%2F"
            "&page_title=ChatGPT%20%E5%9B%BE%E5%83%8F"
        ):
            commands.next_command()

        pages = commands.list_open_extension_pages()

        self.assertEqual(1, len(pages))
        self.assertEqual("page-chatgpt", pages[0]["page_id"])
        self.assertEqual("auto_chatgpt_com", pages[0]["platform_id"])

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

    def test_harvest_image_rejects_missing_base64(self):
        app = Flask(__name__)
        app.register_blueprint(commands.web_injection_command_bp)
        client = app.test_client()
        response = client.post("/api/web-injection/harvest-image", json={})
        self.assertEqual(400, response.status_code)
        body = response.get_json()
        self.assertFalse(body["ok"])
        self.assertIn("缺少图片数据", body["error"])

    def test_harvest_image_rejects_non_image_mime(self):
        app = Flask(__name__)
        app.register_blueprint(commands.web_injection_command_bp)
        client = app.test_client()
        response = client.post(
            "/api/web-injection/harvest-image",
            json={"base64": "AAAA", "mime": "application/pdf"},
        )
        self.assertEqual(400, response.status_code)
        body = response.get_json()
        self.assertFalse(body["ok"])
        self.assertIn("资料库条目不是图片", body["error"])

    def test_harvest_image_rejects_invalid_base64(self):
        app = Flask(__name__)
        app.register_blueprint(commands.web_injection_command_bp)
        client = app.test_client()
        response = client.post(
            "/api/web-injection/harvest-image",
            json={"base64": "invalid_base64_data@@", "mime": "image/png"},
        )
        self.assertEqual(400, response.status_code)
        body = response.get_json()
        self.assertFalse(body["ok"])
        self.assertIn("图片数据不是有效 Base64", body["error"])

    def test_harvest_image_writes_to_explicit_target_path(self):
        import base64
        test_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
        encoded = base64.b64encode(test_png).decode("ascii")
        target_file = Path(self.tempdir.name) / "custom_dir" / "my_harvested.png"

        app = Flask(__name__)
        app.register_blueprint(commands.web_injection_command_bp)
        client = app.test_client()
        response = client.post(
            "/api/web-injection/harvest-image",
            json={
                "base64": encoded,
                "mime": "image/png",
                "target_path": str(target_file),
            },
        )
        self.assertEqual(200, response.status_code)
        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(str(target_file.resolve()), body["target_path"])
        self.assertEqual("my_harvested.png", body["file_name"])
        self.assertEqual("image/png", body["mime"])
        self.assertEqual(len(test_png), body["size"])
        self.assertTrue(target_file.is_file())
        self.assertEqual(test_png, target_file.read_bytes())

    def test_harvest_image_writes_to_output_dir_with_sanitized_name(self):
        import base64
        test_jpeg = b"\xff\xd8\xff\xe0" + b"\x00" * 16
        encoded = base64.b64encode(test_jpeg).decode("ascii")
        output_dir = Path(self.tempdir.name) / "output_harvest"

        app = Flask(__name__)
        app.register_blueprint(commands.web_injection_command_bp)
        client = app.test_client()
        response = client.post(
            "/api/web-injection/harvest-image",
            json={
                "base64": encoded,
                "mime": "image/jpeg",
                "output_dir": str(output_dir),
                "file_name": "shot:01/name*.jpeg",
            },
        )
        self.assertEqual(200, response.status_code)
        body = response.get_json()
        self.assertTrue(body["ok"])
        written_path = Path(body["target_path"])
        self.assertTrue(written_path.is_file())
        self.assertEqual(output_dir.resolve(), written_path.parent.resolve())
        self.assertEqual(test_jpeg, written_path.read_bytes())
        self.assertEqual("image/jpeg", body["mime"])
        self.assertEqual(len(test_jpeg), body["size"])

    def test_harvest_image_accepts_data_url_prefix(self):
        import base64
        test_png = b"\x89PNG\r\n\x1a\n" + b"\x11" * 8
        encoded_data_url = "data:image/png;base64," + base64.b64encode(test_png).decode("ascii")
        target_file = Path(self.tempdir.name) / "data_url.png"

        app = Flask(__name__)
        app.register_blueprint(commands.web_injection_command_bp)
        client = app.test_client()
        response = client.post(
            "/api/web-injection/harvest-image",
            json={
                "base64": encoded_data_url,
                "mime": "image/png",
                "target_path": str(target_file),
            },
        )
        self.assertEqual(200, response.status_code)
        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertTrue(target_file.is_file())
        self.assertEqual(test_png, target_file.read_bytes())


if __name__ == "__main__":
    unittest.main()
