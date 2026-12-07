"""Loopback-only mock API host for the mobile PWA browser acceptance test."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from flask import Flask, jsonify, make_response, request, send_file
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "server"
sys.path.insert(0, str(SERVER))

from routes.mobile_routes import mobile_bp  # noqa: E402


app = Flask(
    "mobile_preview",
    template_folder=str(SERVER / "templates"),
    static_folder=str(SERVER / "static"),
)
app.register_blueprint(mobile_bp)

PROJECTS = [
    {"path": "C:/Projects/demo", "name": "demo"},
    {"path": "C:/Projects/second", "name": "second"},
]
IDES = [
    {"key": "codex", "name": "Codex", "type": "desktop", "enabled": True},
    {"key": "cursor", "name": "Cursor", "type": "desktop", "enabled": True},
]
TASKS = [
    {"task_id": "task-xss-1", "title": "<img src=x onerror=window.mobileXss=1>", "text": "<script>window.mobileXss=2</script>", "status": "draft", "target_ide": "cursor", "project": "C:/Projects/second", "created_at": "2026-10-06T10:30:00", "classification": {"functional_areas": []}},
    {"task_id": "task-draft-1", "title": "保留草稿", "text": "检查界面", "status": "draft", "target_ide": "codex", "project": "C:/Projects/demo", "created_at": "2026-10-06T10:00:00", "classification": {"functional_areas": []}},
    {"task_id": "task-queued-1", "title": "待派发任务", "text": "审查变更", "status": "queued", "target_ide": "cursor", "project": "C:/Projects/demo", "created_at": "2026-10-06T09:00:00", "classification": {"functional_areas": []}},
    {"task_id": "task-auto-1", "title": "旧数据自动目标", "text": "使用当前 IDE 派发", "status": "draft", "target_ide": "auto", "project": "C:/Projects/second", "created_at": "2026-10-06T08:30:00", "classification": {"functional_areas": []}},
    {"task_id": "task-pending-test-1", "title": "等待验收", "text": "检查结果", "status": "pending_test", "target_ide": "codex", "project": "C:/Projects/second", "created_at": "2026-10-06T08:15:00", "classification": {"functional_areas": []}},
    {"task_id": "task-failed-1", "title": "可见的失败任务", "text": "已失败", "status": "failed", "target_ide": "cursor", "project": "C:/Projects/second", "created_at": "2026-10-06T08:00:00", "classification": {"functional_areas": []}},
    *[{"task_id": f"task-layout-{index}", "title": f"布局滚动任务 {index}", "text": "完整任务内容在详情里显示", "status": "draft", "target_ide": "codex", "project": "C:/Projects/second", "created_at": f"2026-10-06T07:{index:02d}:00", "classification": {"functional_areas": []}} for index in range(1, 6)],
]
REQUESTS: list[dict] = []
CLIPBOARD = [
    {"id": "clip-1", "text": "共享剪贴板引用内容", "pinned": False},
    {"id": "clip-2", "text": "<script>window.composerXss=1</script>", "pinned": True},
]
HISTORY: list[dict] = [
    {"sender": "user", "text": "关联任务原始输入", "target": "codex", "task_id": "task-draft-1", "time": "09:00:00"},
    {"sender": "agent", "text": "另一 IDE 的记录", "target": "cursor", "time": "09:01:00"},
]
CONTROL = {"scenario": "success", "crop_profile": "saved-default"}
CURRENT_PROJECT = PROJECTS[0]["path"]
LAUNCHED_IDES: set[str] = set()
TASK_QUERY_COUNTS: dict[str, int] = {}


@app.get("/__test/state")
def test_state():
    return jsonify({"requests": REQUESTS, "scenario": CONTROL["scenario"], "current_project": CURRENT_PROJECT, "tasks": TASKS})


@app.post("/__test/control")
def test_control():
    global CURRENT_PROJECT
    CONTROL["scenario"] = (request.get_json(silent=True) or {}).get("scenario", "success")
    CONTROL["crop_profile"] = (request.get_json(silent=True) or {}).get("crop_profile", CONTROL["crop_profile"])
    TASK_QUERY_COUNTS.clear()
    if CONTROL["scenario"] == "empty-project":
        CURRENT_PROJECT = ""
    REQUESTS.clear()
    return jsonify({"ok": True})


def record():
    body = request.get_json(silent=True)
    REQUESTS.append({"method": request.method, "path": request.path, "query": request.args.to_dict(flat=True), "json": body})
    return body or {}


OFFLINE_RECEIPTS = {}


@app.before_request
def mock_offline_import():
    if request.path != '/api/mobile/offline-tasks/import':
        return None
    data = record()
    if CONTROL['scenario'] == 'offline-project-removed':
        return jsonify(ok=False, message='原项目已移除'), 409
    import_id = data.get('client_request_id')
    if import_id not in OFFLINE_RECEIPTS:
        task = {'task_id': f'mobile-{import_id}', 'text': data['text'], 'title': data['text'][:60],
                'project': data['project'], 'status': 'draft', 'target_ide': None}
        OFFLINE_RECEIPTS[import_id] = task; TASKS.append(task)
    task = OFFLINE_RECEIPTS[import_id]
    if CONTROL['scenario'] == 'offline-receipt-lost':
        return jsonify(ok=False, message='回执中断'), 503
    if CONTROL['scenario'] == 'offline-import-delayed':
        time.sleep(.8)
    return jsonify(ok=True, task_id=task['task_id'], project=task['project'], status=task['status'])


@app.get("/api/projects")
@app.get("/ping")
def projects():
    return jsonify({"projects": PROJECTS, "current_project": CURRENT_PROJECT})


@app.post("/api/projects/select")
def select_project():
    global CURRENT_PROJECT
    data = record()
    if CONTROL["scenario"] == "project-failure":
        return jsonify({"ok": False, "message": "Mock project switch failure"}), 503
    if CONTROL["scenario"] == "project-delay":
        time.sleep(0.8)
    CURRENT_PROJECT = data.get("path", CURRENT_PROJECT)
    return jsonify({"ok": True, "path": CURRENT_PROJECT, "selected_path": CURRENT_PROJECT, "message": "已选择"})


@app.get("/api/desktop-ides")
def desktop_ides():
    if CONTROL["scenario"] == "empty-ides":
        return jsonify({"ides": [], "allowlist_initialized": True})
    if CONTROL["scenario"] == "ide-list-failure":
        return jsonify({"error": "Mock IDE list failure"}), 503
    return jsonify({"ides": IDES, "allowlist_initialized": True})


@app.get("/api/ide/active_status")
def active_status():
    if CONTROL["scenario"] == "ide-race":
        TASK_QUERY_COUNTS["ide-active"] = TASK_QUERY_COUNTS.get("ide-active", 0) + 1
        count = TASK_QUERY_COUNTS["ide-active"]
        if count == 1:
            time.sleep(0.8)
        cursor_running = count > 1
    else:
        cursor_running = "cursor" in LAUNCHED_IDES
    return jsonify({"ides": [{"key": "codex", "running": True}, {"key": "cursor", "running": cursor_running}]})


@app.post("/api/launch-ide")
def launch_ide():
    data = record()
    key = data.get("key", "")
    if key and CONTROL["scenario"] != "launch-unconfirmed":
        LAUNCHED_IDES.add(key)
    return jsonify({"success": True, "message": "Mock IDE started"})


@app.get("/history")
def history():
    if CONTROL["scenario"] == "history-failure":
        return jsonify({"error": "Mock history failure"}), 503
    limit = request.args.get("limit", default=50, type=int)
    return jsonify(HISTORY[-limit:])


@app.get("/api/ide-profiles/<key>")
def ide_profile(key):
    if CONTROL["scenario"] == "profile-delayed":
        time.sleep(0.8)
    if CONTROL["scenario"] == "profile-failure":
        return jsonify({"ok": False, "error": "Mock profile unavailable"}), 503
    return jsonify({"ok": True, "profile": {"capabilities": ["history", "open_project"] if key == "codex" else []}})


@app.post("/api/stop-ide")
def stop_ide():
    data = record()
    if CONTROL["scenario"] == "stop-failure":
        return jsonify({"success": False, "message": "Mock close failure"}), 503
    LAUNCHED_IDES.discard(data.get("key", ""))
    return jsonify({"success": True, "message": "Mock close requested"})


@app.post("/window/<operation>")
def window_operation(operation):
    record()
    if CONTROL["scenario"] == "window-operation-delayed":
        time.sleep(0.8)
    return jsonify({"ok": CONTROL["scenario"] != "window-operation-failure"})


@app.route("/ide/<key>/open-project", methods=["POST"])
@app.route("/ide/<key>/sessions", methods=["GET"])
@app.route("/ide/<key>/sessions/<thread_id>/open", methods=["POST"])
def ide_operations(key, thread_id=None):
    record()
    if key != "codex" or CONTROL["scenario"] == "capability-conflict":
        return jsonify({"ok": False, "error": "当前 IDE 不支持此操作"}), 409
    if CONTROL["scenario"] == "session-delayed":
        time.sleep(0.8)
    if request.method == "GET":
        return jsonify({"ok": True, "sessions": [{"id": "12345678-1234-1234-1234-123456789abc", "title": "<img src=x onerror=window.toolsXss=1>", "updated_at": "2026-10-08"}]})
    return jsonify({"ok": True, "message": "Mock open requested"})


@app.get("/screenshot/monitors")
def monitors():
    moved = CONTROL["scenario"] == "monitor-moved"
    return jsonify({"ok": True, "monitors": [{"name": "mock-secondary" if moved else "mock-primary", "left": 0, "top": 0, "right": 1920, "bottom": 1080}]})


@app.get("/screenshot/window-info")
def window_info():
    record()
    if CONTROL["scenario"] == "window-missing":
        return jsonify({"ok": False, "error": "Mock window missing"}), 404
    if CONTROL["scenario"] == "identity-delayed":
        time.sleep(0.8)
    return jsonify({"ok": True, "window": {"left": 0, "top": 0, "right": 1200, "bottom": 800}})


@app.route("/screenshot/crop-config", methods=["GET", "POST"])
def crop_config():
    data = record()
    if request.method == "POST" and CONTROL["scenario"] == "crop-conflict":
        return jsonify({"ok": False, "error": "目标显示器已变化，请重新读取"}), 409
    if request.method == "POST":
        CONTROL["crop_profile"] = "saved-updated"
    return jsonify({"ok": True, "monitor": "mock-secondary" if CONTROL["scenario"] == "monitor-moved" else "mock-primary",
                    "config": {"left": 20, "right": 30, "top": 10, "bottom": 15, "calib_width": 640, "calib_height": 400}})


@app.get("/screenshot/full")
def full_preview():
    response = make_response('<svg xmlns="http://www.w3.org/2000/svg" width="640" height="400"><rect width="100%" height="100%" fill="#263247"/></svg>')
    response.headers["Content-Type"] = "image/svg+xml"
    response.headers["X-Capture-Source"] = "monitor" if CONTROL["scenario"] == "preview-fallback" else "window"
    return response


@app.get("/clipboard")
def clipboard_list():
    if CONTROL["scenario"] == "clipboard-failure":
        return jsonify({"error": "Mock clipboard unavailable"}), 503
    return jsonify(sorted(CLIPBOARD, key=lambda item: not item["pinned"]))


@app.post("/clipboard/pin")
def clipboard_pin():
    data = record()
    for item in CLIPBOARD:
        if item["id"] == data.get("id") or item["text"] == data.get("text"):
            item["pinned"] = not item["pinned"]
    return jsonify({"status": "success"})


@app.post("/upload")
def upload():
    file = request.files.get("file")
    REQUESTS.append({"method": "POST", "path": "/upload", "query": {}, "json": None,
                     "file": file.filename if file else "", "form": request.form.to_dict()})
    if CONTROL["scenario"] == "upload-failure":
        return jsonify({"ok": False, "raw": "Mock upload rejected"}), 503
    if CONTROL["scenario"] == "upload-delayed":
        time.sleep(0.8)
    if not file:
        return jsonify({"ok": False, "raw": "Missing file"}), 400
    return jsonify({"ok": True, "path": f"C:/Bridge/uploads/{file.filename}", "url": f"/uploads/{file.filename}"})


@app.post("/send")
def send():
    data = record()
    HISTORY.append({"sender": "user", "text": data.get("text", ""), "target": data.get("target", "auto"), "time": "11:30:00"})
    scenario = CONTROL["scenario"]
    if scenario == "send-delayed-success":
        time.sleep(0.8)
        HISTORY.append({"sender": "agent", "text": "Mock delivery confirmed", "target": data.get("target", "codex"), "time": "11:30:01"})
        return jsonify({"ok": True, "raw": "Mock delivery confirmed", "routed_to": data.get("target", "codex")})
    if scenario == "send-failure":
        return jsonify({"ok": False, "raw": "Mock send failure", "routed_to": "codex"}), 502
    if scenario == "send-business-failure":
        return jsonify({"ok": False, "raw": "Mock business rejection", "routed_to": "codex"})
    if scenario == "send-uncertain":
        # Model a server that received the write but whose response was unavailable.
        return jsonify({"ok": False, "raw": "Connection response unavailable"}), 503
    HISTORY.append({"sender": "agent", "text": "Mock delivery confirmed", "target": data.get("target", "codex"), "time": "11:30:01"})
    return jsonify({"ok": True, "raw": "Mock delivery confirmed", "routed_to": data.get("target", "codex")})


@app.get("/api/tasks")
def tasks():
    REQUESTS.append({"method": "GET", "path": request.path, "query": request.args.to_dict(flat=True), "json": None})
    project = request.args.get("project", "")
    if CONTROL["scenario"] == "task-list-failure":
        return jsonify({"error": "Mock task list failure"}), 503
    if CONTROL["scenario"] == "task-race" and project == "C:/Projects/second":
        time.sleep(0.8)
    query_count = 0
    if CONTROL["scenario"] == "same-project-task-race":
        TASK_QUERY_COUNTS[project] = TASK_QUERY_COUNTS.get(project, 0) + 1
        query_count = TASK_QUERY_COUNTS[project]
        if query_count == 1:
            time.sleep(0.8)
    current = [t for t in TASKS if not project or t.get("project") in (None, project)]
    if CONTROL["scenario"] == "same-project-task-race":
        marker = "task-stale-response" if query_count == 1 else "task-latest-response"
        current = current + [{"task_id": marker, "title": marker, "text": marker, "status": "draft", "target_ide": "cursor", "project": project}]
    return jsonify({"success": True, "tasks": current})


@app.post("/api/tasks/create")
def create_task():
    data = record()
    if CONTROL["scenario"] == "create-delayed":
        time.sleep(0.8)
    task = {"task_id": "task-created-1", "title": data.get("title") or data.get("text", "新任务"), "text": data.get("text", ""), "status": "queued" if data.get("target_ide") not in (None, "", "auto") and not data.get("auto_dispatch") else "draft", "target_ide": data.get("target_ide", "auto"), "project": CURRENT_PROJECT, "created_at": "2026-10-06T11:00:00", "classification": {"functional_areas": []}}
    TASKS[:] = [existing for existing in TASKS if existing.get("task_id") != task["task_id"]]
    TASKS.insert(0, task)
    return jsonify({"ok": True, "task_id": task["task_id"], "task": task})


@app.post("/api/tasks/<task_id>/dispatch")
def dispatch_task(task_id):
    data = record()
    if CONTROL["scenario"] == "dispatch-failure":
        return jsonify({"ok": False, "message": "Mock dispatch failure", "task_id": task_id}), 503
    if CONTROL["scenario"] == "dispatch-delayed":
        time.sleep(0.8)
    task = next((item for item in TASKS if item["task_id"] == task_id), None)
    if task:
        task.update(status="running", target_ide=data.get("target_ide", task.get("target_ide")))
    return jsonify({"ok": True, "task_id": task_id, "reply": "Mock dispatch"})


@app.get("/api/tasks/<task_id>")
def task_detail(task_id):
    record()
    if CONTROL["scenario"] == "detail-failure":
        return jsonify({"error": "Mock detail failure"}), 503
    task = next((item for item in TASKS if item["task_id"] == task_id), None)
    if not task:
        return jsonify({"ok": False, "error": "task_not_found"}), 404
    if CONTROL["scenario"] == "batch-task-moved" and task_id == "task-draft-1":
        task = {**task, "project": "C:/Projects/second"}
    if CONTROL["scenario"] == "batch-status-changed" and task_id == "task-draft-1":
        task = {**task, "status": "running"}
    return jsonify({"ok": True, "task": task})


@app.post("/api/tasks/edit")
def edit_task():
    data = record()
    if CONTROL["scenario"] == "edit-failure":
        return jsonify({"success": False, "message": "Mock edit rejected"}), 503
    if CONTROL["scenario"] == "edit-delayed":
        time.sleep(0.8)
    task = next((item for item in TASKS if item["task_id"] == data.get("task_id")), None)
    if not task:
        return jsonify({"success": False, "message": "Task not found"}), 404
    task.update(text=data["message"], title=data["message"][:60], status="draft")
    return jsonify({"success": True, "message": "任务已更新并退回待派发"})


@app.delete("/api/tasks/<task_id>")
def delete_task(task_id):
    record()
    if CONTROL["scenario"] == "batch-delete-delayed":
        time.sleep(0.8)
    if CONTROL["scenario"] == "batch-delete-partial" and task_id == "task-draft-1":
        return jsonify({"success": False, "message": "Mock one task rejected"}), 400
    if CONTROL["scenario"] == "delete-failure":
        return jsonify({"success": False, "message": "Mock delete rejected"}), 503
    TASKS[:] = [item for item in TASKS if item["task_id"] != task_id]
    return jsonify({"success": True})


@app.post("/api/tasks/feedback")
def task_feedback():
    data = record()
    task = next((item for item in TASKS if item["task_id"] == data.get("task_id")), None)
    if task:
        task.setdefault("feedbacks", []).append({"text": data.get("feedback", "")})
        HISTORY.append({"sender": "user", "text": data.get("feedback", ""), "target": task.get("target_ide"), "task_id": task["task_id"], "time": "11:40:00"})
    return jsonify({"ok": True})


@app.post("/api/tasks/<task_id>/complete")
def complete_task(task_id):
    record()
    task = next((item for item in TASKS if item["task_id"] == task_id), None)
    if task:
        task["status"] = "done"
    return jsonify({"ok": True, "task_id": task_id})


@app.get("/screen/status")
def screen_status():
    return jsonify({"ok": True, "supported": CONTROL["scenario"] != "screen-unsupported", "locked": CONTROL["scenario"] == "screen-locked"})


@app.post("/screen/<operation>")
def screen_operation(operation):
    record()
    if CONTROL["scenario"] == "screen-failure":
        return jsonify({"ok": False, "error": "Mock screen control failed"}), 400
    return jsonify({"ok": True, "locked_after": CONTROL["scenario"] == "screen-locked"})


@app.route("/api/mobile/opencode/sessions", methods=["GET", "POST"])
@app.get("/api/mobile/opencode/sessions/<session_id>")
def mobile_oc_sessions(session_id=None):
    data = record()
    project = data.get("project") if request.method == "POST" else request.args.get("project")
    if CONTROL["scenario"] == "oc-delayed":
        time.sleep(0.8)
    if CONTROL["scenario"] == "oc-auth-failure":
        return jsonify({"ok": False, "error": "OpenCode 认证失败"}), 409
    session = {"id": "ses_mock", "title": data.get("title") or f'{project} <img src=x onerror=window.ocXss=1>'}
    if request.method == "POST":
        return jsonify({"ok": True, "session": session})
    if session_id:
        return jsonify({"ok": True, "session": session, "messages": [{"role": "user", "text": "用户输入"}, {"role": "assistant", "text": "<script>window.ocXss=2</script> OpenCode 实际回复"}]})
    return jsonify({"ok": True, "sessions": [session]})


@app.get("/screenshot/crop")
def screenshot():
    REQUESTS.append({"method": "GET", "path": request.path, "query": request.args.to_dict(flat=True), "json": None})
    if CONTROL["scenario"] == "screenshot-failure":
        return jsonify({"error": "Mock screenshot unavailable"}), 503
    if CONTROL["scenario"] == "screenshot-delayed":
        time.sleep(0.2)
    if CONTROL["scenario"] == "screenshot-slow":
        time.sleep(5.5)
    # The mock server models the currently saved crop config; profile changes affect the returned image ratio.
    dimensions = {"saved-default": (320, 300), "saved-updated": (400, 180)}.get(CONTROL["crop_profile"], (320, 300))
    width, height = dimensions
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}"><rect width="100%" height="100%" fill="#263247"/></svg>'
    response = make_response(svg, 200)
    response.headers["Content-Type"] = "image/svg+xml"
    response.headers["X-Window-Found"] = "false" if CONTROL["scenario"] == "screenshot-window-not-found" else "true"
    return response


def main():
    server = make_server("127.0.0.1", 0, app, threaded=True)
    print(json.dumps({"ready": True, "url": f"http://127.0.0.1:{server.server_port}"}), flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
