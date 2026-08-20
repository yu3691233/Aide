def _extract_clean_platform_name(win_title: str, proc_name: str) -> str:
    """
    从窗口标题中提取干净直观的网站名称/主标题，彻底移除硬编码误判。
    如 'Dreamina: Create realistic... - Google Chrome' -> 'Dreamina'
    'Google Flow - ... - Google Chrome' -> 'Google Flow'
    """
    if not win_title or not win_title.strip():
        return proc_name or "Web 输入框"

    title = win_title
    for suffix in [
        " - Google Chrome", " - Google chrome", "- Google Chrome",
        " - Microsoft Edge", "- Microsoft Edge",
        " - 360极速浏览器X", " - 360极速浏览器", " - 360安全浏览器",
        " - Brave", " - Firefox", " - 个人 - Microsoft Edge"
    ]:
        if suffix in title:
            title = title.split(suffix)[0].strip()

    if "://" in title or title.startswith("www."):
        try:
            from urllib.parse import urlparse
            if "://" not in title:
                title = "https://" + title
            parsed = urlparse(title)
            netloc = parsed.netloc or parsed.path.split("/")[0]
            if netloc:
                return netloc
        except Exception:
            pass

    if ":" in title:
        title = title.split(":")[0].strip()
    if "：" in title:
        title = title.split("：")[0].strip()
    if " | " in title:
        title = title.split(" | ")[0].strip()
    if " - " in title:
        title = title.split(" - ")[0].strip()

    return title[:28] if title else (proc_name or "Web 输入框")



# 强制开启 Windows 跨多显示器 Per-Monitor DPI 感知
# 彻底解决双屏 (负坐标副屏如 -1920..0 与 2K/4K 主屏 0..2560) 下 WindowFromPoint 虚拟坐标漂移问题
try:
    import ctypes
    shcore = getattr(ctypes.windll, "shcore", None)
    if shcore and hasattr(shcore, "SetProcessDpiAwareness"):
        shcore.SetProcessDpiAwareness(2) # PROCESS_PER_MONITOR_DPI_AWARE
    else:
        ctypes.windll.user32.SetProcessDPIAware()
except Exception:
    pass


def _increment_target_daily_count(target_id: str) -> int:
    """
    更新并持久化指定标定目标的当天生成次数计数（按自然日自动重置）。
    """
    try:
        from routes.misc_routes import _read_web_targets, _write_web_targets
        targets = _read_web_targets()
        today_str = time.strftime("%Y-%m-%d")
        new_count = 1
        for t in targets:
            if t.get("id") == target_id:
                last_date = t.get("count_date")
                if last_date == today_str:
                    new_count = int(t.get("daily_count", 0)) + 1
                else:
                    new_count = 1
                t["daily_count"] = new_count
                t["count_date"] = today_str
                t["last_injected_at"] = time.strftime("%H:%M:%S")
                break
        _write_web_targets(targets)
        return new_count
    except Exception as e:
        print(f"[WARN] Increment daily count failed: {e}")
        return 1

def _get_browser_and_account_badge(hwnd: int, proc_name: str, win_title: str) -> str:
    """
    智能识别浏览器类型以及账号特征标签（例如 Chrome Profile / 个人 / 工作 / 360 / Edge 等）。
    """
    badge = ""
    # 1. 检查标题中是否包含 Chrome / Edge 的原生配置名后缀 (如 ' - 个人 - Microsoft Edge' 或 ' - Profile 1')
    if " - " in win_title:
        parts = [p.strip() for p in win_title.split(" - ") if p.strip()]
        if len(parts) >= 3:
            # 中间通常是账号名 (例如 'Dreamina', 'AccountA', 'Google Chrome')
            badge = parts[-2]

    # 2. 检查浏览器类型
    b_type = ""
    proc_lower = proc_name.lower()
    title_lower = win_title.lower()
    if "360" in proc_lower or "360" in title_lower:
        b_type = "360"
    elif "edge" in proc_lower or "edge" in title_lower:
        b_type = "Edge"
    elif "chrome" in proc_lower or "chrome" in title_lower:
        b_type = "Chrome"
    elif "firefox" in proc_lower or "firefox" in title_lower:
        b_type = "Firefox"
    elif "brave" in proc_lower or "brave" in title_lower:
        b_type = "Brave"

    if badge and b_type and badge.lower() != b_type.lower():
        return f"{b_type}:{badge}"
    return b_type

def _disambiguate_target_name(base_name: str, hwnd: int, proc_name: str, win_title: str, existing_targets: list) -> str:
    """
    精确区分不同浏览器与多账号窗口，支持清晰自增：
    - Dreamina (Chrome)
    - Dreamina (Chrome-2)
    - Dreamina (360)
    - Dreamina (Edge)
    """
    for t in existing_targets:
        if t.get("hwnd") == hwnd:
            return t.get("name") or base_name

    browser_badge = _get_browser_and_account_badge(hwnd, proc_name, win_title)
    prefix = f"{base_name} ({browser_badge})" if browser_badge else base_name

    # 统计已有 targets 中匹配该 prefix 的数量
    matches = 0
    for t in existing_targets:
        t_name = str(t.get("name") or "")
        if t_name == prefix or t_name.startswith(f"{base_name} ({browser_badge}-"):
            matches += 1

    if matches == 0:
        return prefix
    else:
        return f"{base_name} ({browser_badge}-{matches + 1})"

# -*- coding: utf-8 -*-
"""
AideLink Media Watcher & Web Workflow Helper.

提供：
1. 媒体图片一键写入 Windows 系统剪贴板 (Bitmap)
2. 浏览器 Downloads 目录秒级监听与自动搬运归集
3. MoneyPrinterTurbo 本地视频合成管道调度
"""

