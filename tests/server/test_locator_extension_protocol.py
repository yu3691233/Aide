import json
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
EXTENSION_DIR = REPO_ROOT / "tools" / "component-locator" / "locator-extension"


class LocatorExtensionProtocolTests(unittest.TestCase):
    def test_extension_reports_exact_page_identity_with_protocol_five(self):
        content = (EXTENSION_DIR / "content.js").read_text(encoding="utf-8")
        background = (EXTENSION_DIR / "background.js").read_text(encoding="utf-8")
        manifest = json.loads((EXTENSION_DIR / "manifest.json").read_text(encoding="utf-8"))

        self.assertIn('protocol: "5"', content)
        self.assertIn("page_id: pageId", content)
        self.assertIn("page_url: location.href", content)
        self.assertIn('sessionStorage.setItem("aidelink_web_target_id", registeredTargetId)', content)
        self.assertIn("if (resp && resp.ok === true) return", content)
        self.assertIn("focusTextCleared: true", content)
        self.assertIn('setInputValue(input, "")', content)
        self.assertIn('msg.type === "GET_WEB_PAGE_ID"', background)
        self.assertIn('id: String(msg.command_id || msg.id || "")', background)
        self.assertIn('const BROWSER_INSTANCE_KEY = "aidelinkBrowserInstanceId"', background)
        self.assertIn("browser_instance_id: browserInstanceId", background)
        self.assertIn("account_key: source.account_key || `extension:${browserInstanceId}:${hostname}", background)
        self.assertIn("event.composedPath", content)
        self.assertIn("[contenteditable]:not([contenteditable='false'])", content)
        self.assertIn("[data-lexical-editor='true']", content)
        self.assertIn("data-skill-id='skill_bar_button_17'", content)
        self.assertIn('command.generation_type || ""', content)
        self.assertIn('msg.type === "WEB_TARGET_RESOLVE"', background)
        self.assertIn("async function ensureAideLinkTargetId()", content)
        self.assertIn('sessionStorage.setItem("aidelink_web_target_id", targetId)', content)
        self.assertIn("candidates = clean.length ? clean : dom", content)
        self.assertIn("project_id: materialImportProjectId", content)
        self.assertIn('import_scope: "unassigned"', content)
        self.assertIn("project_id: capture.project_id || fields.project_id", background)
        self.assertGreaterEqual(tuple(map(int, manifest["version"].split("."))), (2, 4, 9))


if __name__ == "__main__":
    unittest.main()
