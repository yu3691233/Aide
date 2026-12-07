import json
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from plugin_loader import instantiate_plugin


class VideoWorkflowPluginTests(unittest.TestCase):
    def setUp(self):
        self.plugin, self.manifest = instantiate_plugin("video-workflow")
        self.module = sys.modules[self.plugin.__class__.__module__]

    def test_manifest_and_mcp_tools_expose_p1_contract(self):
        self.assertEqual("p2-floating-window-ui", self.manifest.metadata["migration_status"])
        names = {tool["name"] for tool in self.plugin.get_mcp_tool_definitions()}
        self.assertEqual(
            {
                "push_media_shot_tasks",
                "harvest_media_download",
                "assemble_video_via_mpt",
                "import_storyboard_to_console",
            },
            names,
        )

    def test_push_creates_global_media_shot_contract(self):
        calls = []

        class Runtime:
            def create_task(self, **kwargs):
                calls.append(kwargs)
                return {"task_id": f"task-{len(calls)}"}

        with patch.object(self.module, "_get_runtime", return_value=Runtime()):
            result = self.plugin.handle_mcp_tool(
                "push_media_shot_tasks",
                {
                    "shots": [
                        {
                            "title": "Shot 1",
                            "image_path": "shot_1.png",
                            "prompt": "camera pans right",
                            "dialogue": "第一幕",
                        }
                    ]
                },
            )

        payload = json.loads(result["content"][0]["text"])
        self.assertEqual(1, payload["count"])
        metadata = calls[0]["metadata"]
        self.assertEqual("media_shot", metadata["task_type"])
        self.assertEqual("global", metadata["project_scope"])
        self.assertEqual("video-workflow", metadata["plugin_id"])
        self.assertEqual(1, metadata["contract_version"])

    def test_harvest_uses_media_watcher_without_real_browser(self):
        watcher = SimpleNamespace(
            watch_and_harvest_download=lambda **kwargs: {
                "ok": True,
                "target": kwargs["target_path"],
            }
        )
        with patch.dict(sys.modules, {"media_watcher": watcher}):
            result = self.plugin.handle_mcp_tool(
                "harvest_media_download",
                {"target_path": "shot_1.mp4", "timeout": 3},
            )
        payload = json.loads(result["content"][0]["text"])
        self.assertEqual("shot_1.mp4", payload["target"])

    def test_harvest_prefers_direct_video_source_over_download_directory(self):
        download = SimpleNamespace(
            download_video_url=lambda url, **kwargs: {
                "ok": True,
                "video_url": url,
                "target_path": kwargs["target_path"],
                "source": kwargs["source"],
            }
        )
        with patch.dict(sys.modules, {"cdp_browser": download}):
            result = self.plugin.handle_mcp_tool(
                "harvest_media_download",
                {
                    "target_path": "shot_1.mp4",
                    "video_src": "https://cdn.example/ori/video.mp4?x=1&amp;y=2",
                    "referer": "https://app.pixverse.ai/create",
                    "timeout": 30,
                },
            )

        payload = json.loads(result["content"][0]["text"])
        self.assertEqual("https://cdn.example/ori/video.mp4?x=1&y=2", payload["video_url"])
        self.assertEqual("video.currentSrc", payload["source"])

    def test_assembly_keeps_material_order_and_sequential_mode(self):
        watcher = SimpleNamespace(resolve_moneyprinter_turbo_dir=lambda _value: Path("MPT"))
        completed = subprocess.CompletedProcess([], 0, stdout="final.mp4", stderr="")
        with patch.dict(sys.modules, {"media_watcher": watcher}), patch.object(
            self.module.subprocess,
            "run",
            return_value=completed,
        ) as run:
            result = self.plugin.handle_mcp_tool(
                "assemble_video_via_mpt",
                {
                    "video_script": "第一幕。第二幕。",
                    "video_materials": ["shot_1.mp4", "shot_2.mp4"],
                },
            )

        self.assertFalse(result.get("isError", False))
        command = run.call_args.args[0]
        materials_index = command.index("--video-materials") + 1
        concat_index = command.index("--video-concat-mode") + 1
        self.assertEqual("shot_1.mp4,shot_2.mp4", command[materials_index])
        self.assertEqual("sequential", command[concat_index])
        self.assertEqual("MPT", run.call_args.kwargs["cwd"])

    def test_registers_video_workspace_contributions(self):
        from adapter_core import PluginContext
        from floating_window_ui_registry import FloatingWindowUiRegistry

        registry = FloatingWindowUiRegistry()
        self.plugin.register(
            PluginContext(app=None, ui_registry=registry, manifest=self.manifest)
        )
        contributions = registry.list_contributions("web")
        self.assertEqual(
            {
                "header_after_listener",
                "header_after_calibration",
                "target_row_actions",
                "content",
            },
            {item.slot for item in contributions},
        )
        self.assertTrue(all(item.owner == "video-workflow" for item in contributions))

    def test_video_workspace_renders_shot_card_through_plugin(self):
        widgets = []

        class Widget:
            def __init__(self, parent=None, **kwargs):
                self.parent = parent
                self.kwargs = kwargs
                self.children = []
                self.bindings = {}
                if parent is not None and hasattr(parent, "children"):
                    parent.children.append(self)
                widgets.append(self)

            def pack(self, **_kwargs):
                return self

            def bind(self, event, callback, **_kwargs):
                self.bindings[event] = callback
                return None

            def winfo_children(self):
                return list(self.children)

            def winfo_width(self):
                return 500

            def configure(self, **kwargs):
                self.kwargs.update(kwargs)

        class FakeTk:
            Frame = Widget
            Label = Widget
            Button = Widget

        parent = Widget()
        host = SimpleNamespace(
            tk=FakeTk,
            current_model={
                "tasks": [
                    {
                        "task_id": "shot-9999",
                        "title": "Shot 9999",
                        "status": "draft",
                        "metadata": {
                            "task_type": "media_shot",
                            "shot_index": 9999,
                            "prompt": "camera pans right",
                            "dialogue": "第一幕",
                        },
                    }
                ]
            },
            web_targets=[],
            selected_target_id=None,
            shot_target_bindings={},
            thumbnail_cache={},
            _navigation_font_size=lambda: 8,
            _copy_single_image=lambda _path: None,
            _copy_single_text=lambda _text, _message: None,
            _dispatch_to_calibrated_target=lambda *_args: None,
            execute_task_action=lambda *_args: None,
        )

        self.plugin.render_video_workspace(host, parent, {})

        for widget in widgets:
            callback = widget.bindings.get("<Configure>")
            if callback:
                callback()

        texts = {widget.kwargs.get("text") for widget in widgets}
        self.assertIn("🎬 Shot 9999", texts)
        self.assertIn("🚀 派发到输入框", texts)
        self.assertIn("camera pans right", texts)
        prompt_widget = next(
            widget
            for widget in widgets
            if widget.kwargs.get("text") == "camera pans right"
        )
        self.assertEqual(490, prompt_widget.kwargs["wraplength"])
        font_sizes = [
            widget.kwargs["font"][1]
            for widget in widgets
            if isinstance(widget.kwargs.get("font"), tuple)
        ]
        self.assertTrue(all(isinstance(size, int) for size in font_sizes))

    def test_sync_completed_media_shot_tasks_auto_marks_done(self):
        import tempfile
        from media_watcher import resolve_shot_video_file, sync_completed_media_shot_tasks

        with tempfile.TemporaryDirectory() as tmpdir:
            video_file = Path(tmpdir) / "shot_1.mp4"
            video_file.write_bytes(b"fake mp4 video bytes")

            task = {
                "task_id": "shot-auto-1",
                "title": "Shot 1",
                "status": "draft",
                "metadata": {
                    "task_type": "media_shot",
                    "shot_index": 1,
                    "video_path": str(video_file),
                },
            }

            resolved = resolve_shot_video_file(task)
            self.assertEqual(str(video_file.resolve()), resolved)

            completed_calls = []
            class MockRuntime:
                def confirm_task_done(self, tid, is_manual=True):
                    completed_calls.append(tid)

            marked = sync_completed_media_shot_tasks(runtime=MockRuntime(), tasks=[task])
            self.assertEqual(["shot-auto-1"], marked)
            self.assertEqual("done", task["status"])
            self.assertEqual(["shot-auto-1"], completed_calls)


if __name__ == "__main__":
    unittest.main()
