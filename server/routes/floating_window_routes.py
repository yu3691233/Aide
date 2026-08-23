import ctypes
import os
import time
from ctypes import wintypes
from datetime import datetime

import psutil
from flask import Blueprint, jsonify, request

from config import load_settings, normalize_project_path, project_path_key, is_ide_enabled
from paths import BRIDGE_DIR as BASE_DIR
from project_capabilities import enrich_project, inspect_project_capabilities
from routes.task_routes import map_task_for_client
from task_contracts import is_inspiration, summarize_tasks_for_project, task_matches_project


floating_window_bp = Blueprint("floating_window", __name__)


def _local_only():
    """Keep PC-file queue operations unavailable to LAN clients."""
    remote = (request.remote_addr or "").split("%", 1)[0]
    if remote not in {"127.0.0.1", "::1"}:
        return jsonify({"ok": False, "error": "APK 待安装队列仅允许本机浮窗访问"}), 403
    return None


def _browser_window():
    if os.name != "nt":
        return None
    supported = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe"}
    matches = []
    user32 = ctypes.windll.user32
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def visit(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        try:
            name = psutil.Process(pid.value).name().lower()
        except (psutil.Error, OSError):
            return True
        if name in supported:
            title = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, title, length + 1)
            matches.append((int(hwnd), name, title.value))
        return True

    user32.EnumWindows(callback_type(visit), 0)
    return matches[0] if matches else None


def _current_project(settings):
    current = normalize_project_path(settings.get("current_project") or settings.get("project_dir") or "")
    projects = settings.get("projects", [])
    match = next(
        (
            item for item in projects
            if project_path_key(item.get("path", "")) == project_path_key(current)
        ),
        None,
    )
    if match:
        return enrich_project(match)
    if current:
        return enrich_project({"path": current, "name": current.rsplit("\\", 1)[-1]})
    return None


def _ide_statuses():
    import ide_scanner
    from dispatch_utils import get_ide_running_statuses
    from shared_runtime import runtime

    all_ides = ide_scanner.get_all_ides()
    running_statuses = get_ide_running_statuses(all_ides)
    settings = load_settings()
    result = []
    for ide_info in all_ides:
        key = ide_info.get("key", "")
        runtime_status = runtime.get_ide_status(key) or {}
        runtime_state = runtime_status.get("status", "idle")
        running = bool(running_statuses.get(key, False))
        busy = runtime_state == "busy"
        # 租约已过期时视为可派发
        if busy and runtime_status.get("lease_expires_at"):
            try:
                from datetime import datetime
                expires = datetime.fromisoformat(runtime_status["lease_expires_at"])
                if expires <= datetime.now():
                    busy = False
            except Exception:
                pass
        dispatchable = running and not busy
        blocking_reasons = []
        if not running:
            blocking_reasons.append("ide_not_running")
        if busy:
            blocking_reasons.append("ide_busy")
        result.append({
            "key": key,
            "name": ide_info.get("name", key),
            "path": ide_info.get("path", ""),
            "icon_url": (
                f"{request.host_url.rstrip('/')}/api/desktop-ides/{key}/icon"
                if ide_info.get("path") and key else ""
            ),
            "running": running,
            "status": runtime_state,
            "busy": busy,
            "current_task_id": runtime_status.get("current_task_id"),
            "dispatchable": dispatchable,
            "blocking_reasons": blocking_reasons,
            "block_reason": blocking_reasons[0] if blocking_reasons else None,
            "lease_expires_at": runtime_status.get("lease_expires_at"),
            "error": runtime_status.get("error"),
            "is_primary": bool(ide_info.get("is_primary", False)),
            "accept_test_tasks": bool(ide_info.get("accept_test_tasks", False)),
            "enabled": is_ide_enabled(settings, key),
        })
    return result


