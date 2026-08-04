import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask


SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
sys.path.insert(0, str(SERVER_DIR))

from routes.task_routes import task_bp  # noqa: E402


class FakeRuntime:
    def __init__(self, tasks=None):
        self._tasks = list(tasks or [])

    def get_task(self, task_id):
        for task in self._tasks:
            if task.get("task_id") == task_id:
                return task
        return None

    def assign_task(self, task_id, ide):
        for task in self._tasks:
            if task.get("task_id") == task_id:
                task["target_ide"] = ide
                task["status"] = "queued"
                return task
        return None


class TaskDispatchRouteTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__)
        app.register_blueprint(task_bp)
        self.client = app.test_client()

    def test_dispatch_missing_task_returns_404(self):
        with patch("shared_runtime.runtime", FakeRuntime([])):
            resp = self.client.post("/api/tasks/nope/dispatch", json={})
        self.assertEqual(404, resp.status_code)

    def test_dispatch_rejects_done_task(self):
        runtime = FakeRuntime([{"task_id": "t1", "status": "done"}])
        with patch("shared_runtime.runtime", runtime):
            resp = self.client.post("/api/tasks/t1/dispatch", json={})
        self.assertEqual(400, resp.status_code)
        self.assertIn("不允许派发", resp.get_json()["message"])

    def test_dispatch_assigns_and_dispatches(self):
        runtime = FakeRuntime([{"task_id": "t1", "title": "任务", "status": "draft"}])
        with patch("shared_runtime.runtime", runtime), patch(
            "ide_scanner.get_primary_ide_key",
            return_value="",
        ), patch(
            "dispatch_utils.dispatch_task",
            return_value=(True, "已派发到 CODEX"),
        ) as dispatch:
            resp = self.client.post("/api/tasks/t1/dispatch", json={})
        self.assertEqual(200, resp.status_code)
        body = resp.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual("t1", body["task_id"])
        self.assertEqual("codex", runtime.get_task("t1")["target_ide"])
        self.assertEqual("queued", runtime.get_task("t1")["status"])
        dispatch.assert_called_once()

    def test_dispatch_uses_target_ide_argument(self):
        runtime = FakeRuntime([{"task_id": "t1", "status": "pending"}])
        with patch("shared_runtime.runtime", runtime), patch(
            "dispatch_utils.dispatch_task",
            return_value=(True, "ok"),
        ) as dispatch:
            resp = self.client.post(
                "/api/tasks/t1/dispatch",
                json={"target_ide": "trae"},
            )
        self.assertEqual(200, resp.status_code)
        self.assertEqual("trae", runtime.get_task("t1")["target_ide"])
        dispatch.assert_called_once()

    def test_dispatch_failure_keeps_task_queued(self):
        runtime = FakeRuntime([{"task_id": "t1", "status": "draft"}])
        with patch("shared_runtime.runtime", runtime), patch(
            "ide_scanner.get_primary_ide_key",
            return_value="",
        ), patch(
            "dispatch_utils.dispatch_task",
            return_value=(False, "IDE 不可达"),
        ):
            resp = self.client.post("/api/tasks/t1/dispatch", json={})
        self.assertEqual(503, resp.status_code)
        self.assertFalse(resp.get_json()["ok"])
        self.assertEqual("queued", runtime.get_task("t1")["status"])
        self.assertEqual("codex", runtime.get_task("t1")["target_ide"])


if __name__ == "__main__":
    unittest.main()