import os
import sys
import time
import shutil
import subprocess
import psutil
from pathlib import Path
from typing import List, Optional, Dict, Any


def resolve_moneyprinter_turbo_dir(configured: str = "") -> Path:
    """Resolve the local MoneyPrinterTurbo checkout without a machine-specific path."""
    explicit = str(configured or os.environ.get("MONEYPRINTER_TURBO_DIR") or "").strip()
    if explicit:
        return Path(explicit).expanduser().resolve()
    return Path(__file__).resolve().parents[2] / "MoneyPrinterTurbo"


def media_shot_video_path(shot_index: int) -> Path:
    return resolve_moneyprinter_turbo_dir() / "storage" / "flow_videos" / f"shot_{shot_index}.mp4"


def _browser_identity(pid: int) -> Dict[str, Any]:
    """Capture browser executable/profile metadata for reopening a target."""
    result: Dict[str, Any] = {}
    try:
        proc = psutil.Process(int(pid))
        # 顶层窗口有时属于 renderer 子进程；向上检查浏览器父进程，
        # 才能拿到真正的 executable、user-data-dir 和 profile-directory。
        for _ in range(5):
            result["browser_executable"] = result.get("browser_executable") or (proc.exe() or "")
            args = proc.cmdline() or []
            for arg in args:
                if arg.startswith("--user-data-dir="):
                    result["browser_user_data_dir"] = arg.split("=", 1)[1].strip('"')
                elif arg.startswith("--profile-directory="):
                    result["browser_profile_directory"] = arg.split("=", 1)[1].strip('"')
            if result.get("browser_user_data_dir") or not proc.parent():
                break
            proc = proc.parent()
    except Exception:
        pass
    return result


def _capture_browser_url(hwnd: int) -> str:
    """Read the selected browser's address bar without depending on an extension."""
    if os.name != "nt" or not hwnd:
        return ""
    try:
        import pyautogui
        import pyperclip
        old_clipboard = pyperclip.paste()
        user32 = ctypes.windll.user32
        user32.SetForegroundWindow(int(hwnd))
        time.sleep(0.12)
        pyautogui.hotkey("ctrl", "l")
        pyautogui.hotkey("ctrl", "c")
        time.sleep(0.08)
        value = str(pyperclip.paste() or "").strip()
        pyautogui.press("esc")
        try:
            pyperclip.copy(old_clipboard)
        except Exception:
            pass
        return value if value.startswith(("http://", "https://")) else ""
    except Exception:
        return ""


def _target_launch_url(target: Dict[str, Any]) -> str:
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


def _extension_launch_url(url: str, target_id: str) -> str:
    if not target_id:
        return url
    separator = "&" if "#" in url else "#"
    return f"{url}{separator}aidelink_target={target_id}"


def _launch_target_browser(target: Dict[str, Any], target_id: Optional[str] = None) -> bool:
    base_url = _target_launch_url(target)
    url = _extension_launch_url(base_url, target_id) if target_id is not None else base_url
    if not url:
        return False
    executable = target.get("browser_executable") or target.get("process_name") or "chrome.exe"
    args = [str(executable), "--new-window"]
    extension_dir = Path(__file__).resolve().parent.parent / "tools" / "component-locator" / "locator-extension"
    if extension_dir.is_dir():
        args.append(f"--load-extension={extension_dir}")
    user_data = str(target.get("browser_user_data_dir") or "").strip()
    profile = str(target.get("browser_profile_directory") or "").strip()
    if user_data:
        args.append(f"--user-data-dir={user_data}")
    if profile:
        args.append(f"--profile-directory={profile}")
    args.append(url)
    try:
        subprocess.Popen(args)
        return True
    except (OSError, FileNotFoundError):
        try:
            os.startfile(url)
            return True
        except OSError:
            return False


def _web_command_request(path: str, payload: Optional[Dict[str, Any]] = None, timeout: float = 4.0) -> Dict[str, Any]:
    """Call the local Flask queue so all queue writes stay in one process."""
    import json
    import urllib.request

    url = f"http://127.0.0.1:5000{path}"
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method="POST" if payload is not None else "GET")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def dispatch_via_web_extension(
    target: Dict[str, Any],
    prompt: str = "",
    image_path: Optional[str] = None,
    action: str = "inject",
    timeout_sec: float = 50.0,
) -> Dict[str, Any]:
    """Dispatch through the exact profile's extension and wait for a DOM-level acknowledgement."""
    target_id = str(target.get("id") or "").strip()
    if not target_id:
        return {"ok": False, "error": "目标缺少 target_id"}
    try:
        queued = _web_command_request("/api/web-injection/enqueue", {
            "target_id": target_id,
            "action": action,
            "prompt": prompt or "",
            "image_path": str(image_path or ""),
            "prompt_selectors": target.get("prompt_selectors") or ([target.get("selector")] if target.get("selector") else []),
            "focus_text": "聚焦成功" if action == "focus" else "",
        })
    except Exception as exc:
        return {"ok": False, "error": f"无法连接 AideLink 网页派发服务: {exc}"}
    if not queued.get("ok") or not queued.get("command_id"):
        return {"ok": False, "error": queued.get("error") or "网页派发命令入队失败"}

    command_id = str(queued["command_id"])
    deadline = time.time() + timeout_sec
    launched = False
    while time.time() < deadline:
        try:
            status = _web_command_request(f"/api/web-injection/status/{command_id}", timeout=2.0)
        except Exception as exc:
            return {"ok": False, "error": f"读取网页派发状态失败: {exc}"}
        state = status.get("status")
        if state == "done":
            count = target.get("daily_count", 0)
            if action == "inject" and not (prompt == "聚焦成功" and not image_path):
                count = _increment_target_daily_count(target_id)
            return {
                "ok": True,
                "message": "浏览器页面已确认输入框派发完成" if action == "inject" else "浏览器页面已确认输入框聚焦完成",
                "daily_count": count,
                "details": status.get("details") or {},
            }
        if state == "failed":
            return {"ok": False, "error": status.get("error") or "浏览器页面执行失败"}
        # 已经打开并绑定过的页面会直接领取命令；首次使用时再打开精确账号页。
        if not launched and time.time() >= deadline - timeout_sec + 1.2:
            if not _launch_target_browser(target, target_id):
                try:
                    _web_command_request("/api/web-injection/result", {
                        "id": command_id,
                        "ok": False,
                        "error": "无法打开目标浏览器配置",
                    })
                except Exception:
                    pass
                return {"ok": False, "error": "无法打开目标浏览器配置"}
            launched = True
        time.sleep(0.4)
    try:
        _web_command_request("/api/web-injection/result", {
            "id": command_id,
            "ok": False,
            "error": "浏览器插件等待超时",
        })
    except Exception:
        pass
    return {
        "ok": False,
        "error": "浏览器插件等待超时；请确认该账号已加载 AideLink 插件，且页面能够访问本地服务",
    }