def _foreground_ide_key(ides):
    """Return the supported IDE owning the foreground window without activating it."""
    if os.name != "nt":
        return None
    try:
        hwnd = int(ctypes.windll.user32.GetForegroundWindow() or 0)
        if not hwnd:
            return None
        pid = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return None
        process = psutil.Process(pid.value)
        actual_path = os.path.normcase(os.path.abspath(process.exe() or ""))
        actual_name = (process.name() or os.path.basename(actual_path)).lower()
    except (OSError, psutil.Error, AttributeError):
        return None

    for ide in ides:
        if not ide.get("running"):
            continue
        target_path = os.path.normcase(os.path.abspath(ide.get("path") or ""))
        target_name = os.path.basename(target_path).lower()
        if target_path and actual_path == target_path:
            return ide.get("key")
        if target_name and actual_name == target_name:
            return ide.get("key")
    return None


def _selected_target(settings, ides):
    foreground_key = _foreground_ide_key(ides)
    if foreground_key:
        return next((item for item in ides if item["key"] == foreground_key), None)

    running = [item for item in ides if item.get("running")]
    if len(running) == 1:
        return running[0]

    configured = str(settings.get("desktop_ide") or "auto").strip().lower()
    if configured and configured != "auto":
        match = next((item for item in ides if item["key"] == configured and item.get("running")), None)
        if match:
            return match
    return next((item for item in ides if item.get("dispatchable")), None)


@floating_window_bp.route("/api/floating-window/bootstrap", methods=["GET"])
def api_floating_window_bootstrap():
    settings = load_settings()
    project = _current_project(settings)
    project_path = project.get("path") if project else ""

    from shared_runtime import runtime

    strict = request.args.get("strict_project", "1") != "0"
    all_tasks = runtime.read_tasks()
    try:
        import media_watcher
        sync_fn = getattr(media_watcher, "sync_completed_media_shot_tasks", None)
        if callable(sync_fn):
            sync_fn(runtime=runtime, tasks=all_tasks)
    except Exception:
        pass
    summary = summarize_tasks_for_project(
        all_tasks,
        project_path=project_path,
        strict_project=strict,
        limit=50,
    )
    inspirations = [
        task for task in all_tasks
        if isinstance(task, dict)
        and is_inspiration(task)
        and task_matches_project(task, project_path, strict_project=strict)
    ]
    inspirations.sort(
        key=lambda task: str(task.get("updated_at") or task.get("created_at") or ""),
        reverse=True,
    )
    completed = [
        task for task in all_tasks
        if isinstance(task, dict)
        and not is_inspiration(task)
        and (task.get("status") or "").lower() in {"done", "completed"}
        and task_matches_project(task, project_path, strict_project=strict)
    ]
    completed.sort(
        key=lambda task: str(task.get("completed_at") or task.get("updated_at") or ""),
        reverse=True,
    )
    ides = _ide_statuses()
    selected = _selected_target(settings, ides)

    capabilities = project.get("capabilities", ["general"]) if project else ["general"]
    apk_queue = None
    android_devices = None
    if "android" in capabilities:
        try:
            from routes.device_routes import get_device_snapshot

            android_devices = get_device_snapshot()
        except Exception as exc:
            android_devices = {"ok": False, "devices": [], "error": str(exc)}
        try:
            from apk_install_queue import get_queue_snapshot

            apk_queue = get_queue_snapshot()
        except Exception as exc:
            apk_queue = {"items": [], "devices": [], "authorized_devices": [], "error": str(exc)}

    return jsonify({
        "ok": True,
        "schema_version": 1,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "project": project,
        "capabilities": capabilities,
        "ides": ides,
        "selected_target": selected,
        "task_summary": summary["summary"],
        "tasks": [
            map_task_for_client(task)
            for task in [*summary["tasks"], *completed[:50], *inspirations[:20]]
        ],
        "warnings": summary["warnings"],
        # Additive field: old floating-window clients can ignore it.
        "apk_install_queue": apk_queue,
        "android_devices": android_devices,
    })


