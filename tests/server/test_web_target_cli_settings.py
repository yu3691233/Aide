import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from routes import misc_routes  # noqa: E402


class WebTargetCliSettingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state_file = Path(self.tmp.name) / "web_targets.json"
        self.path_patch = patch.object(misc_routes, "WEB_TARGETS_FILE", self.state_file)
        self.path_patch.start()
        self.addCleanup(self.path_patch.stop)
        app = Flask(__name__)
        app.register_blueprint(misc_routes.misc_bp)
        self.client = app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def test_cli_fields_persist_without_overwriting_browser_settings(self):
        payload = {
            "id": "target_jimeng_1",
            "name": "即梦账号",
            "platform_id": "jimeng",
            "launch_url": "https://jimeng.jianying.com/ai-tool/home?type=video",
            "browser_profile_directory": "Default",
            "cdp_port": 9275,
            "driver": "cli",
            "cliCommand": "jimeng",
            "cookieFile": "C:/secure/jimeng.txt",
            "model": "jimeng-video-3.5-pro",
            "remaining_credits": 88,
        }
        response = self.client.post("/api/web-targets/register", json=payload)
        self.assertEqual(200, response.status_code)
        target = response.get_json()["target"]
        self.assertEqual("cli", target["driver"])
        self.assertEqual(88, target["remaining_credits"])
        self.assertEqual(9275, target["cdp_port"])

        update = self.client.post("/api/web-targets/register", json={
            "id": "target_jimeng_1",
            "name": "即梦账号（已改名）",
            "platform_id": "jimeng",
        })
        updated = update.get_json()["target"]
        self.assertEqual("cli", updated["driver"])
        self.assertEqual("C:/secure/jimeng.txt", updated["cookieFile"])
        self.assertEqual("Default", updated["browser_profile_directory"])
        self.assertEqual(9275, updated["cdp_port"])

    def test_register_does_not_truncate_accounts_after_twenty_targets(self):
        existing = [
            {
                "id": f"target_pixverse_{index}",
                "name": f"PixVerse {index}",
                "platform_id": "pixverse",
                "launch_url": "https://app.pixverse.ai/",
            }
            for index in range(25)
        ]
        misc_routes._write_web_targets(existing)

        response = self.client.post("/api/web-targets/register", json={
            "id": "target_pixverse_0",
            "name": "PixVerse 0 updated",
            "platform_id": "pixverse",
        })

        self.assertEqual(200, response.status_code)
        saved = misc_routes._read_web_targets()
        self.assertEqual(25, len(saved))
        self.assertEqual(
            {target["id"] for target in existing},
            {target["id"] for target in saved},
        )

    def test_non_email_display_name_does_not_become_account_email(self):
        response = self.client.post("/api/web-targets/register", json={
            "id": "target_jimeng_display_name",
            "name": "即梦主账号",
            "platform_id": "jimeng",
        })

        self.assertEqual(200, response.status_code)
        target = response.get_json()["target"]
        self.assertEqual("", target["account_email"])
        self.assertEqual("即梦主账号", target["name"])

    def test_extension_profile_identity_separates_accounts_and_reuses_same_profile(self):
        base = {
            "name": "豆包 (Chrome profile)",
            "window_title": "豆包",
            "launch_url": "https://www.doubao.com/chat/",
            "browser_instance_label": "Chrome profile",
        }
        first = self.client.post("/api/web-targets/register", json={
            **base,
            "account_key": "extension:profile-a:www.doubao.com",
            "browser_instance_id": "profile-a",
            "account_email": "profile-a@example.com",
            "browser_user_data_dir": "C:/Chrome/User Data",
            "browser_profile_directory": "Profile A",
            "browser_window_id": 11,
            "browser_tab_id": 101,
        }).get_json()["target"]
        second = self.client.post("/api/web-targets/register", json={
            **base,
            "account_key": "extension:profile-b:www.doubao.com",
            "browser_instance_id": "profile-b",
            "account_email": "profile-b@example.com",
            "browser_user_data_dir": "C:/Chrome/User Data",
            "browser_profile_directory": "Profile B",
            "browser_window_id": 22,
            "browser_tab_id": 202,
        }).get_json()["target"]
        repeated = self.client.post("/api/web-targets/register", json={
            **base,
            "account_key": "extension:profile-a:www.doubao.com",
            "browser_instance_id": "profile-a",
            "account_email": "profile-a@example.com",
            "browser_user_data_dir": "C:/Chrome/User Data",
            "browser_profile_directory": "Profile A",
            "browser_window_id": 33,
            "browser_tab_id": 303,
        }).get_json()["target"]

        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(first["id"], repeated["id"])
        self.assertEqual("profile-a", repeated["browser_instance_id"])
        self.assertEqual(33, repeated["browser_window_id"])
        self.assertEqual(303, repeated["browser_tab_id"])
        self.assertEqual(2, len(misc_routes._read_web_targets()))

        resolved = self.client.post("/api/web-targets/resolve-extension", json={
            "browser_instance_id": "profile-a",
            "browser_window_id": 33,
            "browser_tab_id": 303,
            "url": "https://www.doubao.com/chat/new-session",
        }).get_json()
        self.assertTrue(resolved["ok"])
        self.assertEqual(first["id"], resolved["target"]["id"])

    def test_extension_resolver_reuses_unique_account_after_browser_restart(self):
        misc_routes._write_web_targets([{
            "id": "target_chatgpt_profile_9",
            "name": "chatgpt.com（9920118-Chrome）",
            "platform_id": "auto_chatgpt_com",
            "account_email": "9920118@gmail.com",
            "browser_instance_id": "old-instance",
            "account_key": "extension:old-instance:chatgpt.com:window:1:tab:10",
            "browser_window_id": 1,
            "browser_tab_id": 10,
            "launch_url": "https://chatgpt.com/images#aidelink_target=target_chatgpt_profile_9",
        }])

        resolved = self.client.post("/api/web-targets/resolve-extension", json={
            "browser_instance_id": "new-instance",
            "browser_window_id": 7,
            "browser_tab_id": 70,
            "account_email": "9920118@gmail.com",
            "url": "https://chatgpt.com/images",
        }).get_json()

        self.assertTrue(resolved["ok"])
        self.assertEqual("target_chatgpt_profile_9", resolved["target"]["id"])

    def test_extension_resolver_fails_closed_for_ambiguous_same_account_profiles(self):
        misc_routes._write_web_targets([
            {
                "id": "target_chatgpt_profile_9a",
                "account_email": "9920118@gmail.com",
                "launch_url": "https://chatgpt.com/images",
            },
            {
                "id": "target_chatgpt_profile_9b",
                "account_email": "9920118@gmail.com",
                "launch_url": "https://chatgpt.com/images",
            },
        ])

        resolved = self.client.post("/api/web-targets/resolve-extension", json={
            "browser_instance_id": "new-instance",
            "browser_window_id": 7,
            "browser_tab_id": 70,
            "account_email": "9920118@gmail.com",
            "url": "https://chatgpt.com/images",
        }).get_json()

        self.assertTrue(resolved["ok"])
        self.assertIsNone(resolved["target"])

    def test_extension_status_finds_existing_target_on_new_tab_of_same_profile(self):
        misc_routes._write_web_targets([{
            "id": "target_dola_chrome_default",
            "name": "dola.com（129-Chrome）",
            "platform_id": "dola",
            "account_email": "1297290@gmail.com",
            "browser_instance_id": "chrome-instance-1",
            "account_key": "extension:chrome-instance-1:dola.com:window:1:tab:10",
            "browser_window_id": 1,
            "browser_tab_id": 10,
            "launch_url": "https://www.dola.com/chat/old",
        }])

        response = self.client.post("/api/web-targets/extension-status", json={
            "browser_instance_id": "chrome-instance-1",
            "browser_window_id": 1,
            "browser_tab_id": 20,
            "page_url": "https://www.dola.com/chat/new",
            "account_email": "1297290@gmail.com",
        })

        self.assertEqual(200, response.status_code)
        body = response.get_json()
        self.assertEqual(["target_dola_chrome_default"], [item["id"] for item in body["matches"]])
        self.assertEqual("target_dola_chrome_default", body["recommended_target_id"])
        self.assertEqual("account_email", body["matches"][0]["match_reason"])

    def test_extension_rebind_updates_page_identity_without_creating_target(self):
        misc_routes._write_web_targets([{
            "id": "target_dola_chrome_default",
            "name": "dola.com（129-Chrome）",
            "platform_id": "dola",
            "account_email": "1297290@gmail.com",
            "browser_instance_id": "chrome-instance-1",
            "account_key": "extension:chrome-instance-1:dola.com:window:1:tab:10",
            "browser_window_id": 1,
            "browser_tab_id": 10,
            "launch_url": "https://www.dola.com/chat/old",
        }])

        response = self.client.post("/api/web-targets/rebind-extension", json={
            "target_id": "target_dola_chrome_default",
            "browser_instance_id": "chrome-instance-1",
            "browser_window_id": 1,
            "browser_tab_id": 20,
            "page_id": "page-session:20",
            "page_url": "https://www.dola.com/chat/new",
            "page_title": "新对话 - Dola",
            "account_email": "1297290@gmail.com",
            "selector": "[contenteditable]",
            "prompt_selectors": ["[contenteditable]"],
        })

        self.assertEqual(200, response.status_code)
        target = response.get_json()["target"]
        self.assertEqual("target_dola_chrome_default", target["id"])
        self.assertEqual(20, target["browser_tab_id"])
        self.assertEqual("page-session:20", target["web_page_id"])
        self.assertEqual("https://www.dola.com/chat/new", target["launch_url"])
        self.assertEqual(1, len(misc_routes._read_web_targets()))

    def test_extension_rebind_rejects_different_account(self):
        misc_routes._write_web_targets([{
            "id": "target_dola_chrome_default",
            "platform_id": "dola",
            "account_email": "1297290@gmail.com",
            "browser_instance_id": "chrome-instance-1",
            "launch_url": "https://www.dola.com/chat/old",
        }])

        response = self.client.post("/api/web-targets/rebind-extension", json={
            "target_id": "target_dola_chrome_default",
            "browser_instance_id": "chrome-instance-1",
            "browser_window_id": 1,
            "browser_tab_id": 20,
            "page_id": "page-session:20",
            "page_url": "https://www.dola.com/chat/new",
            "account_email": "another@example.com",
        })

        self.assertEqual(409, response.status_code)
        self.assertIn("拒绝重绑定", response.get_json()["error"])

    def test_extension_version_can_select_aide_video_locator_copy(self):
        extension = Path(self.tmp.name) / "locator-extension"
        extension.mkdir()
        (extension / "manifest.json").write_text('{"version":"2.5.9"}', encoding="utf-8")
        with patch.dict("os.environ", {"AIDELINK_LOCATOR_EXTENSION_DIR": str(extension)}):
            response = self.client.get("/api/web-extension/version?extension=locator")
        self.assertEqual(200, response.status_code)
        self.assertEqual("2.5.9", response.get_json()["version"])

    def test_open_page_reuses_current_live_extension_page(self):
        misc_routes._write_web_targets([{
            "id": "target_dola_chrome_default",
            "launch_url": "https://www.dola.com/chat/old-session",
            "web_page_id": "old-page",
        }])
        live_page = {
            "target_id": "target_dola_chrome_default",
            "page_id": "current-page",
            "page_url": "https://www.dola.com/chat",
        }
        with patch(
            "routes.web_injection_command_routes.list_open_extension_pages",
            return_value=[live_page],
        ), patch(
            "routes.web_injection_command_routes._resolve_live_page_id",
            return_value="current-page",
        ), patch("media_watcher.open_target_page") as open_page:
            response = self.client.post(
                "/api/web-targets/open-page",
                json={"target": {"id": "target_dola_chrome_default"}},
            )

        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertTrue(body["reused"])
        self.assertEqual("current-page", body["page_id"])
        self.assertEqual("https://www.dola.com/chat", body["url"])
        open_page.assert_not_called()

    def test_dreamina_free_account_defaults_to_one_generation_per_day(self):
        response = self.client.post("/api/web-targets/register", json={
            "id": "target_dreamina_free",
            "name": "Dreamina Free",
            "platform_id": "dreamina",
            "launch_url": "https://dreamina.capcut.com/ai-tool/home?type=video",
        })
        self.assertEqual(200, response.status_code)
        target = response.get_json()["target"]
        self.assertEqual(1, target["daily_generation_limit"])
        self.assertEqual("has_quota", target["quota_status"])

    def test_video_generation_type_is_forwarded_to_dispatch_engine(self):
        with patch("media_watcher.inject_to_native_target", return_value={"ok": True}) as inject:
            response = self.client.post("/api/web-targets/inject", json={
                "target": {"id": "doubao-1", "platform_config_id": "doubao"},
                "prompt": "生成视频",
                "generation_type": "video",
                "requested_duration_sec": 8,
            })

        self.assertEqual(200, response.status_code)
        self.assertTrue(response.get_json()["ok"])
        self.assertEqual("video", inject.call_args.kwargs["generation_type"])
        self.assertEqual(8, inject.call_args.kwargs["requested_duration_sec"])

    def test_platform_page_preparation_settings_persist_and_sync_to_accounts(self):
        misc_routes._write_web_targets([{
            "id": "doubao-account-2",
            "name": "豆包账号 2",
            "platform_id": "doubao",
            "platform_config_id": "doubao",
            "account_email": "account-2@example.com",
            "browser_user_data_dir": "C:/Chrome/User Data",
            "browser_profile_directory": "Profile 2",
        }])

        response = self.client.post("/api/web-targets/register", json={
            "id": "doubao-account-1",
            "name": "豆包账号 1",
            "platform_id": "doubao",
            "platform_config_id": "doubao",
            "account_email": "account-1@example.com",
            "browser_user_data_dir": "C:/Chrome/User Data",
            "browser_profile_directory": "Profile 1",
            "page_prepare_enabled": True,
            "page_prepare_mode_label": "视频生成",
            "page_prepare_wait_ms": 1200,
            "page_prepare_duration_mode": "text",
            "page_prepare_duration_selector": "[data-duration]",
            "page_prepare_duration_template": "{seconds}秒",
        })

        self.assertEqual(200, response.status_code)
        saved = misc_routes._read_web_targets()
        self.assertEqual(2, len(saved))
        for target in saved:
            self.assertTrue(target["page_prepare_enabled"])
            self.assertEqual("视频生成", target["page_prepare_mode_label"])
            self.assertEqual(1200, target["page_prepare_wait_ms"])
            self.assertEqual("text", target["page_prepare_duration_mode"])

    def test_dreamina_account_is_unavailable_after_today_limit(self):
        from datetime import date

        misc_routes._write_web_targets([{
            "id": "target_dreamina_used",
            "name": "Dreamina Used",
            "platform_id": "dreamina",
            "daily_count": 1,
            "count_date": date.today().isoformat(),
            "quota_status": "has_quota",
        }])
        response = self.client.get("/api/web-targets")
        target = response.get_json()["targets"][0]
        self.assertEqual(1, target["daily_generation_limit"])
        self.assertEqual("no_quota", target["quota_status"])
        self.assertEqual("daily_generation_limit", target["quota_reason"])

    def test_daily_limit_resets_on_the_next_day(self):
        misc_routes._write_web_targets([{
            "id": "target_dreamina_old",
            "name": "Dreamina Old",
            "platform_id": "dreamina",
            "daily_count": 1,
            "count_date": "2026-01-01",
            "daily_generation_limit": 1,
            "quota_status": "no_quota",
            "quota_reason": "daily_generation_limit",
        }])
        response = self.client.get("/api/web-targets")
        target = response.get_json()["targets"][0]
        self.assertEqual(0, target["daily_count"])
        self.assertEqual("has_quota", target["quota_status"])
        self.assertNotIn("quota_reason", target)


if __name__ == "__main__":
    unittest.main()