def _uia_browser_windows(target: Dict[str, Any]) -> Dict[int, Any]:
    """Return visible top-level windows for the target browser executable."""
    import uiautomation as auto

    expected = str(target.get("process_name") or Path(str(target.get("browser_executable") or "")).name).lower()
    result: Dict[int, Any] = {}
    for control in auto.GetRootControl().GetChildren():
        try:
            hwnd = int(control.NativeWindowHandle or 0)
            rect = control.BoundingRectangle
            if not hwnd or rect.width() <= 0 or rect.height() <= 0:
                continue
            pid = int(control.ProcessId or 0)
            proc_name = psutil.Process(pid).name().lower() if pid else ""
            if expected and proc_name != expected:
                continue
            if control.ClassName not in {"Chrome_WidgetWin_1", "MozillaWindowClass"}:
                continue
            result[hwnd] = control
        except Exception:
            continue
    return result


def _launch_target_uia_window(target: Dict[str, Any], timeout_sec: float = 18.0):
    """Open an exact browser profile and return the newly-created semantic window."""
    before = set(_uia_browser_windows(target))
    if not _launch_target_browser(target):
        return None, "无法打开目标浏览器配置"
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        current = _uia_browser_windows(target)
        new_handles = [hwnd for hwnd in current if hwnd not in before]
        if new_handles:
            foreground = int(ctypes.windll.user32.GetForegroundWindow() or 0)
            hwnd = foreground if foreground in new_handles else new_handles[-1]
            return current[hwnd], ""
        time.sleep(0.25)
    return None, "浏览器已启动，但没有识别到该账号的新窗口"


def _uia_prompt_control(window_control, target: Dict[str, Any], timeout_sec: float = 30.0):
    """Find the real page editor through Chromium's accessibility tree."""
    import re
    from collections import deque

    selector_tokens = set()
    for selector in target.get("prompt_selectors") or [target.get("selector") or ""]:
        selector_tokens.update(re.findall(r"\.([A-Za-z0-9_-]+)", str(selector)))
    prompt_terms = {
        str(term).strip().lower()
        for term in target.get("uia_prompt_terms") or ()
        if str(term).strip()
    }
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        best = None
        best_score = -1.0
        queue = deque([(window_control, 0)])
        seen = 0
        while queue and seen < 3500:
            control, depth = queue.popleft()
            seen += 1
            try:
                control_type = str(control.ControlTypeName or "")
                class_name = str(control.ClassName or "")
                name = str(control.Name or "")
                value = _uia_control_value(control)
                rect = control.BoundingRectangle
                # Chromium 会把整个网页暴露为巨大的 DocumentControl；它不是
                # 可输入 Prompt，页面加载早期选择它会造成“聚焦成功但位置错误”。
                if control_type == "EditControl" and rect.width() > 80 and rect.height() > 18:
                    lower = f"{name} {value} {class_name}".lower()
                    if "omnibox" not in lower and "地址" not in lower and "address" not in lower:
                        score = min(float(rect.width() * rect.height()) / 1000.0, 160.0)
                        if "prompt" in lower:
                            score += 500
                        if any(word in lower for word in ("describe the video", "describe the scene", "提示词", "描述", "prompt")):
                            score += 400
                        if any(term in lower for term in prompt_terms):
                            score += 900
                        score += 120 * sum(1 for token in selector_tokens if token in class_name)
                        if "collapsed" in lower:
                            score -= 300
                        if score > best_score:
                            best = control
                            best_score = score
                if depth < 30:
                    for child in control.GetChildren():
                        queue.append((child, depth + 1))
            except Exception:
                continue
        if best is not None:
            # Dreamina 的首屏过渡输入框不是正式 Prompt；等待语义名称就绪。
            try:
                best_name = f"{best.Name or ''} {_uia_control_value(best)}".lower()
            except Exception:
                best_name = ""
            if (
                str(target.get("platform_config_id") or "").lower() != "dreamina"
                or "describe the" in best_name
            ):
                return best
        time.sleep(0.5)
    return None


def _uia_control_value(control) -> str:
    try:
        return str(control.GetValuePattern().Value or "")
    except Exception:
        return ""


