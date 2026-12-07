import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from routes import image_generation_routes


class ImageGenerationRouteTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.register_blueprint(image_generation_routes.image_generation_bp)
        self.client = app.test_client()

    def test_chatgpt_browser_target_is_normalized_to_images_workspace(self):
        target = {
            "id": "target_chatgpt_1",
            "launch_url": "https://chatgpt.com/#aidelink_target=target_chatgpt_1",
            "cdp_port": 9231,
        }
        with patch("routes.web_injection_command_routes.list_open_extension_pages", return_value=[]):
            normalized = image_generation_routes._prepare_chatgpt_images_target(target)

        self.assertEqual("https://chatgpt.com/images#aidelink_target=target_chatgpt_1", normalized)
        self.assertEqual(normalized, target["launch_url"])
        self.assertEqual(normalized, target["url"])

    def test_force_new_chat_is_forwarded_to_chatgpt_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_path = str(Path(tmp) / "generated.png")
            with patch.object(
                image_generation_routes.chatgpt_image_harvest,
                "dispatch_i2i_to_chatgpt",
                return_value=(True, "dispatched"),
            ) as dispatch, patch.object(
                image_generation_routes.chatgpt_image_harvest,
                "harvest_image",
                return_value=True,
            ):
                response = self.client.post(
                    "/api/media/generate-image",
                    json={
                        "prompt": "draw a shot",
                        "output_path": output_path,
                        "force_new_chat": False,
                    },
                )

        self.assertEqual(200, response.status_code)
        self.assertFalse(dispatch.call_args.kwargs["force_new_chat"])

    def test_chatgpt_browser_route_requires_target_id(self):
        response = self.client.post(
            "/api/media/generate-image",
            json={
                "route": "browser",
                "prompt": "draw a portrait",
                "output_dir": "F:/assets/images",
            },
        )
        self.assertEqual(400, response.status_code)
        body = response.get_json()
        self.assertFalse(body["ok"])
        self.assertIn("必须指定已绑定的 ChatGPT target_id", body["error"])

    def test_chatgpt_browser_route_rejects_unregistered_target(self):
        with patch("routes.misc_routes._read_web_targets", return_value=[]):
            response = self.client.post(
                "/api/media/generate-image",
                json={
                    "route": "browser",
                    "target_id": "target_not_found",
                    "prompt": "draw a portrait",
                    "output_dir": "F:/assets/images",
                },
            )
        self.assertEqual(400, response.status_code)
        body = response.get_json()
        self.assertFalse(body["ok"])
        self.assertIn("指定的 ChatGPT 浏览器目标不存在", body["error"])

    def test_chatgpt_browser_route_rejects_non_chatgpt_target(self):
        dola_target = {
            "id": "target_dola_1",
            "platform_id": "dola",
            "launch_url": "https://www.dola.com/chat",
        }
        with patch("routes.misc_routes._read_web_targets", return_value=[dola_target]):
            response = self.client.post(
                "/api/media/generate-image",
                json={
                    "route": "browser",
                    "target_id": "target_dola_1",
                    "prompt": "draw a portrait",
                    "output_dir": "F:/assets/images",
                },
            )
        self.assertEqual(400, response.status_code)
        body = response.get_json()
        self.assertFalse(body["ok"])
        self.assertIn("指定目标不是 ChatGPT 浏览器账号", body["error"])

    def test_chatgpt_browser_route_inspect_failure_aborts_dispatch(self):
        chatgpt_target = {
            "id": "target_chatgpt_1",
            "platform_id": "chatgpt",
            "launch_url": "https://chatgpt.com/images",
        }
        with patch("routes.misc_routes._read_web_targets", return_value=[chatgpt_target]), patch(
            "media_watcher.dispatch_via_web_extension",
            return_value={"ok": False, "error": "页面未就绪"},
        ) as mock_dispatch:
            response = self.client.post(
                "/api/media/generate-image",
                json={
                    "route": "browser",
                    "target_id": "target_chatgpt_1",
                    "prompt": "draw a landscape",
                    "output_dir": "F:/assets/images",
                    "project_id": "proj_1",
                    "shot_id": "shot_1",
                },
            )
        self.assertEqual(502, response.status_code)
        body = response.get_json()
        self.assertFalse(body["ok"])
        self.assertIn("ChatGPT 图片页检查失败: 页面未就绪", body["error"])
        self.assertEqual(1, mock_dispatch.call_count)
        self.assertEqual("inspect", mock_dispatch.call_args.kwargs["action"])

    def test_chatgpt_browser_route_inject_and_send_failure_aborts_harvest(self):
        chatgpt_target = {
            "id": "target_chatgpt_1",
            "platform_id": "chatgpt",
            "launch_url": "https://chatgpt.com/images",
        }
        inspect_result = {
            "ok": True,
            "details": {"generatedImages": [{"url": "https://img.test/old1.png", "id": "old1"}]},
        }
        send_result = {"ok": False, "error": "输入框点击失败"}
        with patch("routes.misc_routes._read_web_targets", return_value=[chatgpt_target]), patch(
            "media_watcher.dispatch_via_web_extension",
            side_effect=[inspect_result, send_result],
        ) as mock_dispatch:
            response = self.client.post(
                "/api/media/generate-image",
                json={
                    "route": "browser",
                    "target_id": "target_chatgpt_1",
                    "prompt": "draw a landscape",
                    "output_dir": "F:/assets/images",
                },
            )
        self.assertEqual(502, response.status_code)
        body = response.get_json()
        self.assertFalse(body["ok"])
        self.assertIn("ChatGPT 浏览器生图派发失败: 输入框点击失败", body["error"])
        self.assertEqual(2, mock_dispatch.call_count)
        self.assertEqual("inject_and_send", mock_dispatch.call_args_list[1].kwargs["action"])

    def test_chatgpt_browser_route_suppressed_send_aborts_harvest(self):
        chatgpt_target = {
            "id": "target_chatgpt_1",
            "platform_id": "chatgpt",
            "launch_url": "https://chatgpt.com/images",
        }
        inspect_result = {"ok": True, "details": {"generatedImages": []}}
        send_result = {
            "ok": True,
            "details": {"promptInjected": False, "sendSuppressed": True},
        }
        with patch("routes.misc_routes._read_web_targets", return_value=[chatgpt_target]), patch(
            "media_watcher.dispatch_via_web_extension",
            side_effect=[inspect_result, send_result],
        ) as mock_dispatch:
            response = self.client.post(
                "/api/media/generate-image",
                json={
                    "route": "browser",
                    "target_id": "target_chatgpt_1",
                    "prompt": "draw a landscape",
                    "output_dir": "F:/assets/images",
                },
            )
        self.assertEqual(502, response.status_code)
        body = response.get_json()
        self.assertFalse(body["ok"])
        self.assertIn("提示词或参考图未在 ChatGPT 图片页完成确认", body["error"])
        self.assertEqual(2, mock_dispatch.call_count)

    def test_chatgpt_browser_route_harvest_failure(self):
        chatgpt_target = {
            "id": "target_chatgpt_1",
            "platform_id": "chatgpt",
            "launch_url": "https://chatgpt.com/images",
        }
        inspect_result = {"ok": True, "details": {"generatedImages": []}}
        send_result = {"ok": True, "details": {"promptInjected": True, "sendSuppressed": False}}
        harvest_result = {"ok": False, "error": "等待新图片超时"}
        with patch("routes.misc_routes._read_web_targets", return_value=[chatgpt_target]), patch(
            "media_watcher.dispatch_via_web_extension",
            side_effect=[inspect_result, send_result, harvest_result],
        ):
            response = self.client.post(
                "/api/media/generate-image",
                json={
                    "route": "browser",
                    "target_id": "target_chatgpt_1",
                    "prompt": "draw a landscape",
                    "output_dir": "F:/assets/images",
                },
            )
        self.assertEqual(504, response.status_code)
        body = response.get_json()
        self.assertFalse(body["ok"])
        self.assertIn("等待新图片超时", body["error"])

    def test_chatgpt_browser_route_harvest_missing_saved_images(self):
        chatgpt_target = {
            "id": "target_chatgpt_1",
            "platform_id": "chatgpt",
            "launch_url": "https://chatgpt.com/images",
        }
        inspect_result = {"ok": True, "details": {"generatedImages": []}}
        send_result = {"ok": True, "details": {"promptInjected": True, "sendSuppressed": False}}
        harvest_result = {"ok": True, "details": {"saved_images": []}}
        with patch("routes.misc_routes._read_web_targets", return_value=[chatgpt_target]), patch(
            "media_watcher.dispatch_via_web_extension",
            side_effect=[inspect_result, send_result, harvest_result],
        ):
            response = self.client.post(
                "/api/media/generate-image",
                json={
                    "route": "browser",
                    "target_id": "target_chatgpt_1",
                    "prompt": "draw a landscape",
                    "output_dir": "F:/assets/images",
                },
            )
        self.assertEqual(504, response.status_code)
        body = response.get_json()
        self.assertFalse(body["ok"])
        self.assertIn("没有本地图片路径", body["error"])

    def test_chatgpt_browser_route_full_chain_inspect_inject_and_harvest(self):
        chatgpt_target = {
            "id": "target_chatgpt_1",
            "platform_id": "chatgpt",
            "launch_url": "https://chatgpt.com/images",
            "selector": "#prompt-old",
        }
        inspect_result = {
            "ok": True,
            "details": {
                "generatedImages": [
                    {"url": "https://img.test/old1.png", "id": "id_old1"},
                    {"url": "https://img.test/old2.png", "id": "id_old2"},
                ]
            },
        }
        send_result = {
            "ok": True,
            "details": {"promptInjected": True, "sendSuppressed": False},
        }
        harvest_result = {
            "ok": True,
            "details": {
                "saved_images": ["F:/aide-video/assets/images/gen_01.png"],
                "images": [{"url": "https://img.test/new1.png", "id": "id_new1"}],
                "page_url": "https://chatgpt.com/images",
                "generated_filter_active": True,
                "baseline_count": 4,
            },
        }
        with patch("routes.misc_routes._read_web_targets", return_value=[chatgpt_target]), patch(
            "media_watcher.dispatch_via_web_extension",
            side_effect=[inspect_result, send_result, harvest_result],
        ) as mock_dispatch:
            response = self.client.post(
                "/api/media/generate-image",
                json={
                    "route": "browser",
                    "target_id": "target_chatgpt_1",
                    "target": {"selector": "#prompt-textarea"},
                    "prompt": "epic fantasy castle",
                    "output_path": "F:/aide-video/assets/images/gen_01.png",
                    "output_dir": "F:/aide-video/assets/images",
                    "project_id": "proj_story_01",
                    "shot_id": "shot_10",
                    "expected_count": 1,
                    "timeout": 120,
                },
            )
        self.assertEqual(200, response.status_code)
        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(1, body["count"])
        self.assertEqual(["F:/aide-video/assets/images/gen_01.png"], body["saved_images"])
        self.assertEqual("F:/aide-video/assets/images/gen_01.png", body["output_path"])
        self.assertTrue(body["browser_route"])
        self.assertEqual("https://chatgpt.com/images", body["library_url"])
        self.assertTrue(body["generated_filter_active"])
        self.assertEqual(4, body["baseline_count"])

        self.assertEqual(3, mock_dispatch.call_count)
        # Call 1: inspect
        inspect_call = mock_dispatch.call_args_list[0]
        self.assertEqual("inspect", inspect_call.kwargs["action"])
        self.assertFalse(inspect_call.kwargs["allow_auto_open"])
        self.assertEqual("image", inspect_call.kwargs["generation_type"])
        self.assertEqual("proj_story_01", inspect_call.kwargs["project_id"])
        self.assertEqual("shot_10", inspect_call.kwargs["shot_id"])
        self.assertEqual("#prompt-textarea", inspect_call.args[0]["selector"])

        # Call 2: inject_and_send
        send_call = mock_dispatch.call_args_list[1]
        self.assertEqual("inject_and_send", send_call.kwargs["action"])
        self.assertFalse(send_call.kwargs["allow_auto_open"])
        self.assertEqual("epic fantasy castle", send_call.kwargs["prompt"])
        self.assertEqual("image", send_call.kwargs["generation_type"])

        # Call 3: harvest_image
        harvest_call = mock_dispatch.call_args_list[2]
        self.assertEqual("harvest_image", harvest_call.kwargs["action"])
        self.assertFalse(harvest_call.kwargs["allow_auto_open"])
        self.assertEqual("image", harvest_call.kwargs["generation_type"])
        rule = harvest_call.kwargs["harvest_rule"]
        self.assertEqual(["https://img.test/old1.png", "https://img.test/old2.png"], rule["baseline_urls"])
        self.assertEqual(["id_old1", "id_old2"], rule["baseline_ids"])
        self.assertEqual("epic fantasy castle", rule["prompt"])
        self.assertEqual(1, rule["expected_count"])
        self.assertEqual("F:/aide-video/assets/images/gen_01.png", rule["output_path"])


if __name__ == "__main__":
    unittest.main()
