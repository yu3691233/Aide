"""<AIDE> 指令协议：POST /api/browser-command

浏览器插件是网页版 ChatGPT 的“手”，通过 AideLink 执行指令。本端点承担
第三层保护：服务端原子幂等。配合插件端的两层保护（启动历史基线过滤、
指令唯一 ID + 本地执行记录），任何一层失效时其余层仍能阻止重复执行。

- 每条指令必须携带唯一 command_id（一次具体操作）；
- 服务端用模块级锁保证“检查-执行-记录”原子，多窗口/崩溃重放只执行一次；
- 已执行的 command_id 直接返回 duplicate，不重复执行；
- 指令按白名单校验，未知指令直接拒绝。
"""

import re
import threading
from datetime import datetime

from flask import Blueprint, jsonify, request

from json_utils import safe_read_json, safe_write_json
from paths import STATE_DIR

browser_command_bp = Blueprint("browser_command", __name__)

COMMAND_LOG_PATH = STATE_DIR / "browser_command_log.json"
AUTO_DISPATCH_CONFIG_PATH = STATE_DIR / "browser_command_config.json"

ALLOWED_COMMANDS = {"status", "dispatch_next", "complete_current", "auto_dispatch"}
_COMMAND_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_exec_lock = threading.Lock()


def _read_log():
    return safe_read_json(COMMAND_LOG_PATH, default={})


def _write_log(log):
    safe_write_json(COMMAND_LOG_PATH, log)


def _cmd_status(runtime):
    """查询型指令：只读任务池统计，风险最低。"""
    tasks = runtime.read_tasks()

    def count(statuses):
        return sum(1 for t in tasks if t.get("status") in statuses)

    ides = runtime.get_ide_status() or {}
    return {
        "ok": True,
        "result": {
            "pending_dispatch": count({"draft", "pending", "queued"}),
            "running": count({"running", "dispatched"}),
            "pending_test": count({"pending_test"}),
            "done": count({"done"}),
            "failed": count({"failed"}),
            "ides": {
                str(key): str(value.get("status") or "unknown")
                for key, value in ides.items()
            },
        },
    }


def _cmd_dispatch_next(runtime, arguments):
    """一次性动作：派发最旧的一条待派发任务。

    IDE 选择顺序：arguments.target_ide -> 主 IDE -> codex。
    没有待派发任务时拒绝执行。
    """
    from task_runtime import SUPPORTED_IDES
    from dispatch_utils import dispatch_task
    from ide_scanner import get_primary_ide_key

    ide = str(arguments.get("target_ide") or "").strip().lower()
    if ide and ide not in SUPPORTED_IDES:
        return {"ok": False, "error": f"不支持的 IDE 目标: {ide}"}
    if not ide:
        ide = str(get_primary_ide_key() or "").strip().lower()
    if not ide or ide not in SUPPORTED_IDES:
        ide = "codex"

    tasks = runtime.read_tasks()
    candidates = [
        task
        for task in tasks
        if task.get("status") in ("draft", "pending") and not task.get("target_ide")
    ]
    candidates.sort(key=lambda t: t.get("created_at") or t.get("updated_at") or "")
    if not candidates:
        return {"ok": False, "error": "没有待派发的任务"}

    task = candidates[0]
    assigned = runtime.assign_task(task["task_id"], ide)
    if not assigned:
        return {"ok": False, "error": f"任务 {task['task_id']} 分配失败"}
    ok, message = dispatch_task(assigned, runtime)
    return {
        "ok": ok,
        "error": None if ok else message,
        "result": {
            "task_id": task["task_id"],
            "title": task.get("title") or "",
            "target_ide": ide,
            "message": message,
        },
    }


def _cmd_complete_current(runtime):
    """一次性动作：完成当前进行中的唯一任务。

    存在多个进行中任务（或多个 IDE 各占一个）时拒绝执行，
    不自行猜测操作对象。
    """
    tasks = runtime.read_tasks()
    running = [t for t in tasks if t.get("status") in ("running", "dispatched")]
    if not running:
        return {"ok": False, "error": "当前没有进行中的任务"}
    if len(running) > 1:
        titles = "、".join(str(t.get("title") or t.get("task_id")) for t in running[:3])
        return {
            "ok": False,
            "error": f"有 {len(running)} 个进行中任务，无法唯一确定完成对象：{titles}",
        }
    task = running[0]
    done = runtime.confirm_task_done(task["task_id"], is_manual=True)
    if not done:
        return {"ok": False, "error": f"任务 {task['task_id']} 完成失败"}
    return {
        "ok": True,
        "result": {
            "task_id": task["task_id"],
            "title": task.get("title") or "",
            "status": "done",
        },
    }


def _cmd_auto_dispatch(arguments):
    """状态设置型指令：幂等开关，重复设置为 on 结果仍为 on。"""
    value = str(arguments.get("value") or "").strip().lower()
    config = safe_read_json(AUTO_DISPATCH_CONFIG_PATH, default={})
    if value in ("on", "off"):
        config["auto_dispatch"] = value == "on"
        config["updated_at"] = datetime.now().isoformat(timespec="seconds")
        safe_write_json(AUTO_DISPATCH_CONFIG_PATH, config)
    return {
        "ok": True,
        "result": {"auto_dispatch": bool(config.get("auto_dispatch", False))},
    }


def _execute_command(command, arguments):
    from shared_runtime import runtime

    if command == "status":
        return _cmd_status(runtime)
    if command == "dispatch_next":
        return _cmd_dispatch_next(runtime, arguments)
    if command == "complete_current":
        return _cmd_complete_current(runtime)
    if command == "auto_dispatch":
        return _cmd_auto_dispatch(arguments)
    return {"ok": False, "error": f"不支持的指令: {command}"}


@browser_command_bp.route("/api/browser-command", methods=["POST"])
def api_browser_command():
    data = request.get_json(silent=True) or {}
    command_id = str(data.get("command_id") or "").strip()
    command = str(data.get("command") or "").strip().lower()
    arguments = data.get("arguments") or {}
    if not isinstance(arguments, dict):
        arguments = {}

    if not _COMMAND_ID_RE.match(command_id):
        return jsonify({"ok": False, "error": "command_id 格式不合法"}), 400
    if command not in ALLOWED_COMMANDS:
        return jsonify({"ok": False, "error": f"不支持的指令: {command}"}), 400

    # 原子幂等：锁内完成“检查-执行-记录”，多窗口并发也只执行一次。
    with _exec_lock:
        log = _read_log()
        if command_id in log:
            return jsonify({
                "ok": True,
                "duplicate": True,
                "command_id": command_id,
                "command": command,
            })
        try:
            outcome = _execute_command(command, arguments)
        except Exception as exc:  # noqa: BLE001 - 指令执行失败也要记录，防止无限重试
            outcome = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

        record = {
            "command": command,
            "status": "success" if outcome.get("ok") else "error",
            "executed_at": datetime.now().isoformat(timespec="seconds"),
            "result": outcome.get("result"),
            "error": outcome.get("error"),
        }
        log[command_id] = record
        _write_log(log)
        return jsonify({
            "ok": True,
            "duplicate": False,
            "command_id": command_id,
            "command": command,
            "status": record["status"],
            "result": outcome.get("result"),
            "error": outcome.get("error"),
        })