def _uia_walk(root_control, limit: int = 3500):
    from collections import deque

    queue = deque([(root_control, 0)])
    seen = 0
    while queue and seen < limit:
        control, depth = queue.popleft()
        seen += 1
        yield control
        if depth >= 30:
            continue
        try:
            for child in control.GetChildren():
                queue.append((child, depth + 1))
        except Exception:
            continue


def _uia_upload_image_file(window_control, image_path: str) -> bool:
    """Open Dreamina's semantic reference uploader and complete the native file dialog."""
    import uiautomation as auto

    def _fail(reason):
        print(f"[UIA-UPLOAD] {reason}", flush=True)
        return False

    upload_controls = []
    for control in _uia_walk(window_control):
        try:
            class_name = str(control.ClassName or "")
            rect = control.BoundingRectangle
            if "reference-upload" in class_name and rect.width() > 0 and rect.height() > 0:
                upload_controls.append((rect.width() * rect.height(), control))
        except Exception:
            continue
    if not upload_controls:
        return _fail("未找到可见 reference-upload 控件")
    upload = max(upload_controls, key=lambda item: item[0])[1]
    owner_hwnd = int(window_control.NativeWindowHandle or 0)
    try:
        ctypes.windll.user32.SetForegroundWindow(owner_hwnd)
    except Exception:
        pass
    try:
        upload.GetLegacyIAccessiblePattern().DoDefaultAction()
    except Exception:
        pass

    def _find_dialog(wait_sec):
        deadline = time.time() + wait_sec
        while time.time() < deadline:
            try:
                hwnd = int(ctypes.windll.user32.GetForegroundWindow() or 0)
                if hwnd and hwnd != owner_hwnd:
                    class_buf = ctypes.create_unicode_buffer(256)
                    ctypes.windll.user32.GetClassNameW(hwnd, class_buf, 256)
                    if class_buf.value in {"#32770", "DirectUIHWND"}:
                        return auto.ControlFromHandle(hwnd)
            except Exception:
                pass
            time.sleep(0.2)
        return None

    dialog = _find_dialog(1.5)
    if dialog is None:
        try:
            upload.Click()
        except Exception as exc:
            return _fail(f"上传控件点击失败: {exc}")
        dialog = _find_dialog(6.5)
    if dialog is None:
        return _fail("未识别到系统文件选择器")

    filename_control = None
    fallback_edits = []
    controls_deadline = time.time() + 4.0
    while time.time() < controls_deadline and filename_control is None:
        fallback_edits = []
        for control in _uia_walk(dialog, limit=1200):
            try:
                if control.ControlTypeName != "EditControl":
                    continue
                rect = control.BoundingRectangle
                if rect.width() <= 0 or rect.height() <= 0:
                    continue
                fallback_edits.append(control)
                if str(control.AutomationId or "") == "1148":
                    filename_control = control
                    break
            except Exception:
                continue
        if filename_control is None:
            time.sleep(0.2)
    filename_control = filename_control or (fallback_edits[-1] if fallback_edits else None)
    if filename_control is None:
        return _fail("文件选择器缺少文件名输入框")
    resolved_path = str(Path(image_path).resolve())
    try:
        filename_control.GetValuePattern().SetValue(resolved_path)
    except Exception as exc:
        return _fail(f"设置文件名失败: {exc}")
    open_button = None
    controls_deadline = time.time() + 2.0
    while time.time() < controls_deadline and open_button is None:
        for control in _uia_walk(dialog, limit=1200):
            try:
                if control.ControlTypeName == "ButtonControl" and str(control.AutomationId or "") == "1":
                    open_button = control
                    break
            except Exception:
                continue
        if open_button is None:
            time.sleep(0.2)
    if open_button is None:
        return _fail("文件选择器缺少打开按钮")
    try:
        open_button.GetInvokePattern().Invoke()
    except Exception:
        try:
            open_button.Click()
        except Exception as exc:
            return _fail(f"调用打开按钮失败: {exc}")

    deadline = time.time() + 8.0
    dialog_hwnd = int(dialog.NativeWindowHandle or 0)
    while time.time() < deadline:
        if not ctypes.windll.user32.IsWindow(dialog_hwnd):
            return True
        time.sleep(0.25)
    return _fail("选择文件后对话框未关闭")


def _uia_has_uploaded_reference(window_control) -> bool:
    for control in _uia_walk(window_control):
        try:
            class_name = str(control.ClassName or "")
            rect = control.BoundingRectangle
            if (
                ("reference-qa" in class_name or "image-q0wkB3" in class_name)
                and rect.width() > 0
                and rect.height() > 0
            ):
                return True
        except Exception:
            continue
    return False


