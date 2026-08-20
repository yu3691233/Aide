import json
import sys
import tempfile
import unittest
from pathlib import Path


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from feature_flags import is_feature_enabled
from floating_window_ui_registry import FloatingWindowTab, FloatingWindowUiRegistry
from plugin_loader import discover_plugins, load_enabled_plugins


class PluginLoaderTests(unittest.TestCase):
    def _write_plugin(self, root: Path, *, plugin_id="example", source=None):
        plugin_dir = root / plugin_id
        plugin_dir.mkdir(parents=True)
        (plugin_dir / "aidelink-plugin.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "id": plugin_id,
                    "name": "Example",
                    "version": "0.1.0",
                    "entrypoint": "plugin.py:create_plugin",
                    "feature_flag": f"{plugin_id}_plugin",
                    "capabilities": ["example.capability"],
                }
            ),
            encoding="utf-8",
        )
        (plugin_dir / "plugin.py").write_text(
            source
            or """
class Plugin:
    def register(self, context):
        context.ui_registry.register_tab(
            __import__('floating_window_ui_registry').FloatingWindowTab(
                tab_id='example', label='Example', render=lambda: None, owner='example'
            )
        )
def create_plugin():
    return Plugin()
""",
            encoding="utf-8",
        )

    def test_feature_flag_defaults_off_and_environment_overrides(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            state_path = Path(temp_dir) / "flags.json"
            self.assertFalse(
                is_feature_enabled("video_workflow_plugin", state_path=state_path, environ={})
            )
            self.assertTrue(
                is_feature_enabled(
                    "video_workflow_plugin",
                    state_path=state_path,
                    environ={"AIDELINK_FEATURE_VIDEO_WORKFLOW_PLUGIN": "1"},
                )
            )

    def test_disabled_plugin_is_discovered_without_import(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._write_plugin(root, source="raise RuntimeError('must not import')")
            report = load_enabled_plugins(plugins_dir=root, flags={})
            self.assertEqual(report["discovered"], ["example"])
            self.assertEqual(report["disabled"], ["example"])
            self.assertEqual(report["errors"], [])

    def test_enabled_plugin_registers_ui_contribution(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._write_plugin(root)
            registry = FloatingWindowUiRegistry()
            report = load_enabled_plugins(
                plugins_dir=root,
                flags={"example_plugin": True},
                ui_registry=registry,
            )
            self.assertEqual(report["loaded"], ["example"])
            self.assertEqual([tab.tab_id for tab in registry.list_tabs()], ["example"])

    def test_broken_plugin_is_isolated(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._write_plugin(root, source="raise RuntimeError('broken plugin')")
            report = load_enabled_plugins(
                plugins_dir=root,
                flags={"example_plugin": True},
            )
            self.assertEqual(report["loaded"], [])
            self.assertEqual(report["errors"][0]["plugin"], "example")

    def test_invalid_manifest_is_reported(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            plugin_dir = Path(temp_dir) / "bad"
            plugin_dir.mkdir()
            (plugin_dir / "aidelink-plugin.json").write_text("{}", encoding="utf-8")
            manifests, errors = discover_plugins(Path(temp_dir))
            self.assertEqual(manifests, [])
            self.assertEqual(len(errors), 1)

    def test_registry_rejects_duplicate_tab_ids(self):
        registry = FloatingWindowUiRegistry()
        tab = FloatingWindowTab("same", "Same", lambda: None, owner="test")
        registry.register_tab(tab)
        with self.assertRaises(ValueError):
            registry.register_tab(tab)

    def test_bundled_plugin_can_be_enabled_by_manifest_default(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._write_plugin(root)
            manifest_path = root / "example" / "aidelink-plugin.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["default_enabled"] = True
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            registry = FloatingWindowUiRegistry()
            report = load_enabled_plugins(plugins_dir=root, ui_registry=registry, flags={})
            self.assertEqual(["example"], report["loaded"])


if __name__ == "__main__":
    unittest.main()