@floating_window_bp.route("/api/floating-window/apk-queue", methods=["GET", "POST"])
def api_floating_window_apk_queue():
    blocked = _local_only()
    if blocked:
        return blocked
    from apk_install_queue import add_apk, get_queue_snapshot

    if request.method == "GET":
        return jsonify({"ok": True, **get_queue_snapshot()})
    path = str((request.json or {}).get("path") or "").strip()
    if not path:
        return jsonify({"ok": False, "error": "缺少 APK 文件路径"}), 400
    try:
        item = add_apk(path)
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, "message": "APK 已加入待安装队列", "item": item}), 201


@floating_window_bp.route("/api/floating-window/apk-queue/<item_id>/reselect", methods=["POST"])
def api_floating_window_apk_queue_reselect(item_id):
    blocked = _local_only()
    if blocked:
        return blocked
    from apk_install_queue import reselect_apk

    path = str((request.json or {}).get("path") or "").strip()
    if not path:
        return jsonify({"ok": False, "error": "缺少 APK 文件路径"}), 400
    try:
        item = reselect_apk(item_id, path)
    except KeyError as exc:
        return jsonify({"ok": False, "error": str(exc.args[0])}), 404
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    return jsonify({"ok": True, "message": "APK 文件已重新选择", "item": item})


@floating_window_bp.route("/api/floating-window/apk-queue/<item_id>", methods=["DELETE"])
def api_floating_window_apk_queue_delete(item_id):
    blocked = _local_only()
    if blocked:
        return blocked
    from apk_install_queue import remove_item

    if not remove_item(item_id):
        return jsonify({"ok": False, "error": "待安装任务不存在"}), 404
    return jsonify({"ok": True, "message": "待安装任务已关闭"})


@floating_window_bp.route("/api/floating-window/apk-queue/<item_id>/install", methods=["POST"])
def api_floating_window_apk_queue_install(item_id):
    blocked = _local_only()
    if blocked:
        return blocked
    from apk_install_queue import install_item

    data = request.json or {}
    target_device = str(data.get("target_device") or "").strip()
    if not target_device:
        return jsonify({"ok": False, "error": "请选择目标设备"}), 400
    try:
        result = install_item(
            item_id,
            target_device,
            confirm_update=data.get("confirm_update") is True,
        )
    except KeyError as exc:
        return jsonify({"ok": False, "error": str(exc.args[0])}), 404
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": f"安装失败：{exc}"}), 500
    if result.get("requires_update_confirmation"):
        return jsonify(result), 409
    return jsonify(result)


@floating_window_bp.route("/api/floating-window/apk-queue/<item_id>/open", methods=["POST"])
def api_floating_window_apk_queue_open(item_id):
    blocked = _local_only()
    if blocked:
        return blocked
    from apk_install_queue import open_installed_app

    target_device = str((request.json or {}).get("target_device") or "").strip()
    try:
        result = open_installed_app(item_id, target_device)
    except KeyError as exc:
        return jsonify({"ok": False, "error": str(exc.args[0])}), 404
    except ValueError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400
    except RuntimeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    return jsonify(result)


@floating_window_bp.route("/api/floating-window/web-refresh", methods=["POST"])
def api_floating_window_web_refresh():
    browser = _browser_window()
    if not browser:
        return jsonify({"ok": False, "message": "未找到可刷新的浏览器窗口"}), 404
    hwnd, process_name, title = browser
    try:
        user32 = ctypes.windll.user32
        user32.ShowWindow(hwnd, 9)
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.15)
        import pyautogui
        pyautogui.hotkey("ctrl", "r")
    except (AttributeError, OSError) as exc:
        return jsonify({"ok": False, "message": f"刷新浏览器失败：{exc}"}), 500
    return jsonify({
        "ok": True,
        "message": "浏览器页面已刷新",
        "browser": process_name,
        "title": title,
    })