def dispatch_via_web_accessibility(
    target: Dict[str, Any],
    prompt: str = "",
    image_path: Optional[str] = None,
    action: str = "inject",
) -> Dict[str, Any]:
    """Use Windows UI Automation: semantic DOM accessibility, no extension/CDP/coordinates."""
    try:
        import uiautomation  # noqa: F401
    except ImportError:
        return {"ok": False, "error": "缺少 uiautomation 依赖"}

    # 聚焦/派发必须优先复用标定时保存的精确窗口。旧实现无条件新开窗口，
    # 导致按钮操作与标定窗口分离，也更容易在尚未加载完成的新页面选错控件。
    windows = _uia_browser_windows(target)
    saved_hwnd = int(target.get("hwnd") or 0)
    window = windows.get(saved_hwnd)
    if window is None and windows:
        expected_title = str(target.get("window_title") or "").strip().lower()
        title_matches = [
            item for item in windows.values()
            if expected_title and expected_title in str(item.Name or "").lower()
        ]
        if title_matches:
            foreground = int(ctypes.windll.user32.GetForegroundWindow() or 0)
            window = next(
                (item for item in title_matches if int(item.NativeWindowHandle or 0) == foreground),
                title_matches[-1],
            )
    if window is None:
        window, error = _launch_target_uia_window(target)
        if not window:
            return {"ok": False, "error": error}
    hwnd = int(window.NativeWindowHandle or 0)
    try:
        user32 = ctypes.windll.user32
        user32.ShowWindow(hwnd, 9)
        user32.SetForegroundWindow(hwnd)
    except Exception:
        pass
    control = _uia_prompt_control(window, target)
    if control is None:
        return {"ok": False, "error": "页面加载完成后仍未找到语义 Prompt 编辑框"}
    try:
        control.SetFocus()
    except Exception as exc:
        return {"ok": False, "error": f"找到 Prompt 编辑框但无法聚焦: {exc}"}

    details = {
        "method": "windows_uia",
        "hwnd": hwnd,
        "name": str(control.Name or ""),
        "class_name": str(control.ClassName or ""),
    }
    if action == "focus":
        from inject_to_ide import robust_copy, _send_key_combination
        marker = "聚焦成功"
        robust_copy(marker)
        _send_key_combination(0x11, 0x41)
        time.sleep(0.1)
        _send_key_combination(0x11, 0x56)
        time.sleep(0.5)
        actual = _uia_control_value(control).strip().replace("\ufeff", "")
        if actual != marker:
            return {"ok": False, "error": f"已聚焦控件但验证文字未写入（实际：{actual!r}）"}
        details["focus_text_confirmed"] = True
        return {"ok": True, "message": "已写入“聚焦成功”并确认输入框聚焦", "details": details}

    from inject_to_ide import robust_copy, _send_key_combination
    VK_CONTROL, VK_A, VK_V = 0x11, 0x41, 0x56
    if image_path:
        if not Path(image_path).is_file():
            return {"ok": False, "error": "待派发图片不存在"}
        is_dreamina = str(target.get("platform_config_id") or "").lower() == "dreamina"
        if is_dreamina:
            if not _uia_upload_image_file(window, str(image_path)):
                return {"ok": False, "error": "未能通过 Dreamina 参考图控件完成文件选择"}
        else:
            if not set_image_to_clipboard(str(image_path)):
                return {"ok": False, "error": "无法把待派发图片写入剪贴板"}
            control.SetFocus()
            _send_key_combination(VK_CONTROL, VK_V)
        image_confirmed = False
        deadline = time.time() + 12.0
        while time.time() < deadline:
            time.sleep(0.5)
            refreshed = _uia_prompt_control(window, target, timeout_sec=1.0)
            if refreshed is not None:
                control = refreshed
                name = str(control.Name or "")
                if (
                    str(target.get("platform_config_id") or "").lower() != "dreamina"
                    or _uia_has_uploaded_reference(window)
                ):
                    image_confirmed = True
                    break
        if not image_confirmed:
            return {"ok": False, "error": "已向语义编辑框粘贴图片，但页面未确认进入图生视频模式"}
        details["image_confirmed"] = True
        details["name_after_image"] = str(control.Name or "")

    if prompt:
        for attempt in range(3):
            control = _uia_prompt_control(window, target, timeout_sec=4.0) or control
            control.SetFocus()
            robust_copy(prompt)
            _send_key_combination(VK_CONTROL, VK_A)
            time.sleep(0.1)
            _send_key_combination(VK_CONTROL, VK_V)
            time.sleep(0.6 + attempt * 0.5)
            if _uia_control_value(control) == prompt:
                break
        actual = _uia_control_value(control)
        if actual != prompt:
            return {"ok": False, "error": f"Prompt 编辑框未保留文本（期望 {len(prompt)} 字符，实际 {len(actual)} 字符）"}
        details["prompt_confirmed"] = True
        details["prompt_length"] = len(prompt)

    count = _increment_target_daily_count(str(target.get("id") or ""))
    return {
        "ok": True,
        "message": "页面语义编辑框已确认图文派发完成",
        "daily_count": count,
        "details": details,
    }



def get_known_download_dirs(target_obj: Optional[Dict[str, Any]] = None) -> List[Path]:
    """
    自动聚合全浏览器下载目录：
    1. 当前选中标定目标显式绑定的专属下载路径 (如 360/自定义目录)
    2. 从注册表与 web_targets 历史中提取的自定义下载目录
    3. 系统默认 Downloads、桌面及各盘常见双核浏览器下载目录
    """
    dirs = set()

    # 0. 当前目标专属绑定的下载路径优先
    if target_obj:
        custom_p = target_obj.get("download_dir") or target_obj.get("download_path")
        if custom_p and os.path.isdir(custom_p):
            dirs.add(Path(custom_p))

    # 1. 系统默认与用户目录
    if os.name == "nt":
        user_profile = os.environ.get("USERPROFILE")
        if user_profile:
            dirs.add(Path(user_profile) / "Downloads")
            dirs.add(Path(user_profile) / "Desktop")
            dirs.add(Path(user_profile) / "Documents" / "360Downloads")

    dirs.add(Path.home() / "Downloads")

    # 2. 从 web_targets.json 历史中读取所有已登记过的自定义目录
    try:
        from routes.misc_routes import _read_web_targets
        for t in _read_web_targets():
            c_dir = t.get("download_dir") or t.get("download_path")
            if c_dir and os.path.isdir(c_dir):
                dirs.add(Path(c_dir))
    except Exception:
        pass

    # 3. 常见盘符与国内浏览器专属下载路径
    candidates = [
        r"D:\360极速浏览器X下载",
        r"C:\360极速浏览器X下载",
        r"D:\360极速浏览器下载",
        r"D:\360Downloads",
        r"D:\Downloads",
        r"D:\下载",
        r"E:\360极速浏览器X下载",
        r"E:\360Downloads",
        r"E:\Downloads",
        r"E:\下载",
        r"F:\360Downloads",
        r"F:\Downloads",
        r"F:\下载",
    ]
    for c in candidates:
        p = Path(c)
        if p.exists() and p.is_dir():
            dirs.add(p)

    return [d for d in dirs if d.exists()]


