import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
sys.path.insert(0, str(SERVER_DIR))

from routes.browser_command_routes import (  # noqa: E402
    AUTO_DISPATCH_CONFIG_PATH,
    COMMAND_LOG_PATH,
    _cmd_auto_dispatch,
    _cmd_complete_current,
    _cmd_dispatch_next,
    _cmd_status,
    api_browser_command,
    browser_command_bp,
)


class FakeRuntime:
    """最小 TaskRuntime 替身：只提供测试用到的接口。"""

    def __init__(self, tasks=None, ides=None):
        self._tasks = list(tasks or [])
        self._ides = dict(ides or {})
        self.confirmed = []

    def read_tasks(self):
        return list(self._tasks)

    def get_ide_status(self, ide=None):
        if ide:
            return self._ides.get(ide)
        return dict(self._ides)

    def assign_task(self, task_id, ide):
        for task in self._tasks:
            if task.get("task_id") == task_id:
                task["target_ide"] = ide
                task["status"] = "queued"
                return task
        return None

    def confirm_task_done(self, task_id, is_manual=False):
        for task in self._tasks:
            if task.get("task_id") == task_id:
                task["status"] = "done"
                self.confirmed.append(task_id)
                return task
        return None


class BrowserCommandRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp_path = Path(self.tmp.name)
        patchers = [
            patch("routes.browser_command_routes.COMMAND_LOG_PATH", tmp_path / "log.json"),
            patch(
                "routes.browser_command_routes.AUTO_DISPATCH_CONFIG_PATH",
                tmp_path / "config.json",
            ),
        ]
        for p in patchers:
            p.start()
            self.addCleanup(p.stop)
        app = Flask(__name__)
        app.register_blueprint(browser_command_bp)
        self.client = app.test_client()

    def tearDown(self):
        self.tmp.cleanup()

    def test_rejects_invalid_command_id(self):
        resp = self.client.post(
            "/api/browser-command",
            json={"command_id": "bad id!", "command": "status"},
        )
        self.assertEqual(400, resp.status_code)

    def test_rejects_unknown_command(self):
        resp = self.client.post(
            "/api/browser-command",
            json={"command_id": "cmd-ok-1", "command": "rm_rf"},
        )
        self.assertEqual(400, resp.status_code)

    def test_idempotent_same_command_id_executes_once(self):
        outcome = {"ok": True, "result": {"pending_dispatch": 1}}
        with patch(
            "routes.browser_command_routes._execute_command",
            return_value=outcome,
        ) as execute:
            first = self.client.post(
                "/api/browser-command",
                json={"command_id": "cmd-abc-1", "command": "status"},
            )
            second = self.client.post(
                "/api/browser-command",
                json={"command_id": "cmd-abc-1", "command": "status"},
            )
        self.assertEqual(200, first.status_code)
        self.assertFalse(first.get_json()["duplicate"])
        self.assertEqual(1, execute.call_count, "同一 command_id 只执行一次")
        self.assertEqual(200, second.status_code)
        self.assertTrue(second.get_json()["duplicate"])

    def test_failed_execution_is_recorded_and_not_retried(self):
        with patch(
            "routes.browser_command_routes._execute_command",
            side_effect=RuntimeError("boom"),
        ):
            first = self.client.post(
                "/api/browser-command",
                json={"command_id": "cmd-fail-1", "command": "status"},
            )
            second = self.client.post(
                "/api/browser-command",
                json={"command_id": "cmd-fail-1", "command": "status"},
            )
        self.assertEqual("error", first.get_json()["status"])
        self.assertIn("boom", first.get_json()["error"])
        self.assertTrue(second.get_json()["duplicate"])

    def test_status_counts_task_pool(self):
        runtime = FakeRuntime(
            tasks=[
                {"task_id": "t1", "status": "draft"},
                {"task_id": "t2", "status": "pending"},
                {"task_id": "t3", "status": "running"},
                {"task_id": "t4", "status": "pending_test"},
                {"task_id": "t5", "status": "done"},
            ],
            ides={"codex": {"status": "busy"}},
        )
        result = _cmd_status(runtime)
        self.assertTrue(result["ok"])
        self.assertEqual(2, result["result"]["pending_dispatch"])
        self.assertEqual(1, result["result"]["running"])
        self.assertEqual(1, result["result"]["pending_test"])
        self.assertEqual("busy", result["result"]["ides"]["codex"])

    def test_dispatch_next_dispatches_oldest_pending(self):
        runtime = FakeRuntime(
            tasks=[
                {"task_id": "old", "title": "旧任务", "status": "pending"},
                {"task_id": "new", "title": "新任务", "status": "draft"},
            ]
        )
        with patch(
            "ide_scanner.get_primary_ide_key",
            return_value="codex",
        ), patch(
            "dispatch_utils.dispatch_task",
            return_value=(True, "已派发"),
        ) as dispatch:
            result = _cmd_dispatch_next(runtime, {})
        self.assertTrue(result["ok"])
        self.assertEqual("old", result["result"]["task_id"])
        self.assertEqual("codex", result["result"]["target_ide"])
        dispatch.assert_called_once()
        self.assertEqual("queued", runtime._tasks[0]["status"])

    def test_dispatch_next_rejects_when_no_pending_task(self):
        runtime = FakeRuntime(tasks=[{"task_id": "t1", "status": "done"}])
        with patch("ide_scanner.get_primary_ide_key", return_value=""):
            result = _cmd_dispatch_next(runtime, {})
        self.assertFalse(result["ok"])
        self.assertIn("没有待派发", result["error"])

    def test_dispatch_next_rejects_unknown_ide_argument(self):
        runtime = FakeRuntime(tasks=[{"task_id": "t1", "status": "draft"}])
        result = _cmd_dispatch_next(runtime, {"target_ide": "not_an_ide"})
        self.assertFalse(result["ok"])
        self.assertIn("不支持的 IDE", result["error"])

    def test_complete_current_completes_single_running_task(self):
        runtime = FakeRuntime(
            tasks=[{"task_id": "run-1", "title": "进行中", "status": "running"}]
        )
        result = _cmd_complete_current(runtime)
        self.assertTrue(result["ok"])
        self.assertEqual("run-1", result["result"]["task_id"])
        self.assertEqual(["run-1"], runtime.confirmed)

    def test_complete_current_rejects_multiple_running(self):
        runtime = FakeRuntime(
            tasks=[
                {"task_id": "r1", "title": "A", "status": "running"},
                {"task_id": "r2", "title": "B", "status": "dispatched"},
            ]
        )
        result = _cmd_complete_current(runtime)
        self.assertFalse(result["ok"])
        self.assertIn("无法唯一确定", result["error"])
        self.assertEqual([], runtime.confirmed)

    def test_complete_current_rejects_when_none_running(self):
        runtime = FakeRuntime(tasks=[{"task_id": "t1", "status": "draft"}])
        result = _cmd_complete_current(runtime)
        self.assertFalse(result["ok"])
        self.assertIn("没有进行中", result["error"])

    def test_auto_dispatch_on_off_is_idempotent(self):
        on1 = _cmd_auto_dispatch({"value": "on"})
        on2 = _cmd_auto_dispatch({"value": "on"})
        off = _cmd_auto_dispatch({"value": "off"})
        self.assertTrue(on1["result"]["auto_dispatch"])
        self.assertTrue(on2["result"]["auto_dispatch"])
        self.assertFalse(off["result"]["auto_dispatch"])


if __name__ == "__main__":
    unittest.main()
