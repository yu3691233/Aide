import ctypes
from ctypes import wintypes
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path
import socket
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from floating_icons import IconFactory
from floating_window_geometry import compute_window_geometry

import io

from PIL import Image, ImageDraw, ImageTk, ImageFont


def _enable_dpi_awareness():
    """开启进程级 DPI 感知，避免浮窗被 DWM 位图拉伸导致字体发虚。

    必须在创建 Tk root 之前调用。与截图/注入等模块一致使用 per-monitor 感知；
    本函数仅在浮窗子进程内生效，不影响已各自开启 DPI 感知的服务器模块。
    """
    if os.name != "nt":
        return
    try:
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(
            ctypes.c_void_p(-4)
        ):
            return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


def _geometry_for_monitor(monitor):
    if not monitor or len(monitor) < 4:
        return compute_window_geometry(1920, 1040, 96)
    _left, _top, work_width, work_height = monitor[:4]
    dpi_scale = float(monitor[6] or 1.0) if len(monitor) >= 7 else 1.0
    return compute_window_geometry(
        work_width,
        work_height,
        round(dpi_scale * 96),
    )


def _clamp_size(value, minimum, maximum, fallback):
    try:
        v = int(round(value))
    except Exception:
        return int(fallback)
    return max(int(minimum), min(v, int(maximum)))


def _process_path(pid):
    """Return a process executable path using only the Win32 API."""
    if os.name != "nt" or not pid:
        return ""
    process_handle = None
    try:
        kernel32 = ctypes.windll.kernel32
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        process_handle = kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid)
        )
        if not process_handle:
            return ""
        path_buffer = ctypes.create_unicode_buffer(32768)
        path_length = wintypes.DWORD(len(path_buffer))
        if not kernel32.QueryFullProcessImageNameW(
            process_handle, 0, path_buffer, ctypes.byref(path_length)
        ):
            return ""
        return os.path.normcase(os.path.abspath(path_buffer.value))
    except (AttributeError, OSError):
        return ""
    finally:
        if process_handle:
            try:
                ctypes.windll.kernel32.CloseHandle(process_handle)
            except (AttributeError, OSError):
                pass


def _foreground_process_path():
    """Return the foreground window executable path without activating it."""
    if os.name != "nt":
        return ""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return _process_path(pid.value)
    except (AttributeError, OSError):
        return ""


def _foreground_window_handle():
    if os.name != "nt":
        return 0
    try:
        return int(ctypes.windll.user32.GetForegroundWindow() or 0)
    except (AttributeError, OSError):
        return 0


def _ide_window_rect(executable_path):
    """Return the largest visible top-level window owned by an executable."""
    if os.name != "nt" or not executable_path:
        return None
    target_path = os.path.normcase(os.path.abspath(executable_path))
    target_name = os.path.basename(target_path)
    candidates = []
    try:
        user32 = ctypes.windll.user32
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def visit(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                return True
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            actual_path = _process_path(pid.value)
            if not actual_path:
                return True
            if actual_path != target_path and os.path.basename(actual_path) != target_name:
                return True
            rect = wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                width = max(0, rect.right - rect.left)
                height = max(0, rect.bottom - rect.top)
                if width and height:
                    candidates.append((width * height, rect.left, rect.top, rect.right, rect.bottom))
            return True

        user32.EnumWindows(callback_type(visit), 0)
    except (AttributeError, OSError):
        return None
    if not candidates:
        return None
    _area, left, top, right, bottom = max(candidates)
    return left, top, right, bottom


def _is_foreground_ide(ides, foreground_path=None):
    """Whether the foreground executable matches an enabled, running IDE or a Web browser."""
    actual_path = os.path.normcase(os.path.abspath(
        foreground_path if foreground_path is not None else _foreground_process_path()
    )) if (foreground_path is not None or os.name == "nt") else ""
    if not actual_path:
        return False
    actual_name = os.path.basename(actual_path).lower()

    # 1. 如果前台是浏览器 (Chrome/Edge/Brave/Firefox 等)，且当前项目支持 Web 或用户在 Web 交互，保持置顶
    browser_names = {"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe"}
    if actual_name in browser_names:
        return True

    # 2. 检查 IDE
    for ide in ides or []:
        if not ide.get("running"):
            continue
        target = ide.get("path") or ""
        if not target:
            continue
        target_path = os.path.normcase(os.path.abspath(target))
        if actual_path == target_path or actual_name == os.path.basename(target_path).lower():
            return True
    return False

# ctypes: 在模块加载时一次性配置函数签名，避免拖动过程中频繁重绑 argtypes
# 触发原生层异常。同时提供 IsWindow 以校验跨 DPI 拖动时根窗口句柄是否仍然有效。
_SET_WINDOW_POS = None
_IS_WINDOW = None
if os.name == "nt":
    try:
        _set_window_pos = ctypes.windll.user32.SetWindowPos
        _set_window_pos.argtypes = (
            wintypes.HWND,
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        )
        _set_window_pos.restype = wintypes.BOOL
        _is_window = ctypes.windll.user32.IsWindow
        _is_window.argtypes = (wintypes.HWND,)
        _is_window.restype = wintypes.BOOL
        _IS_WINDOW = _is_window
    except (AttributeError, OSError):
        _set_window_pos = None
        _IS_WINDOW = None


def _set_window_rect(hwnd, x, y, w, h):
    """用 SetWindowPos 把窗口精确摆到虚拟屏坐标（支持负坐标，绕过 Tk geometry 的限制）。

    跨 DPI 显示器拖动时，根窗口可能被 DWM 重建；先用 IsWindow 验证句柄，避免
    向失效句柄发起原生调用导致进程被静默终止（曾出现拖动跨屏闪退的现象）。
    """
    if _set_window_pos is None:
        return
    try:
        handle = int(hwnd)
    except (TypeError, ValueError):
        return
    if not handle:
        return
    if _IS_WINDOW is not None:
        try:
            if not _IS_WINDOW(handle):
                return
        except Exception:
            pass
    try:
        SWP_NOZORDER = 0x04
        SWP_NOACTIVATE = 0x10
        SWP_SHOWWINDOW = 0x40
        _set_window_pos(
            handle,
            0,
            int(x),
            int(y),
            int(w),
            int(h),
            SWP_NOZORDER | SWP_NOACTIVATE | SWP_SHOWWINDOW,
        )
    except Exception:
        pass


def _toplevel_window_handle(window):
    if os.name != "nt":
        return window.winfo_id()
    client_handle = window.winfo_id()
    try:
        get_ancestor = ctypes.windll.user32.GetAncestor
        get_ancestor.argtypes = (wintypes.HWND, wintypes.UINT)
        get_ancestor.restype = wintypes.HWND
        root_handle = get_ancestor(int(client_handle), 2)
        if root_handle:
            return root_handle
    except (AttributeError, OSError, TypeError, ValueError):
        pass
    try:
        frame_handle = window.wm_frame()
        return int(str(frame_handle), 0)
    except (AttributeError, TypeError, ValueError):
        return client_handle


def _begin_native_window_drag(window):
    if os.name != "nt":
        return False
    try:
        user32 = ctypes.windll.user32
        user32.ReleaseCapture()
        send_message = user32.SendMessageW
        send_message.argtypes = (
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        )
        send_message.restype = wintypes.LPARAM
        send_message(
            int(_toplevel_window_handle(window)),
            0x00A1,
            2,
            0,
        )
        return True
    except (AttributeError, OSError, TypeError, ValueError):
        return False


def _install_window_exception_logger():
    """把未捕获异常写到 state/_fw_err.log，方便排查闪退。"""
    import logging
    import sys
    from pathlib import Path as _P
    if os.name != "nt":
        return
    try:
        log_path = _P(__file__).resolve().parent / "state" / "_fw_err.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(log_path, encoding="utf-8")
        handler.setLevel(logging.ERROR)
        logging.basicConfig(level=logging.ERROR, handlers=[handler], force=True)
        sys.excepthook = lambda et, ev, tb: logging.error("uncaught", exc_info=(et, ev, tb))
    except Exception:
        pass

def _fetch_monitors():
    """从 AideLink 桥接服务获取显示器列表（复用 /screenshot/monitors）。

    显示器枚举与截图都放在「服务器进程」里完成——服务器进程已正确开启 DPI 感知，
    多屏截图稳定；本进程保持非 DPI 感知（否则浮窗 UI 会缩小），只负责 UI。

    返回 (monitors, err)：monitors 为
    [{name, rect:(设备像素 l,t,r,b), primary:bool, scale_factor:float}, ...]，
    按主屏优先、左边界排序；err 为错误信息字符串（成功时 None）。
    """
    try:
        data = api_request("screenshot/monitors", timeout=5)
    except Exception as exc:
        return None, f"无法连接截图服务：{exc}"
    if not isinstance(data, dict) or not data.get("ok"):
        err = data.get("error") if isinstance(data, dict) else str(data)
        return None, f"截图服务返回异常：{err}"
    raw = data.get("monitors") or []
    monitors = []
    for m in raw:
        left, top, right, bottom = m.get("left"), m.get("top"), m.get("right"), m.get("bottom")
        if right is None or bottom is None or right <= left or bottom <= top:
            continue
        monitors.append({
            "name": m.get("name") or "primary",
            "rect": (int(left), int(top), int(right), int(bottom)),
            "primary": bool(m.get("primary")),
            "scale_factor": float(m.get("scale_factor") or 1.0),
        })
    if not monitors:
        return None, "未检测到显示器"
    monitors.sort(key=lambda m: (0 if m["primary"] else 1, m["rect"][0]))
    return monitors, None
BRIDGE_URL = os.environ.get("AIDELINK_BRIDGE_URL", "http://127.0.0.1:5000")
BOOTSTRAP_URL = f"{BRIDGE_URL.rstrip('/')}/api/floating-window/bootstrap"
WINDOW_MUTEX_NAME = "Local\\AideLinkFloatingWindow"
WINDOW_TITLE_FALLBACK = "暂无项目"
WINDOW_WIDTH = 370
SHOW_SIGNAL_PORT = int(os.environ.get("AIDELINK_FLOATING_WINDOW_PORT", "51231"))
VISIBLE_TASK_ACTIONS = ("copy", "view", "more")
DEFAULT_QUICK_REPLIES = ("继续", "安装到手机", "升级版本号并提交git")
DEFAULT_COLLAPSED_GROUPS = frozenset({"待测试", "已完成"})
TEST_FEEDBACK_MARKER = "\n\n---\n测试反馈："
INPUT_HINT = "描述任务目标，或粘贴生成后的提示词…"
PROMPT_TASK_TYPES = (
    ("unspecified", "未指定"),
    ("feature", "新增功能"),
    ("optimize", "功能优化"),
    ("ui", "界面优化"),
    ("bug", "修复bug"),
)
PROMPT_CATEGORY_TO_COMPOSE_TYPE = {
    "unspecified": "auto",
    "feature": "feature_change",
    "optimize": "feature_change",
    "ui": "feature_change",
    "bug": "bug_fix",
}
PROMPT_CATEGORY_TO_CLASSIFICATION_TYPE = {
    "feature": "feature",
    "optimize": "optimization",
    "ui": "optimization",
    "bug": "bug_fix",
}
QUICK_REPLIES_FILE = Path(__file__).resolve().parent / "state" / "floating_quick_replies.json"
WINDOW_STATE_FILE = Path(__file__).resolve().parent / "state" / "floating_window_state.json"
WEB_TARGETS_STATE_FILE = Path(__file__).resolve().parent / "state" / "web_targets.json"
# 记录浮窗启动时获取 Codex 额度的时间戳，10 分钟内重启不重复获取。
QUOTA_LAST_FETCH_FILE = Path(__file__).resolve().parent / "state" / "floating_window_quota_last_fetch.json"
QUOTA_STARTUP_FETCH_INTERVAL = 600
# 选中 Codex 时浮窗顶部额度条定时刷新间隔（秒）。
QUOTA_REFRESH_INTERVAL = 300
PLATFORM_SPECS = (
    ("android", "smartphone", "#35a853", "Android"),
    ("web", "globe", "#0867f2", "Web"),
    ("windows", "windows", "#0867f2", "Windows"),
)


def _window_profile_for_monitor(monitor):
    geometry = _geometry_for_monitor(monitor)
    return geometry.width, geometry.min_height, geometry.max_height


def _project_name(project):
    if not project:
        return WINDOW_TITLE_FALLBACK
    name = str(project.get("name") or "").strip()
    if name:
        return name
    path = str(project.get("path") or "").strip().rstrip("\\/")
    return os.path.basename(path) if path else WINDOW_TITLE_FALLBACK


def _capability_badge(capabilities):
    capabilities = {str(item).lower() for item in (capabilities or [])}
    return (
        ("📱" if "android" in capabilities else "")
        + ("🌐" if "web" in capabilities else "")
        + ("🖥" if "windows" in capabilities else "")
    )


def _project_platforms(capabilities):
    available = {str(item).strip().lower() for item in (capabilities or [])}
    return [key for key, _icon, _color, _label in PLATFORM_SPECS if key in available]


def apk_drop_candidates(paths):
    """Split a native file drop into supported APKs and rejected paths."""
    accepted = []
    rejected = []
    seen = set()
    for raw_path in paths or []:
        path = os.path.abspath(str(raw_path or "").strip())
        key = os.path.normcase(path)
        if not path or key in seen:
            continue
        seen.add(key)
        if Path(path).suffix.lower() == ".apk":
            accepted.append(path)
        else:
            rejected.append(path)
    return accepted, rejected


def android_device_connection_state(device):
    """Map only live App-heartbeat and authorized ADB evidence to UI state."""
    aide_online = bool(device.get("is_online") or device.get("is_active"))
    adb_online = bool(device.get("is_adb_connected"))
    if aide_online and adb_online:
        return "full_online"
    if aide_online:
        return "aidelink_only"
    if adb_online:
        return "adb_only"
    return "offline"


def _task_surface(task, project_capabilities):
    metadata = task.get("metadata") or {}
    component = metadata.get("component") or {}
    hints = " ".join(str(value) for value in (
        task.get("surface"),
        task.get("platform"),
        metadata.get("surface"),
        metadata.get("platform"),
        component.get("platform"),
        task.get("title"),
    ) if value).lower()
    if "android" in hints or "apk" in hints or "app" in hints:
        return "android"
    if "web" in hints or "网页" in hints or "页面" in hints or "browser" in hints:
        return "web"
    capabilities = {str(item).lower() for item in (project_capabilities or [])}
    if capabilities == {"android"}:
        return "android"
    if capabilities == {"web"}:
        return "web"
    return "general"


def _status_label(status):
    return {
        "pending_test": "待测试",
        "test_failed": "待修复",
        "merge_conflict": "冲突",
        "running": "执行中",
        "dispatched": "已派发",
        "queued": "排队中",
        "draft": "待派发",
        "pending": "待派发",
        "failed": "失败",
        "timeout": "超时",
        "done": "已完成",
        "completed": "已完成",
    }.get(status or "", status or "未知")


def _task_group_name(task):
    status = task.get("status") or ""
    if status == "已完成":
        return "已完成"
    if status in {"待测试", "超时"}:
        return "待测试"
    if status in {"执行中", "已派发", "排队中"}:
        return "进行中"
    return "待派发"


def _task_test_result(task):
    status = _status_label(task.get("status") or "")
    if status not in {"待测试", "超时"}:
        return ""
    result = str(task.get("test_result") or "").strip().lower()
    return result if result in {"queued", "dispatched", "passed", "failed"} else ""


def _latest_task_id(tasks):
    if not tasks:
        return None
    return _latest_task(tasks).get("task_id")


def _latest_task(tasks):
    if not tasks:
        return None
    return max(
        tasks,
        key=lambda task: str(task.get("updated_at") or task.get("created_at") or ""),
    )


def _task_title(task):
    title = str(task.get("title") or "").strip()
    if title and not title.lower().startswith("<think>"):
        return title
    return task.get("text") or task.get("message") or task.get("task_id") or "无标题任务"


def _clean_task_text(value):
    text = str(value or "")
    text = re.sub(r"<think>.*?</think>", " ", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"^<think>.*?(?=\n\n|$)", " ", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"```(?:\w+)?|```", " ", text)
    text = re.sub(r"\bThe user (?:is asking|wants).*?(?=\n|$)", " ", text, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", text).strip()


def task_copy_text(task):
    title = _clean_task_text(task.get("title"))
    body = _clean_task_text(task.get("text") or task.get("message"))
    parts = [part for part in (title, body) if part]
    if len(parts) == 2 and parts[0] == parts[1]:
        parts.pop()
    return "\n\n".join(parts) or "无标题任务"


def choose_selected_ide(current_key, ides, preferred_key=None):
    # Busy is a status hint, not a selection lock. A running IDE remains a
    # valid target for the next direct message.
    # 只把"启用且运行"的 IDE 作为自动选择候选；用户在 IDE 管理里取消勾选的不算。
    available = [ide for ide in ides if ide.get("running") and ide.get("enabled") is not False]
    keys = {ide.get("key") for ide in available}
    if current_key in keys:
        return current_key
    if preferred_key in keys:
        return preferred_key
    return available[0].get("key") if available else None


def build_home_model(payload):
    payload = payload or {}
    project = payload.get("project") or {}
    raw_ides = payload.get("ides") or []
    # 与 Web 任务管理派发 / IDE 管理同步：用户取消勾选的 IDE 不在浮窗出现。
    ides = [ide for ide in raw_ides if ide.get("enabled") is not False]
    summary = payload.get("task_summary") or {}
    tasks = payload.get("tasks") or []
    selected = payload.get("selected_target") or {}

    by_status = summary.get("by_status") or {}
    pending_test = int(by_status.get("pending_test") or 0) + int(by_status.get("timeout") or 0)
    running = int(by_status.get("running") or 0) + int(by_status.get("dispatched") or 0) + int(by_status.get("queued") or 0)
    pending_dispatch = sum(int(by_status.get(status) or 0) for status in ("draft", "pending", "failed", "test_failed", "merge_conflict"))
    completed = int(by_status.get("done") or 0) + int(by_status.get("completed") or 0)

    capabilities = payload.get("capabilities") or project.get("capabilities") or ["general"]
    project_name = _project_name(project)
    badge = _capability_badge(capabilities)

    return {
        "title": f"{project_name} {badge}".strip(),
        "project_name": _project_name(project),
        "project_path": project.get("path") or "",
        "capabilities": capabilities,
        "ides": [
            {
                "key": ide.get("key", ""),
                "name": ide.get("name") or ide.get("key") or "IDE",
                "running": bool(ide.get("running")),
                "busy": bool(ide.get("busy")),
                "dispatchable": bool(ide.get("dispatchable", ide.get("running"))),
                "dot": "🟡" if ide.get("busy") else ("●" if ide.get("running") else "○"),
                "current_task_id": ide.get("current_task_id"),
                "path": ide.get("path") or "",
            }
            for ide in ides
        ],
        "selected_target": selected.get("name") or selected.get("key") or "未选择 IDE",
        "selected_target_key": selected.get("key"),
        "summary": {
            "待派发": pending_dispatch,
            "待测试": pending_test,
            "进行中": running,
            "已完成": completed,
        },
        "apk_install_queue": payload.get("apk_install_queue") or {
            "items": [],
            "devices": [],
            "authorized_devices": [],
        },
        "android_devices": payload.get("android_devices"),
        "tasks": [
            {
                "title": _clean_task_text(_task_title(task)) or "无标题任务",
                "text": task.get("text") or task.get("message") or "",
                "task_id": task.get("task_id") or "",
                "status": _status_label(task.get("status")),
                "target_ide": task.get("target_ide") or "未分配",
                "surface": _task_surface(task, capabilities),
                "progress": int(task.get("progress") or (task.get("metadata") or {}).get("progress") or 0),
                "allowed_actions": list(task.get("allowed_actions") or ["view"]),
                "feedbacks": list(task.get("feedbacks") or (task.get("metadata") or {}).get("feedbacks") or []),
                "summary": task.get("summary") or "",
                "error": task.get("error") or "",
                "updated_at": task.get("updated_at") or task.get("created_at") or "",
                "content_kind": (task.get("metadata") or {}).get("content_kind") or "task",
                "version": task.get("app_version") or task.get("version") or task.get("git_version") or "",
                "task_type": task.get("task_type") or (task.get("metadata") or {}).get("task_type") or "",
                "metadata": task.get("metadata") or {},
                "image_path": task.get("image_path") or (task.get("metadata") or {}).get("image_path") or "",
                "prompt": task.get("prompt") or (task.get("metadata") or {}).get("prompt") or "",
                "dialogue": task.get("dialogue") or (task.get("metadata") or {}).get("dialogue") or "",
            }
            for task in tasks
        ],
    }


def fetch_bootstrap(timeout=3):
    with urlopen(BOOTSTRAP_URL, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def api_request(path, method="GET", payload=None, timeout=15):
    url = f"{BRIDGE_URL.rstrip('/')}/{path.lstrip('/')}"
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = Request(
        url,
        data=body,
        method=method,
        headers={"Content-Type": "application/json; charset=utf-8"},
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            result = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            result = {"message": raw or str(exc)}
        result.setdefault("ok", False)
        result.setdefault("status", exc.code)
        return result


def http_get_bytes(url, timeout=15):
    """下载二进制数据（如截图字节）。失败返回 None。"""
    try:
        with urlopen(url, timeout=timeout) as response:
            return response.read()
    except (HTTPError, URLError, TimeoutError, OSError):
        return None


def http_post_multipart(url, fields=None, files=None, timeout=30):
    """上传 multipart/form-data（用于 /upload 接口）。
    fields: dict[str, str]；files: dict[field_name, (filename, bytes, content_type)]。
    """
    boundary = "----AideLinkFloatingWindow" + str(int(time.time() * 1000))
    parts = []
    for name, value in (fields or {}).items():
        parts.append(f"--{boundary}\r\n".encode("utf-8"))
        parts.append(
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8")
        )
        parts.append(f"{value}\r\n".encode("utf-8"))
    for field_name, (filename, data, content_type) in (files or {}).items():
        parts.append(f"--{boundary}\r\n".encode("utf-8"))
        parts.append(
            f'Content-Disposition: form-data; name="{field_name}"; '
            f'filename="{filename}"\r\n'.encode("utf-8")
        )
        parts.append(f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"))
        parts.append(data)
        parts.append(b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    request = Request(
        url,
        data=b"".join(parts),
        method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            result = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            result = {"message": raw or str(exc)}
        result.setdefault("ok", False)
        result.setdefault("status", exc.code)
        return result
    except (URLError, TimeoutError, OSError) as exc:
        return {"ok": False, "message": str(exc)}


class SingleInstance:
    def __init__(self, name=WINDOW_MUTEX_NAME):
        self.name = name
        self.handle = None

    def acquire(self):
        if os.name != "nt":
            return True
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.handle = kernel32.CreateMutexW(None, False, self.name)
        if not self.handle:
            return True
        return ctypes.get_last_error() != 183

    def release(self):
        if os.name == "nt" and self.handle:
            try:
                ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(self.handle)
            finally:
                self.handle = None


@dataclass
class RefreshResult:
    ok: bool
    model: dict
    error: str = ""


class FloatingWindowApp:
    def __init__(self, refresh_seconds=7):
        import tkinter as tk

        self.tk = tk
        self.refresh_seconds = refresh_seconds
        self.thumbnail_cache = {}
        self.archived_shots_collapsed = True
        self.auto_bind_enabled = False
        self.calibration_mode_enabled = False
        self._calib_thread = None
        self._calib_stop_event = None
        self.shot_target_bindings = {}
        self.web_targets = self._load_web_targets()
        self.selected_target_id = self.web_targets[0]["id"] if self.web_targets else None
        self.auto_harvest_enabled = False
        self._harvest_thread = None
        self._harvest_stop_event = None
        self.drag_start = (0, 0)
        self.drag_moved = False
        self.is_dragging = False
        self.native_drag_started = False
        self.compact_mode = False
        self._full_window_height_before_compact = None
        self.resize_mode = False
        self.is_resizing = False
        self.resize_edge = None
        self.resize_origin = None
        self.user_size_override_dip = None
        self.user_size_dirty = False
        self.is_topmost = True
        self._contextual_topmost_active = False
        self._applied_topmost = False
        self.selected_ide_key = None
        self.selected_surface = None
        self.surface_project_key = None
        self.active_tab = "create"
        self.prompt_task_type = "unspecified"
        self.prompt_component_name = ""
        self.prompt_component_location = ""
        self.prompt_component_ref = {}
        self.component_pools = {}
        self.prompt_candidates = []
        self.expanded_task_id = None
        self.test_selection_mode = False
        self.selected_test_task_ids = set()
        self.collapsed_groups = set(DEFAULT_COLLAPSED_GROUPS)
        self.completed_display_limit = 5
        self.input_expanded = False
        self.input_expand_after_id = None
        self.input_draft_after_id = None
        self.refresh_in_progress = False
        self.last_render_signature = None
        self.connection_failed = False
        self._connection_status_visible = True
        self._startup_quota_done = False
        self._quota_poll_after_id = None
        self.current_quota = {}
        self.monitor_sync_after_id = None
        self.status_detail = ""
        self.ui_callbacks = queue.Queue()
        self.editing_task_id = None
        self.input_draft_before_task_edit = ""
        self.test_feedback_task_id = None
        self.input_draft_before_test_feedback = ""
        self.test_feedback_context = ""
        self.current_model = {}
        self._drop_hwnd = None
        self._drop_subclass_id = None
        self._drop_wndproc = None
        self.root = tk.Tk()
        # 启动阶段先保持隐藏，避免 Tk 在 (0, 0) 映射窗口后再异步移动，
        # 导致用户看到浮窗固定出现在左上角或出现明显闪动。
        self.root.withdraw()
        self.ui_scale = 1.0
        self._apply_scaling()
        self.icons = IconFactory(self.root)
        self.icons.scale = self.ui_scale
        self.root.title(WINDOW_TITLE_FALLBACK)
        self.window_width = WINDOW_WIDTH
        self.min_window_height = 420
        self.max_window_height = 620
        default_x, default_y = self._initial_window_position(560)
        initial_height = getattr(self, "target_window_height", 560)
        self.initial_window_height = initial_height
        # 非负坐标可以先交给 Tk，确保主屏启动时请求位置就是保存位置；
        # 负坐标副屏仍由映射后的 SetWindowPos 精确校正。
        initial_x = default_x if default_x >= 0 else 0
        initial_y = default_y if default_y >= 0 else 0
        self.root.geometry(
            f"{self.window_width}x{initial_height}{initial_x:+d}{initial_y:+d}"
        )
        self.root.minsize(min(int(350 * self.ui_scale), self.window_width), 200)
        self.root.overrideredirect(True)
        # 置顶状态由前台 IDE 轮询决定；避免浏览器、文档等非开发场景中浮窗
        # 仍覆盖在用户当前工作的窗口之上。
        self.root.attributes("-topmost", False)
        self.root.configure(bg="#ffffff")
        self.root.after_idle(
            lambda: self._show_initial_window(
                default_x, default_y, self.window_width, initial_height
            )
        )
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.bind("<Configure>", self._schedule_monitor_sync, add="+")
        self.root.after(0, self._enable_rounded_window)
        self._build_ui()
        self._set_status("正在连接 AideLink 服务...", "#657084")
        self._sync_contextual_topmost()
        self.root.after_idle(self._enable_file_drop)
        self.root.bind("<ButtonPress-1>", self._on_title_pointer_press, add="+")
        self.root.bind("<B1-Motion>", self._on_title_pointer_motion, add="+")
        self.root.bind("<ButtonRelease-1>", self._on_title_pointer_release, add="+")
        self._restore_input_draft()
        self.root.after(25, self._drain_ui_callbacks)
        self.refresh()
        # 兼容 object.__new__ 派生的测试实例。
        self.user_size_override_dip = getattr(self, 'user_size_override_dip', None)
        self.user_size_dirty = getattr(self, 'user_size_dirty', False)
        self.resize_mode = getattr(self, 'resize_mode', False)
        self.is_resizing = getattr(self, 'is_resizing', False)
        self.resize_edge = getattr(self, 'resize_edge', None)
        self.resize_origin = getattr(self, 'resize_origin', None)
        self.resize_button = getattr(self, 'resize_button', None)
        self.resize_handles = getattr(self, 'resize_handles', [])
        self.resize_grip = getattr(self, 'resize_grip', None)
        self.resize_edge_px = getattr(self, 'resize_edge_px', 6)
        self.is_dragging = getattr(self, 'is_dragging', False)
        self.native_drag_started = getattr(self, 'native_drag_started', False)
        self._start_signal_server()
        self._schedule_refresh()

    def _build_ui(self):
        tk = self.tk
        bg = "#ffffff"
        card = "#ffffff"
        border = "#dbe2ea"
        text = "#172033"
        muted = "#657084"
        blue = "#0867f2"

        shell = tk.Frame(self.root, bg=bg, highlightbackground="#dbe2ea", highlightthickness=1)
        self.shell = shell
        shell.pack(fill="both", expand=True)

        # title_bar 高度按 ui_scale 缩放，避免高分辨率档位下
        # 内部按钮（pin / close）被 pack_propagate(False) 纵向裁剪而看不见。
        self.title_bar_height = max(28, round(40 * self.ui_scale))
        self.title_bar = tk.Frame(shell, bg=card, height=self.title_bar_height, highlightthickness=0)
        self.title_bar.pack(fill="x")
        self.title_bar.pack_propagate(False)

        project_box = tk.Frame(self.title_bar, bg=card, highlightthickness=0)
        project_box.pack(side="left", padx=8, pady=2)
        self.title_label = tk.Label(project_box, text=WINDOW_TITLE_FALLBACK, fg=text, bg=card, font=("Microsoft YaHei UI", 10, "bold"), anchor="w", padx=4)
        self.title_label.pack(side="left", ipady=7)
        self.title_label.bind("<ButtonRelease-1>", self._open_project_picker)
        self.chevron_label = tk.Label(project_box, image=self.icons.get("chevron_down", 13), bg=card)
        self.chevron_label.pack(side="left", padx=(0, 6))
        tk.Frame(project_box, bg=border, width=1, height=28).pack(side="left", padx=2)
        self.capability_frame = tk.Frame(project_box, bg=card, highlightthickness=0)
        self.capability_frame.pack(side="left", padx=(5, 2))

        self.quota_frame = tk.Frame(self.title_bar, bg=card, highlightthickness=0)
        self.quota_frame.place(relx=0.55, rely=0.5, anchor="center")
        self.quota_prefix = tk.Label(
            self.quota_frame, text="codex", fg="#8a94a6", bg=card,
            font=("Microsoft YaHei UI", 8), width=5, anchor="w",
        )
        self.quota_prefix.pack(side="left", padx=(0, 2))
        self.quota_canvas = tk.Canvas(
            self.quota_frame, width=40, height=8, bg=card, highlightthickness=0
        )
        self.quota_canvas.pack(side="left", padx=(0, 4))
        self.quota_label = tk.Label(
            self.quota_frame, text="--%", fg="#657084", bg=card,
            font=("Microsoft YaHei UI", 8), width=4, anchor="w",
        )
        self.quota_label.pack(side="left")
        for widget in (self.quota_frame, self.quota_prefix, self.quota_canvas, self.quota_label):
            widget.bind("<ButtonRelease-1>", self._on_quota_click)

        actions = tk.Frame(self.title_bar, bg=card, highlightthickness=0)
        actions.pack(side="right", padx=5, pady=2)
        self.compact_btn = self._icon_button(actions, "minus", self.toggle_compact_mode, size=16)
        self.compact_btn.pack(side="left", padx=1)
        self.top_btn = self._icon_button(actions, "pin", self.toggle_topmost, size=16)
        self.top_btn.pack(side="left", padx=1)
        self.close_btn = self._icon_button(actions, "x", self.close, size=16)
        self.close_btn.pack(side="left", padx=1)

        composer = tk.Frame(shell, bg=bg)
        self.composer = composer
        composer.pack(side="bottom", fill="x", padx=10, pady=(0, 8))

        ide_row = tk.Frame(composer, bg=bg)
        self.ide_row = ide_row
        ide_row.pack(fill="x", pady=(0, 3))
        self.ide_frame = tk.Frame(ide_row, bg=bg)
        self.ide_frame.pack(side="left", fill="x", expand=True)

        self.input_frame = tk.Frame(composer, bg=bg)
        self.input_frame.pack(fill="x")

        s = self.ui_scale
        self._input_shell_height = round(58 * s)
        self._input_shell_height_expanded = round(120 * s)
        input_shell = tk.Canvas(self.input_frame, bg=bg, height=self._input_shell_height, highlightthickness=0)
        input_shell.pack(fill="x")
        self.input_shell = input_shell
        self.input_box = tk.Text(input_shell, height=1, wrap="word", relief="flat", bd=0, bg=card, fg=text, insertbackground=text, font=("Microsoft YaHei UI", 10), undo=True, autoseparators=True, maxundo=-1)
        input_window = input_shell.create_window(round(12 * s), round(9 * s), anchor="nw", window=self.input_box)
        self.input_box.insert("1.0", INPUT_HINT)
        self.input_box.edit_reset()
        self.input_box.config(fg="#8a94a6")
        self.input_box.bind("<FocusIn>", self._clear_input_hint)
        self.input_box.bind("<KeyRelease>", self._schedule_auto_expand)
        self.input_box.bind("<Return>", self._handle_input_return)
        self.input_box.bind("<Control-Return>", self._handle_input_ctrl_return)
        self.input_box.bind("<Control-z>", self._handle_input_undo)
        add_image = self.icons.get("plus", 20, "#283246")
        expand_image = self.icons.get("expand", 17, "#657084")
        prompt_image = self.icons.get("bot", 18, "#7757e8")
        send_image = self.icons.get("send", 20, "#0867f2")
        input_shell._action_images = (add_image, expand_image, prompt_image, send_image)
        add_icon_item = input_shell.create_image(round(22 * s), round(40 * s), image=add_image, tags="add-action")
        expand_icon_item = input_shell.create_image(round(350 * s), round(12 * s), image=expand_image, tags="expand-action")
        prompt_icon_item = input_shell.create_image(round(330 * s), round(40 * s), image=prompt_image, tags="prompt-action")
        send_icon_item = input_shell.create_image(round(368 * s), round(40 * s), image=send_image, tags=("send-action", "send-icon"))
        input_shell.tag_bind("add-action", "<Button-1>", lambda _event: self.show_composer_menu())
        input_shell.tag_bind("expand-action", "<Button-1>", lambda _event: self.toggle_input_expanded())
        input_shell.tag_bind("prompt-action", "<Button-1>", lambda _event: self.handle_prompt_action())
        input_shell.tag_bind("send-action", "<Button-1>", lambda _event: self._send_input())
        self.send_btn = input_shell
        self.send_btn._text_item = "send-icon"
        def _resize_input(event):
            input_shell.delete("rounded-bg")
            action_y = event.height - round(19 * s)
            self._draw_round_rect(input_shell, 1, 1, event.width - 1, event.height - 1, round(15 * s), fill=card, outline="#dbe2ea", tags="rounded-bg")
            input_shell.tag_lower("rounded-bg")
            input_shell.itemconfigure(input_window, width=max(100, event.width - round(48 * s)), height=max(18, event.height - round(37 * s)))
            input_shell.coords(add_icon_item, round(22 * s), action_y)
            input_shell.coords(expand_icon_item, event.width - round(16 * s), round(14 * s))
            input_shell.coords(prompt_icon_item, event.width - round(50 * s), action_y)
            input_shell.coords(send_icon_item, event.width - round(19 * s), action_y)
            input_shell.tag_raise(add_icon_item)
            input_shell.tag_raise(expand_icon_item)
            input_shell.tag_raise(prompt_icon_item)
            input_shell.tag_raise(send_icon_item)
        input_shell.bind("<Configure>", _resize_input)

        body = tk.Frame(shell, bg=bg)
        self.body = body
        body.pack(fill="both", expand=True)
        task_section = tk.Frame(body, bg=bg)
        self.task_section = task_section
        task_section.pack(fill="both", expand=True, padx=12, pady=(10, 0))
        self.summary_frame = tk.Frame(task_section, bg=bg)
        self.summary_frame.pack_forget()
        self.context_tools_frame = tk.Frame(task_section, bg=bg)
        self.context_tools_frame.pack(fill="x", pady=(0, 3))
        tabs = tk.Frame(task_section, bg=bg)
        self.tabs = tabs
        tabs.pack(fill="x", pady=(0, 3))
        self.tab_buttons = {}
        self.tab_lines = {}
        for key, label in (("create", "创建任务"), ("manage", "任务管理"), ("web", "Web 注入"), ("tools", "工具")):
            cell = tk.Frame(tabs, bg=bg)
            cell.pack(side="left", fill="x", expand=True)
            button = tk.Button(
                cell,
                text=label,
                command=lambda value=key: self.select_tab(value),
                relief="flat",
                bd=0,
                bg=bg,
                fg="#657084",
                activebackground=bg,
                activeforeground="#0867f2",
                font=("Microsoft YaHei UI", self._navigation_font_size()),
                padx=6,
                pady=1,
                cursor="hand2",
                highlightthickness=0,
            )
            button.pack(fill="x")
            line = tk.Frame(cell, bg="#dbe2ea", height=2)
            line.pack(fill="x", padx=12)
            self.tab_buttons[key] = button
            self.tab_lines[key] = line
        self.task_canvas = tk.Canvas(task_section, bg=bg, highlightthickness=0, bd=0)
        self.task_canvas.pack(fill="both", expand=True)
        self.task_frame = tk.Frame(self.task_canvas, bg=bg)
        self.task_canvas_window = self.task_canvas.create_window(0, 0, anchor="nw", window=self.task_frame)
        self.task_frame.bind(
            "<Configure>",
            lambda _event: self.task_canvas.configure(scrollregion=self.task_canvas.bbox("all")),
        )
        self.task_canvas.bind(
            "<Configure>",
            lambda event: self.task_canvas.itemconfigure(self.task_canvas_window, width=event.width),
        )
        self.root.bind("<MouseWheel>", self._on_task_scroll)
        # 重建 UI 时不能重新显示“正在连接”的占位文案；状态统一由
        # _set_status 驱动，避免服务恢复后占位控件永久残留。
        self.status_label = tk.Label(task_section, text="", fg=muted, bg=bg, anchor="w")

    def _enable_file_drop(self):
        """Accept Explorer file drops without adding a Tk DnD dependency."""
        if os.name != "nt" or getattr(self, "_drop_hwnd", None):
            return
        try:
            hwnd = int(_toplevel_window_handle(self.root))
            shell32 = ctypes.windll.shell32
            comctl32 = ctypes.windll.comctl32
            shell32.DragAcceptFiles.argtypes = (wintypes.HWND, wintypes.BOOL)
            shell32.DragQueryFileW.argtypes = (
                wintypes.HANDLE,
                wintypes.UINT,
                wintypes.LPWSTR,
                wintypes.UINT,
            )
            shell32.DragQueryFileW.restype = wintypes.UINT
            shell32.DragFinish.argtypes = (wintypes.HANDLE,)

            long_ptr = ctypes.c_ssize_t
            subclass_proc_type = ctypes.WINFUNCTYPE(
                long_ptr,
                wintypes.HWND,
                wintypes.UINT,
                wintypes.WPARAM,
                wintypes.LPARAM,
                ctypes.c_size_t,
                ctypes.c_size_t,
            )
            comctl32.SetWindowSubclass.argtypes = (
                wintypes.HWND,
                subclass_proc_type,
                ctypes.c_size_t,
                ctypes.c_size_t,
            )
            comctl32.SetWindowSubclass.restype = wintypes.BOOL
            comctl32.DefSubclassProc.argtypes = (
                wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
            )
            comctl32.DefSubclassProc.restype = long_ptr

            def wndproc(window, message, wparam, lparam, _subclass_id, _ref_data):
                if message == 0x0233:  # WM_DROPFILES
                    paths = []
                    try:
                        count = shell32.DragQueryFileW(wparam, 0xFFFFFFFF, None, 0)
                        for index in range(count):
                            length = shell32.DragQueryFileW(wparam, index, None, 0)
                            buffer = ctypes.create_unicode_buffer(length + 1)
                            shell32.DragQueryFileW(wparam, index, buffer, length + 1)
                            paths.append(buffer.value)
                    finally:
                        shell32.DragFinish(wparam)
                    # Do not call into Tcl/Tk while its native WNDPROC is still
                    # dispatching WM_DROPFILES.  Re-entering Tk here aborts the
                    # process in ucrtbase (0xc0000409).  The existing UI queue
                    # is drained by Tk's normal event loop every 25 ms.
                    self._post_ui(
                        lambda values=tuple(paths): self._handle_dropped_files(values)
                    )
                    return 0
                return comctl32.DefSubclassProc(window, message, wparam, lparam)

            callback = subclass_proc_type(wndproc)
            subclass_id = id(self)
            if not comctl32.SetWindowSubclass(hwnd, callback, subclass_id, 0):
                return
            shell32.DragAcceptFiles(hwnd, True)
            self._drop_hwnd = hwnd
            self._drop_subclass_id = subclass_id
            self._drop_wndproc = callback
        except (AttributeError, OSError, TypeError, ValueError):
            self._drop_hwnd = None
            self._drop_subclass_id = None
            self._drop_wndproc = None

    def _disable_file_drop(self):
        if os.name != "nt" or not getattr(self, "_drop_hwnd", None):
            return
        try:
            hwnd = int(self._drop_hwnd)
            ctypes.windll.shell32.DragAcceptFiles(hwnd, False)
            comctl32 = ctypes.windll.comctl32
            comctl32.RemoveWindowSubclass.argtypes = (
                wintypes.HWND,
                type(self._drop_wndproc),
                ctypes.c_size_t,
            )
            comctl32.RemoveWindowSubclass.restype = wintypes.BOOL
            comctl32.RemoveWindowSubclass(
                hwnd, self._drop_wndproc, self._drop_subclass_id
            )
        except (AttributeError, OSError, TypeError, ValueError):
            pass
        finally:
            self._drop_hwnd = None
            self._drop_subclass_id = None
            self._drop_wndproc = None

    def _handle_dropped_files(self, paths):
        capabilities = set((self.current_model or {}).get("capabilities") or [])
        if "android" not in capabilities:
            self._set_status("当前项目不是 Android 项目，未接收 APK", "#b42318", 2400)
            return
        accepted, rejected = apk_drop_candidates(paths)
        if rejected:
            self._set_status("第一版仅支持 APK，已忽略 AAB 或其他文件", "#b42318", 2400)
        if not accepted:
            return
        self.selected_surface = "android" if len(_project_platforms(capabilities)) > 1 else self.selected_surface
        self.active_tab = "tools"
        self._enqueue_apk_paths(accepted)

    def choose_apk_files(self):
        from tkinter import filedialog

        paths = filedialog.askopenfilenames(
            title="选择要加入待安装队列的 APK",
            parent=self.root,
            filetypes=(("Android APK", "*.apk"), ("所有文件", "*.*")),
        )
        if paths:
            self._handle_dropped_files(paths)

    def _enqueue_apk_paths(self, paths):
        self._set_status(f"正在解析 {len(paths)} 个 APK…")

        def worker():
            added = 0
            errors = []
            for path in paths:
                try:
                    result = api_request(
                        "/api/floating-window/apk-queue",
                        method="POST",
                        payload={"path": path},
                        timeout=30,
                    )
                except Exception as exc:
                    errors.append(f"{os.path.basename(path)}：{exc}")
                    continue
                if result.get("ok"):
                    added += 1
                else:
                    errors.append(
                        f"{os.path.basename(path)}：{result.get('error') or result.get('message') or '解析失败'}"
                    )

            def finish():
                if added:
                    self._set_status(f"已加入 {added} 个 APK 待安装任务", "#239957", 2200)
                    self.refresh()
                elif errors:
                    self._set_status(errors[0], "#b42318", 3200)

            self._post_ui(finish)

        threading.Thread(target=worker, daemon=True, name="AideLinkApkQueueAdd").start()

    def _enable_rounded_window(self):
        if os.name != "nt":
            return
        try:
            preference = ctypes.c_int(2)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                self.root.winfo_id(),
                33,
                ctypes.byref(preference),
                ctypes.sizeof(preference),
            )
        except (AttributeError, OSError):
            pass

    def _flat_button(self, parent, text, command):
        return self.tk.Button(parent, text=text, command=command, relief="flat", bd=0, bg="#ffffff", fg="#283246", activebackground="#f1f5f9", activeforeground="#0867f2", font=("Microsoft YaHei UI", 9), padx=10, pady=7)

    def _icon_button(self, parent, icon_name, command, size=18, color="#263246"):
        return self.tk.Button(
            parent,
            image=self.icons.get(icon_name, size, color),
            command=command,
            relief="flat",
            bd=0,
            bg="#ffffff",
            activebackground="#f1f5f9",
            cursor="hand2",
            padx=7,
            pady=6,
        )

    @staticmethod
    def _draw_round_rect(canvas, x1, y1, x2, y2, radius, **kwargs):
        points = [
            x1 + radius, y1, x2 - radius, y1, x2, y1, x2, y1 + radius,
            x2, y2 - radius, x2, y2, x2 - radius, y2, x1 + radius, y2,
            x1, y2, x1, y2 - radius, x1, y1 + radius, x1, y1,
        ]
        return canvas.create_polygon(points, smooth=True, splinesteps=24, **kwargs)

    def _measure_canvas_text(self, canvas, text, font):
        """测量给定文字在 canvas 上、以指定 font 渲染时的实际像素宽度。

        用 Tk 内建的 `font measure` 来拿，避免对中文 / 数字 / emoji 宽度做硬编码估算。
        调用方传入的 font 可以是 ("Microsoft YaHei UI", size, "bold") 这样的元组。
        """
        if not text:
            return 0
        try:
            # font measure 第一个参数是 Tk 的 font spec：可以直接接受一个完整元组
            return int(canvas.tk.call("font", "measure", font, text))
        except Exception:
            # 回退：按中英文字符粗略估算，足以做居中布局。
            ascii_w = sum(1 for ch in text if ord(ch) < 128)
            cjk_w = len(text) - ascii_w
            size = font[1] if isinstance(font, tuple) and len(font) > 1 else 10
            return int(ascii_w * size * 0.55 + cjk_w * size)

    def _rounded_button(self, parent, text, command, width, height, fill, outline, fg, bold=False, font_size=10, radius=16, icon_name=None, icon_size=17, dot_color=None):
        s = self.ui_scale
        width = max(1, round(width * s))
        height = max(1, round(height * s))
        radius = max(0, round(radius * s))
        # IconFactory 已按 self.icons.scale 自动放大传入的 size；这里仅保留
        # 物理像素版本用于布局计算（icon_w、gap 等），不要把已放大值再传给
        # IconFactory，否则会触发双重缩放（ui_scale × ui_scale）。
        icon_size_phys = max(1, round(icon_size * s))
        canvas = self.tk.Canvas(parent, width=width, height=height, bg=parent.cget("bg"), highlightthickness=0, cursor="hand2")
        canvas._shape_item = self._draw_round_rect(canvas, 1, 1, width - 1, height - 1, radius, fill=fill, outline=outline, width=1)
        canvas._command = command
        font = ("Microsoft YaHei UI", font_size, "bold" if bold else "normal")
        if icon_name:
            icon = self.icons.get(icon_name, icon_size, fg)
            canvas._icon_image = icon
            if text:
                # 图标 + 文字水平并排作为一个整体居中。
                # 之前用 width/2 - 8 / width/2 + 10 两个对称点定位，icon 与文字
                # 都向中线靠拢，导致图标右沿盖到文字左沿而起视觉上"挡字"。
                # 现在先测出文字实际宽度，再让 [icon, gap, text] 作为一个
                # 整组平移到画布水平中线。
                text_width = self._measure_canvas_text(canvas, text, font)
                gap = round(6 * s)
                icon_w = max(icon_size_phys, round(12 * s))
                group_w = icon_w + gap + text_width
                group_x = max(round(4 * s), (width - group_w) / 2)  # 整体起点；至少留 4px 边距
                icon_x = group_x + icon_w / 2
                text_x = group_x + icon_w + gap + text_width / 2
                canvas.create_image(icon_x, height / 2, image=icon)
                canvas._text_item = canvas.create_text(text_x, height / 2, text=text, fill=fg, font=font, anchor="center")
            else:
                canvas._text_item = canvas.create_image(width / 2, height / 2, image=icon)
        elif dot_color:
            canvas.create_oval(round(12 * s), height / 2 - round(4 * s), round(20 * s), height / 2 + round(4 * s), fill=dot_color, outline=dot_color)
            canvas._text_item = canvas.create_text(width / 2 + round(5 * s), height / 2, text=text, fill=fg, font=font)
        else:
            canvas._text_item = canvas.create_text(width / 2, height / 2, text=text, fill=fg, font=font)
        canvas.bind("<Button-1>", lambda _event: command())
        return canvas

    def _web_mode_button(self, parent, selected):
        s = self.ui_scale
        width, height = max(1, round(30 * s)), max(1, round(30 * s))
        canvas = self.tk.Canvas(parent, width=width, height=height, bg=parent.cget("bg"), highlightthickness=0, cursor="hand2")
        bg_fill = "#eff6ff" if selected else "#ffffff"
        border_col = "#0867f2" if selected else "#dbe2ea"
        self._draw_round_rect(canvas, 1, 1, width - 1, height - 1, round(8 * s), fill=bg_fill, outline=border_col)
        icon_img = self.icons.get("globe", 15, "#0867f2" if selected else "#526078")
        canvas._icon = icon_img
        canvas.create_image(width / 2, height / 2, image=icon_img)
        canvas.bind("<Button-1>", lambda _event: self.select_ide("web"))
        return canvas

    def _ide_button(self, parent, ide, selected):
        s = self.ui_scale
        width, height = max(1, round(30 * s)), max(1, round(30 * s))
        canvas = self.tk.Canvas(parent, width=width, height=height, bg=parent.cget("bg"), highlightthickness=0, cursor="hand2")
        badge = self.icons.ide_badge(ide["key"], ide.get("path"), selected=selected, size=30)
        canvas._ide_badge = badge
        canvas.create_image(width / 2, height / 2, image=badge)
        canvas.bind("<Button-1>", lambda _event, key=ide["key"]: self.select_ide(key))
        return canvas

    def _navigation_font_size(self):
        return 8

    def _draw_group_header(self, canvas, width, fill, outline, fg, name, count, icon, collapsed=False, show_chevron=True):
        canvas.delete("all")
        s = self.ui_scale
        center_y = round(13 * s)
        icon_image = self.icons.get(icon, 12, fg)
        chevron_image = (
            self.icons.get("chevron_down" if collapsed else "chevron_up", 12, "#526078")
            if show_chevron else None
        )
        canvas._header_images = tuple(image for image in (icon_image, chevron_image) if image)
        canvas.create_image(round(9 * s), center_y, image=icon_image)
        canvas.create_text(
            round(21 * s),
            center_y,
            text=f"{name}  {count}",
            fill=fg,
            anchor="w",
            font=(
                "Microsoft YaHei UI",
                self._navigation_font_size(),
                "bold",
            ),
        )
        if chevron_image:
            canvas.create_image(width - round(10 * s), center_y, image=chevron_image)

    def _draw_task_card(self, canvas, width, task, type_labels, latest_running=False):
        canvas.delete("all")
        height = int(canvas.cget("height"))
        base_height = self._task_base_height(task)
        test_result = _task_test_result(task)
        if _task_group_name(task) == "待派发":
            card_outline = "#9b7be3"
        elif _task_group_name(task) == "待测试" and test_result == "queued":
            card_outline = "#0867f2"
        elif _task_group_name(task) == "待测试" and test_result in {"dispatched", "passed"}:
            card_outline = "#2e9d55"
        elif _task_group_name(task) == "待测试" and test_result == "failed":
            card_outline = "#d83b3b"
        elif _task_group_name(task) == "待测试":
            card_outline = "#f08a00"
        elif latest_running:
            card_outline = "#35b86b"
        else:
            card_outline = "#e1e6ed"
        s = self.ui_scale
        self._draw_round_rect(canvas, 1, 1, width - 1, height - 1, round(12 * s), fill="#ffffff", outline=card_outline, tags="card-hit")
        metadata = task.get("metadata") or {}
        img_path = metadata.get("image_path")
        thumb_img = None
        s = self.ui_scale
        if img_path and os.path.exists(img_path):
            if img_path not in self.thumbnail_cache:
                try:
                    from PIL import Image, ImageTk
                    with Image.open(img_path) as im:
                        im_copy = im.copy()
                        # 缩略图是分镜卡片的主要识别信息，原来的 48x72 在宽浮窗里
                        # 只占很小一块；放大后仍保持原图比例，避免拉伸变形。
                        im_copy.thumbnail((round(78 * s), round(106 * s)))
                        self.thumbnail_cache[img_path] = ImageTk.PhotoImage(im_copy)
                except Exception:
                    pass
            thumb_img = self.thumbnail_cache.get(img_path)

        body = _clean_task_text(task.get("text") or task.get("title")) or "无内容"
        show_test_checkbox = (
            _task_group_name(task) == "待测试"
            and self.test_selection_mode
        )
        body_x = round(32 * s) if show_test_checkbox else round(12 * s)
        if thumb_img:
            canvas.create_image(body_x + round(39 * s), height // 2, image=thumb_img, tags="card-hit")
            body_x += round(90 * s)
        # 任务内容区域只显示任务要求：右侧留白仅容纳复制/派发按钮，
        # 不再绘制版本号徽章与 IDE/状态/进度行，让正文占满卡片。
        canvas.create_text(body_x, round(9 * s), text=body, fill="#20293a", anchor="nw", width=max(round(130 * s), width - body_x - round(52 * s)), font=("Microsoft YaHei UI", 9), tags="card-hit")
        if show_test_checkbox:
            selected = task.get("task_id") in self.selected_test_task_ids
            tag = f"select-test-{task.get('task_id')}"
            self._draw_round_rect(canvas, round(10 * s), round(9 * s), round(25 * s), round(24 * s), round(4 * s), fill="#0867f2" if selected else "#ffffff", outline="#0867f2", tags=tag)
            if selected:
                canvas.create_text(round(17.5 * s), round(16.5 * s), text="✓", fill="#ffffff", font=("Microsoft YaHei UI", 9, "bold"), tags=tag)
            canvas.tag_bind(tag, "<Button-1>", lambda _event, item=task: (self.toggle_test_selection(item.get("task_id")), "break")[-1])


        # 待测试卡片右侧图标是"原任务重新派发"；"派发测试"只放在展开操作里。
        dispatch_action = "dispatch"
        dispatch_label = "派发"
        action_y = max(round(18 * s), height // 2 - round(22 * s))
        actions = (
            (("复制", "copy", action_y), ("已完成", "confirm_done", action_y + round(22 * s)), (dispatch_label, dispatch_action, action_y + round(44 * s)))
            if _task_group_name(task) == "待测试"
            else (("复制", "copy", action_y), (dispatch_label, dispatch_action, action_y + round(22 * s)))
        )
        action_images = []
        for action, action_name, center_y in actions:
            tag = f"{action}-{task.get('task_id')}"
            if action_name == "confirm_done":
                self._draw_round_rect(
                    canvas, width - round(49 * s), center_y - round(9 * s), width - round(11 * s), center_y + round(9 * s), round(6 * s),
                    fill="#effaf3", outline="#8fd3a8", tags=tag,
                )
                canvas.create_text(
                    width - round(30 * s), center_y, text="完成", fill="#24864b",
                    font=("Microsoft YaHei UI", 9, "bold"), tags=tag,
                )
            else:
                # 图标保持 12px，但给它一个稳定的 32x24 点击热区。
                # 之前只有图标本身响应点击，点到右侧空白时会落到 card-hit，
                # 表现为"没有进入派发流程"。整体左移 6px 避免挡住卡片右边框。
                self._draw_round_rect(
                    canvas, width - round(40 * s), center_y - round(12 * s), width - round(8 * s), center_y + round(12 * s), round(7 * s),
                    fill="#ffffff", outline="", tags=tag,
                )
                icon_name = "copy" if action_name == "copy" else "dispatch"
                action_image = self.icons.get(icon_name, 12, "#526078")
                action_images.append(action_image)
                canvas.create_image(width - round(22 * s), center_y, image=action_image, tags=tag)
            callback = (
                (lambda _event, item=task: (self.copy_task(item), "break")[-1])
                if action_name == "copy"
                else (
                    lambda _event, value=action_name, item=task:
                    (self.execute_task_action(value, item), "break")[-1]
                )
            )
            canvas.tag_bind(tag, "<Button-1>", callback)
        images = [*action_images]
        if self.expanded_task_id == task.get("task_id"):
            canvas.create_line(round(10 * s), base_height, width - round(10 * s), base_height, fill="#edf0f4")
            for index, (action, label) in enumerate(self._expanded_actions(task)):
                row, column = divmod(index, 4)
                x1 = round(10 * s) + column * round(78 * s)
                y1 = base_height + round(6 * s) + row * round(27 * s)
                x2, y2 = x1 + round(70 * s), y1 + round(21 * s)
                tag = f"expanded-{action}-{task.get('task_id')}"
                self._draw_round_rect(canvas, x1, y1, x2, y2, round(7 * s), fill="#ffffff", outline="#dbe2ea", tags=tag)
                canvas.create_text((x1 + x2) / 2, (y1 + y2) / 2, text=label, fill="#526078", font=("Microsoft YaHei UI", 9), tags=tag)
                if action == "view":
                    callback = lambda _event, item=task: (self.view_task(item), "break")[-1]
                elif action == "smart_prompt":
                    callback = lambda _event, item=task: (self.compose_task_smart_prompt(item), "break")[-1]
                else:
                    callback = lambda _event, value=action, item=task: (self.execute_task_action(value, item), "break")[-1]
                canvas.tag_bind(tag, "<Button-1>", callback)
        canvas._task_images = tuple(images)
        canvas.tag_bind("card-hit", "<Button-1>", lambda _event, item=task: self.toggle_task_more(item.get("task_id")))

    def _task_base_height(self, task):
        body = _clean_task_text(task.get("text") or task.get("title")) or ""
        lines = 0
        for paragraph in body.splitlines() or [""]:
            lines += max(1, (len(paragraph) + 20) // 21)
        s = self.ui_scale
        # 行高、padding、最小高度都按 ui_scale 缩放，避免字体被 tk scaling
        # 放大后多行内容挤在一起。
        # 最小高度 76*s（原 68*s）：
        # - 待测试卡片派发按钮 center_y=58*s，热区 ±12*s，rect 底部 70*s；
        #   最小高度 76*s 让卡片底部留 6*s 余量，修复"派发按钮挡住卡片边框"。
        metadata = task.get("metadata") or {}
        # 图片卡片按缩略图高度决定卡片高度，避免图片上、下留下大块空白。
        min_h = round(120 * s) if metadata.get("image_path") else round(76 * s)
        return max(min_h, round(44 * s) + round(lines * 16 * s))

    def _task_card_height(self, task):
        height = self._task_base_height(task)
        if self.expanded_task_id == task.get("task_id"):
            actions = self._expanded_actions(task)
            s = self.ui_scale
            height += round(8 * s) + ((len(actions) + 3) // 4) * round(27 * s)
        return height

    @staticmethod
    @staticmethod
    def _expanded_actions(task):
        metadata = task.get("metadata") or {}
        if metadata.get("task_type") == "media_shot" or task.get("task_type") == "media_shot":
            return (
                ("copy_image", "复制图片"),
                ("copy_prompt", "复制Prompt"),
                ("copy_dialogue", "复制台词"),
                ("inject_web", "注入网页"),
                ("harvest_download", "监听下载"),
                ("complete", "已完成"),
                ("delete", "删除"),
            )
        actions = [
            ("edit", "编辑"),
            ("smart_prompt", "智能提示词"),
        ]
        if _task_group_name(task) == "进行中":
            actions.append(("pending_test", "待测试"))
        if _task_group_name(task) == "待测试":
            test_result = _task_test_result(task)
            if test_result != "passed":
                actions.append(("test_feedback", "测试反馈"))
            if test_result == "failed":
                actions.append(("send_test_feedback", "反馈开发 IDE"))
            if test_result in {"dispatched", "passed"}:
                actions.append(("confirm_done", "确认完成"))
            else:
                actions.append(("confirm_done", "已完成"))
            actions.append((
                "dispatch_test",
                "重新测试" if test_result else "派发测试",
            ))
        else:
            actions.append(("complete", "已完成"))
        actions.append(("delete", "删除"))
        return tuple(actions)

    def _render_task_tab(self, tasks, summary_styles, group_names=None):
        tk = self.tk
        type_labels = {
            "android": ("Android", "#effaf3", "#24864b", "smartphone"),
            "web": ("Web", "#eff6ff", "#0867f2", "globe"),
            "general": ("通用", "#f4f1ff", "#7657d9", "bot"),
        }
        all_groups = (
            ("待派发", [task for task in tasks if _task_group_name(task) == "待派发"]),
            ("进行中", [task for task in tasks if _task_group_name(task) == "进行中"]),
            ("待测试", [task for task in tasks if _task_group_name(task) == "待测试"]),
            ("已完成", [task for task in tasks if _task_group_name(task) == "已完成"]),
        )
        visible_names = set(group_names or (name for name, _items in all_groups))
        groups = tuple((name, items) for name, items in all_groups if name in visible_names)
        running_tasks = next((items for name, items in groups if name == "进行中"), [])
        latest_running_id = _latest_task_id(running_tasks)
        for group_name, group_tasks in groups:
            if not group_tasks:
                continue
            collapsed = group_name in self.collapsed_groups
            group_bg, group_fg, group_border = summary_styles[group_name]
            icon = {"待派发": "alert", "待测试": "clock", "进行中": "loader", "已完成": "copy"}[group_name]
            header_count = (
                int(self.current_model.get("summary", {}).get("已完成") or len(group_tasks))
                if group_name == "已完成"
                else len(group_tasks)
            )
            header_height = round(26 * self.ui_scale)
            header_row = tk.Frame(
                self.task_frame,
                bg="#ffffff",
                height=header_height,
            )
            header_row.pack(fill="x", pady=(0, 2))
            header_row.pack_propagate(False)
            header = tk.Canvas(
                header_row,
                height=header_height,
                bg="#ffffff",
                highlightthickness=0,
            )
            header.bind("<Configure>", lambda event, canvas=header, bg=group_bg, border=group_border, fg=group_fg, name=group_name, count=header_count, symbol=icon, is_collapsed=collapsed: self._draw_group_header(canvas, event.width, bg, border, fg, name, count, symbol, is_collapsed, name != "待测试"))
            header.bind("<Button-1>", lambda _event, name=group_name: self.toggle_group(name))
            if group_name == "待测试":
                selected_count = len(self.selected_test_task_ids)
                chevron_width = round(24 * self.ui_scale)
                chevron = tk.Canvas(
                    header_row,
                    width=chevron_width,
                    height=header_height,
                    bg="#ffffff",
                    highlightthickness=0, cursor="hand2",
                )
                chevron_image = self.icons.get(
                    "chevron_down" if collapsed else "chevron_up", 12, "#526078",
                )
                chevron._header_image = chevron_image
                chevron.create_image(
                    chevron_width // 2,
                    header_height // 2,
                    image=chevron_image,
                )
                chevron.bind("<Button-1>", lambda _event: self.toggle_group("待测试"))
                chevron.pack(side="right")
                if self.test_selection_mode and selected_count >= 2:
                    queue_button = tk.Button(
                        header_row,
                        text=f"排队测试（{selected_count}）",
                        command=self.dispatch_selected_tests,
                        relief="flat",
                        bg="#0867f2",
                        fg="#ffffff",
                        cursor="hand2",
                        font=("Microsoft YaHei UI", 8, "bold"),
                        width=11,
                        padx=2,
                        pady=0,
                    )
                    queue_button.pack(side="right", padx=(3, 0))
                tk.Button(
                    header_row,
                    text="取消" if self.test_selection_mode else "多选",
                    command=self.toggle_test_selection_mode,
                    relief="flat",
                    bg="#f3f5f8",
                    fg="#526078",
                    cursor="hand2",
                    font=("Microsoft YaHei UI", 8),
                    width=4,
                    padx=2,
                    pady=0,
                ).pack(side="right")
            # 右侧操作先占据其请求宽度，标题画布最后填充剩余空间。
            # 如果先 pack(expand=True) 标题，Tk 会把后加入的中文按钮压到约一个字宽。
            header.pack(side="left", fill="both", expand=True)
            if collapsed:
                continue
            visible_group_tasks = (
                group_tasks[:self.completed_display_limit]
                if group_name == "已完成"
                else group_tasks
            )
            for task in visible_group_tasks:
                task_card = tk.Canvas(self.task_frame, height=self._task_card_height(task), bg="#ffffff", highlightthickness=0, cursor="hand2")
                task_card.pack(fill="x", pady=(0, 4))
                is_latest_running = (
                    group_name == "进行中"
                    and task.get("task_id") == latest_running_id
                )
                task_card.bind(
                    "<Configure>",
                    lambda event, canvas=task_card, item=task, labels=type_labels, highlighted=is_latest_running:
                        self._draw_task_card(canvas, event.width, item, labels, highlighted),
                )
            if group_name == "已完成" and len(group_tasks) > len(visible_group_tasks):
                remaining = len(group_tasks) - len(visible_group_tasks)
                more = tk.Label(
                    self.task_frame,
                    text=f"显示更多（还有 {remaining} 条）",
                    bg="#ffffff",
                    fg="#0867f2",
                    font=("Microsoft YaHei UI", 8),
                    cursor="hand2",
                    pady=4,
                )
                more.pack(fill="x", pady=(0, 4))
                more.bind("<Button-1>", lambda _event: self.show_more_completed())

    def _render_create_tab(self, tasks, summary_styles):
        pending = [task for task in tasks if _task_group_name(task) == "待派发"]
        if pending:
            self._render_task_tab(pending, summary_styles, group_names=("待派发",))
        else:
            self.tk.Label(
                self.task_frame,
                text="暂无待派发任务",
                bg="#ffffff",
                fg="#8a94a6",
                anchor="w",
                font=("Microsoft YaHei UI", 8),
            ).pack(fill="x", padx=3, pady=(3, 8))
        self._render_prompt_builder()

    def _render_compact_pending_task(self, task):
        if not task:
            return
        # 精简模式只展示一张任务卡，不允许再展开更多操作撑高窗口。
        self.expanded_task_id = None
        type_labels = {
            "android": ("Android", "#effaf3", "#24864b", "smartphone"),
            "web": ("Web", "#eff6ff", "#0867f2", "globe"),
            "general": ("通用", "#f4f1ff", "#7657d9", "bot"),
        }
        task_card = self.tk.Canvas(
            self.task_frame,
            height=self._task_card_height(task),
            bg="#ffffff",
            highlightthickness=0,
            cursor="arrow",
        )
        task_card.pack(fill="x")
        task_card.bind(
            "<Configure>",
            lambda event, canvas=task_card, item=task, labels=type_labels:
                self._draw_task_card(canvas, event.width, item, labels),
        )

    def _compact_window_height(self, pending_task=None):
        input_height = (
            self._input_shell_height_expanded
            if self.input_expanded
            else self._input_shell_height
        )
        height = self.title_bar_height + input_height + round(12 * self.ui_scale)
        if pending_task:
            height += self._task_card_height(pending_task) + round(8 * self.ui_scale)
        return max(round(108 * self.ui_scale), height)

    def _current_compact_pending_task(self):
        tasks = [
            task for task in (self.current_model.get("tasks", []) if self.current_model else [])
            if task.get("content_kind") != "inspiration"
            and _task_group_name(task) == "待派发"
        ]
        return _latest_task(tasks)

    def _minimum_window_height(self):
        if getattr(self, "compact_mode", False):
            return self._compact_window_height(self._current_compact_pending_task())
        return 200

    def _apply_compact_widget_layout(self, has_pending_task):
        if self.compact_mode:
            self.ide_row.pack_forget()
            self.context_tools_frame.pack_forget()
            self.tabs.pack_forget()
            self.status_label.pack_forget()
            if has_pending_task:
                if not self.body.winfo_manager():
                    self.body.pack(fill="both", expand=True)
                if not self.task_canvas.winfo_manager():
                    self.task_canvas.pack(fill="both", expand=True)
            else:
                self.body.pack_forget()
            return

        if not self.body.winfo_manager():
            self.body.pack(fill="both", expand=True)
        if not self.ide_row.winfo_manager():
            self.ide_row.pack(fill="x", pady=(0, 3), before=self.input_frame)
        if not self.context_tools_frame.winfo_manager():
            self.context_tools_frame.pack(fill="x", pady=(0, 3), before=self.task_canvas)
        if not self.tabs.winfo_manager():
            self.tabs.pack(fill="x", pady=(0, 3), before=self.task_canvas)
        if not self.task_canvas.winfo_manager():
            self.task_canvas.pack(fill="both", expand=True)
        if not self.status_label.winfo_manager():
            self.status_label.pack(fill="x", pady=(4, 0))

    def _render_prompt_builder(self):
        tk = self.tk
        panel = tk.Frame(
            self.task_frame,
            bg="#f8faff",
            highlightbackground="#d8e3f5",
            highlightthickness=1,
        )
        panel.pack(fill="x", pady=(2, 6), ipady=7)

        heading = tk.Frame(panel, bg="#f8faff")
        heading.pack(fill="x", padx=9, pady=(1, 6))
        tk.Label(
            heading,
            text="修改目标",
            bg="#f8faff",
            fg="#263246",
            font=("Microsoft YaHei UI", 9, "bold"),
        ).pack(side="left")
        tk.Label(
            heading,
            text="点击目标插入输入框，右键可移除",
            bg="#f8faff",
            fg="#7a8496",
            font=("Microsoft YaHei UI", 8),
        ).pack(side="right")

        tk.Label(
            panel,
            text="任务类型",
            bg="#f8faff",
            fg="#657084",
            anchor="w",
            font=("Microsoft YaHei UI", 8),
        ).pack(fill="x", padx=9)
        type_row = tk.Frame(panel, bg="#f8faff")
        type_row.pack(fill="x", padx=8, pady=(2, 6))
        selected_type = getattr(self, "prompt_task_type", "unspecified")
        for index, (key, label) in enumerate(PROMPT_TASK_TYPES):
            active = key == selected_type
            type_row.columnconfigure(index, weight=1)
            tk.Button(
                type_row,
                text=label,
                command=lambda value=key: self.select_prompt_task_type(value),
                relief="flat",
                bd=0,
                bg="#0867f2" if active else "#edf2fa",
                fg="#ffffff" if active else "#526078",
                activebackground="#0757cd" if active else "#e3eaf5",
                activeforeground="#ffffff" if active else "#263246",
                font=("Microsoft YaHei UI", 8, "bold" if active else "normal"),
                padx=2,
                pady=3,
                cursor="hand2",
            ).grid(row=0, column=index, sticky="ew", padx=2)

        target_row = tk.Frame(panel, bg="#f8faff")
        target_row.pack(fill="x", padx=9, pady=(0, 2))
        pool = self._current_component_pool()
        for item in pool[:6]:
            phrase = self._component_phrase(item)
            short_label = str(item.get("name") or phrase).strip()
            if len(short_label) > 12:
                short_label = short_label[:11] + "…"
            button = tk.Button(
                target_row,
                text=short_label,
                command=lambda value=item: self.insert_component_target(value),
                relief="flat", bd=0, bg="#edf2fa", fg="#40516b",
                activebackground="#dde8f8", font=("Microsoft YaHei UI", 8),
                padx=6, pady=3, cursor="hand2",
            )
            button.pack(side="left", padx=(0, 4), pady=2)
            button.bind("<Button-3>", lambda _event, value=item: self.remove_component_target(value))
        if len(pool) > 6:
            tk.Button(
                target_row, text=f"更多 {len(pool) - 6}",
                command=self.show_component_pool_menu,
                relief="flat", bd=0, bg="#f3f5f8", fg="#657084",
                font=("Microsoft YaHei UI", 8), padx=5, pady=3,
            ).pack(side="left", padx=(0, 4))
        tk.Button(
            target_row,
            text="＋ 添加目标",
            command=self.open_prompt_component_locator,
            relief="flat",
            bg="#edf2fa",
            fg="#526078",
            activebackground="#e3eaf5",
            font=("Microsoft YaHei UI", 8),
            padx=8,
            pady=3,
            cursor="hand2",
        ).pack(side="left")

        candidates = getattr(self, "prompt_candidates", []) or []
        if candidates:
            tk.Frame(panel, bg="#dbe3ef", height=1).pack(fill="x", padx=9, pady=(7, 4))
            for index, candidate in enumerate(candidates[:3]):
                title = str(candidate.get("title") or f"候选 {index + 1}").strip()
                understanding = str(candidate.get("understanding") or "").strip()
                label = title if not understanding else f"{title} · {understanding}"
                button = tk.Button(
                    panel,
                    text=label,
                    command=lambda value=index: self.select_prompt_candidate(value),
                    relief="flat",
                    bd=0,
                    bg="#ffffff",
                    fg="#3f4d63",
                    activebackground="#edf4ff",
                    activeforeground="#0867f2",
                    anchor="w",
                    justify="left",
                    wraplength=max(220, self.window_width - 48),
                    font=("Microsoft YaHei UI", 8),
                    padx=8,
                    pady=4,
                    cursor="hand2",
                )
                button.pack(fill="x", padx=9, pady=(0, 3))

    def _load_web_targets(self):
        try:
            if WEB_TARGETS_STATE_FILE.exists():
                with open(WEB_TARGETS_STATE_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    return data if isinstance(data, list) else []
        except Exception:
            pass
        return []

    def _save_web_targets(self):
        try:
            WEB_TARGETS_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            with open(WEB_TARGETS_STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(self.web_targets, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"[WARN] Save web targets failed: {e}")


    def toggle_global_auto_harvest(self):
        self.auto_harvest_enabled = not getattr(self, "auto_harvest_enabled", False)
        if self.auto_harvest_enabled:
            self._start_global_harvest_daemon()
            self._set_status("🟢 自动监听已开启：网页下载视频将自动按顺序归集入库！", "#239957", 2500)
        else:
            self._stop_global_harvest_daemon()
            self._set_status("⚪ 自动监听已关闭", "#64748b", 1500)
        self._render(self.current_model)

    def _start_global_harvest_daemon(self):
        import threading
        if getattr(self, "_harvest_stop_event", None):
            self._harvest_stop_event.set()

        self._harvest_stop_event = threading.Event()
        stop_ev = self._harvest_stop_event

        def _daemon_loop():
            import time
            from media_watcher import media_shot_video_path, watch_and_harvest_download
            while not stop_ev.is_set():
                model = getattr(self, "current_model", {}) or {}
                all_tasks = getattr(self, "_raw_tasks_with_media", model.get("tasks", []))
                shot_tasks = [
                    t for t in all_tasks
                    if t.get("task_type") == "media_shot" or (t.get("metadata") and t.get("metadata", {}).get("task_type") == "media_shot")
                ]
                pending_shot = next((t for t in shot_tasks if str(t.get("status") or "").lower() not in {"done", "completed", "已完成"}), None)

                if not pending_shot:
                    time.sleep(2.0)
                    continue

                meta = pending_shot.get("metadata") or {}
                shot_idx = meta.get("shot_index") or 1
                target_path = str(media_shot_video_path(shot_idx))

                try:
                    res = watch_and_harvest_download(target_path, timeout_sec=3, min_mtime=time.time() - 300.0)
                    if res.get("ok"):
                        tid = pending_shot.get("task_id") or pending_shot.get("id")
                        try:
                            from shared_runtime import runtime
                            runtime.confirm_task_done(tid, is_manual=True)
                        except Exception:
                            try:
                                from shared_runtime import runtime
                                runtime.update_task(tid, status="done", _skip_status_check=True)
                            except Exception:
                                pass
                        self.root.after(0, lambda idx=shot_idx: (
                            self._set_status(f"🎉 镜头 {idx} 视频已自动归集完成！", "#239957", 3000),
                            self.refresh()
                        ))
                except Exception:
                    pass

                time.sleep(1.0)

        t = threading.Thread(target=_daemon_loop, daemon=True, name="aide-auto-harvest")
        t.start()
        self._harvest_thread = t

    def _stop_global_harvest_daemon(self):
        if getattr(self, "_harvest_stop_event", None):
            self._harvest_stop_event.set()
            self._harvest_stop_event = None

    def _select_web_target(self, target_id):
        self.selected_target_id = target_id
        self._render(self.current_model)

    def _delete_web_target(self, target_id):
        self.web_targets = [t for t in (self.web_targets or []) if t.get("id") != target_id]
        self._save_web_targets()
        if self.selected_target_id == target_id:
            self.selected_target_id = self.web_targets[0]["id"] if self.web_targets else None
        self._render(self.current_model)

    def _start_native_calibration_flow(self):
        self._set_status("🎯 标定已就绪：请点击目标网页输入框...", "#0867f2", 12000)
        import threading
        def _do():
            try:
                from media_watcher import start_native_calibration
                res = start_native_calibration(timeout_sec=12.0)
                if res.get("ok"):
                    target = res["target"]
                    # 1. 立即写入本地配置
                    self.web_targets = [t for t in (self.web_targets or []) if t.get("id") != target.get("id")]
                    self.web_targets.insert(0, target)
                    self.web_targets = self.web_targets[:20]
                    self._save_web_targets()
                    self.selected_target_id = target.get("id")

                    # 2. 同步通知服务端持久化
                    try:
                        import urllib.request, json
                        req = urllib.request.Request(
                            f"{BRIDGE_URL.rstrip('/')}/api/web-targets/register",
                            data=json.dumps(target).encode("utf-8"),
                            headers={"Content-Type": "application/json"}
                        )
                        urllib.request.urlopen(req, timeout=3)
                    except Exception:
                        pass

                    self.root.after(0, lambda: (
                        self._set_status(f"🎯 成功标定: {target.get('name', '')[:18]}", "#239957", 2500),
                        self._render(self.current_model)
                    ))
                else:
                    self.root.after(0, lambda: self._set_status(res.get("error", "标定未完成"), "#b42318", 2500))
            except Exception as e:
                self.root.after(0, lambda: self._set_status(f"标定异常: {e}", "#b42318", 2500))
        threading.Thread(target=_do, daemon=True).start()

    def _dispatch_to_calibrated_target(self, prompt, image_path, target):
        if not target:
            self._set_status("请先在顶部标定或选择一个目标输入框", "#b42318", 2000)
            return
        self._set_status(f"正在向 {target.get('name', '')[:14]} 派发图文...", "#0867f2", 2000)
        import threading
        def _do():
            try:
                from media_watcher import inject_to_native_target
                res = inject_to_native_target(target, prompt=prompt, image_path=image_path)
                if res.get("ok"):
                    self.root.after(0, lambda: self._set_status("✅ 派发成功！已注入图文到输入框", "#239957", 2500))
                else:
                    self.root.after(0, lambda: self._set_status(f"派发失败: {res.get('error', '')}", "#b42318", 2500))
            except Exception as e:
                self.root.after(0, lambda: self._set_status(f"派发异常: {e}", "#b42318", 2500))
        threading.Thread(target=_do, daemon=True).start()

    def _toggle_archived_shots(self):
        self.archived_shots_collapsed = not getattr(self, "archived_shots_collapsed", True)
        self._render(self.current_model)

    def _show_bind_shot_menu(self, target_obj):
        model = getattr(self, "current_model", {}) or {}
        all_tasks = getattr(self, "_raw_tasks_with_media", model.get("tasks", []))
        shot_tasks = [
            t for t in all_tasks
            if t.get("task_type") == "media_shot" or (t.get("metadata") and t.get("metadata", {}).get("task_type") == "media_shot")
        ]
        if not shot_tasks:
            self._set_status("当前没有可绑定的分镜任务", "#b42318", 1500)
            return

        menu = self.tk.Menu(self.root, tearoff=False)
        t_id = target_obj.get("id")
        t_name = target_obj.get("name") or "目标"

        for task in shot_tasks:
            title = task.get("title") or "分镜"
            tid = task.get("task_id") or task.get("id")
            is_bound = self.shot_target_bindings.get(tid) == t_id
            label = f"{'✓ ' if is_bound else '  '}{title}"

            def _bind(task_id_val=tid):
                self.shot_target_bindings[task_id_val] = t_id
                self._set_status(f"已将 {title} 绑定给 {t_name}", "#239957", 2000)
                self._render(self.current_model)

            menu.add_command(label=label, command=_bind)

        menu.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())

    def _batch_dispatch_bound_shots(self):
        bindings = getattr(self, "shot_target_bindings", {})
        if not bindings:
            self._set_status("请先在目标账号右侧点击 [🔗 绑定任务] 关联分镜", "#b42318", 2200)
            return

        model = getattr(self, "current_model", {}) or {}
        all_tasks = getattr(self, "_raw_tasks_with_media", model.get("tasks", []))
        shot_tasks = {
            (t.get("task_id") or t.get("id")): t
            for t in all_tasks
            if t.get("task_type") == "media_shot" or (t.get("metadata") and t.get("metadata", {}).get("task_type") == "media_shot")
        }

        targets_map = {t["id"]: t for t in (self.web_targets or [])}
        dispatched_count = 0
        failures = []
        ordered_task_ids = [
            (t.get("task_id") or t.get("id"))
            for t in all_tasks
            if (t.get("task_id") or t.get("id")) in bindings
        ]
        ordered_task_ids.extend(tid for tid in bindings if tid not in ordered_task_ids)

        self._set_status(f"准备依次派发 {len(ordered_task_ids)} 个分镜...", "#7c3aed", 3000)

        import threading
        def _do_batch():
            nonlocal dispatched_count
            total = len(ordered_task_ids)
            for index, tid in enumerate(ordered_task_ids, start=1):
                tgt_id = bindings.get(tid)
                task = shot_tasks.get(tid)
                target = targets_map.get(tgt_id)
                if task and target:
                    meta = task.get("metadata") or {}
                    p = task.get("prompt") or meta.get("prompt") or ""
                    im = task.get("image_path") or meta.get("image_path") or ""
                    target_name = target.get("name") or "目标"
                    self.root.after(0, lambda i=index, n=target_name: self._set_status(
                        f"正在依次派发 {i}/{total}: {n}", "#7c3aed", 5000
                    ))
                    try:
                        from media_watcher import inject_to_native_target
                        res = inject_to_native_target(target, prompt=p, image_path=im)
                        if res.get("ok"):
                            dispatched_count += 1
                        else:
                            failures.append(f"{target_name}: {res.get('error') or '未确认完成'}")
                        time.sleep(0.4)
                    except Exception as e:
                        failures.append(f"{target_name}: {e}")
                        print(f"[BATCH-DISPATCH] Error on {tid}: {e}")
                else:
                    failures.append(f"{tid}: 绑定的分镜或目标不存在")

            if failures:
                summary = f"依次派发完成：成功 {dispatched_count}/{total}；失败 {len(failures)} 个：{failures[0]}"
                color = "#b42318"
            else:
                summary = f"✅ 依次派发完成：{dispatched_count}/{total} 个页面均已确认写入"
                color = "#239957"
            self.root.after(0, lambda text=summary, fg=color: (
                self._set_status(text, fg, 6000),
                self.refresh()
            ))

        threading.Thread(target=_do_batch, daemon=True).start()

    def _copy_single_image(self, image_path):
        if not image_path or not os.path.exists(image_path):
            self._set_status("图片文件不存在", "#b42318", 1500)
            return
        try:
            from media_watcher import set_image_to_clipboard
            if set_image_to_clipboard(image_path):
                self._set_status("✅ 图片已写入剪贴板 (去页面按 Ctrl+V 粘贴)", "#239957", 2500)
            else:
                self._set_status("写入图片剪贴板失败", "#b42318", 1500)
        except Exception as e:
            self._set_status(f"复制异常: {e}", "#b42318", 1500)

    def _copy_single_text(self, text, success_msg="已复制"):
        if not text:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update_idletasks()
        self._set_status(f"✅ {success_msg}", "#239957", 1500)


    def toggle_auto_bind(self):
        self.auto_bind_enabled = not getattr(self, "auto_bind_enabled", False)
        if self.auto_bind_enabled:
            self._do_auto_bind_distribution()
            self._set_status("🟢 自动绑定已开启：未完成分镜已自动轮询分配给有额度目标！", "#239957", 2500)
        else:
            self.shot_target_bindings.clear()
            self._set_status("⚪ 自动绑定已关闭：已清空自动绑定", "#64748b", 1500)
        self._render(self.current_model)

    def _do_auto_bind_distribution(self):
        """将未完成的分镜按顺序自动轮询分配给所有有额度的目标账号。"""
        # 1. 过滤出有额度的目标
        eligible_targets = [
            t for t in (self.web_targets or [])
            if t.get("quota_status", "has_quota") != "no_quota"
        ]
        if not eligible_targets:
            self._set_status("没有可用的有额度目标账号", "#b42318", 2000)
            return

        # 2. 找到所有未完成的分镜
        model = getattr(self, "current_model", {}) or {}
        all_tasks = getattr(self, "_raw_tasks_with_media", model.get("tasks", []))
        shot_tasks = [
            t for t in all_tasks
            if t.get("task_type") == "media_shot" or (t.get("metadata") and t.get("metadata", {}).get("task_type") == "media_shot")
        ]
        active_shots = [t for t in shot_tasks if str(t.get("status") or "").lower() not in {"done", "completed", "已完成"}]

        self.shot_target_bindings.clear()
        for idx, shot in enumerate(active_shots):
            tid = shot.get("task_id") or shot.get("id")
            target = eligible_targets[idx % len(eligible_targets)]
            self.shot_target_bindings[tid] = target.get("id")

    def _toggle_target_quota(self, target_id):
        """切换目标的有/无额度状态。"""
        for t in (self.web_targets or []):
            if t.get("id") == target_id:
                cur = t.get("quota_status", "has_quota")
                t["quota_status"] = "no_quota" if cur == "has_quota" else "has_quota"
                break
        self._save_web_targets()
        if getattr(self, "auto_bind_enabled", False):
            self._do_auto_bind_distribution()
        self._render(self.current_model)

    def _move_target_order(self, target_id, direction):
        """上移/下移目标手动排序。"""
        targets = self.web_targets or []
        idx = next((i for i, t in enumerate(targets) if t.get("id") == target_id), -1)
        if idx == -1:
            return
        new_idx = idx + direction
        if 0 <= new_idx < len(targets):
            targets[idx], targets[new_idx] = targets[new_idx], targets[idx]
            self.web_targets = targets
            self._save_web_targets()
            if getattr(self, "auto_bind_enabled", False):
                self._do_auto_bind_distribution()
            self._render(self.current_model)

    def _render_web_tab(self):
        tk = self.tk
        # Web 注入页是独立的图文工作区；不要让跨屏 DPI 的全局缩放把它压成
        # 难以阅读的缩略界面，保持最小可读字号和按钮尺寸。
        s = 1.0
        bg = "#ffffff"

        self.web_targets = self._load_web_targets()
        targets = self.web_targets or []
        if not hasattr(self, "selected_target_id") or not any(t.get("id") == self.selected_target_id for t in targets):
            self.selected_target_id = targets[0]["id"] if targets else None

        # -------------------------------------------------------------
        # 1. 顶部目标与账号管理卡片
        # -------------------------------------------------------------
        top_card = tk.Frame(self.task_frame, bg="#f8fafc", bd=1, relief="solid", padx=round(8 * s), pady=round(6 * s))
        top_card.pack(fill="x", pady=(0, 6), padx=1)

        t_header = tk.Frame(top_card, bg="#f8fafc")
        t_header.pack(fill="x", pady=(0, 4))

        tk.Label(
            t_header,
            text="🎯 派发目标与账号",
            font=("Microsoft YaHei UI", round(8 * s), "bold"),
            bg="#f8fafc",
            fg="#0f172a",
        ).pack(side="left")

        # 监听开关
        is_auto_on = getattr(self, "auto_harvest_enabled", False)
        sw_bg = "#239957" if is_auto_on else "#f1f5f9"
        sw_fg = "#ffffff" if is_auto_on else "#475569"
        sw_txt = "🟢 监听中" if is_auto_on else "⚪ 开启监听"
        tk.Button(
            t_header,
            text=sw_txt,
            command=self.toggle_global_auto_harvest,
            relief="flat",
            bg=sw_bg,
            fg=sw_fg,
            font=("Microsoft YaHei UI", round(7 * s), "bold"),
            cursor="hand2",
            padx=4,
            pady=1,
            bd=1,
        ).pack(side="right")

        # 自动绑定开关
        is_ab_on = getattr(self, "auto_bind_enabled", False)
        ab_bg = "#2563eb" if is_ab_on else "#f1f5f9"
        ab_fg = "#ffffff" if is_ab_on else "#475569"
        ab_txt = "🟢 自动绑定" if is_ab_on else "⚪ 自动绑定"
        tk.Button(
            t_header,
            text=ab_txt,
            command=self.toggle_auto_bind,
            relief="flat",
            bg=ab_bg,
            fg=ab_fg,
            font=("Microsoft YaHei UI", round(7 * s), "bold"),
            cursor="hand2",
            padx=4,
            pady=1,
            bd=1,
        ).pack(side="right", padx=(0, 4))

        # 标定目标开关按钮
        is_calib_on = getattr(self, "calibration_mode_enabled", False)
        cal_bg = "#0867f2" if is_calib_on else "#f1f5f9"
        cal_fg = "#ffffff" if is_calib_on else "#475569"
        cal_txt = "🎯 标定中" if is_calib_on else "⚪ 标定目标"
        tk.Button(
            t_header,
            text=cal_txt,
            command=self._show_smart_window_picker,
            relief="flat",
            bg=cal_bg,
            fg=cal_fg,
            font=("Microsoft YaHei UI", round(7 * s), "bold"),
            cursor="hand2",
            padx=4,
            pady=1,
            bd=1,
        ).pack(side="right", padx=(0, 4))

        # 一键派发按钮（去掉⚡图标）
        tk.Button(
            t_header,
            text="一键派发",
            command=self._batch_dispatch_bound_shots,
            relief="flat",
            bg="#7c3aed",
            fg="#ffffff",
            font=("Microsoft YaHei UI", round(7 * s), "bold"),
            cursor="hand2",
            padx=4,
            pady=1,
        ).pack(side="right", padx=(0, 4))

        # 目标账号列表
        if not targets:
            tk.Label(
                top_card,
                text="暂无标定。点击右上角 [标定目标] 然后点击网页输入框即可捕获！",
                font=("Microsoft YaHei UI", round(7.5 * s)),
                bg="#f8fafc",
                fg="#64748b",
                anchor="w",
            ).pack(fill="x", pady=2)
        else:
            for idx, t in enumerate(targets):
                t_id = t.get("id")
                t_name = t.get("name") or t.get("window_title") or "Web 输入框"
                is_sel = t_id == self.selected_target_id
                today_str = time.strftime("%Y-%m-%d")
                d_count = t.get("daily_count", 0) if t.get("count_date") == today_str else 0
                has_quota = t.get("quota_status", "has_quota") != "no_quota"

                t_row = tk.Frame(top_card, bg="#f8fafc")
                t_row.pack(fill="x", pady=1)

                # 先挂载最左侧: 排序与单选点
                tk.Button(
                    t_row,
                    text="▲",
                    command=lambda sel_id=t_id: self._move_target_order(sel_id, -1),
                    relief="flat",
                    bg="#f1f5f9",
                    fg="#475569",
                    font=("Microsoft YaHei UI", round(6 * s)),
                    cursor="hand2",
                    padx=1,
                    pady=0,
                ).pack(side="left", padx=(0, 1))

                tk.Button(
                    t_row,
                    text="▼",
                    command=lambda sel_id=t_id: self._move_target_order(sel_id, 1),
                    relief="flat",
                    bg="#f1f5f9",
                    fg="#475569",
                    font=("Microsoft YaHei UI", round(6 * s)),
                    cursor="hand2",
                    padx=1,
                    pady=0,
                ).pack(side="left", padx=(0, 2))

                rad_lbl = tk.Label(
                    t_row,
                    text="●" if is_sel else "○",
                    font=("Microsoft YaHei UI", round(7.5 * s), "bold"),
                    bg="#f8fafc",
                    fg="#0867f2" if is_sel else "#94a3b8",
                    cursor="hand2",
                )
                rad_lbl.pack(side="left", padx=(0, 2))
                rad_lbl.bind("<Button-1>", lambda _e, sel_id=t_id: self._select_web_target(sel_id))

                # 先挂载所有右侧控制按钮 (保证 100% 优先显示在屏幕内，不被文本挤压)
                del_btn = tk.Label(
                    t_row,
                    text="×",
                    font=("Microsoft YaHei UI", round(8 * s), "bold"),
                    bg="#f8fafc",
                    fg="#94a3b8",
                    cursor="hand2",
                )
                del_btn.pack(side="right", padx=(1, 0))
                del_btn.bind("<Button-1>", lambda _e, sel_id=t_id: self._delete_web_target(sel_id))

                tk.Button(
                    t_row,
                    text="额度" if has_quota else "无额",
                    command=lambda sel_id=t_id: self._toggle_target_quota(sel_id),
                    relief="flat",
                    bg="#ecfdf5" if has_quota else "#fef2f2",
                    fg="#059669" if has_quota else "#dc2626",
                    font=("Microsoft YaHei UI", round(6.5 * s), "bold"),
                    cursor="hand2",
                    padx=2,
                    pady=0,
                    bd=1,
                ).pack(side="right", padx=1)

                tk.Button(
                    t_row,
                    text="绑定",
                    command=lambda tgt_obj=t: self._show_bind_shot_menu(tgt_obj),
                    relief="flat",
                    bg="#eff6ff",
                    fg="#1d4ed8",
                    font=("Microsoft YaHei UI", round(6.5 * s)),
                    cursor="hand2",
                    padx=2,
                    pady=0,
                ).pack(side="right", padx=1)

                tk.Button(
                    t_row,
                    text="聚焦",
                    command=lambda tgt_obj=t: self._test_focus_target(tgt_obj),
                    relief="flat",
                    bg="#f0fdf4",
                    fg="#15803d",
                    font=("Microsoft YaHei UI", round(6.5 * s), "bold"),
                    cursor="hand2",
                    padx=2,
                    pady=0,
                    bd=1,
                ).pack(side="right", padx=1)

                # 最后挂载中间的名称标签 (占据中间剩余区域)
                name_lbl = self.tk.Label(
                    t_row,
                    text=f"{t_name[:12]} [{d_count}]",
                    font=("Microsoft YaHei UI", round(7.5 * s), "bold" if is_sel else "normal"),
                    bg="#f8fafc",
                    fg="#0867f2" if is_sel else ("#1e293b" if has_quota else "#94a3b8"),
                    anchor="w",
                    cursor="hand2",
                )
                name_lbl.pack(side="left", fill="x", expand=True)
                name_lbl.bind("<Button-1>", lambda _e, sel_id=t_id: self._select_web_target(sel_id))

        # -------------------------------------------------------------
        # 2. 读取并拆分【待生成】与【已就绪】分镜任务
        # -------------------------------------------------------------
        model = getattr(self, "current_model", {}) or {}
        all_tasks = getattr(self, "_raw_tasks_with_media", model.get("tasks", []))
        shot_tasks = [
            t for t in all_tasks
            if t.get("task_type") == "media_shot" or (t.get("metadata") and t.get("metadata", {}).get("task_type") == "media_shot")
        ]
        if not shot_tasks:
            try:
                from shared_runtime import runtime
                raw_all = runtime.read_tasks()
                shot_tasks = [t for t in raw_all if t.get("task_type") == "media_shot" or (t.get("metadata") and t.get("metadata", {}).get("task_type") == "media_shot")]
            except Exception:
                pass

        active_shots = [t for t in shot_tasks if str(t.get("status") or "").lower() not in {"done", "completed", "已完成"}]
        ready_shots = [t for t in shot_tasks if str(t.get("status") or "").lower() in {"done", "completed", "已完成"}]

        if not active_shots and not ready_shots:
            tk.Label(
                self.task_frame,
                text="暂无排队中的 Web 分镜任务\n\n在 Codex 中输入 $aide-video 即可全自动规划分镜并推送到这里！",
                bg="#ffffff",
                fg="#777f8f",
                font=("Microsoft YaHei UI", self._navigation_font_size()),
                justify="center",
                pady=16,
            ).pack(fill="x")
            return

        # -------------------------------------------------------------
        # 3. 待生成分镜卡片 (主工作区)
        # -------------------------------------------------------------
        for task in active_shots:
            self._render_single_shot_ui_card(task, is_done=False)

        # -------------------------------------------------------------
        # 4. 已就绪/已归档分镜抽屉 (默认折叠收缩)
        # -------------------------------------------------------------
        if ready_shots:
            archive_bar = tk.Frame(self.task_frame, bg="#f1faf4", bd=1, relief="solid", padx=round(6 * s), pady=round(4 * s))
            archive_bar.pack(fill="x", pady=(8, 4), padx=1)

            collapsed = getattr(self, "archived_shots_collapsed", True)
            arrow_sym = "▶" if collapsed else "▼"
            toggle_lbl = tk.Label(
                archive_bar,
                text=f"{arrow_sym} 已就绪/已归档分镜 ({len(ready_shots)}个)",
                font=("Microsoft YaHei UI", round(7.5 * s), "bold"),
                bg="#f1faf4",
                fg="#166534",
                cursor="hand2",
            )
            toggle_lbl.pack(side="left")
            toggle_lbl.bind("<Button-1>", lambda _e: self._toggle_archived_shots())

            def _clean_all_archived():
                try:
                    from shared_runtime import runtime
                    all_t = runtime.read_tasks()
                    remain = [t for t in all_t if (t.get("task_id") or t.get("id")) not in [x.get("task_id") or x.get("id") for x in ready_shots]]
                    runtime.write_tasks(remain)
                    self._set_status(f"已清理归档 {len(ready_shots)} 个分镜任务", "#239957", 2000)
                    self.refresh()
                except Exception as err:
                    self._set_status(f"归档失败: {err}", "#b42318", 2000)

            tk.Button(
                archive_bar,
                text="🧹 一键清理已完成",
                command=_clean_all_archived,
                relief="flat",
                bg="#ffffff",
                fg="#166534",
                font=("Microsoft YaHei UI", round(7 * s)),
                cursor="hand2",
                padx=4,
                pady=1,
                bd=1,
            ).pack(side="right")

            if not collapsed:
                for task in ready_shots:
                    self._render_single_shot_ui_card(task, is_done=True)

    def _render_single_shot_ui_card(self, task, is_done=False):
        tk = self.tk
        s = 1.0
        meta = task.get("metadata") or {}
        title = task.get("title") or "分镜"
        dialogue = task.get("dialogue") or meta.get("dialogue") or ""
        prompt = task.get("prompt") or meta.get("prompt") or ""
        img_path = task.get("image_path") or meta.get("image_path") or ""
        tid = task.get("task_id") or task.get("id") or ""

        # 检查是否绑定了特定目标
        bound_tgt_id = getattr(self, "shot_target_bindings", {}).get(tid)
        bound_tgt = next((t for t in (self.web_targets or []) if t.get("id") == bound_tgt_id), None)
        bound_label = f" ➔ [{bound_tgt.get('name', '')[:12]}]" if bound_tgt else ""

        border_col = "#2e9d55" if is_done else "#dbe2ea"
        card = tk.Frame(self.task_frame, bg="#ffffff", bd=1, relief="solid", padx=round(8 * s), pady=round(8 * s))
        card.pack(fill="x", pady=(0, 6), padx=1)

        # 头部
        head = tk.Frame(card, bg="#ffffff")
        head.pack(fill="x", pady=(0, 3))
        tk.Label(
            head,
            text=f"{'✅ [已就绪] ' if is_done else '🎬 '}{title}{bound_label}",
            font=("Microsoft YaHei UI", round(8 * s), "bold"),
            bg="#ffffff",
            fg="#059669" if is_done else ("#7c3aed" if bound_tgt else "#0f172a"),
        ).pack(side="left")

        # 主体：左侧使用更大的分镜缩略图，右侧文本随浮窗宽度展开。
        body = tk.Frame(card, bg="#ffffff")
        body.pack(fill="x", pady=(0, 4))

        if img_path and os.path.exists(img_path):
            # 使用尺寸版本号，避免进程内缓存继续复用旧的小缩略图。
            thumb_cache_key = f"{img_path}::shot-full-height-v3"
            if thumb_cache_key not in self.thumbnail_cache:
                try:
                    from PIL import Image, ImageTk
                    with Image.open(img_path) as im:
                        im_c = im.copy()
                        # 让缩略图成为卡片左侧的满高视觉列，减少上下留白；
                        # 保持原比例，不拉伸图片。
                        # ui_scale 可能低于 1（高 DPI 缩放兼容层），这里按实际显示
                        # 像素补偿，否则 210x320 会被缩成截图中的约 105x160。
                        display_scale = max(s, 1.0)
                        im_c.thumbnail((round(360 * display_scale), round(520 * display_scale)))
                        self.thumbnail_cache[thumb_cache_key] = ImageTk.PhotoImage(im_c)
                except Exception:
                    pass
            thumb = self.thumbnail_cache.get(thumb_cache_key)
            if thumb:
                lbl_t = tk.Label(body, image=thumb, bg="#f8fafc", bd=1, relief="solid", cursor="hand2")
                lbl_t._thumb = thumb
                lbl_t.pack(side="left", padx=(0, 8))
                lbl_t.bind("<Button-1>", lambda _e, p=img_path: self._copy_single_image(p))

        text_f = tk.Frame(body, bg="#ffffff")
        text_f.pack(side="left", fill="both", expand=True)

        def _fit_shot_text(event=None):
            # 不使用固定 210/260px 换行；文本区会随浮窗宽度变化，
            # 否则宽卡片右侧会留下大片空白，同时内容被迫变成窄长块。
            available = max(round(220 * s), text_f.winfo_width() - round(8 * s))
            for widget in text_f.winfo_children():
                if isinstance(widget, tk.Label):
                    widget.configure(wraplength=available)

        text_f.bind("<Configure>", _fit_shot_text)

        if dialogue:
            dialogue_label = tk.Label(
                text_f,
                text=f"💬 {dialogue}",
                font=("Microsoft YaHei UI", round(7.5 * s)),
                bg="#ffffff",
                fg="#334155",
                wraplength=round(220 * s),
                justify="left",
                anchor="w",
            ).pack(fill="x", pady=(0, 2))

        if prompt:
            p_box = tk.Label(
                text_f,
                text=prompt,
                font=("Microsoft YaHei UI", round(7 * s)),
                bg="#f0fdf4",
                fg="#15803d",
                wraplength=round(220 * s),
                justify="left",
                anchor="w",
                padx=4,
                pady=3,
                bd=1,
                relief="solid",
                cursor="hand2",
            )
            p_box.pack(fill="x")
            p_box.bind("<Button-1>", lambda _e, p=prompt: self._copy_single_text(p, "Prompt 已复制"))

        # 底部操作按钮行
        btn_row = tk.Frame(card, bg="#ffffff")
        btn_row.pack(fill="x", pady=(3, 0))

        # 优先使用绑定的目标，未绑定则使用当前选中的目标
        active_tgt = bound_tgt or next((t for t in (self.web_targets or []) if t.get("id") == self.selected_target_id), None)

        tk.Button(
            btn_row,
            text="🚀 派发到输入框",
            command=lambda p=prompt, im=img_path, tgt=active_tgt: self._dispatch_to_calibrated_target(p, im, tgt),
            relief="flat",
            bg="#0867f2",
            fg="#ffffff",
            font=("Microsoft YaHei UI", round(7 * s), "bold"),
            cursor="hand2",
            padx=4,
            pady=1,
        ).pack(side="left", padx=(0, 3))

        if img_path:
            tk.Button(
                btn_row,
                text="📋 贴图",
                command=lambda p=img_path: self._copy_single_image(p),
                relief="flat",
                bg="#f1f5f9",
                fg="#334155",
                font=("Microsoft YaHei UI", round(7 * s)),
                cursor="hand2",
                padx=3,
                pady=1,
            ).pack(side="left", padx=(0, 3))

        if prompt:
            tk.Button(
                btn_row,
                text="📝 贴词",
                command=lambda p=prompt: self._copy_single_text(p, "Prompt 已复制"),
                relief="flat",
                bg="#f1f5f9",
                fg="#334155",
                font=("Microsoft YaHei UI", round(7 * s)),
                cursor="hand2",
                padx=3,
                pady=1,
                ).pack(side="left", padx=(0, 3))

        tk.Button(
            btn_row,
            text="✅ 已完成" if is_done else "标记完成",
            command=lambda t=task: self.execute_task_action("complete", t),
            relief="flat",
            bg="#ecfdf5" if is_done else "#f1f5f9",
            fg="#047857" if is_done else "#64748b",
            font=("Microsoft YaHei UI", round(7 * s)),
            cursor="hand2",
            padx=3,
            pady=1,
        ).pack(side="right")


    def _ensure_global_combo_calibration_daemon(self):
        if getattr(self, "_combo_daemon_started", False):
            return
        self._combo_daemon_started = True

        import threading
        def _loop():
            import ctypes, time
            user32 = ctypes.windll.user32
            VK_MENU, VK_SHIFT, VK_LBUTTON, VK_RBUTTON = 0x12, 0x10, 0x01, 0x02
            print("[CALIBRATE-DAEMON] Global Alt+Shift+Click daemon active...", flush=True)

            while True:
                try:
                    alt = bool(user32.GetAsyncKeyState(VK_MENU) & 0x8000)
                    shift = bool(user32.GetAsyncKeyState(VK_SHIFT) & 0x8000)
                    l_btn = bool((user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000) or (user32.GetAsyncKeyState(VK_LBUTTON) & 0x0001))
                    r_btn = bool((user32.GetAsyncKeyState(VK_RBUTTON) & 0x8000) or (user32.GetAsyncKeyState(VK_RBUTTON) & 0x0001))

                    if alt and shift and (l_btn or r_btn):
                        from media_watcher import capture_target_at_point, POINT
                        pt = POINT()
                        user32.GetCursorPos(ctypes.byref(pt))
                        res = capture_target_at_point(pt)
                        if res.get("ok"):
                            target = res["target"]
                            self.web_targets = [t for t in (self.web_targets or []) if t.get("id") != target.get("id")]
                            self.web_targets.insert(0, target)
                            self.web_targets = self.web_targets[:20]
                            self._save_web_targets()
                            self.selected_target_id = target.get("id")

                            try:
                                import urllib.request, json
                                req = urllib.request.Request(
                                    f"{BRIDGE_URL.rstrip('/')}/api/web-targets/register",
                                    data=json.dumps(target).encode("utf-8"),
                                    headers={"Content-Type": "application/json"}
                                )
                                urllib.request.urlopen(req, timeout=3)
                            except Exception:
                                pass

                            self.root.after(0, lambda: (
                                self._set_status(f"🎯 快捷捕获成功: {target.get('name', '')[:18]}", "#239957", 2500),
                                self._render(self.current_model)
                            ))
                        time.sleep(1.0) # 避免单次按键重复触发
                except Exception:
                    pass
                time.sleep(0.02)

        threading.Thread(target=_loop, daemon=True, name="aide-combo-calib").start()


    def toggle_calibration_mode(self):
        self.calibration_mode_enabled = not getattr(self, "calibration_mode_enabled", False)
        if self.calibration_mode_enabled:
            self._start_calibration_listener()
            self._set_status("🎯 标定模式已开启：在网页输入框按 [Alt+Shift+点击] 即可捕获！", "#0867f2", 3500)
        else:
            self._stop_calibration_listener()
            self._set_status("⚪ 标定模式已关闭", "#64748b", 1500)
        self._render(self.current_model)

    def _start_calibration_listener(self):
        import threading
        if getattr(self, "_calib_stop_event", None):
            self._calib_stop_event.set()

        self._calib_stop_event = threading.Event()
        stop_ev = self._calib_stop_event

        def _loop():
            import ctypes, time
            user32 = ctypes.windll.user32
            VK_MENU, VK_SHIFT, VK_LBUTTON, VK_RBUTTON = 0x12, 0x10, 0x01, 0x02
            print("[CALIBRATE-SWITCH] Calibration mode active, listening for Alt+Shift+Click...", flush=True)

            while not stop_ev.is_set():
                try:
                    alt = bool(user32.GetAsyncKeyState(VK_MENU) & 0x8000)
                    shift = bool(user32.GetAsyncKeyState(VK_SHIFT) & 0x8000)
                    l_btn = bool((user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000) or (user32.GetAsyncKeyState(VK_LBUTTON) & 0x0001))
                    r_btn = bool((user32.GetAsyncKeyState(VK_RBUTTON) & 0x8000) or (user32.GetAsyncKeyState(VK_RBUTTON) & 0x0001))

                    if alt and shift and (l_btn or r_btn):
                        from media_watcher import capture_target_at_point, POINT
                        pt = POINT()
                        user32.GetCursorPos(ctypes.byref(pt))
                        res = capture_target_at_point(pt)
                        if res.get("ok"):
                            target = res["target"]
                            self.web_targets = [t for t in (self.web_targets or []) if t.get("id") != target.get("id")]
                            self.web_targets.insert(0, target)
                            self.web_targets = self.web_targets[:20]
                            self._save_web_targets()
                            self.selected_target_id = target.get("id")

                            try:
                                import urllib.request, json
                                req = urllib.request.Request(
                                    f"{BRIDGE_URL.rstrip('/')}/api/web-targets/register",
                                    data=json.dumps(target).encode("utf-8"),
                                    headers={"Content-Type": "application/json"}
                                )
                                urllib.request.urlopen(req, timeout=3)
                            except Exception:
                                pass

                            # 捕获成功后自动关闭标定模式
                            self.calibration_mode_enabled = False
                            stop_ev.set()

                            self.root.after(0, lambda: (
                                self._set_status(f"🎯 成功标定: {target.get('name', '')[:18]} (标定模式已自动完成关闭)", "#239957", 3000),
                                self._render(self.current_model)
                            ))
                            break
                        time.sleep(0.5)
                except Exception:
                    pass
                time.sleep(0.02)

        t = threading.Thread(target=_loop, daemon=True, name="aide-switch-calib")
        t.start()
        self._calib_thread = t

    def _stop_calibration_listener(self):
        if getattr(self, "_calib_stop_event", None):
            self._calib_stop_event.set()
            self._calib_stop_event = None


    def _show_smart_window_picker(self):
        """智能探测当前所有打开的浏览器窗口，一键快速标定，彻底免受物理点击监听失效困扰。"""
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32

        browser_windows = []
        def enum_cb(h, _):
            if user32.IsWindowVisible(h):
                length = user32.GetWindowTextLengthW(h)
                if length > 0:
                    buff = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(h, buff, length + 1)
                    title = buff.value

                    cls_buff = ctypes.create_unicode_buffer(256)
                    user32.GetClassNameW(h, cls_buff, 256)
                    cls_name = cls_buff.value

                    # 识别浏览器类名或标题
                    if any(k in title.lower() or k in cls_name.lower() for k in ["chrome", "edge", "360", "firefox", "brave", "dreamina", "flow", "jimeng", "kling"]):
                        # 排除 AideLink 浮窗自身
                        if "aidelink" not in title.lower() and "moneyprinter" not in title.lower():
                            browser_windows.append({"hwnd": h, "title": title, "class": cls_name})
            return True

        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        user32.EnumWindows(WNDENUMPROC(enum_cb), 0)

        if not browser_windows:
            self._set_status("未检测到打开的浏览器窗口", "#b42318", 2000)
            return

        menu = self.tk.Menu(self.root, tearoff=False)
        for w in browser_windows:
            w_hwnd = w["hwnd"]
            w_title = w["title"]
            from media_watcher import _extract_clean_platform_name, _disambiguate_target_name
            p_name = _extract_clean_platform_name(w_title, "chrome.exe")
            p_name = _disambiguate_target_name(p_name, w_hwnd, "chrome.exe", w_title, self.web_targets or [])

            def _pick(hwnd_val=w_hwnd, title_val=w_title, name_val=p_name):
                target_id = f"target_{int(time.time() * 1000) % 100000}"
                import psutil
                pid_value = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd_val, ctypes.byref(pid_value))
                process_name = "chrome.exe"
                browser_identity = {}
                try:
                    proc = psutil.Process(int(pid_value.value))
                    process_name = proc.name() or process_name
                    browser_identity["browser_executable"] = proc.exe() or ""
                    for arg in proc.cmdline() or []:
                        if arg.startswith("--user-data-dir="):
                            browser_identity["browser_user_data_dir"] = arg.split("=", 1)[1].strip('"')
                        elif arg.startswith("--profile-directory="):
                            browser_identity["browser_profile_directory"] = arg.split("=", 1)[1].strip('"')
                except Exception:
                    pass
                launch_url = self._capture_browser_url(hwnd_val) or self._web_target_url({"name": name_val})
                from web_platform_profiles import profile_for_url
                platform_profile = profile_for_url(launch_url) or {}
                entry = {
                    "id": target_id,
                    "name": name_val,
                    "window_title": title_val,
                    "process_name": process_name,
                    "hwnd": hwnd_val,
                    "cdp_port": 9222 + (int(target_id.split("_")[-1]) % 100),
                    **browser_identity,
                    # 记录当前浏览器地址栏中的完整 URL（包含 query string），
                    # 例如 /ai-tool/generate?type=video；失败时才回退到平台首页。
                    "launch_url": launch_url,
                    "download_dir": str(Path.home() / "Downloads"),
                    "pct_x": 0.5, # 默认居中偏下输入框位置
                    "pct_y": 0.88,
                    "daily_count": 0,
                    "count_date": time.strftime("%Y-%m-%d"),
                    "quota_status": "has_quota",
                    "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "platform_id": platform_profile.get("id") or "custom",
                    "platform_config_id": platform_profile.get("id") or "custom",
                    "calibration_status": "awaiting_alt_shift_click",
                }
                self.web_targets = [t for t in (self.web_targets or []) if t.get("id") != target_id]
                self.web_targets.insert(0, entry)
                self.web_targets = self.web_targets[:20]
                self._save_web_targets()
                self.selected_target_id = target_id
                from media_watcher import _launch_target_browser
                if not _launch_target_browser(entry, target_id):
                    self._set_status(f"无法使用原 Profile 打开页面: {name_val}", "#b42318", 3000)
                    return
                self._set_status("浏览器已加载内置扩展；请按住 Alt+Shift 点击真实输入框", "#0867f2", 5000)
                self._render(self.current_model)

            menu.add_command(label=f"🌐 {p_name} ({w_title[:28]}...)", command=_pick)

        menu.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())



        '''
        Legacy duplicated focus implementation retained only as a historical
        reference. The active implementation is defined later in the class.
        def _test_focus_target(self, target_obj=None):
        target = target_obj
        if not target:
            targets = self.web_targets or []
            target = next((t for t in targets if t.get("id") == self.selected_target_id), None)
            if not target:
                self._set_status("未指定目标或目标不存在", "#b42318", 2000)
                return
        t_name = target.get("name") or "目标"
        self._set_status(f"🎯 正在聚焦 {t_name} 输入框...", "#0867f2", 1500)
        import threading
        def _do_focus():
            try:
                from inject_to_ide import activate_window
                import ctypes, time, pyautogui
                from ctypes import wintypes
                import pygetwindow as gw
                win = None
                target_hwnd = target.get("hwnd")
                user32 = ctypes.windll.user32
                if target_hwnd and user32.IsWindow(target_hwnd):
                    for w in gw.getAllWindows():
                        if w._hWnd == target_hwnd:
                            win = w
                            break
                if not win:
                    win_title = target.get("window_title") or target.get("name") or ""
                    for w in gw.getAllWindows():
                        if w.title and win_title.lower() in w.title.lower():
                            win = w
                            break
                if not win:
                    self.root.after(0, lambda: self._set_status(f"未找到窗口: {t_name}", "#b42318", 2000))
                    return
                activate_window(win)
                time.sleep(0.3)
                hwnd = win._hWnd
                client_rect = wintypes.RECT()
                if user32.GetClientRect(hwnd, ctypes.byref(client_rect)):
                    win_w = max(client_rect.right - client_rect.left, 1)
                    win_h = max(client_rect.bottom - client_rect.top, 1)
                    pct_x = target.get("pct_x", 0.5)
                    pct_y = target.get("pct_y", 0.88)
                    click_x = int(pct_x * win_w)
                    click_y = int(pct_y * win_h)
                    screen_pt = wintypes.POINT(click_x, click_y)
                    user32.ClientToScreen(hwnd, ctypes.byref(screen_pt))
                    pyautogui.click(screen_pt.x, screen_pt.y)
                    self.root.after(0, lambda: self._set_status(f"✅ 成功聚焦 {t_name} 输入框！", "#239957", 2500))
            except Exception as e:
                self.root.after(0, lambda: self._set_status(f"聚焦异常: {e}", "#b42318", 2000))
        threading.Thread(target=_do_focus, daemon=True).start()
    def _do_focus():
            try:
                from inject_to_ide import activate_window
                import ctypes, time, pyautogui
                from ctypes import wintypes
                import pygetwindow as gw
                win = None
                target_hwnd = target.get("hwnd")
                user32 = ctypes.windll.user32
                if target_hwnd and user32.IsWindow(target_hwnd):
                    for w in gw.getAllWindows():
                        if w._hWnd == target_hwnd:
                            win = w
                            break
                if not win:
                    win_title = target.get("window_title") or target.get("name") or ""
                    for w in gw.getAllWindows():
                        if w.title and win_title.lower() in w.title.lower():
                            win = w
                            break
                if not win:
                    self.root.after(0, lambda: self._set_status(f"未找到窗口: {t_name}", "#b42318", 2000))
                    return
                activate_window(win)
                time.sleep(0.3)
                hwnd = win._hWnd
                client_rect = wintypes.RECT()
                if user32.GetClientRect(hwnd, ctypes.byref(client_rect)):
                    win_w = max(client_rect.right - client_rect.left, 1)
                    win_h = max(client_rect.bottom - client_rect.top, 1)
                    pct_x = target.get("pct_x", 0.5)
                    pct_y = target.get("pct_y", 0.88)
                    click_x = int(pct_x * win_w)
                    click_y = int(pct_y * win_h)
                    screen_pt = wintypes.POINT(click_x, click_y)
                    user32.ClientToScreen(hwnd, ctypes.byref(screen_pt))
                    pyautogui.click(screen_pt.x, screen_pt.y)
                    self.root.after(0, lambda: self._set_status(f"✅ 成功聚焦 {t_name} 输入框！", "#239957", 2500))
            except Exception as e:
                self.root.after(0, lambda: self._set_status(f"聚焦异常: {e}", "#b42318", 2000))
        threading.Thread(target=_do_focus, daemon=True).start()
    def _do_focus():
            try:
                from inject_to_ide import activate_window
                import ctypes, time, pyautogui
                from ctypes import wintypes
                import pygetwindow as gw

                if target.get("platform_config_id") or "dreamina.capcut.com" in launch_url:
                    from cdp_browser import ensure_cdp_focus
                    if ensure_cdp_focus(target, launch_url):
                        self.root.after(0, lambda: self._set_status(f"✅ 已通过 CDP 聚焦 {t_name} 输入框", "#239957", 2500))
                    else:
                        self.root.after(0, lambda: self._set_status(f"{t_name} CDP 页面未就绪，未执行坐标点击", "#b42318", 3500))
                    return

                # 1. 查找窗口
                win = None
                target_hwnd = target.get("hwnd")
                user32 = ctypes.windll.user32
                if target_hwnd and user32.IsWindow(target_hwnd):
                    for w in gw.getAllWindows():
                        if w._hWnd == target_hwnd:
                            win = w
                            break
                if not win:
                    win_title = target.get("window_title") or target.get("name") or ""
                    for w in gw.getAllWindows():
                        if w.title and win_title.lower() in w.title.lower():
                            win = w
                            break

                # 页面名称（Dreamina / Google Flow / 即梦 AI）不是账号标识，
                # 不能拿它去匹配任意浏览器窗口，否则多账号时会串台。
                # 只允许使用原窗口标题 + 原浏览器进程进行恢复；恢复不了就要求重新标定。
                if not win:
                    from inject_to_ide import find_window_by_aliases
                    process_name = str(target.get("process_name") or "").strip()
                    win = find_window_by_aliases(
                        title_aliases=[win_title] if win_title else [],
                        process_names=[process_name] if process_name else [],
                    )

                if not win:
                    self.root.after(0, lambda: self._set_status(f"未找到窗口: {t_name}", "#b42318", 2000))
                    return

                # 2. 激活窗口到最前台
                activate_window(win)
                time.sleep(0.3)

                # 3. 聚焦点击标定坐标
                hwnd = win._hWnd
                client_rect = wintypes.RECT()
                if user32.GetClientRect(hwnd, ctypes.byref(client_rect)):
                    win_w = max(client_rect.right - client_rect.left, 1)
                    win_h = max(client_rect.bottom - client_rect.top, 1)
                    if target.get("top_y") is not None:
                        click_x = int(float(target.get("pct_x", 0.5)) * win_w)
                        click_y = int(target["top_y"])
                    else:
                        pct_x = target.get("pct_x", 0.5)
                        pct_y = target.get("pct_y", 0.88)
                        click_x = int(pct_x * win_w)
                        click_y = int(pct_y * win_h)

                    screen_pt = wintypes.POINT(click_x, click_y)
                    user32.ClientToScreen(hwnd, ctypes.byref(screen_pt))

                    pyautogui.click(screen_pt.x, screen_pt.y)
                    self.root.after(0, lambda: self._set_status(f"✅ 成功聚焦 {t_name} 输入框！", "#239957", 2500))
            except Exception as e:
                self.root.after(0, lambda: self._set_status(f"聚焦异常: {e}", "#b42318", 2000))

        threading.Thread(target=_do_focus, daemon=True).start()

    def _copy_single_image(self, image_path):
        if not image_path or not os.path.exists(image_path):
            self._set_status("图片文件不存在", "#b42318", 1500)
            return
        try:
            from media_watcher import set_image_to_clipboard
            if set_image_to_clipboard(image_path):
                self._set_status("✅ 图片已写入剪贴板 (去页面按 Ctrl+V 粘贴)", "#239957", 2500)
            else:
                self._set_status("写入图片剪贴板失败", "#b42318", 1500)
        except Exception as e:
            self._set_status(f"复制异常: {e}", "#b42318", 1500)

    def _copy_single_text(self, text, success_msg="已复制"):
        if not text:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update_idletasks()
        self._set_status(f"✅ {success_msg}", "#239957", 1500)


    def toggle_auto_bind(self):
        self.auto_bind_enabled = not getattr(self, "auto_bind_enabled", False)
        if self.auto_bind_enabled:
            self._do_auto_bind_distribution()
            self._set_status("🟢 自动绑定已开启：未完成分镜已自动轮询分配给有额度目标！", "#239957", 2500)
        else:
            self.shot_target_bindings.clear()
            self._set_status("⚪ 自动绑定已关闭：已清空自动绑定", "#64748b", 1500)
        self._render(self.current_model)

    def _do_auto_bind_distribution(self):
        """将未完成的分镜按顺序自动轮询分配给所有有额度的目标账号。"""
        # 1. 过滤出有额度的目标
        eligible_targets = [
            t for t in (self.web_targets or [])
            if t.get("quota_status", "has_quota") != "no_quota"
        ]
        if not eligible_targets:
            self._set_status("没有可用的有额度目标账号", "#b42318", 2000)
            return

        # 2. 找到所有未完成的分镜
        model = getattr(self, "current_model", {}) or {}
        all_tasks = getattr(self, "_raw_tasks_with_media", model.get("tasks", []))
        shot_tasks = [
            t for t in all_tasks
            if t.get("task_type") == "media_shot" or (t.get("metadata") and t.get("metadata", {}).get("task_type") == "media_shot")
        ]
        active_shots = [t for t in shot_tasks if str(t.get("status") or "").lower() not in {"done", "completed", "已完成"}]

        self.shot_target_bindings.clear()
        for idx, shot in enumerate(active_shots):
            tid = shot.get("task_id") or shot.get("id")
            target = eligible_targets[idx % len(eligible_targets)]
            self.shot_target_bindings[tid] = target.get("id")

        '''

    def _toggle_target_quota(self, target_id):
        """切换目标的有/无额度状态。"""
        for t in (self.web_targets or []):
            if t.get("id") == target_id:
                cur = t.get("quota_status", "has_quota")
                t["quota_status"] = "no_quota" if cur == "has_quota" else "has_quota"
                break
        self._save_web_targets()
        if getattr(self, "auto_bind_enabled", False):
            self._do_auto_bind_distribution()
        self._render(self.current_model)

    def _move_target_order(self, target_id, direction):
        """上移/下移目标手动排序。"""
        targets = self.web_targets or []
        idx = next((i for i, t in enumerate(targets) if t.get("id") == target_id), -1)
        if idx == -1:
            return
        new_idx = idx + direction
        if 0 <= new_idx < len(targets):
            targets[idx], targets[new_idx] = targets[new_idx], targets[idx]
            self.web_targets = targets
            self._save_web_targets()
            if getattr(self, "auto_bind_enabled", False):
                self._do_auto_bind_distribution()
            self._render(self.current_model)

    def _render_web_tab(self):
        tk = self.tk
        s = 1.0
        bg = "#ffffff"

        self.web_targets = self._load_web_targets()
        targets = self.web_targets or []
        if not hasattr(self, "selected_target_id") or not any(t.get("id") == self.selected_target_id for t in targets):
            self.selected_target_id = targets[0]["id"] if targets else None

        # -------------------------------------------------------------
        # 1. 顶部目标与账号管理卡片
        # -------------------------------------------------------------
        top_card = tk.Frame(self.task_frame, bg="#f8fafc", bd=1, relief="solid", padx=round(8 * s), pady=round(6 * s))
        top_card.pack(fill="x", pady=(0, 6), padx=1)

        t_header = tk.Frame(top_card, bg="#f8fafc")
        t_header.pack(fill="x", pady=(0, 4))

        tk.Label(
            t_header,
            text="🎯 派发目标与账号",
            font=("Microsoft YaHei UI", round(8 * s), "bold"),
            bg="#f8fafc",
            fg="#0f172a",
        ).pack(side="left")

        # 监听开关
        is_auto_on = getattr(self, "auto_harvest_enabled", False)
        sw_bg = "#239957" if is_auto_on else "#f1f5f9"
        sw_fg = "#ffffff" if is_auto_on else "#475569"
        sw_txt = "🟢 监听中" if is_auto_on else "⚪ 开启监听"
        tk.Button(
            t_header,
            text=sw_txt,
            command=self.toggle_global_auto_harvest,
            relief="flat",
            bg=sw_bg,
            fg=sw_fg,
            font=("Microsoft YaHei UI", round(7 * s), "bold"),
            cursor="hand2",
            padx=4,
            pady=1,
            bd=1,
        ).pack(side="right")

        # 自动绑定开关
        is_ab_on = getattr(self, "auto_bind_enabled", False)
        ab_bg = "#2563eb" if is_ab_on else "#f1f5f9"
        ab_fg = "#ffffff" if is_ab_on else "#475569"
        ab_txt = "🟢 自动绑定" if is_ab_on else "⚪ 自动绑定"
        tk.Button(
            t_header,
            text=ab_txt,
            command=self.toggle_auto_bind,
            relief="flat",
            bg=ab_bg,
            fg=ab_fg,
            font=("Microsoft YaHei UI", round(7 * s), "bold"),
            cursor="hand2",
            padx=4,
            pady=1,
            bd=1,
        ).pack(side="right", padx=(0, 4))

        # 标定目标开关按钮
        is_calib_on = getattr(self, "calibration_mode_enabled", False)
        cal_bg = "#0867f2" if is_calib_on else "#f1f5f9"
        cal_fg = "#ffffff" if is_calib_on else "#475569"
        cal_txt = "🎯 标定中" if is_calib_on else "⚪ 标定目标"
        tk.Button(
            t_header,
            text=cal_txt,
            command=self._show_smart_window_picker,
            relief="flat",
            bg=cal_bg,
            fg=cal_fg,
            font=("Microsoft YaHei UI", round(7 * s), "bold"),
            cursor="hand2",
            padx=4,
            pady=1,
            bd=1,
        ).pack(side="right", padx=(0, 4))

        # 一键派发按钮（去掉⚡图标）
        tk.Button(
            t_header,
            text="一键派发",
            command=self._batch_dispatch_bound_shots,
            relief="flat",
            bg="#7c3aed",
            fg="#ffffff",
            font=("Microsoft YaHei UI", round(7 * s), "bold"),
            cursor="hand2",
            padx=4,
            pady=1,
        ).pack(side="right", padx=(0, 4))

        # 目标账号列表
        if not targets:
            tk.Label(
                top_card,
                text="暂无标定。点击右上角 [标定目标] 然后点击网页输入框即可捕获！",
                font=("Microsoft YaHei UI", round(7.5 * s)),
                bg="#f8fafc",
                fg="#64748b",
                anchor="w",
            ).pack(fill="x", pady=2)
        else:
            for idx, t in enumerate(targets):
                t_id = t.get("id")
                t_name = t.get("name") or t.get("window_title") or "Web 输入框"
                is_sel = t_id == self.selected_target_id
                today_str = time.strftime("%Y-%m-%d")
                d_count = t.get("daily_count", 0) if t.get("count_date") == today_str else 0
                has_quota = t.get("quota_status", "has_quota") != "no_quota"

                t_row = tk.Frame(top_card, bg="#f8fafc")
                t_row.pack(fill="x", pady=1)

                # 手动排序按钮 [▲] [▼]
                tk.Button(
                    t_row,
                    text="▲",
                    command=lambda sel_id=t_id: self._move_target_order(sel_id, -1),
                    relief="flat",
                    bg="#f1f5f9",
                    fg="#475569",
                    font=("Microsoft YaHei UI", round(6.5 * s)),
                    cursor="hand2",
                    padx=1,
                    pady=0,
                ).pack(side="left", padx=(0, 1))

                tk.Button(
                    t_row,
                    text="▼",
                    command=lambda sel_id=t_id: self._move_target_order(sel_id, 1),
                    relief="flat",
                    bg="#f1f5f9",
                    fg="#475569",
                    font=("Microsoft YaHei UI", round(6.5 * s)),
                    cursor="hand2",
                    padx=1,
                    pady=0,
                ).pack(side="left", padx=(0, 3))

                # 选中圆点
                rad_lbl = tk.Label(
                    t_row,
                    text="●" if is_sel else "○",
                    font=("Microsoft YaHei UI", round(8 * s), "bold"),
                    bg="#f8fafc",
                    fg="#0867f2" if is_sel else "#94a3b8",
                    cursor="hand2",
                )
                rad_lbl.pack(side="left", padx=(0, 3))
                rad_lbl.bind("<Button-1>", lambda _e, sel_id=t_id: self._select_web_target(sel_id))

                # 平台名称与生成次数
                name_lbl = self.tk.Label(
                    t_row,
                    text=f"{t_name[:16]} [{d_count}次]",
                    font=("Microsoft YaHei UI", round(7.5 * s), "bold" if is_sel else "normal"),
                    bg="#f8fafc",
                    fg="#0867f2" if is_sel else ("#1e293b" if has_quota else "#94a3b8"),
                    cursor="hand2",
                )
                name_lbl.pack(side="left")
                name_lbl.bind("<Button-1>", lambda _e, sel_id=t_id: self._select_web_target(sel_id))

                # 右侧控制按钮
                # 删除 × 按钮
                del_btn = self.tk.Label(
                    t_row,
                    text="×",
                    font=("Microsoft YaHei UI", round(8 * s), "bold"),
                    bg="#f8fafc",
                    fg="#94a3b8",
                    cursor="hand2",
                )
                del_btn.pack(side="right")
                del_btn.bind("<Button-1>", lambda _e, sel_id=t_id: self._delete_web_target(sel_id))

                # 有无额度切换开关按钮
                q_btn = tk.Button(
                    t_row,
                    text="额度" if has_quota else "无额",
                    command=lambda sel_id=t_id: self._toggle_target_quota(sel_id),
                    relief="flat",
                    bg="#ecfdf5" if has_quota else "#fef2f2",
                    fg="#059669" if has_quota else "#dc2626",
                    font=("Microsoft YaHei UI", round(6.5 * s), "bold"),
                    cursor="hand2",
                    padx=3,
                    pady=0,
                    bd=1,
                )
                q_btn.pack(side="right", padx=(3, 2))

                # 绑定任务按钮
                tk.Button(
                    t_row,
                    text="绑定",
                    command=lambda tgt_obj=t: self._show_bind_shot_menu(tgt_obj),
                    relief="flat",
                    bg="#eff6ff",
                    fg="#1d4ed8",
                    font=("Microsoft YaHei UI", round(7 * s)),
                    cursor="hand2",
                    padx=3,
                    pady=0,
                ).pack(side="right", padx=(2, 0))

                # 测试当前目标的输入框聚焦；聚焦逻辑使用当前选中的目标，
                # 因此点击行内按钮前先选中该目标，避免误操作其它账号。
                tk.Button(
                    t_row,
                    text="聚焦",
                    command=lambda sel_id=t_id: self._select_and_test_focus_target(sel_id),
                    relief="flat",
                    bg="#f0fdf4",
                    fg="#15803d",
                    font=("Microsoft YaHei UI", round(6.5 * s), "bold"),
                    cursor="hand2",
                    padx=3,
                    pady=0,
                    bd=1,
                ).pack(side="right", padx=(2, 0))

        # -------------------------------------------------------------
        # 2. 读取并拆分【待生成】与【已就绪】分镜任务
        # -------------------------------------------------------------
        model = getattr(self, "current_model", {}) or {}
        all_tasks = getattr(self, "_raw_tasks_with_media", model.get("tasks", []))
        shot_tasks = [
            t for t in all_tasks
            if t.get("task_type") == "media_shot" or (t.get("metadata") and t.get("metadata", {}).get("task_type") == "media_shot")
        ]
        if not shot_tasks:
            try:
                from shared_runtime import runtime
                raw_all = runtime.read_tasks()
                shot_tasks = [t for t in raw_all if t.get("task_type") == "media_shot" or (t.get("metadata") and t.get("metadata", {}).get("task_type") == "media_shot")]
            except Exception:
                pass

        active_shots = [t for t in shot_tasks if str(t.get("status") or "").lower() not in {"done", "completed", "已完成"}]
        ready_shots = [t for t in shot_tasks if str(t.get("status") or "").lower() in {"done", "completed", "已完成"}]

        if not active_shots and not ready_shots:
            tk.Label(
                self.task_frame,
                text="暂无排队中的 Web 分镜任务\n\n在 Codex 中输入 $aide-video 即可全自动规划分镜并推送到这里！",
                bg="#ffffff",
                fg="#777f8f",
                font=("Microsoft YaHei UI", self._navigation_font_size()),
                justify="center",
                pady=16,
            ).pack(fill="x")
            return

        # -------------------------------------------------------------
        # 3. 待生成分镜卡片 (主工作区)
        # -------------------------------------------------------------
        for task in active_shots:
            self._render_single_shot_ui_card(task, is_done=False)

        # -------------------------------------------------------------
        # 4. 已就绪/已归档分镜抽屉 (默认折叠收缩)
        # -------------------------------------------------------------
        if ready_shots:
            archive_bar = tk.Frame(self.task_frame, bg="#f1faf4", bd=1, relief="solid", padx=round(6 * s), pady=round(4 * s))
            archive_bar.pack(fill="x", pady=(8, 4), padx=1)

            collapsed = getattr(self, "archived_shots_collapsed", True)
            arrow_sym = "▶" if collapsed else "▼"
            toggle_lbl = tk.Label(
                archive_bar,
                text=f"{arrow_sym} 已就绪/已归档分镜 ({len(ready_shots)}个)",
                font=("Microsoft YaHei UI", round(7.5 * s), "bold"),
                bg="#f1faf4",
                fg="#166534",
                cursor="hand2",
            )
            toggle_lbl.pack(side="left")
            toggle_lbl.bind("<Button-1>", lambda _e: self._toggle_archived_shots())

            def _clean_all_archived():
                try:
                    from shared_runtime import runtime
                    all_t = runtime.read_tasks()
                    remain = [t for t in all_t if (t.get("task_id") or t.get("id")) not in [x.get("task_id") or x.get("id") for x in ready_shots]]
                    runtime.write_tasks(remain)
                    self._set_status(f"已清理归档 {len(ready_shots)} 个分镜任务", "#239957", 2000)
                    self.refresh()
                except Exception as err:
                    self._set_status(f"归档失败: {err}", "#b42318", 2000)

            tk.Button(
                archive_bar,
                text="🧹 一键清理已完成",
                command=_clean_all_archived,
                relief="flat",
                bg="#ffffff",
                fg="#166534",
                font=("Microsoft YaHei UI", round(7 * s)),
                cursor="hand2",
                padx=4,
                pady=1,
                bd=1,
            ).pack(side="right")

            if not collapsed:
                for task in ready_shots:
                    self._render_single_shot_ui_card(task, is_done=True)

    def _render_single_shot_ui_card(self, task, is_done=False):
        tk = self.tk
        s = 1.0
        meta = task.get("metadata") or {}
        title = task.get("title") or "分镜"
        dialogue = task.get("dialogue") or meta.get("dialogue") or ""
        prompt = task.get("prompt") or meta.get("prompt") or ""
        img_path = task.get("image_path") or meta.get("image_path") or ""
        tid = task.get("task_id") or task.get("id") or ""

        # 检查是否绑定了特定目标
        bound_tgt_id = getattr(self, "shot_target_bindings", {}).get(tid)
        bound_tgt = next((t for t in (self.web_targets or []) if t.get("id") == bound_tgt_id), None)
        bound_label = f" ➔ [{bound_tgt.get('name', '')[:12]}]" if bound_tgt else ""

        border_col = "#2e9d55" if is_done else "#dbe2ea"
        card = tk.Frame(self.task_frame, bg="#ffffff", bd=1, relief="solid", padx=round(8 * s), pady=round(8 * s))
        card.pack(fill="x", pady=(0, 6), padx=1)

        # 头部
        head = tk.Frame(card, bg="#ffffff")
        head.pack(fill="x", pady=(0, 3))
        tk.Label(
            head,
            text=f"{'✅ [已就绪] ' if is_done else '🎬 '}{title}{bound_label}",
            font=("Microsoft YaHei UI", round(8 * s), "bold"),
            bg="#ffffff",
            fg="#059669" if is_done else ("#7c3aed" if bound_tgt else "#0f172a"),
        ).pack(side="left")

        # 主体: 左侧大尺寸清晰缩略图 (宽72x高108，占足版面不被挤压) + 右侧文本
        body = tk.Frame(card, bg="#ffffff")
        body.pack(fill="x", pady=(0, 4))

        if img_path and os.path.exists(img_path):
            thumb_cache_key = f"{img_path}::active-shot-full-height-v4"
            if thumb_cache_key not in self.thumbnail_cache:
                try:
                    from PIL import Image, ImageTk
                    with Image.open(img_path) as im:
                        im_c = im.copy()
                        # 这是后定义且实际生效的 Web 分镜渲染路径。
                        # 缩略图按卡片主体高度放大，避免左侧只剩一条小图。
                        im_c.thumbnail((round(180 * s), round(300 * s)))
                        self.thumbnail_cache[thumb_cache_key] = ImageTk.PhotoImage(im_c)
                except Exception:
                    pass
            thumb = self.thumbnail_cache.get(thumb_cache_key)
            if thumb:
                lbl_t = tk.Label(body, image=thumb, bg="#f8fafc", bd=1, relief="solid", cursor="hand2")
                lbl_t._thumb = thumb
                lbl_t.pack(side="left", padx=(0, 8))
                lbl_t.bind("<Button-1>", lambda _e, p=img_path: self._copy_single_image(p))

        text_f = tk.Frame(body, bg="#ffffff")
        text_f.pack(side="left", fill="both", expand=True)

        def _fit_active_shot_text(_event=None):
            # 文本区跟随卡片剩余宽度，不能固定成 210/220px，
            # 否则缩略图变大后文字会继续挤在左侧，右边留下空白。
            wrap = max(round(260 * s), text_f.winfo_width() - round(8 * s))
            for widget in text_f.winfo_children():
                if isinstance(widget, tk.Label):
                    widget.configure(wraplength=wrap)

        text_f.bind("<Configure>", _fit_active_shot_text)

        if dialogue:
            tk.Label(
                text_f,
                text=f"💬 {dialogue}",
                font=("Microsoft YaHei UI", round(7.5 * s)),
                bg="#ffffff",
                fg="#334155",
                wraplength=round(260 * s),
                justify="left",
                anchor="w",
            ).pack(fill="x", pady=(0, 2))

        if prompt:
            p_box = tk.Label(
                text_f,
                text=prompt,
                font=("Microsoft YaHei UI", round(7 * s)),
                bg="#f0fdf4",
                fg="#15803d",
                wraplength=round(260 * s),
                justify="left",
                anchor="w",
                padx=4,
                pady=3,
                bd=1,
                relief="solid",
                cursor="hand2",
            )
            p_box.pack(fill="x")
            p_box.bind("<Button-1>", lambda _e, p=prompt: self._copy_single_text(p, "Prompt 已复制"))

        # 底部操作按钮行
        btn_row = tk.Frame(card, bg="#ffffff")
        btn_row.pack(fill="x", pady=(3, 0))

        # 优先使用绑定的目标，未绑定则使用当前选中的目标
        active_tgt = bound_tgt or next((t for t in (self.web_targets or []) if t.get("id") == self.selected_target_id), None)

        tk.Button(
            btn_row,
            text="🚀 派发到输入框",
            command=lambda p=prompt, im=img_path, tgt=active_tgt: self._dispatch_to_calibrated_target(p, im, tgt),
            relief="flat",
            bg="#0867f2",
            fg="#ffffff",
            font=("Microsoft YaHei UI", round(7 * s), "bold"),
            cursor="hand2",
            padx=4,
            pady=1,
        ).pack(side="left", padx=(0, 3))

        if img_path:
            tk.Button(
                btn_row,
                text="📋 贴图",
                command=lambda p=img_path: self._copy_single_image(p),
                relief="flat",
                bg="#f1f5f9",
                fg="#334155",
                font=("Microsoft YaHei UI", round(7 * s)),
                cursor="hand2",
                padx=3,
                pady=1,
            ).pack(side="left", padx=(0, 3))

        if prompt:
            tk.Button(
                btn_row,
                text="📝 贴词",
                command=lambda p=prompt: self._copy_single_text(p, "Prompt 已复制"),
                relief="flat",
                bg="#f1f5f9",
                fg="#334155",
                font=("Microsoft YaHei UI", round(7 * s)),
                cursor="hand2",
                padx=3,
                pady=1,
                ).pack(side="left", padx=(0, 3))

        tk.Button(
            btn_row,
            text="✅ 已完成" if is_done else "标记完成",
            command=lambda t=task: self.execute_task_action("complete", t),
            relief="flat",
            bg="#ecfdf5" if is_done else "#f1f5f9",
            fg="#047857" if is_done else "#64748b",
            font=("Microsoft YaHei UI", round(7 * s)),
            cursor="hand2",
            padx=3,
            pady=1,
        ).pack(side="right")


    def _ensure_global_combo_calibration_daemon(self):
        if getattr(self, "_combo_daemon_started", False):
            return
        self._combo_daemon_started = True

        import threading
        def _loop():
            import ctypes, time
            user32 = ctypes.windll.user32
            VK_MENU, VK_SHIFT, VK_LBUTTON, VK_RBUTTON = 0x12, 0x10, 0x01, 0x02
            print("[CALIBRATE-DAEMON] Global Alt+Shift+Click daemon active...", flush=True)

            while True:
                try:
                    alt = bool(user32.GetAsyncKeyState(VK_MENU) & 0x8000)
                    shift = bool(user32.GetAsyncKeyState(VK_SHIFT) & 0x8000)
                    l_btn = bool((user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000) or (user32.GetAsyncKeyState(VK_LBUTTON) & 0x0001))
                    r_btn = bool((user32.GetAsyncKeyState(VK_RBUTTON) & 0x8000) or (user32.GetAsyncKeyState(VK_RBUTTON) & 0x0001))

                    if alt and shift and (l_btn or r_btn):
                        from media_watcher import capture_target_at_point, POINT
                        pt = POINT()
                        user32.GetCursorPos(ctypes.byref(pt))
                        res = capture_target_at_point(pt)
                        if res.get("ok"):
                            target = res["target"]
                            self.web_targets = [t for t in (self.web_targets or []) if t.get("id") != target.get("id")]
                            self.web_targets.insert(0, target)
                            self.web_targets = self.web_targets[:20]
                            self._save_web_targets()
                            self.selected_target_id = target.get("id")

                            try:
                                import urllib.request, json
                                req = urllib.request.Request(
                                    f"{BRIDGE_URL.rstrip('/')}/api/web-targets/register",
                                    data=json.dumps(target).encode("utf-8"),
                                    headers={"Content-Type": "application/json"}
                                )
                                urllib.request.urlopen(req, timeout=3)
                            except Exception:
                                pass

                            self.root.after(0, lambda: (
                                self._set_status(f"🎯 快捷捕获成功: {target.get('name', '')[:18]}", "#239957", 2500),
                                self._render(self.current_model)
                            ))
                        time.sleep(1.0) # 避免单次按键重复触发
                except Exception:
                    pass
                time.sleep(0.02)

        threading.Thread(target=_loop, daemon=True, name="aide-combo-calib").start()


    def toggle_calibration_mode(self):
        self.calibration_mode_enabled = not getattr(self, "calibration_mode_enabled", False)
        if self.calibration_mode_enabled:
            self._start_calibration_listener()
            self._set_status("🎯 标定模式已开启：在网页输入框按 [Alt+Shift+点击] 即可捕获！", "#0867f2", 3500)
        else:
            self._stop_calibration_listener()
            self._set_status("⚪ 标定模式已关闭", "#64748b", 1500)
        self._render(self.current_model)

    def _start_calibration_listener(self):
        import threading
        if getattr(self, "_calib_stop_event", None):
            self._calib_stop_event.set()

        self._calib_stop_event = threading.Event()
        stop_ev = self._calib_stop_event

        def _loop():
            import ctypes, time
            user32 = ctypes.windll.user32
            VK_MENU, VK_SHIFT, VK_LBUTTON, VK_RBUTTON = 0x12, 0x10, 0x01, 0x02
            print("[CALIBRATE-SWITCH] Calibration mode active, listening for Alt+Shift+Click...", flush=True)

            while not stop_ev.is_set():
                try:
                    alt = bool(user32.GetAsyncKeyState(VK_MENU) & 0x8000)
                    shift = bool(user32.GetAsyncKeyState(VK_SHIFT) & 0x8000)
                    l_btn = bool((user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000) or (user32.GetAsyncKeyState(VK_LBUTTON) & 0x0001))
                    r_btn = bool((user32.GetAsyncKeyState(VK_RBUTTON) & 0x8000) or (user32.GetAsyncKeyState(VK_RBUTTON) & 0x0001))

                    if alt and shift and (l_btn or r_btn):
                        from media_watcher import capture_target_at_point, POINT
                        pt = POINT()
                        user32.GetCursorPos(ctypes.byref(pt))
                        res = capture_target_at_point(pt)
                        if res.get("ok"):
                            target = res["target"]
                            self.web_targets = [t for t in (self.web_targets or []) if t.get("id") != target.get("id")]
                            self.web_targets.insert(0, target)
                            self.web_targets = self.web_targets[:20]
                            self._save_web_targets()
                            self.selected_target_id = target.get("id")

                            try:
                                import urllib.request, json
                                req = urllib.request.Request(
                                    f"{BRIDGE_URL.rstrip('/')}/api/web-targets/register",
                                    data=json.dumps(target).encode("utf-8"),
                                    headers={"Content-Type": "application/json"}
                                )
                                urllib.request.urlopen(req, timeout=3)
                            except Exception:
                                pass

                            # 捕获成功后自动关闭标定模式
                            self.calibration_mode_enabled = False
                            stop_ev.set()

                            self.root.after(0, lambda: (
                                self._set_status(f"🎯 成功标定: {target.get('name', '')[:18]} (标定模式已自动完成关闭)", "#239957", 3000),
                                self._render(self.current_model)
                            ))
                            break
                        time.sleep(0.5)
                except Exception:
                    pass
                time.sleep(0.02)

        t = threading.Thread(target=_loop, daemon=True, name="aide-switch-calib")
        t.start()
        self._calib_thread = t

    def _stop_calibration_listener(self):
        if getattr(self, "_calib_stop_event", None):
            self._calib_stop_event.set()
            self._calib_stop_event = None


    def _show_smart_window_picker(self):
        """智能探测当前所有打开的浏览器窗口，一键快速标定，彻底免受物理点击监听失效困扰。"""
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32

        browser_windows = []
        def enum_cb(h, _):
            if user32.IsWindowVisible(h):
                length = user32.GetWindowTextLengthW(h)
                if length > 0:
                    buff = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(h, buff, length + 1)
                    title = buff.value

                    cls_buff = ctypes.create_unicode_buffer(256)
                    user32.GetClassNameW(h, cls_buff, 256)
                    cls_name = cls_buff.value

                    # 识别浏览器类名或标题
                    if any(k in title.lower() or k in cls_name.lower() for k in ["chrome", "edge", "360", "firefox", "brave", "dreamina", "flow", "jimeng", "kling"]):
                        # 排除 AideLink 浮窗自身
                        if "aidelink" not in title.lower() and "moneyprinter" not in title.lower():
                            browser_windows.append({"hwnd": h, "title": title, "class": cls_name})
            return True

        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        user32.EnumWindows(WNDENUMPROC(enum_cb), 0)

        if not browser_windows:
            self._set_status("未检测到打开的浏览器窗口", "#b42318", 2000)
            return

        menu = self.tk.Menu(self.root, tearoff=False)
        for w in browser_windows:
            w_hwnd = w["hwnd"]
            w_title = w["title"]
            from media_watcher import _extract_clean_platform_name, _disambiguate_target_name
            p_name = _extract_clean_platform_name(w_title, "chrome.exe")
            p_name = _disambiguate_target_name(p_name, w_hwnd, "chrome.exe", w_title, self.web_targets or [])

            def _pick(hwnd_val=w_hwnd, title_val=w_title, name_val=p_name):
                target_id = f"target_{int(time.time() * 1000) % 100000}"
                import psutil
                pid_value = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd_val, ctypes.byref(pid_value))
                process_name = "chrome.exe"
                browser_identity = {}
                try:
                    proc = psutil.Process(int(pid_value.value))
                    process_name = proc.name() or process_name
                    browser_identity["browser_executable"] = proc.exe() or ""
                    for arg in proc.cmdline() or []:
                        if arg.startswith("--user-data-dir="):
                            browser_identity["browser_user_data_dir"] = arg.split("=", 1)[1].strip('"')
                        elif arg.startswith("--profile-directory="):
                            browser_identity["browser_profile_directory"] = arg.split("=", 1)[1].strip('"')
                except Exception:
                    pass
                entry = {
                    "id": target_id,
                    "name": name_val,
                    "window_title": title_val,
                    "process_name": process_name,
                    "hwnd": hwnd_val,
                    "cdp_port": 9222 + (int(target_id.split("_")[-1]) % 100),
                    **browser_identity,
                    # 记录当前浏览器地址栏中的完整 URL（包含 query string），
                    # 例如 /ai-tool/generate?type=video；失败时才回退到平台首页。
                    "launch_url": self._capture_browser_url(hwnd_val) or self._web_target_url({"name": name_val}),
                    "download_dir": str(Path.home() / "Downloads"),
                    "pct_x": 0.5, # 默认居中偏下输入框位置
                    "pct_y": 0.88,
                    "daily_count": 0,
                    "count_date": time.strftime("%Y-%m-%d"),
                    "quota_status": "has_quota",
                    "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
                self.web_targets = [t for t in (self.web_targets or []) if t.get("id") != target_id]
                self.web_targets.insert(0, entry)
                self.web_targets = self.web_targets[:20]
                self._save_web_targets()
                self.selected_target_id = target_id
                self._set_status(f"🎯 成功标定: {name_val}", "#239957", 2500)
                self._render(self.current_model)

            menu.add_command(label=f"🌐 {p_name} ({w_title[:28]}...)", command=_pick)

        menu.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())

    def _restart_after_web_calibration(self):
        """Exit this float and relaunch it after the single-instance port is released."""
        script = Path(__file__).resolve()

        def relaunch():
            time.sleep(1.2)
            subprocess.Popen(
                [str(Path(sys.executable)), str(script)],
                cwd=str(script.parent),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )

        threading.Thread(target=relaunch, daemon=False, name="AideLinkWebCalibrationRestart").start()
        self.root.destroy()


    def _select_and_test_focus_target(self, target_id):
        """选中行内目标后测试其输入框聚焦，避免依赖用户先点圆点。"""
        self.selected_target_id = target_id
        self._test_focus_target()

    @staticmethod
    def _web_target_url(target):
        """Return the official landing page used to reopen a calibrated Web target."""
        explicit = str(target.get("launch_url") or "").strip()
        if explicit:
            return explicit
        name = str(target.get("name") or "").lower()
        if "flow" in name:
            return "https://labs.google/fx/tools/flow"
        if "即梦" in name or "jimeng" in name:
            return "https://www.jimeng.com/"
        if "dreamina" in name:
            return "https://dreamina.capcut.com/"
        return ""

    def _capture_browser_url(self, hwnd):
        """Read the active browser address bar once during calibration."""
        try:
            import pyautogui
            from inject_to_ide import activate_window
            import pygetwindow as gw

            win = next((item for item in gw.getAllWindows() if item._hWnd == hwnd), None)
            if not win or not activate_window(win):
                return ""
            old_clipboard = ""
            try:
                old_clipboard = self.root.clipboard_get()
            except Exception:
                pass
            pyautogui.hotkey("ctrl", "l")
            time.sleep(0.12)
            pyautogui.hotkey("ctrl", "c")
            time.sleep(0.12)
            try:
                url = str(self.root.clipboard_get() or "").strip()
            except Exception:
                url = ""
            pyautogui.press("esc")
            if old_clipboard:
                try:
                    self.root.clipboard_clear()
                    self.root.clipboard_append(old_clipboard)
                except Exception:
                    pass
            return url if url.startswith(("http://", "https://")) else ""
        except Exception:
            return ""

    @staticmethod
    def _launch_web_target(target, url):
        """Open a missing target page in the exact recorded browser/profile."""
        import subprocess
        browser = str(target.get("browser_executable") or "").strip()
        if not browser:
            process_name = str(target.get("process_name") or "").strip().lower()
            browser = {
                "msedge.exe": "msedge.exe",
                "firefox.exe": "firefox.exe",
                "brave.exe": "brave.exe",
                "360chromex.exe": "360chromex.exe",
            }.get(process_name, process_name or "chrome.exe")
        args = [browser, "--new-window"]
        user_data = str(target.get("browser_user_data_dir") or "").strip()
        profile = str(target.get("browser_profile_directory") or "").strip()
        if user_data:
            args.append(f"--user-data-dir={user_data}")
        if profile:
            args.append(f"--profile-directory={profile}")
        args.append(url)
        try:
            # 新目标优先以 CDP 模式启动；旧目标仍保留普通启动回退。
            try:
                from cdp_browser import launch_with_cdp
                cdp_port = int(target.get("cdp_port") or 9222)
                if launch_with_cdp(target, url, cdp_port):
                    return True
            except Exception:
                pass
            subprocess.Popen(args)
            return True
        except OSError:
            try:
                os.startfile(url)
                return True
            except OSError:
                return False

    def _test_focus_target(self):
        targets = self.web_targets or []
        target = next((t for t in targets if t.get("id") == self.selected_target_id), None)
        if not target:
            self._set_status("请先在上方列表选择一个标定目标", "#b42318", 2000)
            return

        t_name = target.get("name") or "目标"
        launch_url = str(target.get("launch_url") or "").strip() or self._web_target_url(target)
        self._set_status(f"🎯 正在测试聚焦 {t_name} 输入框...", "#0867f2", 1500)

        import threading
        def _do_focus():
            try:
                from inject_to_ide import activate_window
                import ctypes, time, pyautogui
                from ctypes import wintypes
                import pygetwindow as gw
                user32 = ctypes.windll.user32

                if target.get("platform_config_id"):
                    from media_watcher import dispatch_via_web_accessibility, dispatch_via_web_extension
                    if "360" in str(target.get("process_name") or "").lower():
                        # 360 会长期缓存旧 service worker；使用兼容的 DOM 注入
                        # 指令写入可见标记，写入成功本身就是最可靠的聚焦验证。
                        result = dispatch_via_web_extension(
                            target,
                            prompt="聚焦成功",
                            action="inject",
                        )
                    else:
                        result = dispatch_via_web_accessibility(target, action="focus")
                    if result.get("ok"):
                        self.root.after(0, lambda: self._set_status(f"✅ 已通过网页元素聚焦 {t_name} 输入框", "#239957", 2500))
                    else:
                        error = result.get("error") or "浏览器插件未确认聚焦"
                        self.root.after(0, lambda err=error: self._set_status(f"{t_name}: {err}", "#b42318", 4500))
                    return

                # 1. 查找窗口
                win = None
                target_hwnd = target.get("hwnd")
                user32 = ctypes.windll.user32
                if target_hwnd and user32.IsWindow(target_hwnd):
                    for w in gw.getAllWindows():
                        if w._hWnd == target_hwnd:
                            win = w
                            break
                if not win:
                    win_title = target.get("window_title") or target.get("name") or ""
                    for w in gw.getAllWindows():
                        if w.title and win_title.lower() in w.title.lower():
                            win = w
                            break

                if not win:
                    process_name = str(target.get("process_name") or "").strip().lower()
                    if not launch_url or not self._launch_web_target(target, launch_url):
                        self.root.after(0, lambda: self._set_status(f"未找到窗口且无法打开页面: {t_name}", "#b42318", 2500))
                        return
                    self.root.after(0, lambda: self._set_status(f"正在打开 {t_name} 页面并等待输入框...", "#0867f2", 2500))
                    # 新窗口启动和网页加载是异步的，轮询原窗口标题/进程，
                    # 找到后再继续激活和点击标定坐标。
                    deadline = time.time() + 12
                    while time.time() < deadline and not win:
                        time.sleep(0.5)
                        for candidate in gw.getAllWindows():
                            if not candidate.title or not candidate.title.strip():
                                continue
                            if win_title and win_title.lower() in candidate.title.lower():
                                win = candidate
                                break
                            if process_name:
                                try:
                                    from inject_to_ide import _window_process_name
                                    if _window_process_name(candidate) == process_name:
                                        win = candidate
                                        break
                                except Exception:
                                    pass
                    if not win:
                        self.root.after(0, lambda: self._set_status(f"页面已打开但尚未找到对应窗口，请稍后再点聚焦: {t_name}", "#b42318", 3000))
                        return

                # 2. 激活窗口到前台
                activate_window(win)
                # 窗口出现不代表页面已经完成导航；360 会先创建窗口，随后才加载
                # React 页面。给页面一个稳定等待期，避免点击到空白/旧页面位置。
                self.root.after(0, lambda: self._set_status(f"正在等待 {t_name} 页面加载完成...", "#0867f2", 2500))
                previous_title = str(getattr(win, "title", "") or "")
                stable_since = time.time()
                deadline = time.time() + 8
                while time.time() < deadline:
                    time.sleep(0.5)
                    current_title = str(getattr(win, "title", "") or "")
                    if current_title != previous_title:
                        previous_title = current_title
                        stable_since = time.time()
                    if time.time() - stable_since >= 2.0:
                        break
                time.sleep(1.0)
                activate_window(win)
                time.sleep(0.4)

                # CDP 可用时按平台 DOM 规则聚焦真实输入框；不可用时继续使用
                # 旧目标坐标作为兼容回退。
                try:
                    from cdp_browser import focus_prompt
                    if focus_prompt(int(target.get("cdp_port") or 9222), launch_url):
                        self.root.after(0, lambda: self._set_status(f"✅ 已通过页面元素聚焦 {t_name}", "#239957", 2500))
                        return
                except Exception:
                    pass

                # 3. CDP 不可用时，使用已保存的账号坐标；若账号没有单独坐标，
                # 目标加载时已经继承平台级 Dreamina 坐标，不使用临时硬编码位置。
                hwnd = win._hWnd
                client_rect = wintypes.RECT()
                if user32.GetClientRect(hwnd, ctypes.byref(client_rect)):
                    win_w = max(client_rect.right - client_rect.left, 1)
                    win_h = max(client_rect.bottom - client_rect.top, 1)
                    pct_x = target.get("pct_x", 0.5)
                    click_x = int(pct_x * win_w)
                    click_y = int(target.get("top_y", 250))

                    screen_pt = wintypes.POINT(click_x, click_y)
                    user32.ClientToScreen(hwnd, ctypes.byref(screen_pt))

                    pyautogui.click(screen_pt.x, screen_pt.y)
                    self.root.after(0, lambda: self._set_status(f"✅ 成功聚焦 {t_name} 输入框！", "#239957", 2500))
            except Exception as e:
                self.root.after(0, lambda: self._set_status(f"聚焦异常: {e}", "#b42318", 2000))

        threading.Thread(target=_do_focus, daemon=True).start()

    def _render_tools_tab(self):
        if self._active_tool_surface((self.current_model or {}).get("capabilities")) == "android":
            self._render_apk_queue_cards()

        actions_frame = self.tk.Frame(self.task_frame, bg="#ffffff")
        actions_frame.pack(fill="x", pady=(5, 0))
        tools = (
            ("快捷回复", "more", self.show_quick_reply_menu),
            ("组件定位", "globe", self.open_prompt_component_locator),
            ("设置", "settings", self.open_settings),
        )
        # "调整浮窗大小" 切换按钮：在外面单独处理，因为 command 里要读 self.resize_mode。
        self.resize_button = self._rounded_button(
            actions_frame, "调整浮窗大小", lambda: self.toggle_resize_mode(),
            width=104, height=34, fill=("#e9f1ff" if self.resize_mode else "#ffffff"),
            outline=("#0867f2" if self.resize_mode else "#dbe2ea"),
            fg=("#0867f2" if self.resize_mode else "#3f4d63"),
            bold=self.resize_mode, font_size=8, icon_name="resize", icon_size=14, radius=10,
        )
        self.resize_button.pack(side="left", padx=(0, 5), pady=3)
        for label, icon, command in tools:
            button = self._rounded_button(
                actions_frame, label, command,
                width=88, height=34, fill="#ffffff", outline="#dbe2ea",
                fg="#3f4d63", font_size=8, icon_name=icon, icon_size=14, radius=10,
            )
            button.pack(side="left", padx=(0, 5), pady=3)

    def _render_apk_queue_cards(self):
        queue_data = (self.current_model or {}).get("apk_install_queue") or {}
        items = queue_data.get("items") or []
        header = self.tk.Frame(self.task_frame, bg="#ffffff")
        header.pack(fill="x", pady=(2, 5))
        self.tk.Label(
            header,
            text="APK 待安装队列",
            bg="#ffffff",
            fg="#263246",
            font=("Microsoft YaHei UI", 9, "bold"),
        ).pack(side="left")
        self.tk.Label(
            header,
            text="不会自动安装",
            bg="#ffffff",
            fg="#8a94a6",
            font=("Microsoft YaHei UI", 7),
        ).pack(side="right")
        if not items:
            self.tk.Label(
                self.task_frame,
                text="可在设备未连接时先拖入 APK；任务会跨浮窗关闭和电脑重启保留。",
                bg="#f8faff",
                fg="#657084",
                anchor="w",
                justify="left",
                wraplength=max(240, self.window_width - 40),
                font=("Microsoft YaHei UI", 8),
                padx=8,
                pady=8,
            ).pack(fill="x", pady=(0, 4))
            return

        status_styles = {
            "ready": ("#effaf3", "#24864b"),
            "waiting_device": ("#fff9ef", "#9a6700"),
            "missing": ("#fff1f0", "#b42318"),
            "failed": ("#fff1f0", "#b42318"),
            "installing": ("#eff6ff", "#0867f2"),
            "completed": ("#effaf3", "#24864b"),
        }
        for item in items:
            card = self.tk.Frame(
                self.task_frame,
                bg="#ffffff",
                highlightbackground="#dbe2ea",
                highlightthickness=1,
            )
            card.pack(fill="x", pady=(0, 5))
            title_row = self.tk.Frame(card, bg="#ffffff")
            title_row.pack(fill="x", padx=8, pady=(6, 1))
            version = item.get("version_name") or "未知"
            self.tk.Label(
                title_row,
                text=f"{item.get('app_name') or item.get('file_name') or 'APK'}  v{version}",
                bg="#ffffff",
                fg="#263246",
                anchor="w",
                font=("Microsoft YaHei UI", 8, "bold"),
            ).pack(side="left", fill="x", expand=True)
            self.tk.Label(
                title_row,
                text=item.get("package_name") or "未识别包名",
                bg="#ffffff",
                fg="#8a94a6",
                font=("Microsoft YaHei UI", 7),
            ).pack(side="right")

            display_status = item.get("display_status") or "waiting_device"
            status_bg, status_fg = status_styles.get(display_status, ("#f3f5f8", "#657084"))
            self.tk.Label(
                card,
                text=item.get("status_message") or "等待处理",
                bg=status_bg,
                fg=status_fg,
                anchor="w",
                font=("Microsoft YaHei UI", 7),
                padx=6,
                pady=2,
            ).pack(fill="x", padx=8, pady=(1, 2))
            self.tk.Label(
                card,
                text=f"{item.get('validity_message') or 'APK 文件有效'} · {item.get('path') or ''}",
                bg="#ffffff",
                fg="#657084",
                anchor="w",
                justify="left",
                wraplength=max(240, self.window_width - 42),
                font=("Microsoft YaHei UI", 7),
            ).pack(fill="x", padx=8)

            action_row = self.tk.Frame(card, bg="#ffffff")
            action_row.pack(fill="x", padx=8, pady=(3, 6))
            if display_status == "missing":
                self._apk_text_button(
                    action_row,
                    "重新选择",
                    lambda value=item: self.reselect_apk_queue_item(value),
                    primary=True,
                ).pack(side="left")
            elif display_status == "completed":
                self._apk_text_button(
                    action_row,
                    "打开应用",
                    lambda value=item: self.open_apk_queue_item(value),
                    primary=True,
                ).pack(side="left")
            elif item.get("ready_to_install") and display_status != "installing":
                self._apk_text_button(
                    action_row,
                    "选择设备并安装" if len(queue_data.get("authorized_devices") or []) > 1 else "安装",
                    lambda value=item: self.choose_apk_install_target(value),
                    primary=True,
                ).pack(side="left")
            self._apk_text_button(
                action_row,
                "关闭",
                lambda value=item: self.remove_apk_queue_item(value),
            ).pack(side="right")

    def _apk_text_button(self, parent, text, command, primary=False):
        return self.tk.Button(
            parent,
            text=text,
            command=command,
            relief="flat",
            bd=0,
            bg="#24864b" if primary else "#f0f3f8",
            fg="#ffffff" if primary else "#526078",
            activebackground="#1f7642" if primary else "#e4e9f0",
            activeforeground="#ffffff" if primary else "#263246",
            font=("Microsoft YaHei UI", 7, "bold" if primary else "normal"),
            padx=7,
            pady=2,
            cursor="hand2",
        )

    def reselect_apk_queue_item(self, item):
        from tkinter import filedialog

        path = filedialog.askopenfilename(
            title="重新选择 APK 文件",
            parent=self.root,
            filetypes=(("Android APK", "*.apk"), ("所有文件", "*.*")),
        )
        if not path:
            return
        self._run_api(
            f"/api/floating-window/apk-queue/{quote(str(item.get('id') or ''))}/reselect",
            method="POST",
            payload={"path": path},
            on_success=lambda _result: (
                self._set_status("APK 文件已重新选择", "#239957", 1800),
                self.refresh(),
            ),
            busy_text="正在重新解析 APK…",
            timeout=30,
        )

    def remove_apk_queue_item(self, item):
        self._run_api(
            f"/api/floating-window/apk-queue/{quote(str(item.get('id') or ''))}",
            method="DELETE",
            on_success=lambda _result: (
                self._set_status("待安装任务已关闭", "#657084", 1600),
                self.refresh(),
            ),
            busy_text="正在关闭待安装任务…",
        )

    def choose_apk_install_target(self, item):
        devices = ((self.current_model or {}).get("apk_install_queue") or {}).get("authorized_devices") or []
        if not devices:
            self._set_status("等待安卓设备连接并授权", "#9a6700", 2200)
            return
        if len(devices) == 1:
            self._confirm_apk_install(item, devices[0])
            return
        menu = self.tk.Menu(self.root, tearoff=False)
        for device in devices:
            menu.add_command(
                label=device.get("label") or device.get("serial") or "Android 设备",
                command=lambda value=device: self._confirm_apk_install(item, value),
            )
        menu.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())

    def _confirm_apk_install(self, item, device):
        from tkinter import messagebox

        target_label = device.get("label") or device.get("serial") or "Android 设备"
        app_name = item.get("app_name") or item.get("file_name") or "此 APK"
        if not messagebox.askyesno(
            "确认安装",
            f"目标设备：{target_label}\n\n安装 {app_name}？",
            parent=self.root,
        ):
            return
        self._request_apk_install(item, device, confirm_update=False)

    def _request_apk_install(self, item, device, confirm_update=False):
        item_id = quote(str(item.get("id") or ""))
        target_serial = str(device.get("serial") or "")
        target_label = device.get("label") or target_serial
        self._set_status(f"正在安装到 {target_label}…")

        def worker():
            try:
                result = api_request(
                    f"/api/floating-window/apk-queue/{item_id}/install",
                    method="POST",
                    payload={
                        "target_device": target_serial,
                        "confirm_update": bool(confirm_update),
                    },
                    timeout=135,
                )
            except Exception as exc:
                self._post_ui(lambda value=str(exc): self._set_status(f"安装失败：{value}", "#b42318", 3200))
                return

            def finish():
                if result.get("requires_update_confirmation"):
                    from tkinter import messagebox

                    confirmed = messagebox.askyesno(
                        "确认覆盖更新",
                        f"目标设备：{target_label}\n\n{result.get('message') or '已安装同包名应用，将执行覆盖更新'}。是否继续？",
                        parent=self.root,
                    )
                    if confirmed:
                        self._request_apk_install(item, device, confirm_update=True)
                    return
                if not result.get("ok"):
                    self._set_status(result.get("error") or result.get("message") or "安装失败", "#b42318", 3400)
                    self.refresh()
                    return
                self._set_status(result.get("message") or "APK 安装完成", "#239957", 2600)
                self.refresh()

            self._post_ui(finish)

        threading.Thread(target=worker, daemon=True, name="AideLinkQueuedApkInstall").start()

    def open_apk_queue_item(self, item):
        self._run_api(
            f"/api/floating-window/apk-queue/{quote(str(item.get('id') or ''))}/open",
            method="POST",
            payload={"target_device": item.get("target_device") or ""},
            on_success=lambda result: self._set_status(
                result.get("message") or "应用已打开", "#239957", 2200
            ),
            busy_text="正在打开应用…",
            timeout=20,
        )

    def _clear_rows(self, frame):
        for child in frame.winfo_children():
            child.destroy()

    def _render(self, model):
        tk = self.tk
        project_key = model.get("project_path") or model.get("project_name") or ""
        if project_key != self.surface_project_key:
            self.surface_project_key = project_key
            self.selected_surface = None
        platforms = _project_platforms(model.get("capabilities"))
        if len(platforms) < 2 or self.selected_surface not in platforms:
            self.selected_surface = None
        self.current_model = model
        self._raw_tasks_with_media = model.get("tasks", [])
        self.selected_ide_key = choose_selected_ide(
            self.selected_ide_key,
            model["ides"],
            model.get("selected_target_key"),
        )
        self.root.title(model["title"])
        raw_model_tasks = [task for task in model["tasks"] if task.get("content_kind") != "inspiration"]
        # media_shot 专属分镜任务只给 web_tab 使用，严禁流入常规待派发或普通任务列表
        visible_tasks = [t for t in raw_model_tasks if t.get("task_type") != "media_shot" and not (t.get("metadata") and t.get("metadata", {}).get("task_type") == "media_shot")]
        if self.active_tab != "web":
            visible_tasks = [t for t in visible_tasks if t.get("task_type") != "media_shot" and not (t.get("metadata") and t.get("metadata", {}).get("task_type") == "media_shot")]
        pending_tasks = [
            task for task in visible_tasks
            if _task_group_name(task) == "待派发"
        ]
        compact_pending_task = _latest_task(pending_tasks) if self.compact_mode else None
        pending_ids = {
            task.get("task_id") for task in visible_tasks
            if _task_group_name(task) == "待测试" and task.get("task_id")
        }
        self.selected_test_task_ids.intersection_update(pending_ids)
        if self.compact_mode:
            compact_height = self._compact_window_height(compact_pending_task)
            self.root.minsize(
                min(int(350 * self.ui_scale), self.window_width),
                compact_height,
            )
            target_h = compact_height
        elif self.active_tab == "create":
            content_height = (
                sum(self._task_card_height(task) + 4 for task in pending_tasks)
                + (24 if pending_tasks else 28)
                + 185
                + min(3, len(getattr(self, "prompt_candidates", []) or [])) * 38
            )
        elif self.active_tab == "web":
            shot_tasks = [t for t in visible_tasks if t.get("task_type") == "media_shot" or (t.get("metadata") and t.get("metadata", {}).get("task_type") == "media_shot")]
            content_height = 50 + max(1, len(shot_tasks)) * 140
        elif self.active_tab == "manage":
            grouped = (
                ("进行中", [task for task in visible_tasks if _task_group_name(task) == "进行中"]),
                ("待测试", [task for task in visible_tasks if _task_group_name(task) == "待测试"]),
                ("已完成", [task for task in visible_tasks if _task_group_name(task) == "已完成"]),
            )
            group_count = sum(bool(items) for _name, items in grouped)
            expanded_tasks = []
            has_more_completed = False
            for name, items in grouped:
                if name in self.collapsed_groups:
                    continue
                if name == "已完成":
                    expanded_tasks.extend(items[:self.completed_display_limit])
                    has_more_completed = len(items) > self.completed_display_limit
                else:
                    expanded_tasks.extend(items)
            content_height = (
                sum(self._task_card_height(task) + 4 for task in expanded_tasks)
                + group_count * 24
                + (24 if has_more_completed else 0)
            )
        else:
            apk_items = (model.get("apk_install_queue") or {}).get("items") or []
            content_height = 42 + min(5, len(apk_items)) * 108
        if not self.compact_mode:
            compact_height = max(self.min_window_height, min(self.max_window_height, int(260 * self.ui_scale) + content_height))
            # 首次渲染使用内容所需的紧凑高度；之后保留用户当前窗口高度。
            try:
                cur_h = self.root.winfo_height()
            except Exception:
                cur_h = 0
            target_h = (
                cur_h
                if cur_h > 1
                else getattr(self, "initial_window_height", compact_height)
            )
            self.root.minsize(min(int(350 * self.ui_scale), self.window_width), 200)
        self.root.geometry(f"{self.window_width}x{target_h}")
        self.title_label.config(text=model["project_name"])
        self._render_capability_icons(model["capabilities"])
        self._render_context_tools(model["capabilities"])
        self._set_status("")
        self._apply_compact_widget_layout(compact_pending_task is not None)
        self._sync_compact_button()

        self._clear_rows(self.ide_frame)
        running = [ide for ide in model["ides"] if ide["running"]]
        stopped = [ide for ide in model["ides"] if not ide["running"]]
        if running:
            for ide in running:
                selected = ide["key"] == self.selected_ide_key
                button = self._ide_button(self.ide_frame, ide, selected)
                button.pack(side="left", padx=(0, 5))
        else:
            tk.Label(self.ide_frame, text="暂无运行中的 IDE", bg="#ffffff", fg="#777f8f", anchor="w").pack(side="left", fill="x", expand=True, pady=7)
        if stopped:
            self._rounded_button(
                self.ide_frame, "", lambda: self.show_launch_menu(stopped),
                width=28, height=28, fill="#ffffff", outline="#ffffff", fg="#0867f2",
                icon_name="plus", icon_size=14,
            ).pack(side="right")

        self._clear_rows(self.summary_frame)
        summary_styles = {
            "待派发": ("#f7f2ff", "#7657d9", "#d9cbf7"),
            "待测试": ("#fff9ef", "#f08a00", "#f5d8ae"),
            "进行中": ("#f3f8ff", "#0867f2", "#c9dcfb"),
            "已完成": ("#f1faf4", "#24864b", "#c5e8d0"),
        }
        android_tools = self._active_tool_surface(model.get("capabilities")) == "android"
        self.tab_buttons["tools"].config(text="APK 安装" if android_tools else "工具")
        for key, button in self.tab_buttons.items():
            active = key == self.active_tab
            button.config(
                fg="#0867f2" if active else "#657084",
                bg="#ffffff",
                font=(
                    "Microsoft YaHei UI",
                    self._navigation_font_size(),
                    "bold" if active else "normal",
                ),
            )
            self.tab_lines[key].config(bg="#0867f2" if active else "#dbe2ea")
        self._clear_rows(self.task_frame)
        tasks = list(visible_tasks)
        if self.compact_mode:
            self._render_compact_pending_task(compact_pending_task)
        elif self.active_tab == "create":
            self._render_create_tab(tasks, summary_styles)
        elif self.active_tab == "web":
            self._render_web_tab()
        elif self.active_tab == "tools":
            self._render_tools_tab()
        elif any(_task_group_name(task) != "待派发" for task in tasks):
            self._render_task_tab(
                tasks,
                summary_styles,
                group_names=("进行中", "待测试", "已完成"),
            )
        else:
            tk.Label(
                self.task_frame,
                text="暂无进行中、待测试或已完成任务",
                bg="#ffffff",
                fg="#777f8f",
                anchor="w",
            ).pack(fill="x", pady=10)

        selected_ide = next((ide for ide in model["ides"] if ide["key"] == self.selected_ide_key), None)
        if self.active_tab == "create":
            self.send_btn.itemconfigure(
                self.send_btn._text_item,
                image=self.icons.get("send", 20, "#0867f2"),
            )
            self.send_btn.tag_bind(
                "send-action",
                "<Button-1>",
                lambda _event: self.create_task(),
            )
        elif selected_ide:
            self.send_btn.itemconfigure(self.send_btn._text_item, image=self.icons.get("send", 20, "#0867f2"))
            self.send_btn.tag_bind("send-action", "<Button-1>", lambda _event: self._send_input())
        else:
            self.send_btn.itemconfigure(self.send_btn._text_item, image=self.icons.get("send", 19, "#8a94a6"))
            self.send_btn.tag_unbind("send-action", "<Button-1>")

    def _render_capability_icons(self, capabilities):
        self._clear_rows(self.capability_frame)
        platforms = _project_platforms(capabilities)
        selectable = len(platforms) > 1
        rendered = False
        for capability, icon_name, color, label in PLATFORM_SPECS:
            if capability not in capabilities:
                continue
            selected = self.selected_surface == capability
            icon_color = color if (selected or not selectable) else "#a8b0bd"
            widget = self.tk.Label(
                self.capability_frame,
                image=self.icons.get(icon_name, 17, icon_color),
                bg="#ffffff",
                padx=2,
                cursor="hand2" if selectable else "",
            )
            widget.pack(side="left")
            if selectable:
                widget.bind(
                    "<Button-1>",
                    lambda _event, value=capability: self.select_surface(value),
                )
            rendered = True
        if not rendered:
            self.tk.Label(
                self.capability_frame,
                image=self.icons.get("bot", 17, "#657084"),
                bg="#ffffff",
                padx=2,
            ).pack(side="left")

    def select_surface(self, surface):
        platforms = _project_platforms(self.current_model.get("capabilities"))
        if len(platforms) < 2 or surface not in platforms:
            return
        self.selected_surface = None if self.selected_surface == surface else surface
        self._render(self.current_model)

    def _active_tool_surface(self, capabilities):
        platforms = _project_platforms(capabilities)
        if len(platforms) == 1:
            return platforms[0]
        selected_surface = getattr(self, "selected_surface", None)
        return selected_surface if selected_surface in platforms else None

    def _ensure_context_tools_visible(self):
        """安全地让 context_tools_frame 可见，避免索引越界崩溃。"""
        frame = self.context_tools_frame
        if frame.winfo_manager():
            return
        # 尝试插在 tabs 之前；找不到就普通 pack
        try:
            siblings = frame.master.winfo_children()
            # 找到第一个在 frame 之后创建的同级组件（tabs/任务列表等）作为锚点
            anchor = None
            for widget in siblings:
                if widget is frame:
                    continue
                if widget.winfo_manager():
                    anchor = widget
                    break
            if anchor is not None and anchor is not frame:
                frame.pack(fill="x", pady=(0, 3), before=anchor)
            else:
                frame.pack(fill="x", pady=(0, 3))
        except Exception:
            frame.pack(fill="x", pady=(0, 3))

    def _render_context_tools(self, capabilities):
        self._clear_rows(self.context_tools_frame)
        surface = self._active_tool_surface(capabilities)
        if surface == "android":
            self._ensure_context_tools_visible()
            queue_data = (self.current_model or {}).get("apk_install_queue") or {}
            item_count = len(queue_data.get("items") or [])
            drop_zone = self.tk.Frame(
                self.context_tools_frame,
                bg="#f1faf4",
                highlightbackground="#71c58b",
                highlightthickness=1,
                cursor="hand2",
            )
            drop_zone.pack(fill="x", pady=(0, 4))
            drop_label = self.tk.Label(
                drop_zone,
                text=f"↓ 拖放 APK 到这里  ·  待安装 {item_count}",
                bg="#f1faf4",
                fg="#24864b",
                font=("Microsoft YaHei UI", 8, "bold"),
                cursor="hand2",
                anchor="w",
            )
            drop_label.pack(side="left", fill="x", expand=True, padx=8, pady=7)
            choose_label = self.tk.Label(
                drop_zone,
                text="选择 APK",
                bg="#24864b",
                fg="#ffffff",
                font=("Microsoft YaHei UI", 7, "bold"),
                cursor="hand2",
                padx=7,
                pady=3,
            )
            choose_label.pack(side="right", padx=6, pady=4)
            for widget in (drop_zone, drop_label, choose_label):
                widget.bind("<Button-1>", lambda _event: self.choose_apk_files())

            device_frame = self.tk.Frame(self.context_tools_frame, bg="#ffffff")
            device_frame.pack(fill="x")
            self._render_android_devices(
                device_frame,
                (self.current_model or {}).get("android_devices"),
            )
            return
        tools = {
            "web": (
                ("刷新页面", "loader", self.refresh_web_page),
                ("组件定位", "globe", self.open_web_component_locator),
            ),
            "windows": (
                ("截图反馈", "windows", self.windows_screenshot_feedback),
                ("窗口定位", "expand", self.locate_windows_target),
            ),
        }.get(surface, ())
        if not tools:
            self.context_tools_frame.pack_forget()
            return
        self._ensure_context_tools_visible()
        for label, icon, command in tools:
            button = self._rounded_button(
                self.context_tools_frame,
                label,
                command,
                width=82,
                height=27,
                fill="#ffffff",
                outline="#e1e6ed",
                fg="#526078",
                font_size=7,
                icon_name=icon,
                icon_size=12,
                radius=9,
            )
            button.pack(side="left", padx=(0, 4))

    def _render_android_devices(self, frame=None, snapshot=None):
        """渲染 Android 设备列表：每台设备一行，含 [📷截图][⚡安装] 入口。

        状态判定（两个数据源都断才算真离线）：
        - is_aidelink_online = is_online || is_active（120s 内有 SSE 心跳）
        - is_adb_online = is_adb_connected（adb devices 能看到）
        - 真离线 = not is_aidelink_online AND not is_adb_online

        点设备名：在线时复制 ip:port，真离线无操作。
        点状态标签：恢复另一个连接（🟡AideLink在线→恢复ADB；🟡ADB在线→恢复AideLink）。

        [⚡安装]：AideLink 在线走 connect+install；仅 ADB 在线走直接 install；真离线置灰
        [📷截图]：仅 AideLink 在线时可点（需要 SSE 推送）；仅 ADB 在线时置灰
        """
        frame = frame or self.context_tools_frame
        if frame is getattr(self, "context_tools_frame", None):
            self._ensure_context_tools_visible()

        try:
            if not frame.winfo_exists():
                return
            for child in frame.winfo_children():
                child.destroy()
        except Exception:
            return

        # 占位标签，等异步加载后替换
        loading = self.tk.Label(frame, text="正在读取设备…", bg="#ffffff", fg="#657084",
                                font=("Microsoft YaHei", 8))
        loading.pack(side="left", padx=(2, 0))

        def render(result):
            try:
                if not frame.winfo_exists():
                    return
            except Exception:
                return
            for child in frame.winfo_children():
                child.destroy()
            devices = result.get("devices") or []
            if not devices:
                self.tk.Label(
                    frame, text="暂无已连接设备，请打开 AideLink App",
                    bg="#ffffff", fg="#b42318", font=("Microsoft YaHei", 8),
                ).pack(side="left", padx=(2, 0))
                return

            for device in devices:
                row = self.tk.Frame(frame, bg="#ffffff")
                row.pack(fill="x", pady=(0, 2))

                alias = device.get("alias")
                ip = device.get("online_ip") or device.get("ip")
                port = device.get("adb_port") or 5555
                # 两个独立的在线状态
                connection_state = android_device_connection_state(device)
                is_aidelink_online = connection_state in {"full_online", "aidelink_only"}
                is_adb_online = connection_state in {"full_online", "adb_only"}
                is_truly_offline = connection_state == "offline"

                # 设备名（在线时点击复制地址，真离线无操作）
                if alias:
                    name_text = f"{alias} ({ip})" if ip else alias
                else:
                    name_text = ip or "未知设备"
                name_color = "#239957" if not is_truly_offline else "#b42318"
                name_label = self.tk.Label(
                    row, text=f"📱 {name_text}",
                    bg="#ffffff", fg=name_color,
                    font=("Microsoft YaHei", 8, "bold"),
                    cursor="hand2" if not is_truly_offline else "arrow",
                )
                name_label.pack(side="left", padx=(2, 6))
                if not is_truly_offline:
                    name_label.bind(
                        "<Button-1>",
                        lambda _e, d=device: self._copy_device_address(d),
                    )

                # 状态标签（四态显示 + 点击恢复另一个连接）
                if is_aidelink_online and is_adb_online:
                    status_text = "🟢全在线"
                    status_color = "#239957"
                    status_cursor = "arrow"
                elif is_aidelink_online and not is_adb_online:
                    status_text = "🟡AideLink在线"
                    status_color = "#b8860b"
                    status_cursor = "hand2"
                elif is_adb_online and not is_aidelink_online:
                    status_text = "🟡ADB在线"
                    status_color = "#b8860b"
                    status_cursor = "hand2"
                else:
                    status_text = "⚪离线"
                    status_color = "#657084"
                    status_cursor = "arrow"
                status_label = self.tk.Label(
                    row, text=status_text, bg="#ffffff", fg=status_color,
                    font=("Microsoft YaHei", 7),
                    cursor=status_cursor,
                )
                status_label.pack(side="left", padx=(0, 6))
                # 点状态标签：恢复另一个连接
                if is_aidelink_online and not is_adb_online:
                    # AideLink 在线但 ADB 不在线 → 恢复 ADB（enable_wireless + adb connect）
                    status_label.bind(
                        "<Button-1>",
                        lambda _e, d=device: self._connect_device(d),
                    )
                elif is_adb_online and not is_aidelink_online:
                    # ADB 在线但 AideLink 不在线 → 恢复 AideLink（start-foreground-service）
                    status_label.bind(
                        "<Button-1>",
                        lambda _e, d=device: self._launch_app_service(d),
                    )

                # 未配 alias 设备额外显示 [🏷别名] 按钮
                if not alias and ip:
                    self._rounded_button(
                        row, "🏷别名",
                        lambda d=device: self._set_alias_for_device(d),
                        width=58, height=22,
                        fill="#ffffff", outline="#e1e6ed", fg="#526078",
                        font_size=7, icon_name="tag", icon_size=10, radius=8,
                    ).pack(side="left", padx=(0, 4))

                # [📷截图] 按钮：仅 AideLink 在线时可点（需要 SSE 推送命令到 App）
                # 仅 ADB 在线但 AideLink 不在线时置灰——无法推送命令
                screenshot_enabled = is_aidelink_online
                screenshot_cmd = (
                    (lambda d=device: self.android_screenshot_feedback(d))
                    if screenshot_enabled else
                    (lambda: self._set_status(
                        "AideLink 不在线，无法推送截图命令；点状态标签可拉起服务"
                        if is_adb_online else
                        "AideLink 不在线，无法推送截图命令；请先在手机上打开 AideLink App",
                        "#b42318", 2200,
                    ))
                )
                self._rounded_button(
                    row, "📷",
                    screenshot_cmd,
                    width=32, height=22,
                    fill="#ffffff" if screenshot_enabled else "#f0f3f8",
                    outline="#e1e6ed" if screenshot_enabled else "#e1e6ed",
                    fg="#526078" if screenshot_enabled else "#b4c0d0",
                    font_size=8, radius=8,
                ).pack(side="left", padx=(0, 4))

                # [⚡安装] 按钮：AideLink 在线走 connect+install；仅 ADB 在线走直接 install；真离线置灰
                install_enabled = not is_truly_offline
                install_cmd = (
                    (lambda d=device: self._install_apk_to_device(d, force_adb_only=is_adb_online and not is_aidelink_online))
                    if install_enabled else
                    (lambda: self._set_status("设备完全离线，请先打开手机无线调试或 AideLink App", "#b42318", 2000))
                )
                self._rounded_button(
                    row, "⚡安装",
                    install_cmd,
                    width=58, height=22,
                    fill="#239957" if install_enabled else "#f0f3f8",
                    outline="#239957" if install_enabled else "#e1e6ed",
                    fg="#ffffff" if install_enabled else "#b4c0d0",
                    font_size=7, bold=install_enabled, radius=8,
                ).pack(side="left", padx=(0, 4))

        def render_error(result):
            try:
                if not frame.winfo_exists():
                    return
            except Exception:
                return
            for child in frame.winfo_children():
                child.destroy()
            message = result.get("error") or result.get("message") or "设备状态读取失败"
            retry = self.tk.Label(
                frame,
                text=f"设备状态读取失败：{message}（点击重试）",
                bg="#ffffff",
                fg="#b42318",
                font=("Microsoft YaHei", 8),
                cursor="hand2",
                anchor="w",
            )
            retry.pack(fill="x", padx=(2, 0))
            retry.bind(
                "<Button-1>",
                lambda _event: self._render_android_devices(frame, None),
            )

        if isinstance(snapshot, dict):
            if snapshot.get("ok", True):
                render(snapshot)
            else:
                render_error(snapshot)
            return
        self._run_api(
            "/api/devices",
            on_success=render,
            on_error=render_error,
            busy_text="正在读取设备…",
        )

    def _copy_device_address(self, device):
        """在线设备点名字 → 复制 ip:port 到剪贴板"""
        ip = device.get("online_ip") or device.get("ip")
        if not ip:
            self._set_status("设备没有可复制的 IP", "#b42318", 1800)
            return
        port = device.get("adb_port") or 5555
        address = f"{ip}:{port}"
        self.root.clipboard_clear()
        self.root.clipboard_append(address)
        self.root.update_idletasks()
        alias = device.get("alias") or ip
        self._set_status(f"已复制 {alias} 地址 {address}", "#239957", 1800)

    def _connect_device(self, device):
        """离线设备点名字 → POST /api/adb/connect 触发 enable_wireless + adb connect"""
        ip = device.get("online_ip") or device.get("ip")
        if not ip:
            self._set_status("设备没有可连接的 IP", "#b42318", 1800)
            return
        port = device.get("adb_port") or 5555
        configured_alias = device.get("alias")
        alias = configured_alias or ip
        payload = (
            {"alias": configured_alias, "timeout": 60}
            if configured_alias
            else {"ip": ip, "port": port, "timeout": 60}
        )

        def on_success(result):
            method = result.get("method", "adb_connect")
            device_id = result.get("device") or f"{ip}:{port}"
            self._set_status(
                f"✅ 已连接 {alias}（{method}）：{device_id}",
                "#239957", 2400,
            )
            # 连接成功后刷新设备列表（更新 is_adb_connected 状态）
            self._render(self.current_model)

        self._run_api(
            "/api/adb/connect", method="POST", payload=payload,
            on_success=on_success, busy_text=f"正在连接 {alias}…",
            timeout=75,
        )

    def _install_apk_to_device(self, device, force_adb_only=False):
        """[⚡安装] 按钮：串行调 /api/adb/connect + /api/adb/project-install。

        参数 force_adb_only：
            False（默认，AideLink 在线场景）→ 走完整链路：/api/adb/connect（enable_wireless + adb connect）+ project-install
            True（仅 ADB 在线、AideLink 不在线场景）→ 跳过 connect，直接 project-install（adb 已连接）
        """
        ip = device.get("online_ip") or device.get("ip")
        if not ip:
            self._set_status("设备没有 IP，无法安装", "#b42318", 1800)
            return
        port = device.get("adb_port") or 5555
        configured_alias = device.get("alias")
        alias = configured_alias or ip
        project_path = (self.current_model.get("project_path") or "").strip()
        if not project_path:
            self._set_status("当前项目未识别，无法安装", "#b42318", 1800)
            return

        def worker():
            if force_adb_only:
                # 仅 ADB 在线：跳过 connect，直接 install（/api/adb/project-install 内部会幂等 adb connect）
                device_ip = ip
                device_port = port
            else:
                # AideLink 在线：走完整 ensure_device 链路（enable_wireless + adb connect）
                connect_payload = (
                    {"alias": configured_alias, "timeout": 60}
                    if configured_alias
                    else {"ip": ip, "port": port, "timeout": 60}
                )
                try:
                    connect_resp = api_request("/api/adb/connect", method="POST", payload=connect_payload, timeout=75)
                except Exception as exc:
                    self._post_ui(lambda msg=f"[ensure_device] {exc}": self._set_status(msg, "#b42318"))
                    return
                if not connect_resp.get("ok"):
                    err = connect_resp.get("error") or "ADB 连接失败"
                    self._post_ui(lambda msg=f"[ensure_device] {alias} {err}": self._set_status(msg, "#b42318", 3000))
                    return
                device_ip = connect_resp.get("ip") or ip
                device_port = int(connect_resp.get("port") or port)

            # 安装 APK
            install_payload = {
                "ip": device_ip, "port": device_port,
                "project_path": project_path,
            }
            try:
                install_resp = api_request(
                    "/api/adb/project-install", method="POST",
                    payload=install_payload, timeout=120,
                )
            except Exception as exc:
                self._post_ui(lambda msg=f"[install] {exc}": self._set_status(msg, "#b42318"))
                return
            if not install_resp.get("ok"):
                err = install_resp.get("error") or "APK 安装失败"
                self._post_ui(lambda msg=f"[install] {alias} {err}": self._set_status(msg, "#b42318", 3000))
                return

            application_id = install_resp.get("application_id", "")
            apk_name = (install_resp.get("apk_path") or "").split("\\")[-1].split("/")[-1]
            msg = f"✅ 已安装到 {alias}"
            if application_id:
                msg += f"：{application_id}"
            if apk_name:
                msg += f" ({apk_name})"

            def on_done():
                self._set_status(msg, "#239957", 3000)
                # 安装成功后刷新列表（更新 ADB 状态）
                self._render(self.current_model)

            self._post_ui(on_done)

        self._set_status(f"正在安装到 {alias}…")
        threading.Thread(target=worker, daemon=True, name="AideLinkApkInstall").start()

    def _launch_app_service(self, device):
        """[仅 ADB 在线场景] 点设备名 → 调 /api/adb/launch-app 拉起 ConnectionService。

        通过 adb shell am start-foreground-service 启动 ConnectionService，
        App 不会切到前台，仅通过 Notification 显示运行状态；SSE 心跳自动恢复。
        """
        ip = device.get("online_ip") or device.get("ip")
        if not ip:
            self._set_status("设备没有 IP，无法拉起服务", "#b42318", 1800)
            return
        port = device.get("adb_port") or 5555
        alias = device.get("alias") or ip
        payload = {"ip": ip, "port": port, "alias": alias}

        def on_success(result):
            self._set_status(
                f"✅ 已拉起 {alias} 的 AideLink 服务，等待 SSE 心跳恢复…",
                "#239957", 4000,
            )
            # SSE 心跳恢复需要 App 进程冷启动 + ConnectionService.onCreate + SSE 建连，
            # 实测约 5-8 秒。分阶段刷新：5 秒 + 10 秒，确保能抓到状态变化。
            self.root.after(5000, lambda: self._render(self.current_model))
            self.root.after(10000, lambda: self._render(self.current_model))

        self._run_api(
            "/api/adb/launch-app", method="POST", payload=payload,
            on_success=on_success, busy_text=f"正在拉起 {alias} 的 AideLink 服务…",
        )

    def _set_alias_for_device(self, device):
        """[🏷别名] 按钮：弹输入框 → POST /api/devices/alias"""
        from tkinter import simpledialog
        ip = device.get("online_ip") or device.get("ip")
        if not ip:
            return
        port = device.get("adb_port") or 5555
        alias = simpledialog.askstring(
            "设置设备别名", f"为 {ip} 设置一个别名（例如：手机 / 平板）：",
            parent=self.root,
        )
        if not alias:
            return
        alias = alias.strip()
        if not alias:
            return

        def on_success(_result):
            self._set_status(f"已设置别名 '{alias}'", "#239957", 1800)
            self._render(self.current_model)

        self._run_api(
            "/api/devices/alias", method="POST",
            payload={"ip": ip, "alias": alias, "port": port},
            on_success=on_success, busy_text=f"正在设置别名 '{alias}'…",
        )

    @staticmethod
    def _pick_android_device(result):
        devices = result.get("devices") or []
        return next(
            (
                item for item in devices
                if item.get("is_adb_connected") or item.get("is_online") or item.get("is_active")
            ),
            devices[0] if devices else None,
        )

    def _load_android_device(self, callback, busy_text):
        def loaded(result):
            device = self._pick_android_device(result)
            if not device:
                self._set_status("没有已登记的 Android 设备", "#b42318")
                return
            callback(device)

        self._run_api("/api/devices", on_success=loaded, busy_text=busy_text)

    def connect_android(self):
        def connect(device):
            payload = {
                "alias": device.get("alias"),
                "ip": device.get("online_ip") or device.get("ip"),
                "port": device.get("adb_port") or 5555,
                "auto_enable": True,
            }
            self._run_api(
                "/api/adb/ensure",
                method="POST",
                payload=payload,
                on_success=lambda result: self._set_status(
                    result.get("message") or "ADB 已连接", "#239957", 2200
                ),
                busy_text="正在连接 ADB…",
            )

        self._load_android_device(connect, "正在读取 Android 设备…")

    def copy_android_address(self):
        def copy_address(device):
            ip = device.get("online_ip") or device.get("ip")
            port = device.get("adb_port") or 5555
            if not ip:
                self._set_status("设备没有可复制的 IP", "#b42318")
                return
            address = f"{ip}:{port}"
            self.root.clipboard_clear()
            self.root.clipboard_append(address)
            self.root.update_idletasks()
            self._set_status(f"已复制 {address}", "#239957", 1800)

        self._load_android_device(copy_address, "正在读取设备地址…")

    def android_screenshot_feedback(self, device=None):
        """通知目标设备弹出 App 端的截图反馈界面。

        通过 POST /api/adb/screenshot-feedback publish 一条 app.command 事件到目标设备，
        App 收到后启动 UiLocatorService 的截图反馈流程（截图 + 标注 + 上传到 IDE）。
        电脑端不再拉截图、不再粘贴、不再发提示词——所有操作都在手机上完成。

        参数 device：从浮窗设备列表传入的目标设备；为 None 时回退到自动挑选第一台在线设备。
        """
        ip = None
        alias = None
        if device:
            ip = device.get("online_ip") or device.get("ip")
            alias = device.get("alias")

        if not ip:
            # 没传 device 或 device 无 IP，回退到自动挑选
            def pick_and_request():
                result = api_request("/api/devices")
                picked = self._pick_android_device(result)
                if not picked:
                    self._post_ui(lambda: self._set_status("没有已登记的 Android 设备", "#b42318", 1800))
                    return
                ip_val = picked.get("online_ip") or picked.get("ip")
                if not ip_val:
                    self._post_ui(lambda: self._set_status("设备没有可用的 IP", "#b42318", 1800))
                    return
                self._do_request_screenshot_feedback(ip_val, picked.get("alias"))

            threading.Thread(target=pick_and_request, daemon=True, name="AideLinkPickDevice").start()
            return

        self._do_request_screenshot_feedback(ip, alias)

    def _do_request_screenshot_feedback(self, ip, alias=None):
        """实际调用 /api/adb/screenshot-feedback 端点。"""
        payload = {"ip": ip}
        if alias:
            payload["alias"] = alias
        if self.selected_ide_key:
            payload["target_ide"] = self.selected_ide_key
        label = alias or ip

        def on_success(result):
            self._set_status(
                f"已通知 {label} 弹出截图反馈界面，请在手机上完成标注",
                "#239957", 3000,
            )

        self._run_api(
            "/api/adb/screenshot-feedback",
            method="POST",
            payload=payload,
            on_success=on_success,
            busy_text=f"正在通知 {label} 弹出截图反馈界面…",
        )

    def refresh_web_page(self):
        self._run_api(
            "/api/floating-window/web-refresh",
            method="POST",
            payload={},
            busy_text="正在刷新浏览器页面…",
        )

    def open_web_component_locator(self):
        # 复用 web 端已完善的 Ctrl+点击组件定位模式（debug-mode.js）
        webbrowser.open(f"{BRIDGE_URL.rstrip('/')}/?debug=1")
        self._set_status("已打开 Web 组件定位模式", "#239957", 1800)

    def open_prompt_component_locator(self):
        surface = self._active_tool_surface(
            getattr(self, "current_model", {}).get("capabilities") or []
        )
        if not surface:
            self._set_status("请先在标题栏选择 Android、Web 或 Windows", "#b42318", 2200)
            return
        active_tab = getattr(self, "active_tab", "")
        current_page = active_tab if active_tab in {"create", "manage", "web", "tools"} else ""
        page_query = f"&current_page={current_page}" if current_page else ""
        self._run_api(
            f"/api/project-map/interfaces?surface={surface}{page_query}",
            on_success=lambda result, selected_surface=surface: self._show_component_map_picker(
                selected_surface, result
            ),
            busy_text="正在读取项目界面地图…",
        )

    def _fallback_component_locator(self, surface):
        if surface == "web":
            self.open_web_component_locator()
        elif surface == "windows":
            self.windows_component_locator()
        elif surface == "android":
            self.android_screenshot_feedback()

    def _show_component_map_picker(self, surface, result):
        interfaces = result.get("interfaces") or []
        pages = interfaces[0].get("pages") if interfaces else []
        pages = sorted(
            pages or [],
            key=lambda page: not bool(page.get("is_current")),
        )
        dialog = self.tk.Toplevel(self.root)
        dialog.title("从项目界面地图选择组件")
        dialog.geometry("760x460")
        dialog.minsize(680, 380)
        dialog.configure(bg="#ffffff")
        dialog.transient(self.root)

        header = self.tk.Frame(dialog, bg="#f6f8fc")
        header.pack(fill="x")
        self.tk.Label(
            header,
            text="从项目界面地图选择",
            bg="#f6f8fc",
            fg="#182230",
            font=("Microsoft YaHei UI", 11, "bold"),
        ).pack(anchor="w", padx=14, pady=(12, 2))
        self.tk.Label(
            header,
            text=(
                "已优先展示当前打开界面的实际可见内容；静态项目地图作为补充。"
                if any(page.get("is_current") for page in pages)
                else "未识别到当前窗口，以下为项目地图内容；需要时可使用截图定位。"
            ),
            bg="#f6f8fc",
            fg="#667085",
            font=("Microsoft YaHei UI", 8),
        ).pack(anchor="w", padx=14, pady=(0, 10))

        catalog = interfaces[0] if interfaces else {}
        component_types = list(catalog.get("component_types") or [])
        mode = {"value": "interface"}
        mode_row = self.tk.Frame(dialog, bg="#ffffff")
        mode_row.pack(fill="x", padx=14, pady=(10, 0))

        search_var = self.tk.StringVar()
        search = self.tk.Entry(
            dialog, textvariable=search_var, relief="solid", bd=1,
            font=("Microsoft YaHei UI", 9),
        )
        search.pack(fill="x", padx=14, pady=(8, 8), ipady=5)

        content = self.tk.Frame(dialog, bg="#ffffff")
        content.pack(fill="both", expand=True, padx=14)
        primary_column = self.tk.Frame(content, bg="#ffffff")
        primary_column.pack(side="left", fill="y", padx=(0, 8))
        primary_title = self.tk.Label(
            primary_column, text="1  选择界面", bg="#ffffff", fg="#344054",
            font=("Microsoft YaHei UI", 8, "bold"),
        )
        primary_title.pack(anchor="w", pady=(0, 4))
        primary_list = self.tk.Listbox(
            primary_column, width=19, exportselection=False, relief="solid", bd=1,
            font=("Microsoft YaHei UI", 9),
        )
        primary_list.pack(fill="y", expand=True)
        secondary_column = self.tk.Frame(content, bg="#ffffff")
        secondary_column.pack(side="left", fill="y", padx=(0, 8))
        secondary_title = self.tk.Label(
            secondary_column, text="2  选择区域", bg="#ffffff", fg="#344054",
            font=("Microsoft YaHei UI", 8, "bold"),
        )
        secondary_title.pack(anchor="w", pady=(0, 4))
        secondary_list = self.tk.Listbox(
            secondary_column, width=19, exportselection=False, relief="solid", bd=1,
            font=("Microsoft YaHei UI", 9),
        )
        secondary_list.pack(fill="y", expand=True)
        component_column = self.tk.Frame(content, bg="#ffffff")
        component_column.pack(side="left", fill="both", expand=True)
        self.tk.Label(
            component_column, text="3  选择组件（可选）", bg="#ffffff", fg="#344054",
            font=("Microsoft YaHei UI", 8, "bold"),
        ).pack(anchor="w", pady=(0, 4))
        component_list = self.tk.Listbox(
            component_column, exportselection=False, relief="solid", bd=1,
            font=("Microsoft YaHei UI", 9),
        )
        component_list.pack(fill="both", expand=True)

        visible_components = []
        visible_secondary = []

        def clean_name(value):
            return re.sub(r"^\[[^\]]+\]\s*", "", str(value or "")).strip()

        def selected_page():
            selection = primary_list.curselection()
            return pages[selection[0]] if selection and selection[0] < len(pages) else None

        def render_components(_event=None):
            nonlocal visible_components, visible_secondary
            query = search_var.get().strip().lower()
            primary_selection = primary_list.curselection()
            secondary_selection = secondary_list.curselection()
            candidates = []
            if mode["value"] == "interface":
                page = selected_page()
                page_components = list((page or {}).get("components") or [])
                areas = []
                for item in page_components:
                    area = str(item.get("area") or "").strip()
                    if area and area not in areas:
                        areas.append(area)
                visible_secondary = [""] + areas
                secondary_list.delete(0, "end")
                secondary_list.insert("end", "全部组件")
                for area in areas:
                    secondary_list.insert("end", area)
                selected_area = ""
                if secondary_selection and secondary_selection[0] < len(visible_secondary):
                    selected_area = visible_secondary[secondary_selection[0]]
                    secondary_list.selection_set(secondary_selection[0])
                else:
                    secondary_list.selection_set(0)
                candidates = [
                    item for item in page_components
                    if not selected_area
                    or str(item.get("area") or "") == selected_area
                    or str(item.get("area") or "").startswith(selected_area + " / ")
                ]
            else:
                type_group = (
                    component_types[primary_selection[0]]
                    if primary_selection and primary_selection[0] < len(component_types)
                    else None
                )
                type_items = list((type_group or {}).get("items") or [])
                page_names = []
                for item in type_items:
                    page_name = str(item.get("page") or "")
                    if page_name and page_name not in page_names:
                        page_names.append(page_name)
                visible_secondary = page_names
                secondary_list.delete(0, "end")
                for page_name in page_names:
                    secondary_list.insert("end", page_name)
                selected_page_name = ""
                if secondary_selection and secondary_selection[0] < len(page_names):
                    selected_page_name = page_names[secondary_selection[0]]
                    secondary_list.selection_set(secondary_selection[0])
                elif page_names:
                    selected_page_name = page_names[0]
                    secondary_list.selection_set(0)
                candidates = [
                    item for item in type_items
                    if not selected_page_name or item.get("page") == selected_page_name
                ]
            if query:
                candidates = [
                    item for item in candidates
                    if query in " ".join([
                        str(item.get("name") or ""),
                        str(item.get("area") or ""),
                        str(item.get("file") or ""),
                    ]).lower()
                ]
            visible_components = candidates
            component_list.delete(0, "end")
            for item in candidates:
                area = str(item.get("area") or "").split(" / ")[-1]
                label = clean_name(item.get("name"))
                component_list.insert("end", f"{label}  ·  {area}" if area else label)

        def render_primary():
            primary_list.delete(0, "end")
            secondary_list.delete(0, "end")
            component_list.delete(0, "end")
            if mode["value"] == "interface":
                primary_title.config(text="1  选择界面")
                secondary_title.config(text="2  选择区域")
                for page in pages:
                    page_name = page.get("name") or "未命名界面"
                    primary_list.insert(
                        "end",
                        f"● 当前  {page_name}" if page.get("is_current") else page_name,
                    )
            else:
                primary_title.config(text="1  选择组件类型")
                secondary_title.config(text="2  所属界面")
                for group in component_types:
                    primary_list.insert(
                        "end", f"{group.get('type') or '其他'} ({group.get('count', 0)})"
                    )
            if primary_list.size():
                primary_list.selection_set(0)
            render_components()

        def switch_mode(value):
            mode["value"] = value
            interface_mode_btn.config(
                bg="#0867f2" if value == "interface" else "#f2f4f7",
                fg="#ffffff" if value == "interface" else "#344054",
            )
            type_mode_btn.config(
                bg="#0867f2" if value == "type" else "#f2f4f7",
                fg="#ffffff" if value == "type" else "#344054",
            )
            render_primary()

        interface_mode_btn = self.tk.Button(
            mode_row, text="按界面", command=lambda: switch_mode("interface"),
            relief="flat", bg="#0867f2", fg="#ffffff", padx=12, pady=4,
        )
        interface_mode_btn.pack(side="left")
        type_mode_btn = self.tk.Button(
            mode_row, text="按组件类型", command=lambda: switch_mode("type"),
            relief="flat", bg="#f2f4f7", fg="#344054", padx=12, pady=4,
        )
        type_mode_btn.pack(side="left", padx=(6, 0))

        def save_target(target, status):
            self.prompt_component_name = str(target.get("name") or "")
            self.prompt_component_location = str(target.get("location") or target.get("page") or "")
            self.prompt_component_ref = {
                key: value for key, value in target.items()
                if key not in {"name", "location"}
            }
            self._add_component_target(target)
            dialog.destroy()
            self.active_tab = "create"
            self._render(self.current_model)
            self.insert_component_target(target)
            self._set_status(status, "#239957", 1800)

        def apply_location_selection(_event=None):
            page = selected_page() if mode["value"] == "interface" else None
            secondary_selection = secondary_list.curselection()
            if mode["value"] == "type":
                page_name = (
                    visible_secondary[secondary_selection[0]]
                    if secondary_selection and secondary_selection[0] < len(visible_secondary)
                    else ""
                )
                page = next(
                    (item for item in pages if item.get("name") == page_name), None
                )
            if not page:
                self._set_status("请先选择界面", "#b42318", 1600)
                return
            page_name = re.sub(r"^[^\w\u4e00-\u9fff]+", "", str(page.get("name") or "")).strip()
            area = ""
            if mode["value"] == "interface" and secondary_selection:
                index = secondary_selection[0]
                area = visible_secondary[index] if index < len(visible_secondary) else ""
            save_target({
                "id": f"location:{surface}:{page.get('id') or page_name}:{area}",
                "surface": surface,
                "page": page_name,
                "area": area,
                "name": "",
                "location": " / ".join(part for part in (page_name, area) if part),
                "file": page.get("file", ""),
                "source": page.get("source", ""),
                "target_kind": "area" if area else "interface",
            }, "已选择界面区域" if area else "已选择整个界面")

        def apply_selection(_event=None):
            selection = component_list.curselection()
            if not selection or selection[0] >= len(visible_components):
                self._set_status("请选择组件，或直接选择界面/区域", "#b42318", 1600)
                return
            item = visible_components[selection[0]]
            page = selected_page() if mode["value"] == "interface" else None
            raw_page_name = str((page or {}).get("name") or item.get("page") or "")
            page_name = re.sub(r"^[^\w\u4e00-\u9fff]+", "", raw_page_name).strip()
            area = str(item.get("area") or "").strip()
            location_parts = [part for part in (page_name, area) if part]
            target = {
                "id": item.get("id", ""),
                "surface": surface,
                "page": page_name,
                "area": area,
                "file": item.get("file", ""),
                "line_start": item.get("line_start", 0),
                "line_end": item.get("line_end", 0),
                "source": item.get("source", ""),
                "confidence": item.get("confidence", 0),
                "name": clean_name(item.get("name")),
                "location": " / ".join(location_parts),
            }
            save_target(target, "已从项目地图选择组件")

        render_primary()
        primary_list.bind("<<ListboxSelect>>", render_components)
        secondary_list.bind("<<ListboxSelect>>", render_components)
        component_list.bind("<Double-Button-1>", apply_selection)
        search_var.trace_add("write", lambda *_args: render_components())

        footer = self.tk.Frame(dialog, bg="#ffffff")
        footer.pack(fill="x", padx=14, pady=12)
        self.tk.Button(
            footer,
            text="地图中没有，使用截图定位",
            command=lambda: (dialog.destroy(), self._fallback_component_locator(surface)),
            relief="flat", bg="#f2f4f7", fg="#344054", padx=10, pady=6,
        ).pack(side="left")
        self.tk.Button(
            footer, text="取消", command=dialog.destroy, relief="flat",
            bg="#ffffff", fg="#475467", padx=10, pady=6,
        ).pack(side="right", padx=(8, 0))
        self.tk.Button(
            footer, text="选择界面/区域", command=apply_location_selection, relief="flat",
            bg="#eaf2ff", fg="#0867f2", padx=12, pady=6,
        ).pack(side="right", padx=(8, 0))
        self.tk.Button(
            footer, text="选择组件", command=apply_selection, relief="flat",
            bg="#0867f2", fg="#ffffff", padx=12, pady=6,
        ).pack(side="right")

    def windows_screenshot_feedback(self):
        """自由框选屏幕任意区域 → 标注 → 上传到剪贴板 → 粘贴到 IDE → 发送提示词"""
        if not self._ensure_ide_for_feedback("windows"):
            return
        self._start_region_capture(mode="feedback")

    def windows_component_locator(self):
        """框选 Windows 组件，用截图模型识别组件名称和界面位置并回填创建页。"""
        self.active_tab = "create"
        self.region_capture_mode = "component"
        self._start_region_capture(mode="component")

    def _start_region_capture(self, mode="feedback"):
        self.region_capture_mode = mode if mode in {"feedback", "component"} else "feedback"
        self._set_status(
            "请框选要识别的 Windows 组件…"
            if self.region_capture_mode == "component"
            else "正在截取屏幕…"
        )
        # 先隐藏浮窗，避免它自身出现在截图中
        self.root.withdraw()
        self.root.update_idletasks()
        self.root.after(200, self._grab_and_snip)

    def _grab_and_snip(self):
        """透明框选：直接在真实屏幕上拖拽选区（不预先显示截图），
        框选落在哪块显示器就截哪块——由服务器按该显示器全屏截图后裁出选区。
        显示器枚举与截图均走 AideLink 桥接服务的 /screenshot/monitors、/screenshot/full
        接口（服务器进程已正确处理多显示器 + DPI），本进程只负责 UI。
        """
        try:
            monitors, err = _fetch_monitors()
            if err:
                self.root.deiconify()
                self._set_status(err, "#b42318")
                return
            self.root.withdraw()
            self._open_snip_overlay(monitors)
        except Exception as exc:
            import traceback
            traceback.print_exc()
            try:
                self.root.deiconify()
            except Exception:
                pass
            self._set_status(f"截图启动失败：{exc}", "#b42318", 5000)
    def _open_snip_overlay(self, monitors):
        """半透明蒙层框选：用 -alpha 0.35 的暗色蒙层覆盖整块虚拟屏（所有显示器）。

        关键：不用 -transparentcolor（它会让透明区域点击穿透到下层窗口，整屏透明时
        点哪里都收不到事件 → 表现为"点击没反应"）。-alpha 只影响渲染、不穿透点击，
        所以整屏都能拖拽，且蒙层可见，用户能明确感知已进入框选。
        """
        user32 = ctypes.windll.user32
        vx = user32.GetSystemMetrics(76)  # SM_XVIRTUALSCREEN
        vy = user32.GetSystemMetrics(77)  # SM_YVIRTUALSCREEN
        vw = max(1, user32.GetSystemMetrics(78))  # SM_CXVIRTUALSCREEN
        vh = max(1, user32.GetSystemMetrics(79))  # SM_CYVIRTUALSCREEN

        # 各显示器在「虚拟屏逻辑坐标」下的矩形（设备像素 / scale_factor）
        mon_rects = []  # (name, sf, v_left, v_top, v_w, v_h, rect)
        for m in monitors:
            l, t, r, b = m["rect"]
            sf = m.get("scale_factor") or 1.0
            if sf <= 0:
                sf = 1.0
            vl, vt = l / sf, t / sf
            vw_m, vh_m = (r - l) / sf, (b - t) / sf
            mon_rects.append((m["name"], sf, vl, vt, vw_m, vh_m, m["rect"]))

        DIM = "#0a0e14"
        ov = self.tk.Toplevel(self.root)
        ov.overrideredirect(True)
        ov.attributes("-topmost", True)
        ov.attributes("-alpha", 0.35)  # 半透明蒙层：可见 + 不穿透点击
        ov.configure(bg=DIM)

        cv = self.tk.Canvas(ov, width=vw, height=vh, bg=DIM,
                            highlightthickness=0, cursor="cross")
        cv.pack()
        ov.update_idletasks()  # 确保 winfo_id() 有效、窗口已 realize

        # 用 SetWindowPos 把浮层精确摆到整块虚拟屏（支持负坐标，绕过 Tk geometry 限制）
        try:
            _set_window_rect(ov.winfo_id(), vx, vy, vw, vh)
        except Exception:
            ov.geometry(f"{vw}x{vh}+{max(0, vx)}+{max(0, vy)}")
        ov.lift()

        # 画出各显示器轮廓，提示用户边界
        for name, sf, vl, vt, vw_m, vh_m, _ in mon_rects:
            rx, ry = int(vl - vx), int(vt - vy)
            rw_, rh_ = int(vw_m), int(vh_m)
            cv.create_rectangle(rx, ry, rx + rw_ - 1, ry + rh_ - 1,
                                outline="#2da9ff", width=1, dash=(4, 3))

        instruction = (
            "拖拽框选目标组件 · 松手后自动识别 · Esc 取消"
            if getattr(self, "region_capture_mode", "feedback") == "component"
            else "拖拽选择区域 · 松手即截取 · Esc 取消"
        )
        cv.create_text(12, 12, text=instruction,
                       fill="#2da9ff", font=("Microsoft YaHei UI", 11), anchor="nw")

        sel = {"x0": None, "y0": None, "x1": None, "y1": None}

        def clamp(v, lo, hi):
            return max(lo, min(hi, v))

        def draw_selection():
            cv.delete("sel")
            if sel["x0"] is None or sel["x1"] is None:
                return
            x0 = clamp(min(sel["x0"], sel["x1"]), 0, vw)
            y0 = clamp(min(sel["y0"], sel["y1"]), 0, vh)
            x1 = clamp(max(sel["x0"], sel["x1"]), 0, vw)
            y1 = clamp(max(sel["y0"], sel["y1"]), 0, vh)
            if x1 - x0 < 2 or y1 - y0 < 2:
                return
            cv.create_rectangle(x0, y0, x1, y1, outline="#2da9ff", width=2, tags="sel")
            label_y = y1 + 16 if y1 + 16 < vh else y0 - 26
            cv.create_text(x0 + 4, label_y, text=f"{x1 - x0} x {y1 - y0}",
                           fill="#2da9ff", font=("Microsoft YaHei UI", 10), anchor="nw", tags="sel")

        def on_press(e):
            sel["x0"] = clamp(e.x, 0, vw)
            sel["y0"] = clamp(e.y, 0, vh)
            sel["x1"] = sel["x0"]
            sel["y1"] = sel["y0"]
            cv.delete("sel")

        def on_drag(e):
            sel["x1"] = clamp(e.x, 0, vw)
            sel["y1"] = clamp(e.y, 0, vh)
            draw_selection()

        def capture():
            if sel["x0"] is None or sel["x1"] is None:
                return
            x0 = clamp(min(sel["x0"], sel["x1"]), 0, vw)
            y0 = clamp(min(sel["y0"], sel["y1"]), 0, vh)
            x1 = clamp(max(sel["x0"], sel["x1"]), 0, vw)
            y1 = clamp(max(sel["y0"], sel["y1"]), 0, vh)
            if x1 - x0 < 5 or y1 - y0 < 5:
                return
            ov.destroy()
            # 选区中心落在哪块显示器，就截哪块
            cx, cy = (x0 + x1) / 2 + vx, (y0 + y1) / 2 + vy
            target = None
            for name, sf, vl, vt, vw_m, vh_m, rect in mon_rects:
                if vl <= cx <= vl + vw_m and vt <= cy <= vt + vh_m:
                    target = (name, sf, vl, vt, vw_m, vh_m, rect)
                    break
            if target is None:
                best, bd = None, 1e18
                for name, sf, vl, vt, vw_m, vh_m, rect in mon_rects:
                    dx = cx - (vl + vw_m / 2)
                    dy = cy - (vt + vh_m / 2)
                    d = dx * dx + dy * dy
                    if d < bd:
                        bd, best = d, (name, sf, vl, vt, vw_m, vh_m, rect)
                target = best
            self._capture_region(target, (x0, y0, x1, y1), (vx, vy))

        def cancel():
            ov.destroy()
            self.root.deiconify()
            self.refresh()

        cv.bind("<ButtonPress-1>", on_press)
        cv.bind("<B1-Motion>", on_drag)
        cv.bind("<ButtonRelease-1>", lambda _e: capture())
        cv.bind("<Escape>", lambda _e: cancel())
        ov.bind("<Escape>", lambda _e: cancel())

        ov.focus_set()
    def _capture_region(self, mon, box, vorigin):
        """确认框选后：调用服务器截取该显示器全屏，按框选的（虚拟屏逻辑）坐标裁出选区，进入标注。

        框选坐标来自覆盖整块虚拟屏的透明浮层（本进程非 DPI 感知，坐标为逻辑像素），
        用「返回图实际尺寸 / 该显示器逻辑宽高」换算回图像像素，天然兼容 DPI 缩放与
        服务器端的 _scale_for_phone 下采样。
        """
        self._set_status("正在截取所选区域…")
        name, sf, vl, vt, vw_m, vh_m, rect = mon
        x0, y0, x1, y1 = box
        vx, vy = vorigin
        # 框选相对该显示器逻辑左上角的偏移，并夹紧到显示器范围内
        rx0 = max(0, min(vw_m, x0 - (vl - vx)))
        ry0 = max(0, min(vh_m, y0 - (vt - vy)))
        rx1 = max(0, min(vw_m, x1 - (vl - vx)))
        ry1 = max(0, min(vh_m, y1 - (vt - vy)))
        url = f"{BRIDGE_URL.rstrip('/')}/screenshot/full?monitor={quote(name)}"
        try:
            raw = http_get_bytes(url, timeout=20)
        except Exception as exc:
            self.root.deiconify()
            self._set_status(f"截图失败：{exc}", "#b42318")
            return
        if not raw:
            self.root.deiconify()
            self._set_status("截图失败：未获取到屏幕图像", "#b42318")
            return
        try:
            screen = Image.open(io.BytesIO(raw)).convert("RGB")
        except Exception as exc:
            self.root.deiconify()
            self._set_status(f"截图解码失败：{exc}", "#b42318")
            return
        iw, ih = screen.size
        # 逻辑宽高 -> 图像像素 的比例（含 DPI 与 _scale_for_phone 下采样）
        sx = iw / vw_m if vw_m else 1.0
        sy = ih / vh_m if vh_m else 1.0
        bx0 = max(0, min(iw, int(round(rx0 * sx))))
        by0 = max(0, min(ih, int(round(ry0 * sy))))
        bx1 = max(0, min(iw, int(round(rx1 * sx))))
        by1 = max(0, min(ih, int(round(ry1 * sy))))
        if bx1 - bx0 < 2 or by1 - by0 < 2:
            self.root.deiconify()
            self._set_status("选区过小，已取消", "#b42318", 2000)
            return
        if getattr(self, "region_capture_mode", "feedback") == "component":
            component_image = self._prepare_windows_component_image(
                screen, (bx0, by0, bx1, by1)
            )
            self.root.deiconify()
            self._recognize_windows_component(
                component_image,
                selection_hint={
                    "selected_box": [bx0, by0, bx1, by1],
                    "screen_size": [iw, ih],
                },
            )
            return
        cropped = screen.crop((bx0, by0, bx1, by1)).convert("RGB")
        self._open_annotate_editor(cropped, (0, 0, cropped.width, cropped.height))

    @staticmethod
    def _prepare_windows_component_image(screen, box):
        """保留组件周边上下文，并用红框明确用户实际选择的目标。"""
        bx0, by0, bx1, by1 = box
        selected_width = max(1, bx1 - bx0)
        selected_height = max(1, by1 - by0)
        pad_x = max(80, int(selected_width * 0.55))
        pad_y = max(60, int(selected_height * 0.8))
        cx0 = max(0, bx0 - pad_x)
        cy0 = max(0, by0 - pad_y)
        cx1 = min(screen.width, bx1 + pad_x)
        cy1 = min(screen.height, by1 + pad_y)
        context = screen.crop((cx0, cy0, cx1, cy1)).convert("RGB")
        draw = ImageDraw.Draw(context)
        outline_width = max(3, min(8, round(min(context.size) / 120)))
        draw.rectangle(
            (bx0 - cx0, by0 - cy0, bx1 - cx0, by1 - cy0),
            outline="#ff2d2d",
            width=outline_width,
        )
        return context

    @staticmethod
    def _selection_location_hint(selection_hint):
        selected = (selection_hint or {}).get("selected_box") or []
        screen_size = (selection_hint or {}).get("screen_size") or []
        if len(selected) != 4 or len(screen_size) != 2:
            return "Windows 界面中的已框选位置"
        width, height = screen_size
        if not width or not height:
            return "Windows 界面中的已框选位置"
        center_x = (selected[0] + selected[2]) / 2 / width
        center_y = (selected[1] + selected[3]) / 2 / height
        horizontal = "左侧" if center_x < 0.34 else "右侧" if center_x > 0.66 else "中部"
        vertical = "顶部" if center_y < 0.34 else "底部" if center_y > 0.66 else "中部"
        return f"Windows 界面{vertical}{horizontal}"

    def _component_prompt_payload(self, image_ref, selection_hint=None):
        category = getattr(self, "prompt_task_type", "unspecified")
        compose_type = PROMPT_CATEGORY_TO_COMPOSE_TYPE.get(category, "auto")
        return {
            "user_text": "【用户未描述具体需求】",
            "task_type": compose_type,
            "category": category,
            "image": image_ref,
            "component": {
                "platform": "Windows",
                "name": "红框内目标组件",
                "location": self._selection_location_hint(selection_hint),
                "technical": selection_hint or {},
            },
        }

    def _recognize_windows_component(self, component_image, selection_hint=None):
        output = io.BytesIO()
        component_image.save(output, "PNG")
        png_bytes = output.getvalue()
        self._set_status("正在识别框选组件和界面位置…")

        def worker():
            try:
                uploaded = http_post_multipart(
                    f"{BRIDGE_URL.rstrip('/')}/upload",
                    fields={"to_clipboard": "false"},
                    files={
                        "file": (
                            f"component_locator_{int(time.time())}.png",
                            png_bytes,
                            "image/png",
                        )
                    },
                )
                if not uploaded.get("ok"):
                    raise RuntimeError(uploaded.get("raw") or "组件截图上传失败")
                image_ref = uploaded.get("url") or uploaded.get("path")
                result = api_request(
                    "/api/prompt/compose",
                    method="POST",
                    payload=self._component_prompt_payload(image_ref, selection_hint),
                    timeout=60,
                )
                if not result.get("ok"):
                    raise RuntimeError(result.get("message") or "组件识别失败")
            except Exception as exc:
                self._post_ui(
                    lambda message=str(exc): self._set_status(
                        f"组件识别失败：{message}", "#b42318", 4000
                    )
                )
                return
            self._post_ui(
                lambda data=result, hint=selection_hint, ref=image_ref: self._apply_windows_component_result(
                    data, hint, ref
                )
            )

        threading.Thread(
            target=worker,
            daemon=True,
            name="AideLinkWindowsComponentLocator",
        ).start()

    def _apply_windows_component_result(self, result, selection_hint=None, image_ref=None):
        image_used = bool(result.get("image_used"))
        recognized_name = str(result.get("component_name") or "").strip()
        recognized_location = str(result.get("component_location") or "").strip()
        generic_names = {"所选组件", "红框内目标组件"}
        if image_used and recognized_name not in generic_names:
            self.prompt_component_name = recognized_name
        elif not getattr(self, "prompt_component_name", ""):
            self.prompt_component_name = "已框选组件"
        if image_used and recognized_location:
            self.prompt_component_location = recognized_location
        else:
            self.prompt_component_location = self._selection_location_hint(selection_hint)
        if image_used and self.prompt_component_name:
            learned_component = {
                "name": self.prompt_component_name,
                "page": self.prompt_component_location or "截图识别组件",
                "area": self.prompt_component_location,
                "description": "由 Aide 结合截图识别并沉淀",
                "source": "screenshot",
                "confidence": 0.68,
                "bounds": selection_hint,
                "image_ref": image_ref or "",
            }
            self.prompt_component_ref = {
                "surface": "windows",
                "page": learned_component["page"],
                "area": learned_component["area"],
                "source": "screenshot",
                "confidence": learned_component["confidence"],
            }
            self._add_component_target({
                **self.prompt_component_ref,
                "name": self.prompt_component_name,
                "location": self.prompt_component_location,
            })
            threading.Thread(
                target=lambda: api_request(
                    "/api/project-map/learn-component",
                    method="POST",
                    payload={"surface": "windows", "component": learned_component},
                    timeout=30,
                ),
                daemon=True,
                name="AideLinkLearnWindowsComponent",
            ).start()
        self._schedule_input_draft_save()
        self._render(self.current_model)
        if image_used:
            self._set_status("已识别组件并回填名称与界面位置", "#239957", 2600)
        else:
            self._set_status(
                "截图模型暂不可用，已回填框选位置，请补充组件名称",
                "#b06b00",
                3200,
            )

    def _open_annotate_editor(self, source_img, bbox):
        """标注编辑器：在框选区域内绘制矩形/箭头/画笔/文字，完成后烧录并发送。"""
        cropped = source_img.crop(bbox).convert("RGB")
        cw, ch = cropped.size
        max_w, max_h = 1000, 660
        scale = min(max_w / cw, max_h / ch, 1.0)
        disp_w, disp_h = max(1, int(cw * scale)), max(1, int(ch * scale))

        editor = self.tk.Toplevel(self.root)
        editor.title("标注截图反馈")
        editor.attributes("-topmost", True)
        editor.resizable(False, False)
        editor.geometry(f"{disp_w + 28}x{disp_h + 116}")

        state = {"tool": "rect", "color": "#ff3b30"}
        ops = []
        temp_op = [None]
        width_var = self.tk.StringVar(value="4")

        toolbar = self.tk.Frame(editor, bg="#f4f6fa")
        toolbar.pack(side="top", fill="x", padx=6, pady=6)

        note_var = self.tk.StringVar(value="可选备注，会附在发送内容里")
        note_entry = self.tk.Entry(
            toolbar, textvariable=note_var, relief="solid", bd=1,
            font=("Microsoft YaHei UI", 9), fg="#9aa3b2",
        )
        note_entry.pack(side="left", fill="x", expand=True, padx=(0, 6), ipady=3)

        def on_note_focus(_e):
            if note_var.get() == "可选备注，会附在发送内容里":
                note_entry.delete(0, "end")
                note_var.set("")
                note_entry.config(fg="#1f2430")

        note_entry.bind("<FocusIn>", on_note_focus)

        canvas = self.tk.Canvas(
            editor, width=disp_w, height=disp_h, bg="#ffffff",
            highlightthickness=1, highlightbackground="#d7dce5",
        )
        canvas.pack(padx=8, pady=(0, 8))

        self._anno_base_img = ImageTk.PhotoImage(cropped.resize((disp_w, disp_h)))
        canvas.create_image(0, 0, image=self._anno_base_img, anchor="nw", tags="base")

        tool_buttons = {}

        def set_tool(name):
            state["tool"] = name
            for n, btn in tool_buttons.items():
                active = n == name
                btn.config(
                    relief="sunken" if active else "flat",
                    bg="#0867f2" if active else "#ffffff",
                    fg="#ffffff" if active else "#526078",
                )

        def cur_width():
            try:
                return max(1, int(width_var.get()))
            except Exception:
                return 4

        def _draw_op(op):
            t = op["type"]
            w = max(1, int(op["width"] * scale))
            if t == "rect":
                canvas.create_rectangle(
                    op["x0"] * scale, op["y0"] * scale, op["x1"] * scale, op["y1"] * scale,
                    outline=op["color"], width=w, tags="op",
                )
            elif t == "arrow":
                x0, y0, x1, y1 = op["x0"] * scale, op["y0"] * scale, op["x1"] * scale, op["y1"] * scale
                canvas.create_line(
                    x0, y0, x1, y1, fill=op["color"], width=w, arrow="last",
                    arrowshape=(max(8, int(w * 3)), max(8, int(w * 3)), max(4, int(w * 2))),
                    tags="op",
                )
            elif t == "pen":
                pts = [(px * scale, py * scale) for (px, py) in op["points"]]
                canvas.create_line(
                    pts, fill=op["color"], width=w, capstyle="round",
                    joinstyle="round", smooth=True, tags="op",
                )
            elif t == "text":
                canvas.create_text(
                    op["x"] * scale, op["y"] * scale, text=op["text"], fill=op["color"],
                    font=("Microsoft YaHei UI", max(12, int(op["width"] * scale * 3))),
                    anchor="nw", tags="op",
                )

        def redraw():
            canvas.delete("op")
            for op in ops:
                _draw_op(op)
            if temp_op[0] is not None:
                _draw_op(temp_op[0])

        drawing = {"active": False, "start": None, "pts": []}

        def to_img(x, y):
            return (x / scale, y / scale)

        def on_press(e):
            ix, iy = to_img(e.x, e.y)
            tool = state["tool"]
            if tool in ("rect", "arrow"):
                drawing["active"] = True
                drawing["start"] = (ix, iy)
                temp_op[0] = {
                    "type": tool, "x0": ix, "y0": iy, "x1": ix, "y1": iy,
                    "color": state["color"], "width": cur_width(),
                }
            elif tool == "pen":
                drawing["active"] = True
                drawing["pts"] = [(ix, iy)]
                temp_op[0] = {"type": "pen", "points": list(drawing["pts"]),
                              "color": state["color"], "width": cur_width()}
            elif tool == "text":
                from tkinter import simpledialog
                txt = simpledialog.askstring("文字标注", "输入标注文字：", parent=editor)
                if txt:
                    ops.append({"type": "text", "x": ix, "y": iy, "text": txt,
                                "color": state["color"], "width": cur_width()})
                    redraw()

        def on_drag(e):
            if not drawing["active"]:
                return
            ix, iy = to_img(e.x, e.y)
            if state["tool"] in ("rect", "arrow"):
                s = drawing["start"]
                temp_op[0] = {"type": state["tool"], "x0": s[0], "y0": s[1], "x1": ix, "y1": iy,
                              "color": state["color"], "width": cur_width()}
            elif state["tool"] == "pen":
                drawing["pts"].append((ix, iy))
                temp_op[0] = {"type": "pen", "points": list(drawing["pts"]),
                              "color": state["color"], "width": cur_width()}
            redraw()

        def on_release(e):
            if not drawing["active"]:
                return
            ix, iy = to_img(e.x, e.y)
            tool = state["tool"]
            if tool in ("rect", "arrow"):
                s = drawing["start"]
                ops.append({"type": tool, "x0": s[0], "y0": s[1], "x1": ix, "y1": iy,
                            "color": state["color"], "width": cur_width()})
            elif tool == "pen":
                ops.append({"type": "pen", "points": list(drawing["pts"]),
                            "color": state["color"], "width": cur_width()})
            drawing["active"] = False
            temp_op[0] = None
            redraw()

        canvas.bind("<ButtonPress-1>", on_press)
        canvas.bind("<B1-Motion>", on_drag)
        canvas.bind("<ButtonRelease-1>", on_release)

        for name, label in (("rect", "矩形"), ("arrow", "箭头"), ("pen", "画笔"), ("text", "文字")):
            btn = self.tk.Button(
                toolbar, text=label, width=5, relief="flat", bg="#ffffff", fg="#526078",
                font=("Microsoft YaHei UI", 9), command=lambda n=name: set_tool(n),
            )
            btn.pack(side="left", padx=2)
            tool_buttons[name] = btn
        set_tool("rect")

        def pick_color():
            from tkinter import colorchooser
            chosen = colorchooser.askcolor(parent=editor, initialcolor=state["color"])
            if chosen and chosen[1]:
                state["color"] = chosen[1]
                color_btn.config(bg=chosen[1])

        color_btn = self.tk.Button(
            toolbar, text="颜色", width=5, relief="flat", bg=state["color"],
            font=("Microsoft YaHei UI", 9), command=pick_color,
        )
        color_btn.pack(side="left", padx=2)

        width_menu = self.tk.OptionMenu(toolbar, width_var, "2", "4", "6", "10")
        width_menu.config(width=3, relief="flat", font=("Microsoft YaHei UI", 9))
        width_menu.pack(side="left", padx=2)

        def undo():
            if ops:
                ops.pop()
                redraw()

        def clear_all():
            ops.clear()
            redraw()

        def cancel():
            editor.destroy()
            self.root.deiconify()
            self.refresh()

        def done():
            note = note_var.get()
            if note == "可选备注，会附在发送内容里":
                note = ""
            png = self._burn_annotations(cropped, ops)
            editor.destroy()
            self.root.deiconify()
            self._send_region_feedback(png, note)

        self.tk.Button(toolbar, text="撤销", width=4, command=undo, relief="flat",
                       font=("Microsoft YaHei UI", 9)).pack(side="left", padx=2)
        self.tk.Button(toolbar, text="清空", width=4, command=clear_all, relief="flat",
                       font=("Microsoft YaHei UI", 9)).pack(side="left", padx=2)
        self.tk.Button(toolbar, text="取消", width=4, command=cancel, relief="flat",
                       bg="#fff3f3", fg="#d92d36", font=("Microsoft YaHei UI", 9)).pack(side="right", padx=2)
        self.tk.Button(toolbar, text="完成", width=4, command=done, relief="flat",
                       bg="#0867f2", fg="#ffffff", font=("Microsoft YaHei UI", 9)).pack(side="right", padx=2)

    def _burn_annotations(self, base_img, ops):
        """把标注烧录进位图，返回 PNG 字节。"""
        import math

        out = base_img.copy()
        d = ImageDraw.Draw(out)
        for op in ops:
            t = op["type"]
            color = op["color"]
            w = max(1, int(op["width"]))
            if t == "rect":
                d.rectangle([op["x0"], op["y0"], op["x1"], op["y1"]], outline=color, width=w)
            elif t == "arrow":
                x0, y0, x1, y1 = op["x0"], op["y0"], op["x1"], op["y1"]
                d.line([(x0, y0), (x1, y1)], fill=color, width=w)
                ang = math.atan2(y1 - y0, x1 - x0)
                hl = max(8, w * 3)
                a1 = ang + math.radians(150)
                a2 = ang - math.radians(150)
                d.line([(x1, y1), (x1 + hl * math.cos(a1), y1 + hl * math.sin(a1))],
                       fill=color, width=w)
                d.line([(x1, y1), (x1 + hl * math.cos(a2), y1 + hl * math.sin(a2))],
                       fill=color, width=w)
            elif t == "pen":
                d.line(op["points"], fill=color, width=w, joint="curve")
            elif t == "text":
                try:
                    font = ImageFont.truetype("msyh.ttc", max(14, w * 3))
                except Exception:
                    font = ImageFont.load_default()
                d.text((op["x"], op["y"]), op["text"], fill=color, font=font)
        buf = io.BytesIO()
        out.save(buf, "PNG")
        return buf.getvalue()

    def _send_region_feedback(self, png_bytes, note):
        if not png_bytes:
            self.refresh()
            return

        def step_upload(ctx):
            filename = f"region_feedback_{int(time.time())}.png"
            result = http_post_multipart(
                f"{BRIDGE_URL.rstrip('/')}/upload",
                fields={"to_clipboard": "true"},
                files={"file": (filename, png_bytes, "image/png")},
            )
            if not result.get("ok"):
                return False, result.get("raw") or "上传截图到剪贴板失败"
            return True, ""

        if note and note.strip():
            text = f"【截图反馈 · 标注】{note.strip()}"
        else:
            text = "【截图反馈 · 标注】请查看标注截图，结合画面分析问题"
        self._run_screenshot_feedback_flow(
            [("上传到剪贴板", step_upload)],
            busy_text="正在发送标注截图反馈",
            final_text=text,
        )

    def locate_windows_target(self):
        # 复用 web 端已完善的 IDE 校准流程（最大化 + 截图 + 拖框保存）
        if not self.selected_ide_key:
            self._set_status("请先选择一个 IDE", "#b42318", 1800)
            return
        webbrowser.open(
            f"{BRIDGE_URL.rstrip('/')}/?calibrate={quote(self.selected_ide_key)}"
        )
        self._set_status("已打开 IDE 校准页面", "#239957", 1800)

    def _ensure_ide_for_feedback(self, surface):
        if not self.selected_ide_key:
            self._set_status(f"请先选择运行中的 IDE 来接收{surface} 截图反馈", "#b42318", 2200)
            return False
        return True

    def _run_screenshot_feedback_flow(self, steps, busy_text="正在发送截图反馈", final_text=None, send_prompt=True):
        """串行执行截图反馈的前置步骤（截图 + 上传到剪贴板），最后统一粘贴到 IDE。

        steps: [(step_name, callable(ctx) -> (ok, message)), ...]
        final_text: 发送时附带的提示词；为 None 时使用默认文案。
        send_prompt: 是否在粘贴截图后发送一句提示词到 IDE。
            Android 设备行的 [📷] 按钮传 False（截图已粘贴，无需多发一句话）；
            Windows 标注反馈传 True（需要文字说明标注内容）。
        """
        self._set_status(busy_text)

        def worker():
            ctx = {"ide": self.selected_ide_key}
            for step_name, step in steps:
                self._post_ui(
                    lambda desc=step_name, base=busy_text: self._set_status(f"{base}（{desc}）")
                )
                try:
                    ok, message = step(ctx)
                except Exception as exc:
                    err = f"{step_name}失败：{exc}"
                    self._post_ui(lambda msg=err: self._set_status(msg, "#b42318"))
                    return
                if not ok:
                    err = message or f"{step_name}失败"
                    self._post_ui(lambda msg=err: self._set_status(msg, "#b42318"))
                    return

            def step_inject(ctx):
                result = api_request(
                    "/inject-clipboard", method="POST", payload={"target": ctx["ide"]}
                )
                if not result.get("ok"):
                    return False, result.get("error") or "粘贴到 IDE 失败"
                return True, ""

            def step_send(ctx):
                payload = {
                    "text": final_text if final_text is not None else "【截图反馈】请查看截图，结合画面分析问题",
                    "target": ctx["ide"],
                }
                result = api_request("/send", method="POST", payload=payload)
                if not result.get("ok"):
                    return False, result.get("raw") or "发送提示词失败"
                return True, ""

            final_steps = [("粘贴到 IDE", step_inject)]
            if send_prompt:
                final_steps.append(("发送提示词", step_send))
            for step_name, step in final_steps:
                self._post_ui(
                    lambda desc=step_name, base=busy_text: self._set_status(f"{base}（{desc}）")
                )
                try:
                    ok, message = step(ctx)
                except Exception as exc:
                    err = f"{step_name}失败：{exc}"
                    self._post_ui(lambda msg=err: self._set_status(msg, "#b42318"))
                    return
                if not ok:
                    err = message or f"{step_name}失败"
                    self._post_ui(lambda msg=err: self._set_status(msg, "#b42318"))
                    return

            self._post_ui(lambda: self._set_status("截图反馈已发送到 IDE", "#239957", 2200))
            self._post_ui(self.refresh)

        threading.Thread(
            target=worker,
            daemon=True,
            name="AideLinkFloatingWindowFeedback",
        ).start()

    def _render_codex_quota(self, quota):
        self.current_quota = dict(quota or {})
        self.quota_canvas.delete("all")
        remaining = self.current_quota.get("remaining_percent")
        if not self.current_quota.get("available") or not isinstance(remaining, (int, float)):
            self.quota_canvas.create_rectangle(0, 2, 40, 6, fill="#e5e9ef", outline="")
            self.quota_label.config(text="--%", fg="#8a94a6")
            return
        remaining = max(0, min(100, round(remaining)))
        self.quota_canvas.create_rectangle(0, 2, 40, 6, fill="#e5e9ef", outline="")
        self.quota_canvas.create_rectangle(
            0, 2, round(40 * remaining / 100), 6, fill="#2fb66d", outline=""
        )
        self.quota_label.config(text=f"{remaining}%", fg="#239957")

    def _on_quota_click(self, _event):
        """点击额度条时获取 Codex 额度。拖拽时不触发。"""
        if getattr(self, "drag_moved", False):
            return
        self._fetch_quota_async(force=True, source="AideLinkQuotaFetch")

    def _on_quota_fetched(self, quota):
        self._quota_fetching = False
        self._render_codex_quota(quota)

    def _maybe_fetch_quota_on_startup(self):
        """启动时恢复额度；10 分钟内读服务端缓存，过期才强制刷新。"""
        # 只在选中 Codex 时获取，非 Codex 不浪费一次请求。
        if not self._is_codex_selected():
            return
        try:
            last = 0.0
            if QUOTA_LAST_FETCH_FILE.exists():
                data = json.loads(QUOTA_LAST_FETCH_FILE.read_text(encoding="utf-8"))
                last = float(data.get("last_fetch_at") or 0.0)
        except (OSError, ValueError, json.JSONDecodeError):
            last = 0.0
        force_refresh = (time.time() - last) >= QUOTA_STARTUP_FETCH_INTERVAL

        def worker():
            try:
                endpoint = "api/codex/quota?force=1" if force_refresh else "api/codex/quota"
                resp = api_request(endpoint, timeout=10)
                quota = resp.get("quota") or {}
            except Exception:
                quota = {}
            if force_refresh:
                try:
                    QUOTA_LAST_FETCH_FILE.parent.mkdir(parents=True, exist_ok=True)
                    QUOTA_LAST_FETCH_FILE.write_text(
                        json.dumps({"last_fetch_at": time.time()}), encoding="utf-8"
                    )
                except OSError:
                    pass
            self.root.after(0, lambda: self._render_codex_quota(quota))

        threading.Thread(target=worker, daemon=True, name="AideLinkQuotaStartup").start()

    def _is_codex_selected(self):
        return (self.selected_ide_key or "").strip().lower() == "codex"

    def _start_quota_poll(self):
        """选中 Codex 时启动顶部额度条的定时刷新；非选中或已运行则忽略。"""
        if not self._is_codex_selected():
            return
        if getattr(self, "_quota_poll_after_id", None) is not None:
            return
        try:
            self._quota_poll_after_id = self.root.after(
                int(QUOTA_REFRESH_INTERVAL * 1000), self._quota_poll_tick
            )
        except Exception:
            self._quota_poll_after_id = None

    def _stop_quota_poll(self):
        """取消 Codex 额度定时刷新（切走或浮窗关闭时调用）。"""
        after_id = getattr(self, "_quota_poll_after_id", None)
        if after_id is None:
            return
        try:
            self.root.after_cancel(after_id)
        except Exception:
            pass
        self._quota_poll_after_id = None

    def _quota_poll_tick(self):
        """定时器回调：到点取一次额度，然后基于是否仍选中 Codex 决定续约。"""
        self._quota_poll_after_id = None
        if not self._is_codex_selected():
            return
        self._fetch_quota_async(force=True, source="AideLinkQuotaPoll")
        # _fetch_quota_async 内部不直接续约，由 select_ide / close 控制生命周期；
        # 若当前仍选中 Codex，重新排程下一次。
        if self._is_codex_selected():
            self._start_quota_poll()

    def _fetch_quota_async(self, force=True, source="AideLinkQuotaFetch"):
        if getattr(self, "_quota_fetching", False):
            return
        self._quota_fetching = True
        self.quota_label.config(text="···", fg="#8a94a6")

        def worker():
            try:
                resp = api_request(
                    "api/codex/quota?force=1" if force else "api/codex/quota", timeout=10
                )
                quota = resp.get("quota") or {}
            except Exception:
                quota = {}
            self.root.after(0, lambda: self._on_quota_fetched(quota))

        threading.Thread(target=worker, daemon=True, name=source).start()

    def select_ide(self, key):
        self.selected_ide_key = key
        self._render(self.current_model)
        # 选中 Codex 时启动顶部额度条定时刷新；切走则取消。
        if self._is_codex_selected():
            self._start_quota_poll()
        else:
            self._stop_quota_poll()

    def select_tab(self, tab):
        if tab not in {"create", "manage", "web", "tools"}:
            return
        self.active_tab = tab
        self._render(self.current_model)

    def toggle_compact_mode(self):
        entering = not getattr(self, "compact_mode", False)
        if entering and getattr(self, "resize_mode", False):
            self.toggle_resize_mode()
        if entering:
            try:
                current_height = int(self.root.winfo_height())
            except (AttributeError, TypeError, ValueError):
                current_height = 0
            self._full_window_height_before_compact = (
                current_height if current_height > 1 else None
            )
        self.compact_mode = entering
        self._update_window_state(compact_mode=self.compact_mode)
        if not entering:
            restore_height = self._full_window_height_before_compact
            if not restore_height:
                restore_height = getattr(
                    self,
                    "target_window_height",
                    getattr(self, "initial_window_height", self.min_window_height),
                )
            restore_height = max(
                self.min_window_height,
                min(self.max_window_height, int(restore_height)),
            )
            self.root.minsize(
                min(int(350 * self.ui_scale), self.window_width),
                200,
            )
            self.root.geometry(f"{self.window_width}x{restore_height}")
            self.root.update_idletasks()
            self._full_window_height_before_compact = None
        if self.current_model:
            self._render(self.current_model)
        self._sync_compact_button()

    def select_prompt_task_type(self, task_type):
        if task_type not in {key for key, _label in PROMPT_TASK_TYPES}:
            return
        self.prompt_task_type = task_type
        self.prompt_candidates = []
        self._schedule_input_draft_save()
        self._render(self.current_model)

    def select_prompt_candidate(self, index):
        candidates = getattr(self, "prompt_candidates", []) or []
        if not 0 <= index < len(candidates):
            return
        prompt = str(candidates[index].get("prompt") or "").strip()
        if not prompt:
            return
        self._set_input_text(prompt)
        self._set_status("已选择智能提示词，可继续编辑", "#239957", 1800)
        self.input_box.focus_set()

    def toggle_task_more(self, task_id):
        if getattr(self, "compact_mode", False):
            return
        self.expanded_task_id = None if self.expanded_task_id == task_id else task_id
        self._render(self.current_model)

    def toggle_group(self, group_name):
        if group_name in self.collapsed_groups:
            self.collapsed_groups.remove(group_name)
        else:
            self.collapsed_groups.add(group_name)
        self._render(self.current_model)

    def toggle_test_selection(self, task_id):
        if not task_id:
            return
        if task_id in self.selected_test_task_ids:
            self.selected_test_task_ids.remove(task_id)
        else:
            self.selected_test_task_ids.add(task_id)
        self._render(self.current_model)

    def toggle_test_selection_mode(self):
        self.test_selection_mode = not self.test_selection_mode
        if self.test_selection_mode:
            self.collapsed_groups.discard("待测试")
        else:
            self.selected_test_task_ids.clear()
        self._render(self.current_model)

    def dispatch_selected_tests(self):
        task_ids = [
            task.get("task_id") for task in self.current_model.get("tasks", [])
            if task.get("task_id") in self.selected_test_task_ids
        ]
        if not task_ids:
            return
        if not self.selected_ide_key:
            self._set_status("请先选择用于测试的运行中 IDE", "#b42318")
            return
        self._run_api(
            "/api/tasks/test",
            method="POST",
            payload={"task_ids": task_ids, "test_ide": self.selected_ide_key},
            on_success=lambda result: (
                self.selected_test_task_ids.clear(),
                setattr(self, "test_selection_mode", False),
                self._set_status(
                    f"已提交 {int(result.get('count') or len(task_ids))} 条排队测试",
                    "#239957", 1800,
                ),
                self.refresh(),
            ),
            busy_text="正在提交排队测试…",
        )

    def show_more_completed(self):
        self.completed_display_limit += 5
        self._render(self.current_model)

    def toggle_input_expanded(self):
        self._set_input_expanded(not self.input_expanded)
        self.input_box.focus_set()

    def _set_input_expanded(self, expanded):
        self.input_expanded = bool(expanded)
        target_height = self._input_shell_height_expanded if self.input_expanded else self._input_shell_height
        self.input_shell.config(height=target_height)
        if getattr(self, "compact_mode", False) and self.current_model:
            self._render(self.current_model)

    def _auto_expand_input(self, _event=None):
        self.input_expand_after_id = None
        if self.input_expanded:
            return
        try:
            display_lines = self.input_box.count("1.0", "end-1c", "displaylines")
            line_count = int(display_lines[0]) + 1 if display_lines else 1
        except (self.tk.TclError, TypeError, ValueError):
            line_count = self.input_box.get("1.0", "end-1c").count("\n") + 1
        if line_count >= 2:
            self._set_input_expanded(True)

    def _schedule_auto_expand(self, _event=None):
        self._schedule_input_draft_save()
        if self.input_expanded:
            return
        if self.input_expand_after_id is not None:
            self.root.after_cancel(self.input_expand_after_id)
        self.input_expand_after_id = self.root.after(120, self._auto_expand_input)

    def _handle_input_return(self, event):
        if event.state & 0x0004:
            return self._insert_input_newline()
        if self.active_tab == "create":
            self.create_task()
            return "break"
        return None

    def _handle_input_ctrl_return(self, _event):
        if self.active_tab != "create":
            return None
        return self._insert_input_newline()

    def _handle_input_undo(self, _event):
        try:
            self.input_box.edit_undo()
        except self.tk.TclError:
            pass
        self.root.after_idle(self._schedule_auto_expand)
        return "break"

    def _on_task_scroll(self, event):
        x, y = self.root.winfo_pointerxy()
        left, top = self.task_canvas.winfo_rootx(), self.task_canvas.winfo_rooty()
        if not (
            left <= x < left + self.task_canvas.winfo_width()
            and top <= y < top + self.task_canvas.winfo_height()
        ):
            return None
        units = -1 if event.delta > 0 else 1
        self.task_canvas.yview_scroll(units * 3, "units")
        return "break"

    def _insert_input_newline(self):
        self.input_box.insert("insert", "\n")
        self.root.after_idle(self._auto_expand_input)
        return "break"

    def _input_text(self):
        value = self.input_box.get("1.0", "end-1c").strip()
        return "" if value == INPUT_HINT else value

    def _set_input_text(self, value):
        try:
            self.input_box.edit_separator()
        except self.tk.TclError:
            pass
        self.input_box.delete("1.0", "end")
        self.input_box.insert("1.0", value)
        try:
            self.input_box.edit_separator()
        except self.tk.TclError:
            pass
        if not value:
            self._set_input_expanded(False)
        else:
            self.root.after_idle(self._auto_expand_input)
        self.input_box.config(fg="#172033")
        self._update_counter()
        self._schedule_input_draft_save()

    def _set_status(self, message, color="#657084", clear_after=0):
        self.status_detail = message
        if message:
            self.status_label.config(text=message, fg=color, cursor="hand2")
            self.status_label.bind("<Button-1>", self._copy_status_detail)
            if not self.status_label.winfo_manager():
                self.status_label.pack(fill="x", pady=(4, 0))
        else:
            self.status_label.unbind("<Button-1>")
            self.status_label.config(cursor="")
            self.status_label.pack_forget()
        if clear_after:
            self.root.after(clear_after, lambda: self._set_status(""))

    def _copy_status_detail(self, _event=None):
        if not self.status_detail:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(self.status_detail)
        self.root.update_idletasks()
        original = self.status_label.cget("text")
        self.status_label.config(text="已复制到剪贴板", fg="#239957")
        self.root.after(1800, lambda: self.status_label.config(text=original, fg="#657084"))

    def _post_ui(self, callback):
        self.ui_callbacks.put(callback)

    def _drain_ui_callbacks(self):
        while True:
            try:
                callback = self.ui_callbacks.get_nowait()
            except queue.Empty:
                break
            try:
                callback()
            except self.tk.TclError:
                return
        self.root.after(25, self._drain_ui_callbacks)

    def _run_api(self, path, method="GET", payload=None, on_success=None, on_error=None, busy_text="处理中…", timeout=15):
        self._set_status(busy_text)

        def worker():
            try:
                result = api_request(path, method=method, payload=payload, timeout=timeout)
            except Exception as exc:
                message = str(exc)
                def fail_exception(value=message):
                    error = {"ok": False, "error": value}
                    if on_error:
                        on_error(error)
                    self._set_status(f"操作失败：{value}", "#b42318")
                self._post_ui(fail_exception)
                return

            def finish():
                ok = result.get("ok", result.get("success", True))
                if not ok:
                    if on_error:
                        on_error(result)
                    self._set_status(result.get("message") or result.get("error") or "操作失败", "#b42318")
                    return
                if on_success:
                    on_success(result)
                else:
                    self._set_status(result.get("message") or "操作成功", "#239957", 1800)

            self._post_ui(finish)

        threading.Thread(target=worker, daemon=True, name="AideLinkFloatingWindowApi").start()

    def _send_text(self, text, clear_input=False):
        """直接发送文本到选中的 IDE"""
        if not text:
            self._set_status("请输入要发送的内容", "#b42318", 1800)
            return
        if not self.selected_ide_key:
            self._set_status("暂无可用 IDE", "#b42318", 1800)
            return

        def sent(result):
            if clear_input:
                self._set_input_text("")
            self._set_status(result.get("raw") or "已发送", "#239957", 2200)
            self.refresh()

        self._run_api(
            "/send",
            method="POST",
            payload={"text": text, "target": self.selected_ide_key},
            on_success=sent,
            busy_text=f"正在发送到 {self.selected_ide_key}…",
        )

    def _send_input(self):
        text = self._input_text()
        self._send_text(text, clear_input=True)

    def show_composer_menu(self):
        self.show_quick_reply_menu()

    def show_quick_reply_menu(self):
        menu = self.tk.Menu(self.root, tearoff=False)
        for reply in self._load_quick_replies():
            menu.add_command(label=reply, command=lambda value=reply: self._send_text(value))
        if menu.index("end") is not None:
            menu.add_separator()
        menu.add_command(label="管理快捷回复…", command=self.manage_quick_replies)
        menu.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())

    @staticmethod
    def _load_quick_replies():
        try:
            values = json.loads(QUICK_REPLIES_FILE.read_text(encoding="utf-8"))
            replies = [str(value).strip() for value in values if str(value).strip()]
            return replies
        except (OSError, TypeError, ValueError):
            return list(DEFAULT_QUICK_REPLIES)

    @staticmethod
    def _save_quick_replies(replies):
        QUICK_REPLIES_FILE.parent.mkdir(parents=True, exist_ok=True)
        QUICK_REPLIES_FILE.write_text(
            json.dumps(list(replies), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def manage_quick_replies(self):
        dialog = self.tk.Toplevel(self.root)
        dialog.title("管理快捷回复")
        dialog.geometry("330x300")
        dialog.resizable(False, False)
        dialog.attributes("-topmost", True)

        entry_row = self.tk.Frame(dialog, bg="#ffffff")
        entry_row.pack(fill="x", padx=12, pady=(12, 8))
        entry = self.tk.Entry(entry_row, relief="solid", bd=1, font=("Microsoft YaHei UI", 9))
        entry.pack(side="left", fill="x", expand=True, ipady=5)
        listbox = self.tk.Listbox(dialog, relief="solid", bd=1, font=("Microsoft YaHei UI", 9), activestyle="none")
        listbox.pack(fill="both", expand=True, padx=12, pady=(0, 8))

        def reload_list():
            listbox.delete(0, "end")
            for reply in self._load_quick_replies():
                listbox.insert("end", reply)

        def add_reply():
            value = entry.get().strip()
            replies = self._load_quick_replies()
            if value and value not in replies:
                replies.append(value)
                self._save_quick_replies(replies)
                entry.delete(0, "end")
                reload_list()

        def remove_reply():
            selection = listbox.curselection()
            if not selection:
                return
            replies = self._load_quick_replies()
            index = selection[0]
            if index < len(replies):
                replies.pop(index)
                self._save_quick_replies(replies)
                reload_list()

        self.tk.Button(entry_row, text="添加", command=add_reply, relief="flat", bg="#0867f2", fg="#ffffff", padx=10, pady=4).pack(side="left", padx=(8, 0))
        self.tk.Button(dialog, text="删除选中", command=remove_reply, relief="flat", bg="#fff3f3", fg="#d92d36", padx=10, pady=4).pack(anchor="e", padx=12, pady=(0, 10))
        entry.bind("<Return>", lambda _event: (add_reply(), "break")[-1])
        reload_list()
        entry.focus_set()

    def _sync_prompt_builder_fields(self):
        for widget_name, state_name in (
            ("prompt_component_name_entry", "prompt_component_name"),
            ("prompt_component_location_entry", "prompt_component_location"),
        ):
            widget = getattr(self, widget_name, None)
            try:
                if widget is not None and widget.winfo_exists():
                    setattr(self, state_name, widget.get().strip())
            except (AttributeError, self.tk.TclError):
                pass

    def _component_pool_key(self):
        model = getattr(self, "current_model", {}) or {}
        return str(model.get("project_path") or model.get("project_name") or "default")

    def _current_component_pool(self):
        pools = getattr(self, "component_pools", {}) or {}
        return list(pools.get(self._component_pool_key()) or [])

    @staticmethod
    def _component_phrase(item):
        surface = str(item.get("surface") or item.get("platform") or "").lower()
        surface_label = {"web": "Web端", "android": "Android端", "windows": "Windows端"}.get(
            surface, str(item.get("platform") or "").strip()
        )
        values = [
            surface_label,
            str(item.get("page") or "").lstrip("📱🌐🪟📡✨ ").strip(),
            str(item.get("area") or item.get("location") or "").strip(),
            str(item.get("name") or "").strip(),
        ]
        parts = []
        for value in values:
            value = re.sub(r"^\[[^\]]+\]\s*", "", value)
            for part in re.split(r"\s*/\s*|\s*·\s*", value):
                part = part.strip()
                if part and part not in parts:
                    parts.append(part)
        return "-".join(parts)

    def _add_component_target(self, item):
        target = dict(item or {})
        phrase = self._component_phrase(target)
        if not phrase:
            return
        key = self._component_pool_key()
        if not hasattr(self, "component_pools"):
            self.component_pools = {}
        pool = self._current_component_pool()
        identity = str(target.get("id") or phrase)
        pool = [
            existing for existing in pool
            if str(existing.get("id") or self._component_phrase(existing)) != identity
        ]
        pool.insert(0, target)
        self.component_pools[key] = pool[:12]
        self._save_input_draft()

    def remove_component_target(self, item):
        key = self._component_pool_key()
        if not hasattr(self, "component_pools"):
            self.component_pools = {}
        identity = str(item.get("id") or self._component_phrase(item))
        self.component_pools[key] = [
            existing for existing in self._current_component_pool()
            if str(existing.get("id") or self._component_phrase(existing)) != identity
        ]
        self._save_input_draft()
        self._render(self.current_model)

    def show_component_pool_menu(self):
        menu = self.tk.Menu(self.root, tearoff=False)
        for item in self._current_component_pool():
            menu.add_command(
                label=self._component_phrase(item)[:80],
                command=lambda value=item: self.insert_component_target(value),
            )
        menu.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())

    def insert_component_target(self, item):
        phrase = self._component_phrase(item)
        if not phrase:
            return
        self.prompt_component_name = str(item.get("name") or "").strip()
        self.prompt_component_location = str(
            item.get("location") or item.get("area") or item.get("page") or ""
        ).strip()
        self.prompt_component_ref = {
            key: value for key, value in dict(item).items()
            if key not in {"name", "location"}
        }
        current = self._input_text()
        if phrase not in current:
            self._set_input_text(f"{phrase}{current}" if current else phrase)
        self.input_box.focus_set()
        self.input_box.mark_set("insert", "end-1c")
        self._schedule_input_draft_save()

    def handle_prompt_action(self):
        text = self._input_text()
        if not text:
            self._set_status("请先输入任务内容", "#b42318", 1800)
            return
        if getattr(self, "prompt_component_name", ""):
            self.compose_smart_prompt()
            return

        def suggested(result):
            candidates = result.get("candidates") or []
            if not candidates:
                self._set_status("项目地图中没有匹配的组件，可手动添加目标", "#b42318", 2200)
                return
            menu = self.tk.Menu(self.root, tearoff=False)
            for item in candidates[:5]:
                label = self._component_phrase(item)
                menu.add_command(
                    label=label[:72],
                    command=lambda value=item: (
                        self._add_component_target(value),
                        self.insert_component_target(value),
                        self._render(self.current_model),
                    ),
                )
            menu.add_separator()
            menu.add_command(label="直接优化当前表达", command=self.compose_smart_prompt)
            menu.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())

        self._run_api(
            "/api/project-map/suggest-components",
            method="POST",
            payload={"text": text, "limit": 5},
            on_success=suggested,
            busy_text="正在从项目地图匹配目标…",
        )

    def compose_smart_prompt(self):
        self._sync_prompt_builder_fields()
        text = self._input_text()
        if not text:
            self._set_status("请先输入需求描述", "#b42318", 1800)
            return

        def composed(result):
            candidates = result.get("candidates") or []
            self.prompt_candidates = [
                candidate for candidate in candidates
                if str(candidate.get("prompt") or "").strip()
            ][:3]
            recognized_name = str(result.get("component_name") or "").strip()
            recognized_location = str(result.get("component_location") or "").strip()
            if recognized_name and recognized_name != "所选组件":
                self.prompt_component_name = recognized_name
            if recognized_location:
                self.prompt_component_location = recognized_location
            prompt = result.get("prompt")
            if not prompt:
                self._set_status("未生成可用提示词", "#b42318")
                return
            self._set_input_text(prompt)
            self._schedule_input_draft_save()
            self._render(self.current_model)
            self._set_status(
                f"已生成 {len(self.prompt_candidates) or 1} 个候选，可在创建页切换",
                "#239957",
                2200,
            )

        capabilities = getattr(self, "current_model", {}).get("capabilities") or []
        active_surface = self._active_tool_surface(capabilities)
        platform_label = next(
            (label for key, _icon, _color, label in PLATFORM_SPECS if key == active_surface),
            "Desktop",
        )
        category = getattr(self, "prompt_task_type", "unspecified")
        self._run_api(
            "/api/prompt/compose",
            method="POST",
            payload={
                "user_text": text,
                "task_type": PROMPT_CATEGORY_TO_COMPOSE_TYPE.get(category, "auto"),
                "category": category,
                "component": {
                    "platform": platform_label,
                    "name": getattr(self, "prompt_component_name", "") or "所选组件",
                    "location": getattr(self, "prompt_component_location", ""),
                    **dict(getattr(self, "prompt_component_ref", {}) or {}),
                },
            },
            on_success=composed,
            busy_text="正在生成智能提示词…",
        )

    def compose_task_smart_prompt(self, task):
        self.active_tab = "create"
        self._set_input_text(task.get("text") or task.get("title") or "")
        self.input_box.focus_set()
        self.compose_smart_prompt()

    def _task_text_with_component(self, text):
        component = str(getattr(self, "prompt_component_name", "") or "").strip()
        location = str(getattr(self, "prompt_component_location", "") or "").strip()
        if not component and not location:
            return text
        if re.search(r"(?m)^(?:定位|组件/类/函数|【界面定位】)\s*[：:]", text):
            return text
        capabilities = getattr(self, "current_model", {}).get("capabilities") or []
        active_surface = self._active_tool_surface(capabilities)
        platform_label = next(
            (label for key, _icon, _color, label in PLATFORM_SPECS if key == active_surface),
            "",
        )
        context = " · ".join(
            part for part in (platform_label, location, component) if part
        )
        return f"目标：{text}\n定位：{context}"

    def create_task(self):
        self._sync_prompt_builder_fields()
        original_text = self._input_text()
        if not original_text:
            self._set_status("请先输入任务内容", "#b42318", 1800)
            return
        text = original_text
        if getattr(self, "test_feedback_task_id", None):
            feedback = text
            if TEST_FEEDBACK_MARKER in feedback:
                feedback = feedback.rsplit(TEST_FEEDBACK_MARKER, 1)[1]
            feedback = feedback.strip()
            if not feedback:
                self._set_status("请在“测试反馈”后输入测试结果", "#b42318", 1800)
                return
            task_id = self.test_feedback_task_id

            def feedback_saved(_result):
                draft = self.input_draft_before_test_feedback
                self.test_feedback_task_id = None
                self.input_draft_before_test_feedback = ""
                self.test_feedback_context = ""
                self._set_input_text(draft)
                self._set_status("测试反馈已提交", "#239957", 1800)
                self.refresh()

            self._run_api(
                "/api/tasks/feedback",
                method="POST",
                payload={"task_id": task_id, "feedback": feedback},
                on_success=feedback_saved,
                busy_text="正在提交测试反馈…",
            )
            return
        if getattr(self, "editing_task_id", None):
            task_id = self.editing_task_id

            def edited(_result):
                draft = self.input_draft_before_task_edit
                self.editing_task_id = None
                self.input_draft_before_task_edit = ""
                self._set_input_text(draft)
                self._set_status("任务已更新并退回待派发", "#239957", 1800)
                self.refresh()

            self._run_api(
                "/api/tasks/edit",
                method="POST",
                payload={"task_id": task_id, "message": text},
                on_success=edited,
                busy_text="正在保存任务…",
            )
            return
        text = self._task_text_with_component(original_text)
        # 创建任务只进入“待派发”；当前选中的 IDE 仅用于下一步点击派发时
        # 作为默认目标，不能在创建阶段把任务写成 queued/进行中。
        payload = {
            "text": text,
            "original_text": original_text,
            "target_ide": "auto",
            "auto_dispatch": False,
            "source": "floating_window",
        }
        current_model = getattr(self, "current_model", {}) or {}
        selected_surface = getattr(self, "selected_surface", None)
        if len(_project_platforms(current_model.get("capabilities"))) > 1 and selected_surface:
            payload["surface"] = selected_surface
        prompt_type = getattr(self, "prompt_task_type", "unspecified")
        classification_type = PROMPT_CATEGORY_TO_CLASSIFICATION_TYPE.get(
            prompt_type, ""
        )
        classification = {
            "surface": selected_surface or self._active_tool_surface(
                current_model.get("capabilities") or []
            ) or "general",
            "task_type": classification_type,
            "ui_location": getattr(self, "prompt_component_location", ""),
            "functional_areas": [],
            "state": "confirmed" if classification_type else "unclassified",
            "source": "user",
        }
        payload["classification"] = classification
        component_ref = dict(getattr(self, "prompt_component_ref", {}) or {})
        component_name = str(getattr(self, "prompt_component_name", "") or "")
        component_location = str(getattr(self, "prompt_component_location", "") or "")
        if component_name or component_location or component_ref:
            payload["component"] = {
                **component_ref,
                "name": component_name,
                "location": component_location,
            }
        if classification_type:
            payload["task_type"] = classification_type
            # classification.task_type 保持后端通用枚举；task_category 保留
            # “功能优化/界面优化”的用户原始选择，供派发前缀准确展示。
            payload["task_category"] = prompt_type

        def created(result):
            task_id = result.get("task_id") or ""
            optimistic_task = {
                "title": text[:60] or "无标题任务",
                "text": text,
                "task_id": task_id,
                "status": "待派发",
                "target_ide": "未分配",
                "surface": _task_surface(
                    {"title": text, "text": text, "metadata": {"surface": selected_surface}},
                    current_model.get("capabilities") or ["general"],
                ),
                "progress": 0,
                "allowed_actions": ["view", "edit", "delete"],
                "feedbacks": [],
                "summary": "",
                "error": "",
                "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "content_kind": "task",
            }
            if self.current_model:
                optimistic_model = {
                    **self.current_model,
                    "tasks": [
                        optimistic_task,
                        *[
                            task for task in self.current_model.get("tasks", [])
                            if not task_id or task.get("task_id") != task_id
                        ],
                    ],
                }
                self._render(optimistic_model)
            self._set_input_text("")
            self.prompt_candidates = []
            self.prompt_component_name = ""
            self.prompt_component_location = ""
            self.prompt_component_ref = {}
            self._set_status("任务已创建", "#239957", 1800)
            self.refresh()

        self._run_api("/api/tasks/create", method="POST", payload=payload, on_success=created, busy_text="正在创建任务…")

    def copy_task(self, task):
        content = task_copy_text(task)
        self.root.clipboard_clear()
        self.root.clipboard_append(content)
        self.root.update_idletasks()
        self._set_status("已复制", "#239957", 1400)

    def view_task(self, task):
        dialog = self.tk.Toplevel(self.root)
        dialog.title(task.get("title") or "任务详情")
        dialog.geometry("560x380")
        dialog.attributes("-topmost", True)
        text = self.tk.Text(dialog, wrap="word", relief="flat", padx=14, pady=14)
        text.pack(fill="both", expand=True)
        details = task_copy_text(task)
        meta = f"\n\n任务 ID：{task.get('task_id') or '无'}\n状态：{task.get('status')}\n目标 IDE：{task.get('target_ide')}"
        if task.get("summary"):
            meta += f"\n结果：{task['summary']}"
        if task.get("error"):
            meta += f"\n错误：{task['error']}"
        feedbacks = task.get("feedbacks") or []
        if feedbacks:
            meta += "\n\n反馈记录：\n" + "\n".join(
                f"- {item.get('text') or item}" if isinstance(item, dict) else f"- {item}"
                for item in feedbacks
            )
        text.insert("1.0", details + meta)
        text.config(state="disabled")

    def show_task_menu(self, event, task):
        labels = {
            "confirm_done": "通过",
            "feedback": "反馈问题",
            "feedback_note": "反馈",
            "retry": "重试",
            "dispatch": "派发",
            "assign": "选择 IDE",
            "edit": "编辑",
            "mark_failed": "标记失败",
            "delete": "删除",
        }
        menu = self.tk.Menu(self.root, tearoff=False)
        for action in task.get("allowed_actions") or []:
            if action in {"view"}:
                continue
            label = labels.get(action)
            if label:
                menu.add_command(label=label, command=lambda value=action, item=task: self.execute_task_action(value, item))
        if menu.index("end") is not None:
            menu.add_separator()
        menu.add_command(label="复制", command=lambda: self.copy_task(task))
        menu.add_command(label="查看", command=lambda: self.view_task(task))
        menu.tk_popup(event.x_root, event.y_root)

    def execute_task_action(self, action, task):
        task_id = task.get("task_id")
        if not task_id:
            self._set_status("任务缺少 ID", "#b42318")
            return
        metadata = task.get("metadata") or {}
        if action == "copy_image":
            img_path = metadata.get("image_path")
            if not img_path or not os.path.exists(img_path):
                self._set_status("图片不存在", "#b42318", 1500)
                return
            try:
                from media_watcher import set_image_to_clipboard
                if set_image_to_clipboard(img_path):
                    self._set_status("图片已复制 (可在 Flow 按 Ctrl+V 粘贴)", "#239957", 2000)
                else:
                    self._set_status("复制图片失败", "#b42318", 1500)
            except Exception as e:
                self._set_status(f"复制失败: {e}", "#b42318", 1500)
            return

        if action == "copy_prompt":
            prompt = metadata.get("prompt") or ""
            if not prompt:
                self._set_status("无 Prompt", "#b42318", 1500)
                return
            self.root.clipboard_clear()
            self.root.clipboard_append(prompt)
            self.root.update_idletasks()
            self._set_status("Prompt 已复制", "#239957", 1500)
            return

        if action == "copy_dialogue":
            dialogue = metadata.get("dialogue") or ""
            if not dialogue:
                self._set_status("无台词", "#b42318", 1500)
                return
            self.root.clipboard_clear()
            self.root.clipboard_append(dialogue)
            self.root.update_idletasks()
            self._set_status("台词已复制", "#239957", 1500)
            return

        if action == "harvest_download":
            shot_idx = metadata.get("shot_index") or 1
            from media_watcher import media_shot_video_path
            target = str(media_shot_video_path(shot_idx))
            self._set_status("正在监听 Downloads 目录新视频...", "#0867f2", 3000)
            import threading
            def _do_harvest():
                try:
                    from media_watcher import watch_and_harvest_download
                    res = watch_and_harvest_download(target, timeout_sec=120)
                    if res.get("ok"):
                        self.root.after(0, lambda: (
                            self._set_status(f"分镜 {shot_idx} 视频已归集!", "#239957", 2500),
                            self.execute_task_action("complete", task)
                        ))
                    else:
                        self.root.after(0, lambda: self._set_status("未检测到新下载", "#b42318", 2000))
                except Exception as e:
                    self.root.after(0, lambda: self._set_status(f"监听失败: {e}", "#b42318", 2000))
            threading.Thread(target=_do_harvest, daemon=True).start()
            return

        if action == "inject_web":
            img_path = metadata.get("image_path")
            prompt = metadata.get("prompt") or ""
            self._set_status("正在注入浏览器...", "#0867f2", 1500)
            import threading
            def _do_inject():
                try:
                    from inject_to_ide import find_window_by_aliases, activate_window, _send_key_combination
                    VK_CONTROL, VK_V = 0x11, 0x56
                    win = find_window_by_aliases(title_aliases=["Flow", "Google", "Chrome", "Edge", "Labs"], process_names=["chrome.exe", "msedge.exe"])
                    if not win:
                        self.root.after(0, lambda: self._set_status("未找到浏览器窗口", "#b42318", 2000))
                        return
                    activate_window(win)
                    time.sleep(0.3)
                    if img_path and os.path.exists(img_path):
                        from media_watcher import set_image_to_clipboard
                        set_image_to_clipboard(img_path)
                        time.sleep(0.1)
                        _send_key_combination(VK_CONTROL, VK_V)
                        time.sleep(1.2)
                    if prompt:
                        from inject_to_ide import robust_copy
                        robust_copy(prompt)
                        time.sleep(0.1)
                        _send_key_combination(VK_CONTROL, VK_V)
                    self.root.after(0, lambda: self._set_status("已注入图文到浏览器!", "#239957", 2000))
                except Exception as e:
                    self.root.after(0, lambda: self._set_status(f"注入失败: {e}", "#b42318", 2000))
            threading.Thread(target=_do_inject, daemon=True).start()
            return

        if action == "edit":
            self.test_feedback_task_id = None
            self.input_draft_before_test_feedback = ""
            self.test_feedback_context = ""
            self.input_draft_before_task_edit = self._input_text()
            self.editing_task_id = task_id
            self.active_tab = "create"
            self._render(self.current_model)
            self._set_input_text(task.get("text") or task.get("title") or "")
            self.input_box.focus_set()
            self._set_status("正在编辑任务，按 Enter 保存", "#0867f2")
            return
        if action == "test_feedback":
            body = _clean_task_text(task.get("text") or task.get("title")) or "无任务正文"
            self.editing_task_id = None
            self.input_draft_before_task_edit = ""
            self.input_draft_before_test_feedback = self._input_text()
            self.test_feedback_task_id = task_id
            self.test_feedback_context = f"原任务上下文：\n{body}{TEST_FEEDBACK_MARKER}"
            self.active_tab = "create"
            self._render(self.current_model)
            self._set_input_text(self.test_feedback_context)
            self.input_box.focus_set()
            self.input_box.mark_set("insert", "end-1c")
            self._set_status("补充测试结果后按 Enter 提交", "#0867f2")
            return
        if action == "send_test_feedback":
            summary = str(task.get("test_summary") or "").strip()
            evidence = str(task.get("test_evidence") or "").strip()
            feedback = "测试未通过"
            if summary:
                feedback += f"：{summary}"
            if evidence:
                feedback += f"\n验证证据：{evidence}"
            self._run_api(
                "/api/tasks/feedback",
                method="POST",
                payload={"task_id": task_id, "feedback": feedback},
                on_success=lambda _result: (
                    self._set_status("测试结果已反馈给开发 IDE", "#239957", 1800),
                    self.refresh(),
                ),
                busy_text="正在反馈给开发 IDE…",
            )
            return
        if action == "dispatch_test":
            if not self.selected_ide_key:
                self._set_status("请先选择用于测试的运行中 IDE", "#b42318")
                return
            self._run_api(
                "/api/tasks/test",
                method="POST",
                payload={
                    "task_id": task_id,
                    "test_ide": self.selected_ide_key,
                },
                on_success=lambda _result: (
                    self._set_status("测试任务已派发", "#239957", 1800),
                    self.refresh(),
                ),
                busy_text="正在派发测试任务…",
            )
            return
        if action in {"feedback", "feedback_note"}:
            from tkinter import simpledialog

            feedback = simpledialog.askstring("任务反馈", "请输入反馈或修改要求：", parent=self.root)
            if not feedback:
                return
            self._run_api(
                "/api/tasks/feedback",
                method="POST",
                payload={"task_id": task_id, "feedback": feedback},
                on_success=lambda _result: (self._set_status("反馈已提交", "#239957", 1800), self.refresh()),
                busy_text="正在提交反馈…",
            )
            return
        if action in {"dispatch", "assign"}:
            if not self.selected_ide_key:
                self._set_status("请先选择运行中的 IDE", "#b42318")
                return
            if action == "assign":
                path = f"/api/tasks/{quote(task_id)}/assign"
                payload = {"target_ide": self.selected_ide_key}
            else:
                path = "/api/tasks/dispatch"
                payload = {"task_ids": [task_id], "target_ide": self.selected_ide_key}
            self._run_api(
                path,
                method="POST",
                payload=payload,
                on_success=lambda _result: (self._set_status("任务已派发", "#239957", 1800), self.refresh()),
                busy_text="正在派发任务…",
            )
            return

        route_map = {
            "pending_test": (
                "/api/tasks/complete",
                "POST",
                {"task_id": task_id, "manual": False, "summary": "等待测试"},
            ),
            "complete": ("/api/tasks/complete", "POST", {"task_id": task_id, "manual": True}),
            "confirm_done": (f"/api/tasks/{quote(task_id)}/confirm", "POST", {}),
            "retry": (f"/api/tasks/{quote(task_id)}/retry", "POST", {}),
            "mark_failed": (f"/api/tasks/{quote(task_id)}/fail", "POST", {"error": "用户从浮窗标记失败"}),
            "delete": (f"/api/tasks/{quote(task_id)}", "DELETE", None),
        }
        route = route_map.get(action)
        if not route:
            self._set_status(f"暂不支持操作：{action}", "#b42318")
            return
        path, method, payload = route
        self._run_api(
            path,
            method=method,
            payload=payload,
            on_success=lambda _result: (self._set_status("任务已更新", "#239957", 1800), self.refresh()),
            busy_text="正在更新任务…",
        )

    def show_launch_menu(self, stopped):
        menu = self.tk.Menu(self.root, tearoff=False)
        for ide in stopped:
            menu.add_command(label=ide["name"], command=lambda item=ide: self.start_ide(item))
        menu.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())

    def start_ide(self, ide):
        key = ide.get("key")
        path = "/api/oc-web/start" if key == "oc_web" else f"/ide/{quote(key or '')}/start"
        self._run_api(
            path,
            method="POST",
            payload={},
            on_success=lambda result: (self._set_status(result.get("message") or f"{ide.get('name')} 已启动", "#239957", 2200), self.refresh()),
            busy_text=f"正在启动 {ide.get('name')}…",
        )

    def _open_project_picker(self, event):
        if self.drag_moved:
            self._apply_monitor_layout()
            self._save_window_position()
        else:
            self.load_project_menu()

    def load_project_menu(self):
        def loaded(result):
            projects = result.get("projects") or []
            menu = self.tk.Menu(self.root, tearoff=False)
            current = result.get("current_project") or ""
            for project in projects:
                path = project.get("path") or ""
                marker = "✓ " if os.path.normcase(path) == os.path.normcase(current) else ""
                menu.add_command(
                    label=marker + (project.get("name") or os.path.basename(path) or path),
                    command=lambda value=path: self.select_project(value),
                )
            if projects:
                menu.add_separator()
            menu.add_command(label="项目管理…", command=self.open_project_management)
            menu.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())
            self._set_status("")

        self._run_api("/api/projects", on_success=loaded, busy_text="正在读取项目…")

    def select_project(self, path):
        self._run_api(
            "/api/projects/select",
            method="POST",
            payload={"path": path},
            on_success=lambda _result: (self._set_status("项目已切换", "#239957", 1600), self.refresh()),
            busy_text="正在切换项目…",
        )

    def _render_error(self, message):
        self.connection_failed = True
        self._connection_status_visible = True
        # Force a full redraw after reconnection even when the server data is
        # identical to the last successful response.
        self.last_render_signature = None
        self.root.title(WINDOW_TITLE_FALLBACK)
        self.title_label.config(text=WINDOW_TITLE_FALLBACK)
        self._set_status("AideLink 服务正在启动或重启，正在重新连接…（点击复制详情）", "#657084")
        self.status_detail = message
        self._clear_rows(self.ide_frame)
        self._clear_rows(self.task_frame)
        self.tk.Label(self.ide_frame, text="等待服务连接", bg="#ffffff", fg="#8a94a6", anchor="w").pack(fill="x", pady=8)
        self.tk.Label(self.task_frame, text="连接恢复后将自动显示任务", bg="#ffffff", fg="#8a94a6", anchor="w").pack(fill="x", pady=8)

    def _clear_input_hint(self, _event):
        if self.input_box.get("1.0", "end-1c") == INPUT_HINT:
            self.input_box.delete("1.0", "end")
            self.input_box.config(fg="#172033")

    def _update_counter(self, _event=None):
        return None

    def refresh_once(self):
        try:
            payload = fetch_bootstrap()
            return RefreshResult(True, build_home_model(payload))
        except (OSError, URLError, TimeoutError, json.JSONDecodeError) as exc:
            return RefreshResult(False, build_home_model({}), f"AideLink 服务连接失败：{exc}")

    def refresh(self):
        if self.refresh_in_progress:
            return
        self.refresh_in_progress = True

        def worker():
            result = self.refresh_once()

            def apply_result():
                self.refresh_in_progress = False
                self._apply_refresh_result(result)

            self._post_ui(apply_result)

        threading.Thread(
            target=worker,
            daemon=True,
            name="AideLinkFloatingWindowRefresh",
        ).start()

    def _apply_refresh_result(self, result):
        if result.ok:
            signature = json.dumps(result.model, ensure_ascii=False, sort_keys=True, default=str)
            if self.connection_failed or signature != self.last_render_signature:
                recovered = self.connection_failed
                self.connection_failed = False
                self.last_render_signature = signature
                self._render(result.model)
                # _render 会清理旧的连接错误；恢复提示必须在渲染后写入。
                if recovered:
                    self._set_status("AideLink 服务已恢复连接", "#239957", 1800)
            # 成功响应本身就是连接已建立的依据。即使模型签名没有变化、
            # 或某次局部重建没有触发完整 _render，也必须结束连接占位状态。
            if getattr(self, "_connection_status_visible", False):
                self._connection_status_visible = False
                if not self.connection_failed and self.status_detail.startswith(
                    ("正在连接 AideLink", "AideLink 服务连接失败")
                ):
                    self._set_status("")
            self._clear_stale_connection_label()
            if hasattr(self, "root") and not getattr(self, "_startup_quota_done", False):
                self._startup_quota_done = True
                self._maybe_fetch_quota_on_startup()
                # 启动时若自动选中了 Codex，直接起定时刷新。
                if self._is_codex_selected():
                    self._start_quota_poll()
        else:
            self._render_error(result.error or "AideLink 服务连接失败")

    def _clear_stale_connection_label(self):
        """Hide a connecting label left behind by a Tk shell rebuild.

        The widget and status_detail can briefly diverge while a monitor/DPI
        rebuild overlaps an async refresh, so inspect the live widget itself.
        """
        try:
            visible_text = str(self.status_label.cget("text") or "").strip()
        except Exception:
            return False
        if visible_text.startswith(("正在连接 AideLink", "AideLink 服务正在启动或重启")):
            self._set_status("")
            self._connection_status_visible = False
            return True
        return False

    def _schedule_refresh(self):
        self.root.after(int(self.refresh_seconds * 1000), self._refresh_timer)

    def _refresh_timer(self):
        self.refresh()
        self._schedule_refresh()

    def _pointer_is_in_title_bar(self, event):
        return (
            self.root.winfo_y()
            <= event.y_root
            < self.root.winfo_y() + self.title_bar_height
        )

    def _on_title_pointer_press(self, event):
        if self._pointer_is_in_title_bar(event):
            self._start_drag(event)

    def _on_title_pointer_motion(self, event):
        if self.is_dragging:
            self._drag(event)

    def _on_title_pointer_release(self, _event):
        if self.is_dragging or self.native_drag_started:
            self._finish_drag()

    def _start_drag(self, event):
        self.drag_moved = False
        self.is_dragging = True
        self.native_drag_started = False
        self.drag_start = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def _schedule_monitor_sync(self, event=None):
        if event is not None and event.widget is not self.root:
            return
        if self.monitor_sync_after_id is not None:
            self.root.after_cancel(self.monitor_sync_after_id)
        self.monitor_sync_after_id = self.root.after(
            100,
            self._sync_monitor_layout,
        )

    def _sync_monitor_layout(self):
        self.monitor_sync_after_id = None
        # 拖动 / 缩放过程中绝不允许 <Configure> 触发自动布局：会通过
        # _render -> self.root.geometry(...) 把用户手动改的尺寸瞬间打回原形。
        if getattr(self, 'is_dragging', False) or getattr(self, 'is_resizing', False):
            return
        self._apply_monitor_layout()

    def _drag(self, event):
        self.drag_moved = True
        x = event.x_root - self.drag_start[0]
        y = event.y_root - self.drag_start[1]
        _set_window_rect(
            _toplevel_window_handle(self.root),
            x,
            y,
            self.root.winfo_width(),
            self.root.winfo_height(),
        )

    def _finish_drag(self, _event=None):
        self.is_dragging = False
        self.native_drag_started = False
        if self.drag_moved:
            self._apply_monitor_layout()
            self._save_window_position()

    @staticmethod
    def _virtual_screen_bounds(root):
        if os.name == "nt":
            user32 = ctypes.windll.user32
            return (
                user32.GetSystemMetrics(76),
                user32.GetSystemMetrics(77),
                user32.GetSystemMetrics(78),
                user32.GetSystemMetrics(79),
            )
        return (0, 0, root.winfo_screenwidth(), root.winfo_screenheight())

    def _initial_window_position(self, window_height):
        left, top, screen_width, screen_height = self._virtual_screen_bounds(self.root)
        default_x = left + screen_width - self.window_width - 6
        default_y = top + 24
        try:
            state = json.loads(WINDOW_STATE_FILE.read_text(encoding="utf-8"))
            x, y = int(state["x"]), int(state["y"])
            frac_w = state.get("width_frac")
            frac_h = state.get("height_frac")
            if isinstance(frac_w, (int, float)) and isinstance(frac_h, (int, float)):
                self.user_size_override_dip = (float(frac_w), float(frac_h))
            else:
                # 兼容旧格式：width_dip/height_dip 是绝对 DIP 值（>1）。
                # 按当前显示器工作区在第一次 _resolve_size_fractions 时迁移。
                old_w = state.get("width_dip")
                old_h = state.get("height_dip")
                if isinstance(old_w, (int, float)) and isinstance(old_h, (int, float)):
                    self.user_size_override_dip = (float(old_w), float(old_h))
        except (OSError, KeyError, TypeError, ValueError):
            x, y = default_x, default_y
        monitor = self._monitor_work_area_at(x + self.window_width // 2, y + 20)
        self._set_monitor_profile(monitor)
        monitor_left, monitor_top, monitor_width, monitor_height = monitor[:4]
        max_x = monitor_left + max(0, monitor_width - self.window_width)
        target_height = getattr(self, "target_window_height", window_height)
        max_y = monitor_top + max(
            0,
            monitor_height - min(target_height, monitor_height),
        )
        return max(monitor_left, min(x, max_x)), max(monitor_top, min(y, max_y))

    def _show_initial_window(self, x, y, width, height):
        """窗口完成初始化后，在保存位置显示并复核一次原生坐标。"""
        self.root.update_idletasks()
        self.root.deiconify()
        self.root.update_idletasks()

        def apply_saved_rect():
            _set_window_rect(
                _toplevel_window_handle(self.root),
                x,
                y,
                width,
                height,
            )

        apply_saved_rect()
        # Tk/Windows 可能在首次 MapWindow 后再次应用请求 geometry；下一帧复核，
        # 防止它把已经恢复的坐标覆盖回左上角。
        self.root.after(50, apply_saved_rect)

    def _monitor_work_area_at(self, x, y):
        if os.name != "nt":
            return (0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())

        class MonitorInfo(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        point = wintypes.POINT(int(x), int(y))
        monitor = ctypes.windll.user32.MonitorFromPoint(point, 2)
        info = MonitorInfo()
        info.cbSize = ctypes.sizeof(info)
        got = ctypes.windll.user32.GetMonitorInfoW(monitor, ctypes.byref(info))
        if monitor and got:
            rect = info.rcWork
            phys_w = rect.right - rect.left
            phys_h = rect.bottom - rect.top
            scale = self._monitor_dpi_scale(monitor)
            return (
                rect.left,
                rect.top,
                phys_w,
                phys_h,
                phys_w,
                phys_h,
                scale,
            )
        return (*self._virtual_screen_bounds(self.root), 0, 0, 1.0)

    @staticmethod
    def _monitor_dpi_scale(hmonitor):
        """返回显示器 DPI 缩放系数（96 → 1.0）。失败返回 1.0。"""
        if os.name != "nt" or not hmonitor:
            return 1.0
        try:
            shcore = ctypes.windll.shcore
            dpi_x = wintypes.UINT()
            dpi_y = wintypes.UINT()
            # MDT_EFFECTIVE_DPI = 0
            if shcore.GetDpiForMonitor(hmonitor, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)) == 0:
                return dpi_x.value / 96.0
        except Exception:
            pass
        return 1.0

    def _resolve_size_fractions(self, monitor, geometry):
        """把 user_size_override_dip 转成「占当前显示器工作区比例（0-1）」。

        新格式：user_size_override_dip 本身就是 (frac_w, frac_h)，直接返回。
        老格式：值是绝对 DIP（>1 的逻辑像素数），按当前显示器工作区换算成比例，
        并把换算结果写回 self.user_size_override_dip 以便下次直接命中。
        """
        try:
            frac_w, frac_h = self.user_size_override_dip
        except Exception:
            return None
        try:
            # 新格式：两个值都在 [0, 1]
            if 0.0 <= frac_w <= 1.0 and 0.0 <= frac_h <= 1.0:
                return float(frac_w), float(frac_h)
        except (TypeError, ValueError):
            return None
        # 老格式：按当前显示器工作区换算
        ui_scale = max(1e-6, float(getattr(self, 'ui_scale', 1.0)))
        work_w_logical = max(1.0, float(monitor[2]) / ui_scale)
        work_h_logical = max(1.0, float(monitor[3]) / ui_scale)
        try:
            new_frac_w = max(0.0, min(1.0, float(frac_w) / work_w_logical))
            new_frac_h = max(0.0, min(1.0, float(frac_h) / work_h_logical))
        except (TypeError, ValueError):
            return None
        self.user_size_override_dip = (new_frac_w, new_frac_h)
        self.user_size_dirty = True
        try:
            self._save_window_position()
        except Exception:
            pass
        return new_frac_w, new_frac_h

    def _set_monitor_profile(self, monitor):
        geometry = _geometry_for_monitor(monitor)
        # 保留原有的 per-monitor UI 缩放策略。其它页面已经按该倍率正常工作，
        # Web 注入页的可读性在各自渲染函数中单独处理，不能在这里改变全局尺寸。
        ui_scale = geometry.ui_scale
        monitor_signature = (
            *monitor[:4],
            geometry.dpi,
        )
        monitor_changed = monitor_signature != getattr(
            self,
            "monitor_signature",
            None,
        )
        self.monitor_signature = monitor_signature
        scale_changed = ui_scale != getattr(self, "ui_scale", 1.0)
        if scale_changed:
            self.ui_scale = ui_scale
            self._apply_scaling()
            # 注意：不能 clear IconFactory._cache。
            # 已创建的 tk.Button/Label 持有旧 PhotoImage 的引用，一旦 cache
            # 被清空、Python 层失去引用，PhotoImage 被 GC 后 Tk 层 image
            # 失效，按钮图标会变空白（表现为右上角按钮消失）。
            # 改为只更新 scale，让后续新查询的图标用新尺寸生成；
            # 并手动刷新 title_bar 里初始化时创建、_render 不会重建的图标。
            try:
                self.icons.scale = self.ui_scale
            except Exception:
                pass
            try:
                self.title_bar_height = max(28, round(40 * self.ui_scale))
                self.title_bar.config(height=self.title_bar_height)
            except Exception:
                pass
            self._refresh_title_bar_icons()
        self.window_width = geometry.width
        self.min_window_height = geometry.min_height
        self.max_window_height = geometry.max_height
        self.target_window_height = geometry.height
        # 用户在工具 Tab 里手动拖边框改的尺寸：存的是「占当前显示器工作区的
        # 比例（0-1）」，跨屏时按相同比例应用，避免 200% 屏上窗口被放大一倍。
        # 老版本存的是绝对 DIP 值（>1 的数字），按比例语义兼容：第一次跨屏
        # 应用时按当前显示器工作区换算成比例并持久化回 state。
        if getattr(self, 'user_size_override_dip', None) and not getattr(self, 'is_resizing', False):
            frac_w, frac_h = self._resolve_size_fractions(monitor, geometry)
            work_w = int(monitor[2])
            work_h = int(monitor[3])
            new_w = int(round(work_w * frac_w))
            new_h = int(round(work_h * frac_h))
            new_w = max(geometry.min_width, min(new_w, geometry.max_width))
            new_h = max(geometry.min_height, min(new_h, geometry.max_height))
            if new_w != geometry.width or new_h != geometry.height:
                geometry = type(geometry)(
                    dpi=geometry.dpi, ui_scale=geometry.ui_scale,
                    width=new_w, height=new_h,
                    min_width=geometry.min_width,
                    max_width=geometry.max_width,
                    min_height=geometry.min_height,
                    max_height=geometry.max_height,
                )
                self.window_width = geometry.width
                self.min_window_height = geometry.min_height
                self.max_window_height = geometry.max_height
                self.target_window_height = geometry.height
                self.root.minsize(
                    min(int(350 * self.ui_scale), self.window_width),
                    self._minimum_window_height(),
                )
        try:
            root_width = int(self.root.winfo_width())
        except (AttributeError, TypeError, ValueError):
            root_width = 0
        if monitor_changed and root_width > 1:
            left, top, work_width, work_height = monitor[:4]
            x = max(
                left,
                min(
                    self.root.winfo_x(),
                    left + max(0, work_width - geometry.width),
                ),
            )
            y = max(
                top,
                min(
                    self.root.winfo_y(),
                    top + max(0, work_height - geometry.height),
                ),
            )
            _set_window_rect(
                _toplevel_window_handle(self.root),
                x,
                y,
                geometry.width,
                geometry.height,
            )
        if scale_changed:
            self._schedule_ui_rebuild()

    def _schedule_ui_rebuild(self):
        """延迟到下一帧事件循环再重建 UI，避免在拖动 / 缩放事件回调里直接
        destroy+rebuild Tk 组件导致的原生句柄失效闪退。

        多次触发会被合并为单次重建（_rebuild_pending 标志）。
        """
        # 拖动或正在缩放时，绝对不能在回调内销毁 shell；统一推后到下一帧。
        if getattr(self, 'is_dragging', False) or getattr(self, 'is_resizing', False):
            self._rebuild_pending = True
            return
        if getattr(self, '_rebuild_pending', False):
            return
        self._rebuild_pending = True

        def _do_rebuild():
            self._rebuild_pending = False
            # 如果重建前又开始拖动 / 缩放，再推后一帧。
            if getattr(self, 'is_dragging', False) or getattr(self, 'is_resizing', False):
                try:
                    self.root.after(20, _do_rebuild)
                except Exception:
                    pass
                self._rebuild_pending = True
                return
            try:
                self._rebuild_ui_for_scale()
            except Exception:
                pass

        try:
            self.root.after_idle(_do_rebuild)
        except Exception:
            # root 已经被销毁时（关闭流程中），直接放弃重建。
            self._rebuild_pending = False

    def _rebuild_ui_for_scale(self):
        if not hasattr(self, "shell") or not self.shell.winfo_exists():
            return
        raw_input = ""
        input_fg = "#8a94a6"
        try:
            raw_input = self.input_box.get("1.0", "end-1c")
            input_fg = self.input_box.cget("fg")
        except Exception:
            pass
        # 保存当前 status 文字 + 颜色。重建后会用新创建的 status_label 替换，
        # 不保存就会回退到 _build_ui 的占位文字「正在连接 AideLink 服务...」，
        # 用户跨屏切档后看起来像「一直正在连接」。
        saved_status = getattr(self, "status_detail", "") or ""
        saved_color = "#657084"
        try:
            if getattr(self, "status_label", None) is not None:
                saved_color = self.status_label.cget("fg")
        except Exception:
            pass
        self.shell.destroy()
        self._build_ui()
        if raw_input:
            self.input_box.delete("1.0", "end")
            self.input_box.insert("1.0", raw_input)
            self.input_box.config(fg=input_fg)
        # 重建后的 widget 实例需要重新填充模型内容（IDE 列表 / 任务列表 / 状态）。
        # _render 末尾会 _set_status("")，所以这里先 render 再恢复旧 status。
        if getattr(self, "current_model", None):
            try:
                self._render(self.current_model)
            except Exception:
                pass
        # 标题栏额度控件也随 shell 一起被销毁，必须从应用状态恢复。
        if getattr(self, "current_quota", None):
            try:
                self._render_codex_quota(self.current_quota)
            except Exception:
                pass
        if saved_status:
            try:
                self._set_status(saved_status, saved_color)
            except Exception:
                pass

    def _refresh_title_bar_icons(self):
        """切换显示器档位后，刷新 title_bar 里初始化时创建、_render 不重建的图标。

        _render 会重建 capability_frame 和 send_btn 的图标，但 title_bar 里的
        compact/pin/close/chevron 按钮只在 _build_ui 时创建一次，需要手动刷新 image。
        """
        self._sync_compact_button()
        try:
            self.top_btn.config(image=self.icons.get("pin", 16, "#0867f2" if self.is_topmost else "#657084"))
        except Exception:
            pass
        try:
            self.close_btn.config(image=self.icons.get("x", 16, "#263246"))
        except Exception:
            pass
        try:
            self.chevron_label.config(image=self.icons.get("chevron_down", 13))
        except Exception:
            pass

    def _sync_compact_button(self):
        button = getattr(self, "compact_btn", None)
        if button is None:
            return
        try:
            icon_name = "expand" if getattr(self, "compact_mode", False) else "minus"
            button.config(image=self.icons.get(icon_name, 16, "#263246"))
        except Exception:
            pass

    def _apply_scaling(self):
        """Apply the target monitor's real DPI to Tk font rendering."""
        try:
            self.root.tk.call(
                "tk",
                "scaling",
                self.ui_scale * 96.0 / 72.0,
            )
        except Exception:
            pass

    def _apply_monitor_layout(self):
        monitor = self._monitor_work_area_at(
            self.root.winfo_x() + self.root.winfo_width() // 2,
            self.root.winfo_y() + 20,
        )
        previous = (self.window_width, self.min_window_height, self.max_window_height)
        self._set_monitor_profile(monitor)
        changed = previous != (self.window_width, self.min_window_height, self.max_window_height)
        self.root.minsize(
            min(int(350 * self.ui_scale), self.window_width),
            self._minimum_window_height(),
        )
        # 拖动 / 缩放时跳过 _render，避免 self.root.geometry(...) 把用户尺寸打回原形。
        if (
            changed
            and self.current_model
            and not getattr(self, 'is_dragging', False)
            and not getattr(self, 'is_resizing', False)
        ):
            self._render(self.current_model)
        return changed

    def _save_window_position(self):
        fields = {
            "x": self.root.winfo_x(),
            "y": self.root.winfo_y(),
        }
        if getattr(self, 'user_size_dirty', False) and getattr(self, 'user_size_override_dip', None):
            fields["width_frac"] = self.user_size_override_dip[0]
            fields["height_frac"] = self.user_size_override_dip[1]
            self.user_size_dirty = False
        self._update_window_state(**fields)

    @staticmethod
    def _read_window_state():
        try:
            state = json.loads(WINDOW_STATE_FILE.read_text(encoding="utf-8"))
            return state if isinstance(state, dict) else {}
        except Exception:
            return {}

    @classmethod
    def _update_window_state(cls, **fields):
        try:
            state = cls._read_window_state()
            state.update(fields)
            WINDOW_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            temporary = WINDOW_STATE_FILE.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(state, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(temporary, WINDOW_STATE_FILE)
        except Exception:
            pass

    def _schedule_input_draft_save(self):
        if self.input_draft_after_id is not None:
            self.root.after_cancel(self.input_draft_after_id)
        self.input_draft_after_id = self.root.after(150, self._save_input_draft)

    def _save_input_draft(self):
        self.input_draft_after_id = None
        if not hasattr(self, "input_box"):
            return
        self._update_window_state(
            input_draft=self._input_text(),
            active_tab=getattr(self, "active_tab", "create"),
            compact_mode=bool(getattr(self, "compact_mode", False)),
            prompt_task_type=getattr(self, "prompt_task_type", "unspecified"),
            prompt_component_name=getattr(self, "prompt_component_name", ""),
            prompt_component_location=getattr(self, "prompt_component_location", ""),
            prompt_component_ref=getattr(self, "prompt_component_ref", {}),
            component_pools=getattr(self, "component_pools", {}),
        )

    def _restore_input_draft(self):
        state = self._read_window_state()
        draft = str(state.get("input_draft") or "")
        restored_tab = str(state.get("active_tab") or "")
        if restored_tab in {"create", "manage", "web", "tools"}:
            self.active_tab = restored_tab
        self.compact_mode = state.get("compact_mode") is True
        self._sync_compact_button()
        restored_type = str(state.get("prompt_task_type") or "")
        if restored_type in {key for key, _label in PROMPT_TASK_TYPES}:
            self.prompt_task_type = restored_type
        self.prompt_component_name = str(state.get("prompt_component_name") or "").strip()
        self.prompt_component_location = str(
            state.get("prompt_component_location") or ""
        ).strip()
        self.prompt_component_ref = dict(state.get("prompt_component_ref") or {})
        self.component_pools = dict(state.get("component_pools") or {})
        if draft:
            self._set_input_text(draft)
            self.input_box.mark_set("insert", "end-1c")

    def _ensure_window_visible(self, window_height):
        left, top, screen_width, screen_height = self._monitor_work_area_at(
            self.root.winfo_x() + self.root.winfo_width() // 2,
            self.root.winfo_y() + 20,
        )[:4]
        x = max(left, min(self.root.winfo_x(), left + max(0, screen_width - self.window_width)))
        y = max(top, min(self.root.winfo_y(), top + max(0, screen_height - window_height)))
        if (x, y) != (self.root.winfo_x(), self.root.winfo_y()):
            self.root.geometry(f"+{x}+{y}")

    def toggle_resize_mode(self):
        self.resize_mode = not getattr(self, 'resize_mode', False)
        if getattr(self, 'resize_mode', False):
            # 重要：Motion / ButtonPress-1 / B1-Motion / ButtonRelease-1 这些序列
            # 上还绑着标题栏拖动逻辑，不能用 unbind() 全清（会把标题栏拖动也
            # 卸载，导致退出 resize 模式后无法拖动窗口，只能重启浮窗）。
            # resize 处理器内部已经用 resize_mode / is_resizing 做门控，
            # 直接复用同一组绑定即可。
            self.root.bind("<Motion>", self._on_resize_hover, add="+")
            self.root.bind("<ButtonPress-1>", self._on_resize_click, add="+")
            self.root.bind("<B1-Motion>", self._on_resize_motion, add="+")
            self.root.bind("<ButtonRelease-1>", self._on_resize_release, add="+")
            self.root.bind("<Escape>", self._exit_resize_from_escape, add="+")
            self._set_status("把鼠标移到浮窗边缘，按住拖动调整大小，按 Esc 退出", "#0867f2")
        else:
            # 退出 resize 模式：清理状态、光标复位、底部提示文字清空。
            # 共享序列的绑定保持不变，依靠 resize_mode / is_resizing 标志让
            # resize 处理器成为 no-op。
            try:
                self.root.config(cursor="")
            except Exception:
                pass
            self.is_resizing = False
            self.resize_edge = None
            self.resize_origin = None
            try:
                self._set_status("")
            except Exception:
                pass
        self._sync_resize_button()

    def _exit_resize_from_escape(self, _event=None):
        if getattr(self, 'resize_mode', False):
            self.toggle_resize_mode()

    # 命中区常量：与 Win32 HTLEFT/HTRIGHT/HTTOP/HTBOTTOM/HT* 相同数值
    HT_LEFT = 10
    HT_RIGHT = 11
    HT_TOP = 12
    HT_TOPLEFT = 13
    HT_TOPRIGHT = 14
    HT_BOTTOM = 15
    HT_BOTTOMLEFT = 16
    HT_BOTTOMRIGHT = 17

    def _edge_at(self, x_root, y_root):
        try:
            win_x = self.root.winfo_rootx()
            win_y = self.root.winfo_rooty()
            win_w = self.root.winfo_width()
            win_h = self.root.winfo_height()
        except Exception:
            return None
        edge = max(4, int(round(6 * max(1.0, self.ui_scale))))
        on_left = (x_root - win_x) <= edge
        on_right = (win_x + win_w - x_root) <= edge
        on_top = (y_root - win_y) <= edge
        on_bottom = (win_y + win_h - y_root) <= edge
        if on_top and on_left:
            return self.HT_TOPLEFT
        if on_top and on_right:
            return self.HT_TOPRIGHT
        if on_bottom and on_left:
            return self.HT_BOTTOMLEFT
        if on_bottom and on_right:
            return self.HT_BOTTOMRIGHT
        if on_left:
            return self.HT_LEFT
        if on_right:
            return self.HT_RIGHT
        if on_top:
            return self.HT_TOP
        if on_bottom:
            return self.HT_BOTTOM
        return None

    def _on_resize_hover(self, event):
        if not getattr(self, 'resize_mode', False):
            return
        edge = self._edge_at(event.x_root, event.y_root)
        cursor = {
            self.HT_LEFT: "sb_h_double_arrow",
            self.HT_RIGHT: "sb_h_double_arrow",
            self.HT_TOP: "sb_v_double_arrow",
            self.HT_BOTTOM: "sb_v_double_arrow",
            self.HT_TOPLEFT: "size_nw_se",
            self.HT_TOPRIGHT: "size_ne_sw",
            self.HT_BOTTOMLEFT: "size_ne_sw",
            self.HT_BOTTOMRIGHT: "size_nw_se",
        }.get(edge, "")
        try:
            self.root.config(cursor=cursor)
        except Exception:
            pass

    def _on_resize_click(self, event):
        if not getattr(self, 'resize_mode', False):
            return
        edge = self._edge_at(event.x_root, event.y_root)
        if edge is None:
            return
        # 进入手动 resize：记录起始几何，鼠标移动时根据 edge 方向调整窗口尺寸。
        try:
            win_x = self.root.winfo_x()
            win_y = self.root.winfo_y()
            win_w = self.root.winfo_width()
            win_h = self.root.winfo_height()
        except Exception:
            return "break"
        # 限制最大尺寸到当前显示器工作区。
        try:
            monitor = self._monitor_work_area_at(
                win_x + win_w // 2, win_y + 20
            )
            max_w = max(int(280 * self.ui_scale), int(monitor[2]))
            max_h = max(int(180 * self.ui_scale), int(monitor[3]))
        except Exception:
            max_w = win_w
            max_h = win_h
        self.is_resizing = True
        self.resize_edge = edge
        self.resize_origin = {
            "mouse_x": event.x_root,
            "mouse_y": event.y_root,
            "win_x": win_x,
            "win_y": win_y,
            "win_w": win_w,
            "win_h": win_h,
            "max_w": max_w,
            "max_h": max_h,
        }
        return "break"

    def _on_resize_motion(self, event):
        if not getattr(self, 'is_resizing', False):
            return
        origin = getattr(self, 'resize_origin', None)
        edge = getattr(self, 'resize_edge', None)
        if not origin or edge is None:
            return
        dx = event.x_root - origin['mouse_x']
        dy = event.y_root - origin['mouse_y']
        # 最小尺寸：350 x 200 DIP，换算到当前 DPI
        try:
            min_w = max(int(280 * self.ui_scale), int(350 * self.ui_scale))
            min_h = max(int(180 * self.ui_scale), int(200 * self.ui_scale))
        except Exception:
            min_w, min_h = 280, 180
        max_w = origin['max_w']
        max_h = origin['max_h']
        x = origin['win_x']
        y = origin['win_y']
        w = origin['win_w']
        h = origin['win_h']
        # 根据命中的 edge / corner 决定哪些边参与调整。
        if edge in (self.HT_LEFT, self.HT_TOPLEFT, self.HT_BOTTOMLEFT):
            new_x = origin['win_x'] + dx
            new_w = origin['win_w'] - dx
            if new_w < min_w:
                new_w = min_w
                new_x = origin['win_x'] + (origin['win_w'] - min_w)
            elif new_w > max_w:
                new_w = max_w
                new_x = origin['win_x'] + (origin['win_w'] - max_w)
            x, w = new_x, int(new_w)
        if edge in (self.HT_RIGHT, self.HT_TOPRIGHT, self.HT_BOTTOMRIGHT):
            new_w = origin['win_w'] + dx
            new_w = max(min_w, min(int(new_w), max_w))
            w = int(new_w)
        if edge in (self.HT_TOP, self.HT_TOPLEFT, self.HT_TOPRIGHT):
            new_y = origin['win_y'] + dy
            new_h = origin['win_h'] - dy
            if new_h < min_h:
                new_h = min_h
                new_y = origin['win_y'] + (origin['win_h'] - min_h)
            elif new_h > max_h:
                new_h = max_h
                new_y = origin['win_y'] + (origin['win_h'] - max_h)
            y, h = new_y, int(new_h)
        if edge in (self.HT_BOTTOM, self.HT_BOTTOMLEFT, self.HT_BOTTOMRIGHT):
            new_h = origin['win_h'] + dy
            new_h = max(min_h, min(int(new_h), max_h))
            h = int(new_h)
        try:
            _set_window_rect(
                _toplevel_window_handle(self.root),
                x,
                y,
                w,
                h,
            )
        except Exception:
            pass
        # 同步窗口当前的窗口宽高变量，供 save 时读取 DIP。
        self.window_width = w
        self.target_window_height = h

    def _on_resize_release(self, _event):
        if not getattr(self, 'is_resizing', False):
            return
        # 落盘「占当前显示器工作区的比例（0-1）」，跨屏时按相同比例应用，
        # 避免 200% 屏上窗口被乘 ui_scale 放大一倍。
        try:
            w = int(self.root.winfo_width())
            h = int(self.root.winfo_height())
            monitor = self._monitor_work_area_at(
                self.root.winfo_x() + w // 2,
                self.root.winfo_y() + 20,
            )
            work_w = max(1, int(monitor[2]))
            work_h = max(1, int(monitor[3]))
            self.user_size_override_dip = (
                max(0.0, min(1.0, w / work_w)),
                max(0.0, min(1.0, h / work_h)),
            )
            self.user_size_dirty = True
            self._save_window_position()
        except Exception:
            pass
        self.is_resizing = False
        self.resize_edge = None
        self.resize_origin = None


    def _sync_resize_button(self):
        """resize 模式切换时刷新按钮外观。

        之前用 btn.delete("all") + 重新画 rect + itemconfigure 旧 _text_item，
        但 delete("all") 已经把 text/image 删掉了，itemconfigure 落到不存在的
        item 上静默失败 -> 按钮变空白。改为原地 itemconfigure 已有的 items。
        """
        btn = getattr(self, "resize_button", None)
        if btn is None or not btn.winfo_exists():
            return
        active = getattr(self, 'resize_mode', False)
        fill = "#e9f1ff" if active else "#ffffff"
        outline = "#0867f2" if active else "#dbe2ea"
        fg = "#0867f2" if active else "#3f4d63"
        # 圆角矩形：先尝试原地更新，shape_item 不存在时（如首次调用）才画一个。
        shape = getattr(btn, "_shape_item", None)
        if shape is not None:
            try:
                btn.itemconfigure(shape, fill=fill, outline=outline)
            except Exception:
                shape = None
        if shape is None:
            radius = getattr(btn, "_radius", 10) or 10
            try:
                width = int(btn.cget("width"))
                height = int(btn.cget("height"))
            except Exception:
                width, height = 120, 28
            btn._shape_item = self._draw_round_rect(
                btn, 1, 1, width - 1, height - 1, radius,
                fill=fill, outline=outline, width=1,
            )
        # 文字：原地改 fill，保留原 item 不重建（避免闪烁/空白）
        text_item = getattr(btn, "_text_item", None)
        if text_item is not None:
            try:
                btn.itemconfigure(text_item, fill=fg)
            except Exception:
                pass
        # 图标：用当前 fg 重新生成并替换已有 image item 的 image 属性
        name = getattr(btn, "_icon_name", None)
        if name:
            try:
                icon = self.icons.get(name, getattr(btn, "_icon_size", 14), fg)
                btn._icon_image = icon
                items = btn.find_all()
                image_items = [item for item in items if btn.type(item) == "image"]
                for item in image_items:
                    btn.itemconfigure(item, image=icon)
            except Exception:
                pass





    def toggle_topmost(self):
        self.is_topmost = not self.is_topmost
        self._apply_contextual_topmost()
        self.top_btn.config(image=self.icons.get("pin", 18, "#0867f2" if self.is_topmost else "#657084"))

    def _apply_contextual_topmost(self):
        should_pin = False
        if self.is_topmost:
            ides = (getattr(self, "current_model", {}) or {}).get("ides", [])
            if _is_foreground_ide(ides):
                should_pin = True
            else:
                # 点击浮窗自身时不要先撤销置顶。否则下一次点击 IDE 会经历
                # “浮窗落到后面 -> 识别到 IDE -> 再置顶”的可见闪烁。
                try:
                    float_hwnd = int(_toplevel_window_handle(self.root) or 0)
                except (TypeError, ValueError, AttributeError):
                    float_hwnd = 0
                if float_hwnd and _foreground_window_handle() == float_hwnd:
                    should_pin = getattr(self, "_contextual_topmost_active", False)
        self._contextual_topmost_active = should_pin
        # 对相同值反复调用 Tk -topmost 会让 Windows 重排 Z 序；在跨屏后
        # 点击 IDE 时表现为窗口短暂隐藏再出现。只在有效状态变化时写入。
        if should_pin != getattr(self, "_applied_topmost", None):
            try:
                self.root.attributes("-topmost", should_pin)
                self._applied_topmost = should_pin
            except Exception:
                pass
        return should_pin

    def _sync_contextual_topmost(self):
        self._apply_contextual_topmost()
        self._follow_single_ide_monitor()
        try:
            self.root.after(500, self._sync_contextual_topmost)
        except Exception:
            pass

    def _follow_single_ide_monitor(self):
        """Move to the IDE's monitor only when exactly one IDE is running."""
        if (
            os.name != "nt"
            or getattr(self, "is_dragging", False)
            or getattr(self, "is_resizing", False)
        ):
            return False
        ides = (getattr(self, "current_model", {}) or {}).get("ides", [])
        running = [ide for ide in ides if ide.get("running") and ide.get("path")]
        if len(running) != 1:
            return False
        ide_rect = _ide_window_rect(running[0]["path"])
        if not ide_rect:
            return False
        ide_x = (ide_rect[0] + ide_rect[2]) // 2
        ide_y = (ide_rect[1] + ide_rect[3]) // 2
        target_monitor = self._monitor_work_area_at(ide_x, ide_y)
        current_monitor = self._monitor_work_area_at(
            self.root.winfo_x() + self.root.winfo_width() // 2,
            self.root.winfo_y() + self.root.winfo_height() // 2,
        )
        if tuple(target_monitor[:4]) == tuple(current_monitor[:4]):
            return False

        current_x_range = max(1, current_monitor[2] - self.root.winfo_width())
        current_y_range = max(1, current_monitor[3] - self.root.winfo_height())
        x_ratio = (self.root.winfo_x() - current_monitor[0]) / current_x_range
        y_ratio = (self.root.winfo_y() - current_monitor[1]) / current_y_range
        x_ratio = max(0.0, min(1.0, x_ratio))
        y_ratio = max(0.0, min(1.0, y_ratio))

        self._set_monitor_profile(target_monitor)
        width = self.window_width
        height = self.target_window_height
        target_x_range = max(0, target_monitor[2] - width)
        target_y_range = max(0, target_monitor[3] - height)
        x = target_monitor[0] + round(target_x_range * x_ratio)
        y = target_monitor[1] + round(target_y_range * y_ratio)
        _set_window_rect(
            _toplevel_window_handle(self.root), x, y, width, height
        )
        self._save_window_position()
        return True

    def close(self):
        self._save_input_draft()
        self._save_window_position()
        self._stop_quota_poll()
        self._disable_file_drop()
        self.root.destroy()

    def activate(self):
        self.root.deiconify()
        self.root.lift()
        self._apply_contextual_topmost()

    def activate_focus(self):
        """置顶浮窗并把键盘焦点收到输入框。

        派发成功后由 dispatch_task 延迟触发（经信号服务 activate_focus 命令）。
        目的：让目标 IDE 失去前台（但仍可见、不最小化）→ IDE 完成时弹 Windows toast
        （被 watcher 捕获→pending_test），同时 App 端 HWND 截图监控不受影响。
        focus_force 在别的进程占前台时可能失败，故用 Win32 SetForegroundWindow +
        AttachThreadInput 兜底（实测有效）。
        """
        self.activate()
        try:
            self.input_box.focus_set()
            self.root.focus_force()
        except Exception:
            pass
        if os.name != "nt":
            return
        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            hwnd = self.root.winfo_id()
            # overrideredirect 窗口 winfo_id 通常即顶层 HWND；取祖先兜底
            try:
                root_hwnd = user32.GetAncestor(hwnd, 2)  # GA_ROOT=2
                if root_hwnd:
                    hwnd = root_hwnd
            except Exception:
                pass
            fg = user32.GetForegroundWindow()
            if fg == hwnd:
                return
            fg_tid = user32.GetWindowThreadProcessId(fg, None)
            cur_tid = kernel32.GetCurrentThreadId()
            attached = False
            if fg_tid and fg_tid != cur_tid:
                attached = user32.AttachThreadInput(cur_tid, fg_tid, True)
            try:
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.SetForegroundWindow(hwnd)
                user32.BringWindowToTop(hwnd)
            finally:
                if attached:
                    user32.AttachThreadInput(cur_tid, fg_tid, False)
            # 抢到前台后再聚焦输入框，确保键盘输入落到输入框
            self.root.after(60, lambda: self._safe_focus_input())
        except Exception:
            pass

    def _safe_focus_input(self):
        try:
            self.input_box.focus_set()
        except Exception:
            pass

    def _start_signal_server(self):
        def _serve():
            server = None
            try:
                # The previous process may release the loopback port slightly
                # after its window disappears. Retry so the fresh process never
                # loses tray control permanently.
                for _attempt in range(30):
                    candidate = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    candidate.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    try:
                        candidate.bind(("127.0.0.1", SHOW_SIGNAL_PORT))
                        server = candidate
                        break
                    except OSError:
                        candidate.close()
                        time.sleep(0.1)
                if server is None:
                    return
                server.listen(2)
                while True:
                    conn, _addr = server.accept()
                    with conn:
                        data = conn.recv(32)
                        command = data.strip()
                        if command == b"close":
                            self._post_ui(self.close)
                            return
                        if command == b"activate":
                            self._post_ui(self.activate)
                        if command == b"activate_focus":
                            self._post_ui(self.activate_focus)
                        if command == b"reload_web_targets":
                            self._post_ui(self.reload_web_targets)
            except OSError:
                return
            finally:
                if server is not None:
                    try:
                        server.close()
                    except Exception:
                        pass

        threading.Thread(target=_serve, daemon=True, name="AideLinkFloatingWindowSignal").start()

    def open_settings(self):
        webbrowser.open(f"{BRIDGE_URL.rstrip('/')}/settings.html")

    def reload_web_targets(self):
        self.web_targets = self._load_web_targets()
        if not any(item.get("id") == self.selected_target_id for item in self.web_targets):
            self.selected_target_id = self.web_targets[0].get("id") if self.web_targets else None
        self._render(self.current_model)
        self._set_status("🎯 网页目标已标定并通过自动聚焦验证", "#239957", 3500)

    def open_project_management(self):
        webbrowser.open(f"{BRIDGE_URL.rstrip('/')}/?page=tasks")

    def run(self):
        self.root.mainloop()


def open_floating_window():
    script = Path(__file__).resolve()
    subprocess.Popen(
        [str(Path(sys.executable)), str(script)],
        cwd=str(script.parent),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )


def send_window_signal(command="activate", timeout=0.5):
    try:
        with socket.create_connection(("127.0.0.1", SHOW_SIGNAL_PORT), timeout=timeout) as client:
            client.sendall(command.encode("ascii"))
        return True
    except OSError:
        return False


def close_floating_window(timeout=0.5):
    return send_window_signal("close", timeout=timeout)


def main():
    _enable_dpi_awareness()
    _install_window_exception_logger()
    # 启用 faulthandler，把原生层崩溃（ctypes segfault）写到 stderr/日志，
    # 便于排查拖动跨 DPI 屏闪退等无 Python traceback 的问题。
    try:
        import faulthandler
        faulthandler.enable()
    except Exception:
        pass
    instance = SingleInstance()
    if not instance.acquire():
        send_window_signal("activate")
        return 0
    try:
        app = FloatingWindowApp()
        app.run()
        return 0
    finally:
        instance.release()


if __name__ == "__main__":
    raise SystemExit(main())