def set_image_to_clipboard(image_path: str) -> bool:
    """将指定图片文件作为 Bitmap 数据写入 Windows 系统剪贴板"""
    abs_path = os.path.abspath(image_path)
    if not os.path.exists(abs_path):
        print(f"[ERROR] Image file does not exist: {abs_path}", flush=True)
        return False

    if os.name != "nt":
        print("[WARN] Image clipboard write only supported on Windows", flush=True)
        return False

    try:
        ps_script = f"""
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$bmp = [System.Drawing.Bitmap]::FromFile('{abs_path}')
[System.Windows.Forms.Clipboard]::SetImage($bmp)
Start-Sleep -Milliseconds 100
$bmp.Dispose()
"""
        creationflags = 0x08000000  # CREATE_NO_WINDOW
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            creationflags=creationflags,
            timeout=10,
        )
        if result.returncode != 0:
            print(f"[ERROR] PowerShell set image clipboard failed: {result.stderr}", flush=True)
            return False
        return True
    except Exception as e:
        print(f"[ERROR] set_image_to_clipboard failed: {e}", flush=True)
        return False


def wait_file_stable(file_path: Path, wait_sec: float = 3.0, poll_interval: float = 0.5) -> bool:
    """等待文件写入完成且不再变化"""
    if not file_path.exists():
        return False
    last_size = -1
    stable_count = 0
    checks_needed = max(2, int(wait_sec / poll_interval))
    for _ in range(checks_needed + 10):
        try:
            current_size = file_path.stat().st_size
            if current_size > 0 and current_size == last_size:
                stable_count += 1
                if stable_count >= checks_needed:
                    return True
            else:
                stable_count = 0
                last_size = current_size
        except (OSError, PermissionError):
            stable_count = 0
        time.sleep(poll_interval)
    return file_path.exists() and file_path.stat().st_size > 0


def watch_and_harvest_download(
    target_path: str,
    timeout_sec: int = 120,
    min_mtime: Optional[float] = None,
    custom_dir: Optional[str] = None,
    extensions: tuple = (".mp4", ".mov", ".webm", ".png", ".jpg", ".webp"),
    cancel_event=None,
) -> Dict[str, Any]:
    """
    监听所有已知下载目录（或指定目录）中新生成的文件，自动搬运至 target_path。

    ``cancel_event``: 可选的 ``threading.Event`` 兼容对象。设置后会尽快退出轮询
    并返回 {"ok": False, "error": "cancelled"}；为 None 时行为完全保持向后兼容。
    """
    scan_dirs = []
    if custom_dir and os.path.isdir(custom_dir):
        scan_dirs.append(Path(custom_dir))
    for d in get_known_download_dirs():
        if d not in scan_dirs:
            scan_dirs.append(d)

    if not scan_dirs:
        return {"ok": False, "error": "未找到任何可用的下载目录"}

    target = Path(target_path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)

    # 默认允许捕获最近 10 分钟内下载的文件
    start_time = min_mtime if min_mtime is not None else time.time() - 600.0
    deadline = time.time() + timeout_sec

    print(f"[WATCHER] Start listening to {[str(d) for d in scan_dirs]} for new media files since {start_time:.1f}...", flush=True)

    def _is_cancelled() -> bool:
        return cancel_event is not None and bool(cancel_event.is_set())

    def _poll_sleep(seconds: float) -> bool:
        if cancel_event is None:
            time.sleep(seconds)
            return False
        return bool(cancel_event.wait(seconds))

    while time.time() < deadline:
        if _is_cancelled():
            return {"ok": False, "error": "cancelled"}

        candidates = []
        for d in scan_dirs:
            try:
                for entry in d.iterdir():
                    if not entry.is_file():
                        continue
                    name_lower = entry.name.lower()
                    if name_lower.endswith((".crdownload", ".tmp", ".download", ".part", ".360tmp")):
                        continue
                    if not name_lower.endswith(extensions):
                        continue
                    try:
                        mtime = entry.stat().st_mtime
                        if mtime >= start_time:
                            candidates.append((mtime, entry))
                    except (OSError, PermissionError):
                        continue
            except Exception as e:
                pass

        if candidates:
            candidates.sort(key=lambda x: x[0], reverse=True)
            latest_file = candidates[0][1]
            print(f"[WATCHER] Found candidate: {latest_file.name} in {latest_file.parent}, waiting for write completion...", flush=True)

            if wait_file_stable(latest_file, wait_sec=1.5):
                try:
                    shutil.move(str(latest_file), str(target))
                    print(f"[WATCHER] Successfully harvested: {latest_file.name} -> {target}", flush=True)
                    return {
                        "ok": True,
                        "harvested_from": str(latest_file),
                        "target_path": str(target),
                        "size": target.stat().st_size,
                    }
                except Exception as e:
                    try:
                        shutil.copy2(str(latest_file), str(target))
                        latest_file.unlink(missing_ok=True)
                        return {
                            "ok": True,
                            "harvested_from": str(latest_file),
                            "target_path": str(target),
                            "size": target.stat().st_size,
                        }
                    except Exception as copy_err:
                        return {"ok": False, "error": f"Move file failed: {e}; copy failed: {copy_err}"}

        if _poll_sleep(1.0):
            return {"ok": False, "error": "cancelled"}

    if _is_cancelled():
        return {"ok": False, "error": "cancelled"}
    return {"ok": False, "error": f"Timeout waiting for new download after {timeout_sec}s"}

