import sys
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from flask import Flask

SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
sys.path.insert(0, str(SERVER_DIR))

from routes.task_routes import task_bp


class FakeRuntime:
    def __init__(self, tasks=None):
        self.tasks = list(tasks or [])

    def create_task(self, **kwargs):
        task = {"task_id": kwargs.get("task_id", "task-1"), **kwargs}
        self.tasks.append(task)
        return task

    def read_tasks(self):
        return list(self.tasks)

    def write_tasks(self, tasks):
        self.tasks = list(tasks)

    def get_task(self, task_id):
        for task in self.tasks:
            if task.get("task_id") == task_id:
                return dict(task)
        return None


class TaskDetailRoutesTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.register_blueprint(task_bp)
        self.client = self.app.test_client()
        self.runtime = FakeRuntime([
            {
                "task_id": "task-user-1",
                "text": "修复界面显示问题",
                "title": "修复界面显示问题",
                "status": "pending",
                "target_ide": "codex",
                "source": "web",
                "metadata": {
                    "surface": "web",
                    "device_label": "Chrome-PC",
                },
                "created_at": "2026-10-05T10:00:00",
            },
            {
                "task_id": "task-test-internal",
                "text": "内部自动化验证任务",
                "title": "内部测试",
                "status": "done",
                "metadata": {
                    "is_test": True,
                },
                "created_at": "2026-10-05T10:05:00",
            },
            {
                "task_id": "task-chat-item",
                "text": "用户聊天消息记录",
                "title": "用户提问",
                "task_type": "chat",
                "status": "done",
                "created_at": "2026-10-05T10:10:00",
            },
        ])

    def test_get_existing_task_success(self):
        with patch("shared_runtime.runtime", self.runtime):
            resp = self.client.get("/api/tasks/task-user-1")

        self.assertEqual(200, resp.status_code)
        data = resp.get_json()
        self.assertTrue(data.get("success"))
        self.assertTrue(data.get("ok"))
        task = data.get("task")
        self.assertIsNotNone(task)
        self.assertEqual("task-user-1", task.get("task_id"))
        self.assertEqual("修复界面显示问题", task.get("text"))
        self.assertEqual("修复界面显示问题", task.get("message"))
        self.assertEqual("Chrome-PC", task.get("device_label"))
        self.assertIn("classification", task)
        self.assertIn("allowed_actions", task)

    def test_get_task_alias_route(self):
        with patch("shared_runtime.runtime", self.runtime):
            resp = self.client.get("/tasks/task-user-1")

        self.assertEqual(200, resp.status_code)
        data = resp.get_json()
        self.assertTrue(data.get("success"))
        self.assertTrue(data.get("ok"))
        self.assertEqual("task-user-1", data["task"]["task_id"])

    def test_get_nonexistent_task_returns_404_json(self):
        with patch("shared_runtime.runtime", self.runtime):
            resp = self.client.get("/api/tasks/task-not-exist")

        self.assertEqual(404, resp.status_code)
        data = resp.get_json()
        self.assertFalse(data.get("success"))
        self.assertFalse(data.get("ok"))
        self.assertEqual("task_not_found", data.get("error"))
        self.assertIn("task-not-exist", data.get("message", ""))

    def test_internal_test_task_hidden_by_default(self):
        with patch("shared_runtime.runtime", self.runtime):
            resp = self.client.get("/api/tasks/task-test-internal")

        self.assertEqual(404, resp.status_code)
        data = resp.get_json()
        self.assertEqual("task_not_found", data.get("error"))

    def test_internal_test_task_visible_when_explicitly_included(self):
        with patch("shared_runtime.runtime", self.runtime):
            resp = self.client.get("/api/tasks/task-test-internal?include_test_tasks=1")

        self.assertEqual(200, resp.status_code)
        data = resp.get_json()
        self.assertTrue(data.get("success"))
        self.assertEqual("task-test-internal", data["task"]["task_id"])

    def test_chat_task_hidden_matching_list_visibility(self):
        with patch("shared_runtime.runtime", self.runtime):
            resp = self.client.get("/api/tasks/task-chat-item")

        self.assertEqual(404, resp.status_code)
        data = resp.get_json()
        self.assertEqual("task_not_found", data.get("error"))

    def test_query_has_no_side_effects(self):
        initial_tasks = [dict(t) for t in self.runtime.tasks]
        with patch("shared_runtime.runtime", self.runtime):
            with patch("routes.task_routes._scan_logs_for_errors_and_create_tasks") as mock_scan:
                resp = self.client.get("/api/tasks/task-user-1")
                self.assertEqual(200, resp.status_code)
                mock_scan.assert_not_called()

        self.assertEqual(initial_tasks, self.runtime.tasks)

    def test_runtime_exception_not_disguised_as_not_found(self):
        broken_runtime = MagicMock()
        broken_runtime.get_task.side_effect = RuntimeError("database disk I/O error")
        with patch("shared_runtime.runtime", broken_runtime):
            resp = self.client.get("/api/tasks/task-user-1")
            self.assertEqual(500, resp.status_code)
            self.assertNotEqual(404, resp.status_code)


if __name__ == "__main__":
    unittest.main()
