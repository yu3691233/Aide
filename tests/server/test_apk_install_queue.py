import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
sys.path.insert(0, str(SERVER_DIR))

import apk_install_queue as queue_store


def _result(stdout="", stderr="", returncode=0):
    return subprocess.CompletedProcess([], returncode, stdout=stdout, stderr=stderr)


def _write_fake_apk(path: Path):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("AndroidManifest.xml", b"binary-manifest")


class ApkInstallQueueTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.queue_file = self.root / "state" / "apk_install_queue.json"
        self.apk = self.root / "demo.apk"
        _write_fake_apk(self.apk)
        self.path_patch = patch.object(queue_store, "APK_INSTALL_QUEUE_FILE", self.queue_file)
        self.state_patch = patch.object(queue_store, "STATE_DIR", self.queue_file.parent)
        self.path_patch.start()
        self.state_patch.start()
        self.metadata_patch = patch.object(
            queue_store,
            "_parse_apk_metadata",
            return_value={
                "app_name": "Demo",
                "package_name": "com.example.demo",
                "version_name": "1.2.3",
                "version_code": "12",
            },
        )
        self.metadata_patch.start()

    def tearDown(self):
        self.metadata_patch.stop()
        self.state_patch.stop()
        self.path_patch.stop()
        self.tmp.cleanup()

    def test_add_persists_while_no_device_and_becomes_ready_later(self):
        with patch.object(queue_store, "list_adb_devices", return_value=[]):
            item = queue_store.add_apk(str(self.apk))
            first = queue_store.get_queue_snapshot()

        self.assertEqual("waiting_device", item["display_status"])
        self.assertTrue(self.queue_file.is_file())
        self.assertEqual("Demo", first["items"][0]["app_name"])
        self.assertFalse(first["items"][0]["ready_to_install"])

        connected = [{
            "serial": "usb-1",
            "label": "Pixel (usb-1)",
            "authorized": True,
        }]
        with patch.object(queue_store, "list_adb_devices", return_value=connected):
            second = queue_store.get_queue_snapshot()

        self.assertEqual("ready", second["items"][0]["display_status"])
        self.assertTrue(second["items"][0]["ready_to_install"])

    def test_missing_file_is_explicit_and_reselect_restores_task(self):
        with patch.object(queue_store, "list_adb_devices", return_value=[]):
            item = queue_store.add_apk(str(self.apk))
        self.apk.unlink()
        with patch.object(queue_store, "list_adb_devices", return_value=[]):
            missing = queue_store.get_queue_snapshot()["items"][0]
        self.assertEqual("missing", missing["display_status"])
        self.assertIn("移动或删除", missing["validity_message"])

        replacement = self.root / "replacement.apk"
        _write_fake_apk(replacement)
        with patch.object(queue_store, "list_adb_devices", return_value=[]):
            restored = queue_store.reselect_apk(item["id"], str(replacement))
        self.assertTrue(restored["file_valid"])
        self.assertEqual(str(replacement.resolve()), restored["path"])

    def test_existing_package_requires_confirmation_before_install(self):
        device = [{
            "serial": "usb-1",
            "label": "Pixel (usb-1)",
            "authorized": True,
        }]
        with patch.object(queue_store, "list_adb_devices", return_value=device):
            item = queue_store.add_apk(str(self.apk))
        with patch.object(queue_store, "list_adb_devices", return_value=device), \
             patch.object(queue_store, "_run_adb", return_value=_result("package:/data/app/demo.apk\n")) as run_adb:
            result = queue_store.install_item(item["id"], "usb-1", confirm_update=False)

        self.assertTrue(result["requires_update_confirmation"])
        self.assertIn("覆盖更新", result["message"])
        self.assertEqual(1, run_adb.call_count)

    def test_confirmed_install_is_pinned_to_selected_serial(self):
        devices = [
            {"serial": "usb-1", "label": "Pixel (usb-1)", "authorized": True},
            {"serial": "usb-2", "label": "Tablet (usb-2)", "authorized": True},
        ]
        with patch.object(queue_store, "list_adb_devices", return_value=devices):
            item = queue_store.add_apk(str(self.apk))
        adb_results = [
            _result("package:/data/app/demo.apk\n"),
            _result("Success\n"),
        ]
        with patch.object(queue_store, "list_adb_devices", return_value=devices), \
             patch.object(queue_store, "_run_adb", side_effect=adb_results) as run_adb:
            result = queue_store.install_item(item["id"], "usb-2", confirm_update=True)

        self.assertTrue(result["ok"])
        self.assertTrue(result["was_update"])
        self.assertEqual("usb-2", run_adb.call_args_list[0].args[0][1])
        self.assertEqual("usb-2", run_adb.call_args_list[1].args[0][1])
        snapshot = queue_store.get_queue_snapshot()
        self.assertEqual("completed", snapshot["items"][0]["display_status"])
        self.assertEqual("usb-2", snapshot["items"][0]["target_device"])

    def test_missing_package_is_installable_when_pm_path_returns_empty_exit_one(self):
        devices = [
            {"serial": "usb-1", "label": "Pixel (usb-1)", "authorized": True},
            {"serial": "usb-2", "label": "Tablet (usb-2)", "authorized": True},
        ]
        with patch.object(queue_store, "list_adb_devices", return_value=devices):
            item = queue_store.add_apk(str(self.apk))
        adb_results = [
            _result(returncode=1),
            _result("Success\n"),
        ]
        with patch.object(queue_store, "list_adb_devices", return_value=devices), \
             patch.object(queue_store, "_run_adb", side_effect=adb_results) as run_adb:
            result = queue_store.install_item(item["id"], "usb-2")

        self.assertTrue(result["ok"])
        self.assertFalse(result["was_update"])
        self.assertEqual(
            ["-s", "usb-2", "shell", "pm", "path", "com.example.demo"],
            run_adb.call_args_list[0].args[0],
        )
        self.assertEqual("usb-2", run_adb.call_args_list[1].args[0][1])

    def test_pm_path_transport_error_is_not_treated_as_missing_package(self):
        device = [{"serial": "usb-2", "label": "Tablet", "authorized": True}]
        with patch.object(queue_store, "list_adb_devices", return_value=device):
            item = queue_store.add_apk(str(self.apk))
        with patch.object(queue_store, "list_adb_devices", return_value=device), \
             patch.object(
                 queue_store,
                 "_run_adb",
                 return_value=_result(stderr="error: device 'usb-2' not found\n", returncode=1),
             ):
            with self.assertRaisesRegex(ValueError, "device 'usb-2' not found"):
                queue_store.install_item(item["id"], "usb-2")

    def test_rejects_aab_in_first_version(self):
        aab = self.root / "demo.aab"
        aab.write_bytes(b"not-supported")
        with self.assertRaisesRegex(ValueError, "仅支持 APK"):
            queue_store.add_apk(str(aab))


if __name__ == "__main__":
    unittest.main()