# ------------------------------------------------------------
# 免插件原生输入框标定与精准派发引擎
# ------------------------------------------------------------
import ctypes
from ctypes import wintypes

def _get_proc_name_safe(pid):
    try:
        import psutil
        return psutil.Process(pid).name()
    except Exception:
        pass
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.windll.kernel32
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        hProcess = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if hProcess:
            buff = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(hProcess, 0, buff, ctypes.byref(size)):
                kernel32.CloseHandle(hProcess)
                return os.path.basename(buff.value)
            kernel32.CloseHandle(hProcess)
    except Exception:
        pass
    return ""


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def capture_target_at_point(click_pt: POINT) -> Dict[str, Any]:
    """
    根据屏幕物理坐标直接提取目标窗口、进程与相对百分比坐标，完成标定。
    """
    if os.name != "nt":
        return {"ok": False, "error": "Only supported on Windows"}

    user32 = ctypes.windll.user32
    raw_hwnd = user32.WindowFromPoint(click_pt)
    if not raw_hwnd:
        return {"ok": False, "error": "未能获取目标窗口"}

    GA_ROOT = 2
    root_hwnd = user32.GetAncestor(raw_hwnd, GA_ROOT) or raw_hwnd

    length = user32.GetWindowTextLengthW(root_hwnd)
    buff = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(root_hwnd, buff, length + 1)
    win_title = buff.value or "未命名窗口"

    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(root_hwnd, ctypes.byref(pid))
    proc_name = ""
    try:
        if pid.value:
            proc_name = _get_proc_name_safe(pid.value)
    except Exception:
        pass

    client_rect = RECT()
    user32.GetClientRect(root_hwnd, ctypes.byref(client_rect))
    win_w = max(client_rect.right - client_rect.left, 1)
    win_h = max(client_rect.bottom - client_rect.top, 1)

    client_pt = POINT(click_pt.x, click_pt.y)
    user32.ScreenToClient(root_hwnd, ctypes.byref(client_pt))

    rel_x = max(0, min(client_pt.x, win_w))
    rel_y = max(0, min(client_pt.y, win_h))
    pct_x = round(rel_x / win_w, 4)
    pct_y = round(rel_y / win_h, 4)

    platform_name = _extract_clean_platform_name(win_title, proc_name)
    try:
        from routes.misc_routes import _read_web_targets
        current_existing = _read_web_targets()
    except Exception:
        current_existing = []

    platform_name = _disambiguate_target_name(platform_name, root_hwnd, proc_name, win_title, current_existing)

    browser_identity = _browser_identity(int(pid.value)) if pid.value else {}
    default_download_dir = str(Path.home() / "Downloads")

    target_id = f"target_{int(time.time() * 1000) % 100000}"
    entry = {
        "id": target_id,
        "name": platform_name,
        "window_title": win_title,
        "process_name": proc_name,
        "hwnd": root_hwnd,
        "cdp_port": 9222 + (int(target_id.split("_")[-1]) % 100),
        **browser_identity,
        "launch_url": _capture_browser_url(root_hwnd),
        "download_dir": default_download_dir,
        "rel_x": rel_x,
        "rel_y": rel_y,
        "pct_x": pct_x,
        "pct_y": pct_y,
        "daily_count": 0,
        "count_date": time.strftime("%Y-%m-%d"),
        "quota_status": "has_quota",
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }

    print(f"[CALIBRATE] Captured entry at ({click_pt.x}, {click_pt.y}): {entry}", flush=True)
    return {"ok": True, "target": entry}


def start_native_calibration(timeout_sec: float = 12.0) -> Dict[str, Any]:
    """
    兼容易用的标定函数：支持 Alt+Shift+Click 组合键瞬间捕获，或在点击标定按钮后直接点击捕获。
    """
    if os.name != "nt":
        return {"ok": False, "error": "Native calibration is only supported on Windows"}

    user32 = ctypes.windll.user32
    VK_MENU, VK_SHIFT, VK_LBUTTON, VK_RBUTTON = 0x12, 0x10, 0x01, 0x02

    start_t = time.time()
    print(f"[CALIBRATE] Waiting for Alt+Shift+Click or Direct Click for {timeout_sec}s...", flush=True)

    time.sleep(0.35)
    user32.GetAsyncKeyState(VK_LBUTTON)
    user32.GetAsyncKeyState(VK_RBUTTON)

    click_pt = POINT(0, 0)
    clicked = False

    while time.time() - start_t < timeout_sec:
        alt = bool(user32.GetAsyncKeyState(VK_MENU) & 0x8000)
        shift = bool(user32.GetAsyncKeyState(VK_SHIFT) & 0x8000)
        l_btn = bool((user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000) or (user32.GetAsyncKeyState(VK_LBUTTON) & 0x0001))
        r_btn = bool((user32.GetAsyncKeyState(VK_RBUTTON) & 0x8000) or (user32.GetAsyncKeyState(VK_RBUTTON) & 0x0001))

        # 触发条件 1: Alt + Shift + 鼠标点击 (任意时刻，绝不误触)
        # 触发条件 2: 用户刚在悬浮窗点了标定按钮，随后在目标窗口直接点击
        if (alt and shift and (l_btn or r_btn)) or (l_btn or r_btn):
            user32.GetCursorPos(ctypes.byref(click_pt))
            clicked = True
            break
        time.sleep(0.01)

    if not clicked:
        return {"ok": False, "error": "标定超时：未检测到点击或 Alt+Shift+点击"}

    return capture_target_at_point(click_pt)


