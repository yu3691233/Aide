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
        self.assertEqual("p1-mcp-and-task-contract", self.manifest.metadata["migration_status"])
        names = {tool["name"] for tool in self.plugin.get_mcp_tool_definitions()}
        self.assertEqual(
            {
                "push_media_shot_tasks",
                "harvest_media_download",
                "assemble_video_via_mpt",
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


if __name__ == "__main__":
    unittest.main()
