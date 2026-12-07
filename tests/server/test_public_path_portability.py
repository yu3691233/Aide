"""可移植性回归：公开分发的代码里不能再写死开发机的盘符路径。"""

import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
sys.path.insert(0, str(SERVER_DIR))

import cdp_browser  # noqa: E402
import chatgpt_image_harvest as harvest  # noqa: E402
import media_watcher  # noqa: E402


PORTABILITY_SOURCES = (
    SERVER_DIR / "chatgpt_image_harvest.py",
    SERVER_DIR / "cdp_browser.py",
    SERVER_DIR / "media_watcher.py",
    SERVER_DIR / "routes" / "web_injection_command_routes.py",
)

# 旧开发机上的专属路径，新装机器上并不存在。
REMOVED_PATH_FRAGMENTS = (
    "F:/aide-video",
    "F:/aide/",
    "F:/aide\\",
    "F:\\aide-video",
    "F:\\aide\\",
    "F:\\360Downloads",
    "F:\\Downloads",
    "F:\\下载",
)

DRIVE_LETTER_PATH = re.compile(r"(?<![\w])[A-Za-z]:[\\/]")


class SourcePortabilityTests(unittest.TestCase):
    def test_sources_keep_no_machine_specific_paths(self):
        for path in PORTABILITY_SOURCES:
            text = path.read_text(encoding="utf-8")
            for fragment in REMOVED_PATH_FRAGMENTS:
                self.assertNotIn(
                    fragment, text, f"{path.name} 仍残留开发机路径 {fragment!r}"
                )

    def test_sources_keep_no_absolute_drive_letter_paths(self):
        for path in PORTABILITY_SOURCES:
            text = path.read_text(encoding="utf-8")
            match = DRIVE_LETTER_PATH.search(text)
            self.assertIsNone(
                match, f"{path.name} 含绝对盘符路径: {match.group(0) if match else ''}"
            )


class CleanerScriptResolutionTests(unittest.TestCase):
    def test_configured_root_wins(self):
        with patch.dict(os.environ, {"AIDE_VIDEO_ROOT": str(Path.cwd())}):
            candidates = cdp_browser.clean_dola_script_candidates()

        self.assertEqual(candidates[0], Path.cwd() / "scripts" / "clean_dola_watermark.py")

    def test_candidates_are_script_paths_without_fixed_drives(self):
        candidates = cdp_browser.clean_dola_script_candidates()

        self.assertTrue(candidates)
        for candidate in candidates:
            self.assertEqual(candidate.name, "clean_dola_watermark.py")
            self.assertEqual(candidate.parent.name, "scripts")

    def test_configured_project_supplies_the_script_path(self):
        import paths

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(paths, "PROJECT_ROOT", Path(tmp)):
                candidates = cdp_browser.clean_dola_script_candidates()

            self.assertIn(Path(tmp) / "scripts" / "clean_dola_watermark.py", candidates)

    def test_code_relative_locations_are_covered(self):
        candidates = cdp_browser.clean_dola_script_candidates()
        here = Path(cdp_browser.__file__).resolve()

        self.assertIn(here.parents[1] / "scripts" / "clean_dola_watermark.py", candidates)
        self.assertIn(
            here.parents[2] / "aide-video" / "scripts" / "clean_dola_watermark.py",
            candidates,
        )


class MediaWatcherPathTests(unittest.TestCase):
    def test_extension_candidates_are_derived_and_relative(self):
        candidates = media_watcher._locator_extension_candidates()
        here = Path(media_watcher.__file__).resolve()

        self.assertTrue(candidates)
        for candidate in candidates:
            self.assertEqual(candidate.name, "locator-extension")
            self.assertEqual(candidate.parent.name, "tools")
        self.assertIn(
            here.parents[2] / "aide-video" / "tools" / "locator-extension", candidates
        )

    def test_configured_project_supplies_the_extension_path(self):
        import paths

        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(paths, "PROJECT_ROOT", Path(tmp)):
                candidates = media_watcher._locator_extension_candidates()

            self.assertIn(Path(tmp) / "tools" / "locator-extension", candidates)

    def test_existing_drive_roots_are_real_directories(self):
        roots = media_watcher._existing_drive_roots()

        for root in roots:
            self.assertTrue(root.is_dir())
            if os.name == "nt":
                self.assertRegex(root.drive, r"^[A-Za-z]:$")

    def test_known_download_dirs_stay_inside_runtime_config(self):
        dirs = media_watcher.get_known_download_dirs()

        self.assertTrue(dirs)
        for directory in dirs:
            self.assertTrue(directory.is_dir())


class HarvestStateFileTests(unittest.TestCase):
    def test_state_file_follows_runtime_state_dir(self):
        from paths import STATE_DIR

        self.assertEqual(harvest.STATE_FILE, Path(STATE_DIR) / "chatgpt_session_binding.json")
        self.assertEqual(harvest.STATE_FILE.parent, Path(STATE_DIR))


if __name__ == "__main__":
    unittest.main()