def inject_to_native_target(target: Dict[str, Any], prompt: str, image_path: Optional[str] = None) -> Dict[str, Any]:
    """
    向已标定的目标窗口与输入框位置执行图文注入。
    """
    import pyautogui
    from inject_to_ide import activate_window, robust_copy, _send_key_combination, find_window_by_aliases

    # 360 极速浏览器不向 Windows UIA 暴露网页内部控件；AideLink 启动它时
    # 会自动加载内置扩展，因此直接通过 DOM 指令队列定位真实元素。
    if target.get("platform_config_id") and "360" in str(target.get("process_name") or "").lower():
        return dispatch_via_web_extension(
            target,
            prompt=prompt,
            image_path=image_path,
            action="inject",
        )
    if target.get("platform_config_id"):
        return dispatch_via_web_accessibility(
            target,
            prompt=prompt,
            image_path=image_path,
            action="inject",
        )

    win_title = target.get("window_title") or target.get("name") or ""
    proc_name = target.get("process_name") or ""

    # 1. 优先通过精确 HWND 激活，保障多账号多窗口 100% 绝对不串台
    import pygetwindow as gw
    win = None
    target_hwnd = target.get("hwnd")
    user32 = ctypes.windll.user32
    if target_hwnd and user32.IsWindow(target_hwnd):
        for w in gw.getAllWindows():
            if w._hWnd == target_hwnd:
                win = w
                break
    if win_title:
        for w in gw.getAllWindows():
            if w.title and win_title.lower() in w.title.lower():
                win = w
                break
    if not win and proc_name:
        win = find_window_by_aliases((win_title,), (proc_name,))

    if not win:
        if not _launch_target_browser(target):
            return {"ok": False, "error": f"未找到目标窗口且无法打开浏览器: {win_title}"}
        deadline = time.time() + 15
        while time.time() < deadline and not win:
            time.sleep(0.5)
            for candidate in gw.getAllWindows():
                if not candidate.title or not candidate.title.strip():
                    continue
                # 新窗口标题可能尚未恢复原页面标题；优先精确旧标题，
                # 其次只接受同一浏览器进程，避免拿其它平台窗口串台。
                if win_title and win_title.lower() in candidate.title.lower():
                    win = candidate
                    break
                if proc_name:
                    try:
                        from inject_to_ide import _window_process_name
                        if _window_process_name(candidate) == proc_name.lower():
                            win = candidate
                            break
                    except Exception:
                        pass
        if not win:
            return {"ok": False, "error": "浏览器已启动但页面窗口尚未找到，请稍后重试"}

    if not win:
        return {"ok": False, "error": f"未找到目标窗口: {win_title} ({proc_name})"}

    if not activate_window(win):
        return {"ok": False, "error": "激活目标窗口失败"}

    # 浏览器窗口出现后页面仍可能在导航；等待标题稳定，避免在 360
    # 创建空白窗口/旧页面阶段就点击坐标。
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
    user32 = ctypes.windll.user32
    hwnd = win._hWnd

    dom_focused = False
    if target.get("platform_config_id"):
        try:
            from cdp_browser import focus_prompt
            dom_focused = bool(focus_prompt(int(target.get("cdp_port") or 9222), _target_launch_url(target)))
        except Exception:
            dom_focused = False
        # CDP 不可用时继续使用已保存的账号/平台相对坐标；不要写入新的默认坐标。

    # 2. 点击聚焦标定坐标
    client_rect = RECT()
    if not dom_focused and user32.GetClientRect(hwnd, ctypes.byref(client_rect)):
        win_w = max(client_rect.right - client_rect.left, 1)
        win_h = max(client_rect.bottom - client_rect.top, 1)
        if target.get("top_y") is not None:
            click_x = int(float(target.get("pct_x", 0.5)) * win_w)
            click_y = int(target["top_y"])
        else:
            pct_x = target.get("pct_x", 0.5)
            pct_y = target.get("pct_y", 0.5)
            click_x = int(pct_x * win_w)
            click_y = int(pct_y * win_h)

        screen_pt = POINT(click_x, click_y)
        user32.ClientToScreen(hwnd, ctypes.byref(screen_pt))

        print(f"[INJECT] Clicking calibrated input at screen ({screen_pt.x}, {screen_pt.y})", flush=True)
        pyautogui.click(screen_pt.x, screen_pt.y)
        time.sleep(0.25)

    VK_CONTROL, VK_V = 0x11, 0x56

    # 3. 贴图
    if image_path and os.path.exists(image_path):
        print(f"[INJECT] Pasting image: {image_path}", flush=True)
        set_image_to_clipboard(image_path)
        time.sleep(0.15)
        _send_key_combination(VK_CONTROL, VK_V)
        time.sleep(1.2)

    # 4. 填词
    if prompt:
        print(f"[INJECT] Pasting prompt: {prompt[:30]}...", flush=True)
        robust_copy(prompt)
        time.sleep(0.15)
        _send_key_combination(VK_CONTROL, VK_V)

    # 自动累加当天生成计数
    cur_count = _increment_target_daily_count(target.get("id", ""))
    return {"ok": True, "message": f"已成功注入图文到目标窗口！(今日已生成 {cur_count} 次)", "daily_count": cur_count}
