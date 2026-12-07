import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from flask import Flask


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
sys.path.insert(0, str(SERVER_DIR))

from routes.web_injection_command_routes import (  # noqa: E402
    _register_aide_video_asset,
    enqueue_web_command,
    web_injection_command_bp,
)


class WebInjectionHarvestImportTests(unittest.TestCase):
    def test_captured_prompt_is_passed_as_utf8_file_and_cleaned_up(self):
        observed = []

        def run(command, **kwargs):
            prompt_path = Path(command[command.index("--source-prompt-file") + 1])
            observed.append(prompt_path)
            self.assertEqual('镜头1：少女说：“有人吗？”\n镜头2：木门打开。', prompt_path.read_text(encoding="utf-8"))
            return Mock(returncode=0, stdout='{"ok":true,"asset_id":"v1"}', stderr="")

        with patch("routes.web_injection_command_routes.subprocess.run", side_effect=run):
            result = _register_aide_video_asset("proj_1", "captured.mp4", actual_prompt='镜头1：少女说：“有人吗？”\n镜头2：木门打开。')
        self.assertTrue(result["ok"])
        self.assertFalse(observed[0].exists())

    def setUp(self):
        app = Flask(__name__)
        app.register_blueprint(web_injection_command_bp)
        self.client = app.test_client()

    def test_registers_unassigned_video_through_aide_video_asset_manager(self):
        completed = Mock(
            returncode=0,
            stdout=json.dumps({"ok": True, "asset_id": "asset_1"}),
            stderr="",
        )
        with patch("routes.web_injection_command_routes.subprocess.run", return_value=completed) as run:
            result = _register_aide_video_asset("proj_1", "F:/videos/captured.mp4")

        self.assertTrue(result["ok"])
        command = run.call_args.args[0]
        self.assertIn("register-asset", command)
        self.assertEqual("proj_1", command[command.index("--project") + 1])
        self.assertEqual("aidelink_harvest", command[command.index("--source") + 1])
        self.assertNotIn("--shot", command)
        self.assertEqual("utf-8", run.call_args.kwargs["encoding"])
        self.assertEqual("replace", run.call_args.kwargs["errors"])

    def test_register_asset_accepts_json_after_cli_diagnostic_output(self):
        completed = Mock(
            returncode=0,
            stdout='database ready\n{"ok": true, "asset_id": "asset_2"}\n',
            stderr="",
        )
        with patch("routes.web_injection_command_routes.subprocess.run", return_value=completed):
            result = _register_aide_video_asset("proj_1", "F:/videos/captured.mp4")

        self.assertTrue(result["ok"])
        self.assertEqual("asset_2", result["asset_id"])

    def test_web_command_retains_material_project_context(self):
        with patch("routes.web_injection_command_routes._read", return_value=[]), patch(
            "routes.web_injection_command_routes._write"
        ):
            command = enqueue_web_command(
                "target_1",
                prompt="video prompt",
                project_id="proj_1",
                shot_id="shot_6",
            )

        self.assertEqual("proj_1", command["project_id"])
        self.assertEqual("shot_6", command["shot_id"])

    def test_manual_import_downloads_unique_file_and_requires_asset_registration(self):
        runtime = Mock()
        runtime.read_tasks.return_value = []
        media_watcher = types.SimpleNamespace(
            media_shot_video_path=lambda _index: "F:/videos/shot_1.mp4",
            sync_completed_media_shot_tasks=Mock(),
        )
        cdp_browser = types.SimpleNamespace(
            download_video_url=Mock(return_value={"ok": True})
        )
        with patch.dict(
            sys.modules,
            {
                "shared_runtime": types.SimpleNamespace(runtime=runtime),
                "media_watcher": media_watcher,
                "cdp_browser": cdp_browser,
            },
        ), patch(
            "routes.web_injection_command_routes._register_aide_video_asset",
            return_value={"ok": True, "asset_id": "asset_1", "relative_path": "assets/videos/asset_1.mp4"},
        ) as register:
            response = self.client.post(
                "/api/web-injection/harvest-now",
                json={
                    "video_url": "https://example.test/video.mp4",
                    "project_id": "proj_1",
                    "import_scope": "unassigned",
                },
            )

        self.assertEqual(200, response.status_code)
        body = response.get_json()
        self.assertEqual("asset_1", body["asset_id"])
        self.assertEqual("unassigned", body["import_scope"])
        downloaded_path = cdp_browser.download_video_url.call_args.args[1]
        self.assertNotEqual("F:/videos/shot_1.mp4", downloaded_path)
        self.assertIn("captured_", downloaded_path)
        register.assert_called_once_with("proj_1", downloaded_path, "")

    def test_manual_import_reports_when_the_exact_video_is_already_registered(self):
        runtime = Mock()
        runtime.read_tasks.return_value = []
        media_watcher = types.SimpleNamespace(
            media_shot_video_path=lambda _index: "F:/videos/shot_1.mp4",
            sync_completed_media_shot_tasks=Mock(),
        )
        cdp_browser = types.SimpleNamespace(
            download_video_url=Mock(return_value={"ok": True})
        )
        with patch.dict(
            sys.modules,
            {
                "shared_runtime": types.SimpleNamespace(runtime=runtime),
                "media_watcher": media_watcher,
                "cdp_browser": cdp_browser,
            },
        ), patch(
            "routes.web_injection_command_routes._register_aide_video_asset",
            return_value={
                "ok": True,
                "asset_id": "asset_existing",
                "relative_path": "assets/videos/existing.mp4",
                "duplicate": True,
            },
        ):
            response = self.client.post(
                "/api/web-injection/harvest-now",
                json={
                    "video_url": "https://example.test/video-2.mp4",
                    "project_id": "proj_1",
                    "import_scope": "unassigned",
                },
            )

        body = response.get_json()
        self.assertEqual(200, response.status_code)
        self.assertTrue(body["duplicate"])
        self.assertEqual("asset_existing", body["asset_id"])
        self.assertIn("无需重复导入", body["message"])

    def test_dola_unwatermarked_source_skips_local_delogo(self):
        runtime = Mock()
        runtime.read_tasks.return_value = []
        media_watcher = types.SimpleNamespace(
            media_shot_video_path=lambda _index: "F:/videos/shot_1.mp4",
            sync_completed_media_shot_tasks=Mock(),
        )
        cdp_browser = types.SimpleNamespace(
            download_video_url=Mock(return_value={"ok": True})
        )
        with patch.dict(
            sys.modules,
            {
                "shared_runtime": types.SimpleNamespace(runtime=runtime),
                "media_watcher": media_watcher,
                "cdp_browser": cdp_browser,
            },
        ), patch(
            "routes.web_injection_command_routes._register_aide_video_asset",
            return_value={"ok": True, "asset_id": "asset_clean", "relative_path": "assets/videos/clean.mp4"},
        ), patch("routes.web_injection_command_routes.subprocess.run") as run:
            response = self.client.post(
                "/api/web-injection/harvest-now",
                json={
                    "video_url": "https://v16-dola.dola.com/source/video.mp4?lr=unwatermarked",
                    "platform": "Dola AI",
                    "page_url": "https://www.dola.com/chat/dola_conv_123",
                    "project_id": "proj_1",
                    "import_scope": "unassigned",
                    "watermark_free_source": True,
                },
            )

        self.assertEqual(200, response.status_code)
        self.assertEqual("asset_clean", response.get_json()["asset_id"])
        run.assert_not_called()

    def test_manual_import_without_project_context_fails_before_download(self):
        runtime = Mock()
        runtime.read_tasks.return_value = []
        media_watcher = types.SimpleNamespace(
            media_shot_video_path=lambda _index: "F:/videos/shot_1.mp4",
            sync_completed_media_shot_tasks=Mock(),
        )
        cdp_browser = types.SimpleNamespace(
            download_video_url=Mock(return_value={"ok": True})
        )
        with patch.dict(
            sys.modules,
            {
                "shared_runtime": types.SimpleNamespace(runtime=runtime),
                "media_watcher": media_watcher,
                "cdp_browser": cdp_browser,
            },
        ), patch(
            "routes.web_injection_command_routes._register_aide_video_asset",
            return_value={"ok": True, "asset_id": "asset_default", "relative_path": "assets/videos/default.mp4"},
        ) as register:
            response = self.client.post(
                "/api/web-injection/harvest-now",
                json={"video_url": "https://example.test/video.mp4", "import_scope": "unassigned"},
            )

        self.assertEqual(400, response.status_code)
        self.assertFalse(response.get_json()["ok"])
        cdp_browser.download_video_url.assert_not_called()
        register.assert_not_called()


if __name__ == "__main__":
    unittest.main()
