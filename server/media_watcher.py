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
                try:
                    from web_target_quota import apply_daily_generation_quota
                    apply_daily_generation_quota(t, today=today_str)
                except Exception:
                    pass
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
import hashlib
import shutil
import subprocess
import psutil
from pathlib import Path
from typing import List, Optional, Dict, Any, Tuple


def _image_path_identity(image_path: str) -> str:
    """按文件内容识别图片，避免语义重命名后的同一图片重复上传。"""
    try:
        normalized = os.path.normcase(os.path.abspath(str(image_path)))
    except Exception:
        normalized = str(image_path or "")
    try:
        digest = hashlib.sha256()
        with open(normalized, "rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
        return f"sha256:{digest.hexdigest()}"
    except Exception:
        return f"path:{normalized}"


def _dedupe_image_paths_by_content(image_paths) -> List[str]:
    """保留首个出现顺序，只让每个真实图片内容进入派发清单一次。"""
    result = []
    seen = set()
    for candidate in image_paths or []:
        value = str(candidate or "").strip()
        if not value:
            continue
        identity = _image_path_identity(value)
        if identity in seen:
            continue
        seen.add(identity)
        result.append(value)
    return result


def resolve_moneyprinter_turbo_dir(configured: str = "") -> Path:
    """Resolve the local MoneyPrinterTurbo checkout without a machine-specific path."""
    explicit = str(configured or os.environ.get("MONEYPRINTER_TURBO_DIR") or "").strip()
    if explicit:
        return Path(explicit).expanduser().resolve()
    return Path(__file__).resolve().parents[2] / "MoneyPrinterTurbo"


def media_shot_video_path(shot_index: int) -> Path:
    return resolve_moneyprinter_turbo_dir() / "storage" / "flow_videos" / f"shot_{shot_index}.mp4"


def resolve_shot_video_file(task: Dict[str, Any]) -> str:
    """Return the resolved local video path for a media_shot task if the file exists."""
    if not isinstance(task, dict):
        return ""
    meta = task.get("metadata") if isinstance(task.get("metadata"), dict) else {}
    candidates = []
    for raw in (
        meta.get("video_path"),
        meta.get("video_target_path"),
        meta.get("target_path"),
        task.get("video_path"),
    ):
        text = str(raw or "").strip()
        if text:
            candidates.append(Path(text))
    shot_index = meta.get("shot_index") or task.get("shot_index")
    try:
        idx = int(shot_index)
        if idx > 0:
            candidates.append(media_shot_video_path(idx))
    except (TypeError, ValueError):
        pass
    for path in candidates:
        try:
            if path.is_file() and path.stat().st_size > 0:
                return str(path.resolve())
        except OSError:
            continue
    return ""


def sync_completed_media_shot_tasks(runtime=None, tasks=None) -> List[str]:
    """Auto-mark media_shot tasks as done once their output video file is present."""
    if tasks is None:
        if runtime is None or not hasattr(runtime, "read_tasks"):
            return []
        tasks = runtime.read_tasks()
    completed_statuses = {"done", "completed", "已完成"}
    marked: List[str] = []
    for task in tasks or []:
        if not isinstance(task, dict):
            continue
        meta = task.get("metadata") if isinstance(task.get("metadata"), dict) else {}
        if task.get("task_type") != "media_shot" and meta.get("task_type") != "media_shot":
            continue
        if str(task.get("status") or "").lower() in completed_statuses:
            continue
        if not resolve_shot_video_file(task):
            continue
        tid = task.get("task_id") or task.get("id")
        if runtime is not None and tid:
            try:
                if hasattr(runtime, "confirm_task_done"):
                    runtime.confirm_task_done(tid, is_manual=True)
                elif hasattr(runtime, "update_task"):
                    runtime.update_task(tid, status="done", _skip_status_check=True)
            except Exception:
                try:
                    if hasattr(runtime, "update_task"):
                        runtime.update_task(tid, status="done", _skip_status_check=True)
                except Exception:
                    pass
        task["status"] = "done"
        if tid:
            marked.append(str(tid))
    return marked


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


def _browser_target_name(url: str, proc_name: str, identity: Dict[str, Any], fallback: str) -> str:
    """Name a captured browser target from confirmed identity only."""
    try:
        from urllib.parse import urlparse
        host = str(urlparse(url).hostname or "").lower()
    except Exception:
        host = ""
    if not host or not any(x in proc_name.lower() for x in ("chrome", "edge", "brave")):
        return fallback
    browser = "Edge" if "edge" in proc_name.lower() else ("Brave" if "brave" in proc_name.lower() else "Chrome")
    email = str(identity.get("account_email") or "").strip()
    prefix = email.split("@", 1)[0].strip() if "@" in email else ""
    if not prefix:
        return fallback
    return f"{host}（{prefix}-{browser}）"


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


def _navigate_browser_url(hwnd: int, url: str) -> bool:
    """在指定浏览器窗口中复用当前账号，跳转到给定地址。"""
    if os.name != "nt" or not hwnd or not url:
        return False


def _navigate_foreground_browser_url(url: str) -> bool:
    """对刚启动或刚激活的浏览器窗口执行地址栏导航。"""
    if os.name != "nt":
        return False


def _open_browser_devtools(hwnd: int) -> bool:
    """激活指定浏览器窗口并打开开发者工具。"""
    if os.name != "nt" or not hwnd:
        return False
    try:
        import pyautogui
        user32 = ctypes.windll.user32
        if not user32.IsWindow(int(hwnd)):
            return False
        user32.SetForegroundWindow(int(hwnd))
        time.sleep(0.15)
        pyautogui.hotkey("ctrl", "shift", "i")
        return True
    except Exception:
        return False
    try:
        hwnd = int(ctypes.windll.user32.GetForegroundWindow() or 0)
        return _navigate_browser_url(hwnd, url)
    except Exception:
        return False
    try:
        import pyautogui
        import pyperclip
        user32 = ctypes.windll.user32
        if not user32.IsWindow(int(hwnd)):
            return False
        old_clipboard = pyperclip.paste()
        user32.SetForegroundWindow(int(hwnd))
        time.sleep(0.15)
        pyautogui.hotkey("ctrl", "l")
        pyperclip.copy(url)
        pyautogui.hotkey("ctrl", "v")
        pyautogui.press("enter")
        time.sleep(0.15)
        try:
            pyperclip.copy(old_clipboard)
        except Exception:
            pass
        return True
    except Exception:
        return False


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
    from urllib.parse import quote, unquote

    base_url, _, fragment = url.partition("#")
    fragment_parts = [
        part for part in fragment.split("&")
        if part and unquote(part.split("=", 1)[0]) != "aidelink_target"
    ]
    fragment_parts.append(f"aidelink_target={quote(str(target_id), safe='')}")
    return f"{base_url}#{'&'.join(fragment_parts)}"


def _launch_target_browser(target: Dict[str, Any], target_id: Optional[str] = None) -> bool:
    base_url = _target_launch_url(target)
    url = _extension_launch_url(base_url, target_id) if target_id is not None else base_url
    if not url:
        return False
    resolved_id = str(target_id or target.get("id") or "").strip()
    if resolved_id:
        try:
            from routes.web_injection_command_routes import is_web_target_extension_live, list_open_extension_pages
            if is_web_target_extension_live(resolved_id, min_protocol=2, max_age_sec=15.0):
                return True
            if any(str(p.get("target_id") or "") == resolved_id for p in list_open_extension_pages(min_protocol=2, max_age_sec=15.0)):
                return True
        except Exception:
            pass
    executable = target.get("browser_executable") or target.get("process_name") or "chrome.exe"
    cdp_port = target.get("cdp_port")
    if cdp_port:
        try:
            from cdp_browser import navigate_to_url
            if navigate_to_url(int(cdp_port), url, timeout=3.0):
                return True
        except Exception:
            pass
    args = [str(executable)]
    if cdp_port:
        try:
            args.append(f"--remote-debugging-port={int(cdp_port)}")
        except (TypeError, ValueError):
            pass
    platform_id = str(target.get("platform_config_id") or target.get("platform_id") or "").lower()
    if platform_id != "flow":
        extension_dir = Path(__file__).resolve().parent.parent / "tools" / "aidelink-ide-extension"
        if not extension_dir.is_dir():
            # 回退到当前配置的项目目录或同级的 aide-video 检出，仅在确实存在时使用。
            for cand in _locator_extension_candidates():
                if cand.is_dir():
                    extension_dir = cand
                    break
        if extension_dir.is_dir():
            args.append(f"--load-extension={extension_dir}")
    user_data = str(target.get("browser_user_data_dir") or "").strip()
    if not user_data and executable:
        try:
            exe_path = Path(str(executable))
            if exe_path.parent.name.lower() == "application":
                portable_user_data = exe_path.parent.parent / "User Data"
                if portable_user_data.is_dir():
                    user_data = str(portable_user_data)
        except Exception:
            pass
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
        # Never fall back to the OS default browser: it loses account/profile
        # identity and silently opens the wrong logged-in session.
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
    image_paths: Optional[List[str]] = None,
    action: str = "inject",
    timeout_sec: float = 50.0,
    allow_auto_open: bool = True,
    focus_text: str = "聚焦成功",
    generation_type: str = "",
    requested_duration_sec: float = 0,
    project_id: str = "",
    shot_id: str = "",
    harvest_rule: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Dispatch through the exact profile's extension and wait for a DOM-level acknowledgement."""
    target_id = str(target.get("id") or "").strip()
    if not target_id:
        return {"ok": False, "error": "目标缺少 target_id"}
    try:
        ordered_image_paths = _dedupe_image_paths_by_content(
            list(image_paths or []) + ([image_path] if image_path else [])
        )
        queued = _web_command_request("/api/web-injection/enqueue", {
            "target_id": target_id,
            "page_id": str(target.get("web_page_id") or ""),
            "action": action,
            "prompt": prompt or "",
            "image_path": str(image_path or ""),
            "image_paths": ordered_image_paths,
            "prompt_selectors": target.get("prompt_selectors") or ([target.get("selector")] if target.get("selector") else []),
            "focus_text": focus_text if action == "focus" else "",
            "harvest_rule": dict(harvest_rule or {}) if isinstance(harvest_rule, dict) else {},
            "generation_type": str(generation_type or "").strip().lower(),
            "requested_duration_sec": max(0.0, float(requested_duration_sec or 0)),
            "project_id": str(project_id or "").strip(),
            "shot_id": str(shot_id or "").strip(),
            "page_prepare": {
                "configured": "page_prepare_enabled" in target,
                "enabled": bool(target.get("page_prepare_enabled", False)),
                "mode_label": str(target.get("page_prepare_mode_label") or ""),
                "mode_selector": str(target.get("page_prepare_mode_selector") or ""),
                "mode_required": bool(target.get("page_prepare_mode_required", False)),
                "wait_ms": int(target.get("page_prepare_wait_ms") or 0),
                "duration_mode": str(target.get("page_prepare_duration_mode") or "none"),
                "duration_selector": str(target.get("page_prepare_duration_selector") or ""),
                "duration_template": str(target.get("page_prepare_duration_template") or "{seconds}秒"),
            },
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
            details = status.get("details") or {}
            image_details = details.get("image") if isinstance(details, dict) else None
            image_skipped = bool(
                isinstance(image_details, dict)
                and image_details.get("requested")
                and not image_details.get("injected")
                and (image_details.get("skipped") or image_details.get("reason") == "image_upload_control_unavailable")
            )
            prompt_injected = bool(details.get("promptInjected"))
            send_suppressed = bool(details.get("sendSuppressed") or (image_skipped and prompt_injected))
            if image_skipped and prompt_injected:
                details["sendSuppressed"] = True
                details["sendSuppressedReason"] = "图片上传控件不可用，提示词已注入但未自动发送"
            count = target.get("daily_count", 0)
            # Daily free generations are consumed by confirmed submission,
            # not by staging a prompt or uploading references. Older content
            # scripts lack sendConfirmed; retain their non-suppressed result.
            if (
                action == "inject_and_send"
                and not send_suppressed
                and details.get("sendConfirmed") is not False
                and (bool(str(prompt or "").strip()) or bool(ordered_image_paths))
            ):
                count = _increment_target_daily_count(target_id)
            return {
                "ok": True,
                "message": (
                    "浏览器页面已确认输入框聚焦完成"
                    if action == "focus"
                    else (
                        "页面准备条件未满足，内容已注入但未自动发送，请手动调整后发送"
                        if send_suppressed
                        else (
                            "网页点击发送但平台提交未确认，保持待核对"
                            if action == "inject_and_send" and details.get("sendConfirmed") is False
                            else "浏览器页面已确认输入框派发完成"
                        )
                    )
                ),
                "daily_count": count,
                "details": details,
                "page_id": str(status.get("page_id") or target.get("web_page_id") or ""),
            }
        if state == "failed":
            error = status.get("error") or "浏览器页面执行失败"
            # Older content scripts aborted before writing the prompt when a
            # page had no file input. Preserve the user's work by retrying the
            # exact same account as prompt-only injection, never auto-send.
            if (
                action in {"inject", "inject_and_send"}
                and ordered_image_paths
                and (
                    "页面尚未提供图片上传控件" in str(error)
                    or "IMAGE_UPLOAD_CONTROL_UNAVAILABLE" in str(error)
                )
            ):
                inspected = dispatch_via_web_extension(
                    target,
                    prompt="",
                    image_path=None,
                    image_paths=[],
                    action="inspect",
                    timeout_sec=max(4.0, min(float(timeout_sec), 10.0)),
                    allow_auto_open=False,
                    generation_type="",
                    requested_duration_sec=0,
                )
                if not inspected.get("ok"):
                    return inspected
                try:
                    from inject_to_ide import _send_key_combination
                    for current_image_path in ordered_image_paths:
                        if not set_image_to_clipboard(current_image_path):
                            return {"ok": False, "error": f"参考图写入剪贴板失败: {current_image_path}"}
                        if not _send_key_combination(0x11, 0x56):
                            return {"ok": False, "error": "已激活目标账号输入框，但 Ctrl+V 图片粘贴失败"}
                        time.sleep(1.2)
                except Exception as exc:
                    return {"ok": False, "error": f"向目标账号输入框粘贴参考图失败: {exc}"}

                retry = dispatch_via_web_extension(
                    target,
                    prompt=prompt,
                    image_path=None,
                    image_paths=[],
                    action="inject",
                    timeout_sec=max(4.0, min(float(timeout_sec), 15.0)),
                    allow_auto_open=False,
                    generation_type=generation_type,
                    requested_duration_sec=requested_duration_sec,
                )
                if retry.get("ok"):
                    retry_details = dict(retry.get("details") or {})
                    if prompt and not retry_details.get("promptInjected"):
                        return {
                            "ok": False,
                            "error": "参考图已粘贴，但网页扩展未确认提示词写入",
                            "details": retry_details,
                        }
                    retry_details.update({
                        "sendSuppressed": True,
                        "sendSuppressedReason": "参考图已通过剪贴板粘贴，提示词已注入但未自动发送",
                        "image": {
                            "requested": True,
                            "injected": True,
                            "skipped": False,
                            "count": len(ordered_image_paths),
                            "method": "clipboard_paste",
                            "verified": False,
                        },
                    })
                    retry["details"] = retry_details
                    retry["message"] = "参考图已通过剪贴板粘贴，提示词已注入但未自动发送，请确认页面附件后手动发送"
                return retry
            return {"ok": False, "error": error}
        # 已经打开并绑定过的页面会直接领取命令；首次使用时再打开精确账号页。
        if allow_auto_open and not launched and time.time() >= deadline - timeout_sec + 1.2:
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


def _target_page_tokens(target: Dict[str, Any]) -> List[str]:
    """Build conservative title tokens used to reject a wrong browser page."""
    raw_values = [target.get("window_title"), target.get("name"), target.get("platform_config_id")]
    tokens = []
    for raw in raw_values:
        value = str(raw or "").strip().lower()
        for suffix in (" - google chrome", " - microsoft edge", " - brave", " - firefox"):
            value = value.replace(suffix, "")
        for part in value.replace("：", ":").split("|"):
            part = part.split(":", 1)[0].strip()
            if " - " in part:
                part = part.split(" - ", 1)[0].strip()
            # Latin titles need at least three characters to avoid ambiguous
            # fragments such as account initials.  CJK platform names are
            # commonly only two characters (for example "豆包"/"即梦"), so
            # applying the same length rule makes extension-registered pages
            # impossible to rediscover when they have no HWND/profile/CDP.
            cjk_count = sum(1 for char in part if "\u3400" <= char <= "\u9fff")
            if len(part) >= 3 or cjk_count >= 2:
                tokens.append(part)
    host = ""
    try:
        from urllib.parse import urlparse
        host = str(urlparse(_target_launch_url(target)).hostname or "").lower()
    except Exception:
        pass
    if host:
        ignored_host_tokens = {"www", "com", "cn", "google", "microsoft", "chrome", "edge"}
        tokens.extend(
            part for part in host.split(".")
            if len(part) >= 4 and part not in ignored_host_tokens
        )
    # These aliases cover pages whose title is localized or generic.
    aliases = {
        "flow": ("flow",),
        "dreamina": ("dreamina",),
        "jimeng": ("jimeng", "即梦"),
        "即梦": ("jimeng", "即梦"),
    }
    for key, values in aliases.items():
        if key in " ".join(tokens):
            tokens.extend(values)
    return list(dict.fromkeys(tokens))


def _target_window_matches_page(target: Dict[str, Any], window_title: str) -> bool:
    title = str(window_title or "").strip().lower()
    if not title:
        return False
    tokens = _target_page_tokens(target)
    return any(token in title for token in tokens)


def _target_window_matches_profile(target: Dict[str, Any], hwnd: int) -> bool:
    """Check if the window at hwnd belongs to this target's specific browser profile/CDP port."""
    if not hwnd or os.name != "nt":
        return True
    target_profile = str(target.get("browser_profile_directory") or "").strip().lower()
    target_cdp = target.get("cdp_port")
    account_email = str(target.get("account_email") or "").strip().lower()
    account_name = str(target.get("account_name") or "").strip().lower()
    is_360 = "360" in str(target.get("process_name") or "").lower() or "360" in str(target.get("name") or "").lower()
    saved_hwnd = int(target.get("hwnd") or 0)
    if is_360 and saved_hwnd == int(hwnd):
        try:
            user32 = ctypes.windll.user32
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid))
            if pid.value:
                proc = psutil.Process(pid.value)
                if "360" in proc.name().lower():
                    return True
        except Exception:
            pass

    if not target_profile and not target_cdp and not account_email and not account_name:
        return True

    # 1. 优先从 Chrome/Edge 的原生窗口子节点读取完整标题（包含账号配置名后缀，例如 ' - to (aide6.com)'）
    full_title = ""
    try:
        import uiautomation as auto
        ctrl = auto.ControlFromHandle(hwnd)
        for child in ctrl.GetChildren()[:8]:
            c_name = str(child.Name or "").strip()
            if " - " in c_name and any(k in c_name for k in ("Chrome", "Edge", "360", "Brave", "Firefox")):
                full_title = c_name.lower()
                break
    except Exception:
        pass

    if full_title:
        # Short aliases such as "to" occur inside ordinary page titles and
        # cannot prove account identity. Only accept a meaningful account label.
        if len(account_name) >= 3 and account_name in full_title:
            return True
        if account_email:
            if account_email in full_title:
                return True
            if "@" in account_email:
                user_part, domain_part = account_email.split("@", 1)
                if domain_part and domain_part in full_title:
                    return True
                if len(user_part) >= 3 and user_part in full_title:
                    return True

    # 2. 检查进程启动参数中的 --profile-directory 或 --remote-debugging-port
    try:
        user32 = ctypes.windll.user32
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid))
        if not pid.value:
            return False
        proc = psutil.Process(pid.value)
        cmdline = " ".join(proc.cmdline() or []).lower()
        if target_profile:
            profile_token = f"--profile-directory={target_profile}"
            if profile_token in cmdline:
                return True
        if target_cdp:
            cdp_token = f"--remote-debugging-port={int(target_cdp)}"
            if cdp_token in cmdline:
                return True
        # A configured profile/CDP/account is an identity constraint, not a
        # hint. If none of those identifiers matched, fail closed. The former
        # unconditional True caused every Dreamina account to resolve to the
        # only open Chrome window and then overwrite its saved HWND.
        if target_profile or target_cdp or account_email or account_name:
            return False
        return True
    except Exception:
        return False


def _find_target_focus_window(target: Dict[str, Any], windows) -> Any:
    """Find only a window that matches the saved target page and profile, never process-only."""
    target_hwnd = int(target.get("hwnd") or 0)
    if target_hwnd and _target_window_matches_profile(target, target_hwnd):
        for window in windows:
            if int(getattr(window, "_hWnd", 0) or 0) == target_hwnd:
                if _target_window_matches_page(target, getattr(window, "title", "")):
                    return window
                # 保存的 HWND 可能已经复用或页面已切换；继续按页面标题查找，
                # 不要因为旧句柄失效就启动第二个浏览器窗口。
                break
    for window in windows:
        hwnd = int(getattr(window, "_hWnd", 0) or 0)
        title = str(getattr(window, "title", "") or "")
        if _target_window_matches_page(target, title) and _target_window_matches_profile(target, hwnd):
            return window

    # 360 does not expose Chrome profile/CDP arguments. When the saved HWND is
    # stale, accept a process-only fallback only if exactly one matching 360
    # page exists; multiple candidates must fail closed to avoid account mixups.
    is_360 = "360" in str(target.get("process_name") or "").lower() or "360" in str(target.get("name") or "").lower()
    if is_360:
        candidates = []
        for window in windows:
            hwnd = int(getattr(window, "_hWnd", 0) or 0)
            title = str(getattr(window, "title", "") or "")
            if not hwnd or not _target_window_matches_page(target, title):
                continue
            try:
                pid = ctypes.c_ulong()
                ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value and "360" in psutil.Process(pid.value).name().lower():
                    candidates.append(window)
            except Exception:
                continue
        if len(candidates) == 1:
            return candidates[0]
    return None


def _wait_for_target_focus_window(target: Dict[str, Any], timeout_sec: float = 5.0) -> Any:
    """Wait for the saved target window to finish navigation before opening another one."""
    import pygetwindow as gw
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        window = _find_target_focus_window(target, gw.getAllWindows())
        if window is not None:
            return window
        time.sleep(0.25)
    return None


def _wait_for_target_page(target: Dict[str, Any], hwnd: int, timeout_sec: float = 8.0) -> bool:
    """Wait for a target page to be addressable/rendered before physical clicks."""
    import pygetwindow as gw
    if hwnd:
        current = next((w for w in gw.getAllWindows() if int(getattr(w, "_hWnd", 0) or 0) == int(hwnd)), None)
        title = str(getattr(current, "title", "") or "") if current else ""
        if title and _target_window_matches_page(target, title):
            return True

    launch_url = _target_launch_url(target)
    focus_strategy = str(target.get("focus_strategy") or "auto").lower()
    is_360_browser = "360" in str(target.get("process_name") or "").lower()
    # 物理模式不应等待一个可能失效的历史 CDP 端口；360 auto 也明确走物理
    # 路径。否则每次测试都会先白等一轮 CDP 超时，再进入窗口标题等待。
    use_cdp = focus_strategy != "physical" and not (focus_strategy == "auto" and is_360_browser)
    if use_cdp and target.get("cdp_port") and launch_url:
        try:
            from cdp_browser import wait_for_page, urlparse_host
            if wait_for_page(int(target["cdp_port"]), url_part=urlparse_host(launch_url), timeout=2.0):
                return True
        except Exception:
            pass

    deadline = time.time() + timeout_sec
    last_title = ""
    stable_since = time.time()
    while time.time() < deadline:
        current = next((w for w in gw.getAllWindows() if int(getattr(w, "_hWnd", 0) or 0) == int(hwnd)), None)
        title = str(getattr(current, "title", "") or "") if current else ""
        if title != last_title:
            last_title = title
            stable_since = time.time()
        if _target_window_matches_page(target, title) and time.time() - stable_since >= 1.0:
            return True
        time.sleep(0.25)
    return False


def open_target_page(target: Dict[str, Any]) -> Dict[str, Any]:
    """Open/navigate the saved account page without running a focus action."""
    base_url = _target_launch_url(target)
    if not base_url:
        return {"ok": False, "error": "该账号没有可打开的目标页面地址"}
    # Bind every opened page to its registered account target.  The extension
    # persists this value in sessionStorage and uses it to claim both injection
    # and harvest commands.  Opening the raw platform URL left the page unable
    # to receive either kind of account-scoped command.
    url = _extension_launch_url(base_url, str(target.get("id") or "").strip())
    # Only wait for an extension command when this exact target has polled
    # recently. Saved extension/account metadata outlives the tab and used to
    # add a fixed four-second timeout whenever that tab was no longer online.
    extension_live = False
    target_id = str(target.get("id") or "").strip()
    if target_id:
        try:
            from routes.web_injection_command_routes import is_web_target_extension_live
            if is_web_target_extension_live(target_id, min_protocol=2, max_age_sec=15.0):
                extension_live = True
        except Exception:
            extension_live = False
        if not extension_live:
            try:
                from routes.web_injection_command_routes import list_open_extension_pages
                if any(
                    str(p.get("target_id") or "") == target_id
                    for p in list_open_extension_pages(min_protocol=2, max_age_sec=15.0)
                ):
                    extension_live = True
            except Exception:
                pass
    if extension_live:
        inspected = dispatch_via_web_extension(
            target,
            prompt="",
            action="inspect",
            timeout_sec=2.0,
            allow_auto_open=False,
        )
        if inspected.get("ok"):
            return {
                "ok": True,
                "message": "已激活对应浏览器账号的目标页面",
                "url": url,
                "details": inspected.get("details") or {},
            }
        return {
            "ok": False,
            "error": f"对应浏览器账号已在线，但聚焦失败（{inspected.get('error') or '未知错误'}），已阻止重复打开",
            "url": url,
        }

    # A complete Chrome profile mapping is the authoritative account identity.
    # Starting Chrome with that user-data/profile pair is immediate and routes
    # the URL to the correct Google account even when its old extension tab,
    # CDP port, or HWND is stale.
    has_exact_profile = bool(target.get("browser_user_data_dir") and target.get("browser_profile_directory"))
    if has_exact_profile and _launch_target_browser(target, str(target.get("id") or "").strip() or None):
        return {"ok": True, "message": "已打开对应浏览器账号和目标页面，请等待页面加载完成", "url": url}

    try:
        if target.get("cdp_port"):
            from cdp_browser import navigate_to_url
            if navigate_to_url(int(target["cdp_port"]), url):
                return {"ok": True, "message": "已在对应浏览器账号中打开目标页面", "url": url}
    except Exception:
        pass

    hwnd = int(target.get("hwnd") or 0)
    saved_hwnd_valid = False
    if hwnd and os.name == "nt":
        try:
            user32 = ctypes.windll.user32
            pid = ctypes.c_ulong()
            if user32.IsWindow(hwnd):
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                actual_process = psutil.Process(pid.value).name().lower() if pid.value else ""
                expected_process = str(target.get("process_name") or Path(str(target.get("browser_executable") or "")).name).lower()
                saved_hwnd_valid = bool(actual_process and (not expected_process or actual_process == expected_process))
        except Exception:
            saved_hwnd_valid = False
    if not saved_hwnd_valid:
        try:
            import pygetwindow as gw
            matching_win = _find_target_focus_window(target, gw.getAllWindows())
            if matching_win is not None:
                hwnd = int(getattr(matching_win, "_hWnd", 0) or 0)
        except Exception:
            pass
    if hwnd and os.name == "nt" and (saved_hwnd_valid or _target_window_matches_profile(target, hwnd)):
        try:
            import pyautogui
            import pyperclip
            user32 = ctypes.windll.user32
            if user32.IsWindow(hwnd):
                from inject_to_ide import _bring_window_to_foreground
                if user32.IsIconic(hwnd):
                    user32.ShowWindow(hwnd, 9)
                else:
                    user32.ShowWindow(hwnd, 5)
                _bring_window_to_foreground(hwnd, user32=user32)
                deadline = time.time() + 1.0
                while time.time() < deadline and int(user32.GetForegroundWindow() or 0) != hwnd:
                    time.sleep(0.05)
                if int(user32.GetForegroundWindow() or 0) != hwnd:
                    return {
                        "ok": False,
                        "error": "目标浏览器未成功成为前台窗口，已停止打开页面，未发送任何键盘输入",
                    }
                old_clipboard = pyperclip.paste()
                try:
                    pyautogui.hotkey("ctrl", "l")
                    time.sleep(0.1)
                    if int(user32.GetForegroundWindow() or 0) != hwnd:
                        return {"ok": False, "error": "打开地址栏时前台窗口发生变化，已停止输入"}
                    pyperclip.copy(url)
                    pyautogui.hotkey("ctrl", "v")
                    time.sleep(0.1)
                    if int(user32.GetForegroundWindow() or 0) != hwnd:
                        return {"ok": False, "error": "粘贴地址后前台窗口发生变化，已停止提交"}
                    pyautogui.press("enter")
                finally:
                    try:
                        pyperclip.copy(old_clipboard)
                    except Exception:
                        pass
                return {"ok": True, "message": "已在当前账号浏览器窗口打开目标页面", "url": url}
        except Exception:
            pass

    return {"ok": False, "error": "绑定的浏览器窗口已失效且账号插件未连接；已阻止在最近使用的浏览器中打开"}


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


def _uia_prompt_control(window_control, target: Dict[str, Any], timeout_sec: float = 6.0):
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


def _uia_set_prompt_value(control, value: str) -> bool:
    try:
        pattern = control.GetValuePattern()
        if pattern is None:
            return False
        pattern.SetValue(str(value))
        time.sleep(0.1)
        return _uia_control_value(control) == str(value)
    except Exception:
        return False


def _uia_focus_prompt_control(window, control) -> bool:
    try:
        hwnd = int(getattr(window, "NativeWindowHandle", 0) or 0)
        if hwnd and os.name == "nt":
            try:
                ctypes.windll.user32.SetForegroundWindow(hwnd)
            except Exception:
                pass
        control.SetFocus()
        time.sleep(0.15)
        import uiautomation as auto
        focused = auto.GetFocusedControl() if hasattr(auto, "GetFocusedControl") else None
        if focused is None:
            return False
        focused_type = str(getattr(focused, "ControlTypeName", "") or "")
        if focused_type == "DocumentControl":
            return False
        return True
    except Exception:
        return False


def _refresh_flow_if_visually_blank(window, target: Dict[str, Any]) -> bool:
    platform_id = str(target.get("platform_config_id") or target.get("platform_id") or "").lower()
    if platform_id != "flow":
        return False
    title = str(getattr(window, "Name", "") or "").lower()
    needs_refresh = any(
        token in title
        for token in ("application error", "client-side exception", "aw, snap")
    )
    if not needs_refresh:
        try:
            import capture_window
            hwnd = int(getattr(window, "NativeWindowHandle", 0) or 0)
            img = None
            if hasattr(capture_window, "capture_window_winrt"):
                img = capture_window.capture_window_winrt(hwnd)
            if img is None and hasattr(capture_window, "capture_window_client"):
                img = capture_window.capture_window_client(hwnd)
            if img is not None:
                extrema = img.convert("L").getextrema()
                if extrema and extrema[1] <= 8:
                    needs_refresh = True
        except Exception:
            pass
    if not needs_refresh:
        return False
    try:
        from inject_to_ide import _send_key_combination
        _send_key_combination(0x74)
        time.sleep(1.5)
        return True
    except Exception:
        return False


def _uia_replace_prompt_via_keyboard(window, control, prompt: str) -> bool:
    from inject_to_ide import robust_copy, _send_key_combination
    VK_CONTROL, VK_A, VK_V = 0x11, 0x41, 0x56
    control.SetFocus()
    robust_copy(prompt)
    _send_key_combination(VK_CONTROL, VK_A)
    time.sleep(0.1)
    _send_key_combination(VK_CONTROL, VK_V)
    time.sleep(0.6)
    return _uia_control_value(control) == prompt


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
    allow_auto_open: bool = True,
    verify_focus_text: bool = True,
    wait_for_page: bool = True,
    auto_send: bool = False,
    timeout_sec: float = 6.0,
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
    if window is not None and not _target_window_matches_page(target, str(window.Name or "")):
        window = None
    if window is None and windows:
        title_matches = [
            item for item in windows.values()
            if _target_window_matches_page(target, str(item.Name or ""))
        ]
        if title_matches:
            foreground = int(ctypes.windll.user32.GetForegroundWindow() or 0)
            window = next(
                (item for item in title_matches if int(item.NativeWindowHandle or 0) == foreground),
                title_matches[-1],
            )
    if window is None:
        if not allow_auto_open:
            return {"ok": False, "error": "目标账号窗口未打开；请先点击“打开页面”，等待页面加载后再测试聚焦"}
        platform_id = str(target.get("platform_config_id") or target.get("platform_id") or "").lower()
        has_exact_profile = bool(target.get("browser_user_data_dir") and target.get("browser_profile_directory"))
        if platform_id == "flow" and not has_exact_profile:
            return {"ok": False, "error": "Flow 目标未绑定精确浏览器账号配置，已阻止自动打开错误账号窗口"}
        window, error = _launch_target_uia_window(target)
        if not window:
            return {"ok": False, "error": error}
    hwnd = int(window.NativeWindowHandle or 0)
    if wait_for_page and (target.get("launch_url") or target.get("window_title")) and not _wait_for_target_page(target, hwnd, timeout_sec=8.0):
        return {"ok": False, "error": "目标页面尚未加载完成或页面地址不匹配，请等待页面稳定后重试"}
    try:
        user32 = ctypes.windll.user32
        user32.ShowWindow(hwnd, 9)
        user32.SetForegroundWindow(hwnd)
    except Exception:
        pass
    _refresh_flow_if_visually_blank(window, target)
    control = _uia_prompt_control(window, target, timeout_sec=timeout_sec)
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
        if not verify_focus_text:
            details["focus_text_skipped"] = True
            return {"ok": True, "message": "已确认输入框聚焦（未写入测试文字）", "details": details}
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
        # 聚焦测试不应把验证文本留在业务输入框中；清空后页面显示的
        # “您希望创作什么内容？”属于 placeholder，不是实际输入内容。
        _send_key_combination(0x11, 0x41)
        _send_key_combination(0x08)
        time.sleep(0.25)
        details["focus_text_confirmed"] = True
        details["focus_text_cleared"] = True
        return {"ok": True, "message": "已确认输入框聚焦，测试文字已清除", "details": details}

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
        wrote = False
        for attempt in range(3):
            control = _uia_prompt_control(window, target, timeout_sec=4.0) or control
            if _uia_replace_prompt_via_keyboard(window, control, prompt):
                wrote = True
                break
            time.sleep(0.4 + attempt * 0.3)
        actual = _uia_control_value(control)
        if not wrote and actual != prompt:
            return {"ok": False, "error": f"Prompt 编辑框未保留文本（期望 {len(prompt)} 字符，实际 {len(actual)} 字符）"}
        details["prompt_write_method"] = "verified_keyboard_paste"
    details["prompt_confirmed"] = True
    details["prompt_length"] = len(prompt)

    if auto_send:
        # 只有在输入框内容回读确认后才提交，避免页面重建时误触生成。
        _send_key_combination(0x0D)
        time.sleep(0.35)
        details["auto_send"] = True

    count = _increment_target_daily_count(str(target.get("id") or ""))
    return {
        "ok": True,
        "message": "页面语义编辑框已确认图文派发完成",
        "daily_count": count,
        "details": details,
    }



def _locator_extension_candidates() -> List[Path]:
    """浏览器扩展目录候选：当前配置的项目，其次同级的 aide-video 检出。

    不写死盘符；调用方只使用真实存在的目录。
    """
    candidates: List[Path] = []
    try:
        from paths import PROJECT_ROOT
        candidates.append(Path(str(PROJECT_ROOT)) / "tools" / "locator-extension")
    except Exception:
        pass
    candidates.append(Path(__file__).resolve().parents[2] / "aide-video" / "tools" / "locator-extension")
    return candidates


_DOWNLOAD_DIR_NAMES = (
    "Downloads",
    "下载",
    "360Downloads",
    "360极速浏览器X下载",
    "360极速浏览器下载",
)


def _existing_drive_roots() -> List[Path]:
    """当前机器真实存在的本地盘符根目录（不写死任何盘符）。

    只取固定盘与可移动盘：网络映射盘断线时探测会卡住，光驱也会拖慢扫描。
    """
    roots: List[Path] = []
    if os.name != "nt":
        return roots
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        mask = int(kernel32.GetLogicalDrives())
    except Exception:
        return roots
    for index, letter in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ"):
        if not mask & (1 << index):
            continue
        root = Path(f"{letter}:\\")
        try:
            drive_type = int(kernel32.GetDriveTypeW(str(root)))
        except Exception:
            drive_type = 0
        if drive_type not in (2, 3):  # DRIVE_REMOVABLE / DRIVE_FIXED
            continue
        try:
            if root.is_dir():
                roots.append(root)
        except OSError:
            continue
    return roots


def _known_downloads_folder() -> Optional[Path]:
    """Windows「下载」已知文件夹（注册表），即系统默认下载目录。"""
    if os.name != "nt":
        return None
    try:
        import winreg
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            value, _kind = winreg.QueryValueEx(
                key, "{374DE290-123F-4565-9164-39C4925E467B}"
            )
    except Exception:
        return None
    try:
        folder = Path(os.path.expandvars(str(value)))
        return folder if folder.is_dir() else None
    except OSError:
        return None


def get_known_download_dirs(target_obj: Optional[Dict[str, Any]] = None) -> List[Path]:
    """
    自动聚合全浏览器下载目录：
    1. 当前选中标定目标显式绑定的专属下载路径 (如 360/自定义目录)
    2. 从注册表与 web_targets 历史中提取的自定义下载目录
    3. 系统默认 Downloads、桌面及本机各盘常见双核浏览器下载目录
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

    # 1b. 系统「下载」已知文件夹（注册表默认下载目录）
    known_downloads = _known_downloads_folder()
    if known_downloads:
        dirs.add(known_downloads)

    # 2. 从 web_targets.json 历史中读取所有已登记过的自定义目录
    try:
        from routes.misc_routes import _read_web_targets
        for t in _read_web_targets():
            c_dir = t.get("download_dir") or t.get("download_path")
            if c_dir and os.path.isdir(c_dir):
                dirs.add(Path(c_dir))
    except Exception:
        pass

    # 3. 本机实际存在的盘符 × 常见国内浏览器下载目录名（运行时推导，不写死盘符）
    for root in _existing_drive_roots():
        for name in _DOWNLOAD_DIR_NAMES:
            p = root / name
            if p.is_dir():
                dirs.add(p)

    return [d for d in dirs if d.exists()]


def set_image_to_clipboard(image_path: str) -> bool:
    """将指定图片文件作为 Bitmap 数据和文件列表写入 Windows 系统剪贴板（保留真实文件名）"""
    abs_path = os.path.abspath(image_path)
    if not os.path.exists(abs_path):
        print(f"[ERROR] Image file does not exist: {abs_path}", flush=True)
        return False

    if os.name != "nt":
        print("[WARN] Image clipboard write only supported on Windows", flush=True)
        return False

    try:
        import base64
        ps_script = f"""
Add-Type -AssemblyName System.Windows.Forms
$data = New-Object System.Windows.Forms.DataObject
$files = New-Object System.Collections.Specialized.StringCollection
$files.Add(@'
{abs_path}
'@)
$data.SetFileDropList($files)
[System.Windows.Forms.Clipboard]::SetDataObject($data, $true)
"""
        encoded = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
        creationflags = 0x08000000  # CREATE_NO_WINDOW
        result = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-EncodedCommand", encoded],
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


_COORDINATE_PROFILE_FIELDS = (
    "coord_mode_x", "coord_mode_y", "pct_x", "pct_y",
    "offset_x", "offset_y", "margin_edge_x", "margin_edge_y",
)


def _monitor_coordinate_key(hwnd: int) -> str:
    """Return the stable physical-monitor key used by screenshot calibration."""
    if os.name != "nt" or not hwnd:
        return "default"
    try:
        user32 = ctypes.windll.user32
        rect = RECT()
        if not user32.GetWindowRect(int(hwnd), ctypes.byref(rect)):
            return "default"
        center_x = (rect.left + rect.right) // 2
        center_y = (rect.top + rect.bottom) // 2

        # screenshot_engine already resolves a monitor to a device-identity hash.
        # Reuse it so screenshot crops and physical input profiles follow the same
        # monitor when the primary display changes or a monitor moves in the layout.
        import screenshot_engine
        for monitor in screenshot_engine.get_all_monitors():
            if (monitor.get("left", 0) <= center_x < monitor.get("right", 0)
                    and monitor.get("top", 0) <= center_y < monitor.get("bottom", 0)):
                return str(monitor.get("config_key") or monitor.get("name") or "default")
    except Exception as exc:
        print(f"[WARN] Failed to resolve coordinate monitor: {exc}", flush=True)
    return "default"


def _coordinate_profile_for(target: Dict[str, Any], hwnd: int, *, viewport: bool = False) -> Dict[str, Any]:
    """Choose the current monitor profile, falling back to legacy target fields."""
    reference = target.get("coordinate_reference")
    if not isinstance(reference, dict):
        reference = {}
    profiles = target.get("coordinate_profiles")
    profile = {}
    current_profile = False
    if isinstance(profiles, dict):
        key = _monitor_coordinate_key(hwnd)
        profile = profiles.get(key) or {}
        current_profile = bool(profiles.get(key))
        # A target calibrated before monitor identity was available may carry
        # a tiny legacy `default` profile alongside the real monitor profile.
        # Falling back to that record can scale a normal 500px margin from a
        # 39px client height into tens of thousands of pixels. Prefer the
        # calibration's recorded monitor, then the largest plausible profile,
        # and only then use the legacy default.
        if not profile:
            reference_key = str(reference.get("monitor_key") or "").strip()
            profile = profiles.get(reference_key) or {}
        if not profile:
            plausible = [
                value for value in profiles.values()
                if isinstance(value, dict)
                and float(value.get("client_width") or 0) >= 500
                and float(value.get("client_height") or 0) >= 300
            ]
            if plausible:
                profile = max(
                    plausible,
                    key=lambda value: float(value.get("client_width") or 0)
                    * float(value.get("client_height") or 0),
                )
        if not profile:
            profile = profiles.get("default") or {}
        if not profile and len(profiles) == 1:
            # A profile captured before monitor identity was available is still
            # safer than treating its pixel margins as native pixels.
            profile = next(iter(profiles.values())) or {}
    if not isinstance(profile, dict):
        profile = {}

    result = dict(profile)
    for field in _COORDINATE_PROFILE_FIELDS:
        if field not in result and target.get(field) is not None:
            result[field] = target.get(field)
    dimension_prefix = "viewport" if viewport else "client"
    ref_w = result.get(f"{dimension_prefix}_width")
    ref_h = result.get(f"{dimension_prefix}_height")
    if ref_w is None:
        ref_w = reference.get(f"{dimension_prefix}_width")
    if ref_h is None:
        ref_h = reference.get(f"{dimension_prefix}_height")
    if viewport:
        ref_w = ref_w or target.get("viewport_width")
        ref_h = ref_h or target.get("viewport_height")
    result["reference_width"] = ref_w
    result["reference_height"] = ref_h
    result["_profile_current_monitor"] = current_profile
    # Inputs near either edge are normally edge-anchored in a resizable browser.
    # Preserve the calibrated top/bottom gap when the window is resized;
    # percentage-only positioning would otherwise move them into the wrong row.
    try:
        pct_y = float(result.get("pct_y"))
        if (result.get("coord_mode_y") or "percent") != "margin" and ref_h:
            if pct_y >= 0.65:
                result["percent_anchor_y"] = "bottom"
                result["anchor_offset_y"] = float(ref_h) * (1.0 - pct_y)
            elif pct_y <= 0.35:
                result["percent_anchor_y"] = "top"
                result["anchor_offset_y"] = float(ref_h) * pct_y
    except (TypeError, ValueError):
        pass
    return result


def _scaled_coordinate_settings(target: Dict[str, Any], hwnd: int, current_w: int, current_h: int,
                                *, viewport: bool = False) -> Dict[str, Any]:
    """Resolve a coordinate profile and scale pixel margins to current geometry."""
    profile = _coordinate_profile_for(target, hwnd, viewport=viewport)
    try:
        scale_x = current_w / max(float(profile.get("reference_width") or current_w), 1.0)
        scale_y = current_h / max(float(profile.get("reference_height") or current_h), 1.0)
    except (TypeError, ValueError):
        scale_x = scale_y = 1.0

    offset_x = profile.get("offset_x")
    offset_y = profile.get("offset_y")
    try:
        offset_x = float(offset_x or 0) * scale_x
    except (TypeError, ValueError):
        offset_x = 0.0
    try:
        offset_y = float(offset_y or 0) * scale_y
    except (TypeError, ValueError):
        offset_y = 0.0
    profile["offset_x_scaled"] = offset_x
    profile["offset_y_scaled"] = offset_y
    try:
        anchor_scale_y = 1.0 if profile.get("_profile_current_monitor") else scale_y
        profile["anchor_offset_y_scaled"] = float(profile.get("anchor_offset_y") or 0) * anchor_scale_y
    except (TypeError, ValueError):
        profile["anchor_offset_y_scaled"] = 0.0
    return profile


def update_coordinate_profiles(target: Dict[str, Any]) -> Dict[str, Any]:
    """Capture the current window/monitor geometry when a target is saved.

    This is deliberately best-effort: old targets and non-Windows callers keep
    their existing schema and behavior. Re-saving a target on another monitor
    adds a profile instead of overwriting the first monitor's calibration.
    """
    if os.name != "nt":
        return target
    try:
        hwnd = int(target.get("hwnd") or 0)
        if not hwnd or not ctypes.windll.user32.IsWindow(hwnd):
            return target
        rect = RECT()
        if not ctypes.windll.user32.GetClientRect(hwnd, ctypes.byref(rect)):
            return target
        client_w = max(rect.right - rect.left, 1)
        client_h = max(rect.bottom - rect.top, 1)
        profile = {
            field: target.get(field)
            for field in _COORDINATE_PROFILE_FIELDS
            if target.get(field) is not None
        }
        profile.update({"client_width": client_w, "client_height": client_h})
        viewport_rect = _browser_viewport_rect(hwnd)
        if viewport_rect is not None:
            profile["viewport_width"] = max(viewport_rect.right - viewport_rect.left, 1)
            profile["viewport_height"] = max(viewport_rect.bottom - viewport_rect.top, 1)

        monitor_key = _monitor_coordinate_key(hwnd)
        profiles = target.get("coordinate_profiles")
        profiles = dict(profiles) if isinstance(profiles, dict) else {}
        profiles[monitor_key] = profile
        target["coordinate_profiles"] = profiles
        reference = target.get("coordinate_reference")
        if not isinstance(reference, dict):
            reference = {
                "monitor_key": monitor_key,
                "client_width": client_w,
                "client_height": client_h,
            }
            if profile.get("viewport_width"):
                reference["viewport_width"] = profile["viewport_width"]
                reference["viewport_height"] = profile["viewport_height"]
            target["coordinate_reference"] = reference
    except Exception as exc:
        print(f"[WARN] Failed to capture coordinate profile: {exc}", flush=True)
    return target


def _browser_viewport_rect(hwnd: int):
    """Return the screen rectangle of Chromium's actual web-rendering child window."""
    if os.name != "nt" or not hwnd:
        return None
    user32 = ctypes.windll.user32
    target_class = "Chrome_RenderWidgetHostHWND"
    found = []
    enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def visit(child, _lparam):
        buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(child, buf, 256)
        if buf.value == target_class and user32.IsWindowVisible(child):
            rect = RECT()
            if user32.GetWindowRect(child, ctypes.byref(rect)):
                if rect.right > rect.left and rect.bottom > rect.top:
                    found.append(rect)
                    return False
        return True

    try:
        user32.EnumChildWindows(int(hwnd), enum_proc(visit), 0)
    except Exception:
        return None
    if not found:
        return None
    return found[0]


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
    # PixVerse targets are the user's existing ground-truth map of Chrome
    # windows to Google accounts. Reuse that map when the same window is used
    # to capture a Doubao input; never infer the account from a shared Chrome
    # process or from the page title.
    known_browser = next(
        (
            item for item in current_existing
            if int(item.get("hwnd") or 0) == int(root_hwnd)
            and str(item.get("account_email") or "").strip()
            and str(item.get("platform_id") or item.get("platform_config_id") or "").lower() == "pixverse"
        ),
        None,
    )
    if known_browser:
        for key in (
            "account_email", "account_name", "browser_instance_id", "browser_instance_label",
            "browser_user_data_dir", "browser_profile_directory", "cdp_port",
        ):
            value = known_browser.get(key)
            if value not in (None, ""):
                browser_identity[key] = value
    launch_url = _capture_browser_url(root_hwnd)
    platform_name = _browser_target_name(launch_url, proc_name, browser_identity, platform_name)
    default_download_dir = str(Path.home() / "Downloads")

    target_id = f"target_{int(time.time() * 1000) % 100000}"
    entry = {
        "id": target_id,
        "name": platform_name,
        "window_title": win_title,
        "process_name": proc_name,
        "hwnd": root_hwnd,
        **browser_identity,
        "launch_url": launch_url,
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
    # Keep the calibration geometry and monitor identity alongside the legacy
    # percentage fields. This makes a newly calibrated target immediately
    # usable by both the old and the adaptive coordinate paths.
    update_coordinate_profiles(entry)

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


def _physical_focus_click(target: Dict[str, Any], hwnd: int, *, log_prefix: str = "PHYSICAL") -> Dict[str, Any]:
    """Click the calibrated input point using the same geometry as focus testing."""
    if os.name != "nt" or not hwnd:
        return {"ok": False, "error": "无法执行 Windows 物理坐标聚焦"}

    import pyautogui
    user32 = ctypes.windll.user32

    client_rect = RECT()
    if not user32.GetClientRect(hwnd, ctypes.byref(client_rect)):
        return {"ok": False, "error": "无法读取目标窗口客户区大小"}

    win_w = max(client_rect.right - client_rect.left, 1)
    win_h = max(client_rect.bottom - client_rect.top, 1)
    coordinate = _scaled_coordinate_settings(target, hwnd, win_w, win_h)
    mode_x = coordinate.get("coord_mode_x") or "percent"
    mode_y = coordinate.get("coord_mode_y") or "percent"
    if mode_x == "margin":
        margin_x = int(round(coordinate.get("offset_x_scaled", 0)))
        edge_x = coordinate.get("margin_edge_x") or "left"
        click_x = margin_x if edge_x == "left" else (win_w - margin_x)
    else:
        click_x = int(float(coordinate.get("pct_x", 0.5)) * win_w)
    if mode_y == "margin":
        margin_y = int(round(coordinate.get("offset_y_scaled", 0)))
        edge_y = coordinate.get("margin_edge_y") or "top"
        click_y = margin_y if edge_y == "top" else (win_h - margin_y)
    elif coordinate.get("percent_anchor_y") == "bottom":
        click_y = int(round(win_h - coordinate.get("anchor_offset_y_scaled", 0)))
    elif coordinate.get("percent_anchor_y") == "top":
        click_y = int(round(coordinate.get("anchor_offset_y_scaled", 0)))
    elif coordinate.get("pct_y") is not None:
        click_y = int(float(coordinate.get("pct_y", 0.5)) * win_h)
    elif target.get("top_y") is not None:
        click_y = int(target["top_y"])
    else:
        click_y = int(float(coordinate.get("pct_y", 0.5)) * win_h)

    screen_pt = POINT(click_x, click_y)
    user32.ClientToScreen(hwnd, ctypes.byref(screen_pt))
    print(f"[{log_prefix}] Clicking calibrated input at screen ({screen_pt.x}, {screen_pt.y})", flush=True)
    pyautogui.click(screen_pt.x, screen_pt.y)
    time.sleep(0.1)
    return {
        "ok": True,
        "message": f"已在屏幕 ({screen_pt.x}, {screen_pt.y}) 执行物理点击聚焦",
        "coords": {
            "screen_x": screen_pt.x,
            "screen_y": screen_pt.y,
            "client_x": click_x,
            "client_y": click_y,
            "win_w": win_w,
            "win_h": win_h,
        },
    }


def _resolve_platform_target_window(
    target: Dict[str, Any],
    *,
    allow_auto_open: bool,
    launch_timeout_sec: float = 15.0,
) -> Tuple[Any, str]:
    """Resolve and remember the exact browser window for a configured target.

    Platform settings and storyboard dispatch must use one HWND/title lookup;
    otherwise the same account can be tested in one browser window and
    dispatched to another when multiple Dreamina windows exist.
    """
    import pygetwindow as gw

    user32 = ctypes.windll.user32
    win = _find_target_focus_window(target, gw.getAllWindows())
    if not win and target.get("hwnd") and user32.IsWindow(int(target.get("hwnd") or 0)):
        # A valid HWND may be in the middle of navigation. Wait before opening
        # a duplicate browser window.
        win = _wait_for_target_focus_window(target, timeout_sec=5.0)

    if not win:
        if not allow_auto_open:
            return None, "目标账号页面未打开或页面不匹配；请先点击“打开页面”，等待加载后再测试聚焦"
        target_id = str(target.get("id") or "").strip() or None
        if not _launch_target_browser(target, target_id):
            title = target.get("window_title") or target.get("name") or ""
            return None, f"未找到匹配的目标页面且无法打开浏览器: {title}"
        deadline = time.time() + launch_timeout_sec
        while time.time() < deadline and not win:
            time.sleep(0.5)
            win = _find_target_focus_window(target, gw.getAllWindows())
        if not win:
            return None, "已打开浏览器，但没有捕获到匹配的目标页面；请先确认页面地址"

    # Browser refresh/open may create a new top-level window. Persist this exact
    # handle so settings focus and storyboard dispatch converge on it.
    target["hwnd"] = int(getattr(win, "_hWnd", 0) or 0)
    try:
        # 若标定基线为全屏最大化 (例如 1920x1032)，自动恢复最大化状态，避免窗口化缩放产生坐标偏离
        ref = target.get("coordinate_reference") or {}
        if ref.get("client_width", 0) >= 1900 and not win.isMaximized:
            user32.ShowWindow(target["hwnd"], 3)  # SW_MAXIMIZE
            time.sleep(0.3)
    except Exception:
        pass
    return win, ""


def inject_to_native_target(
    target: Dict[str, Any],
    prompt: str,
    image_path: Optional[str] = None,
    image_paths: Optional[List[str]] = None,
    auto_send: bool = False,
    allow_native_fallback: bool = True,
    generation_type: str = "",
    requested_duration_sec: float = 0,
    project_id: str = "",
    shot_id: str = "",
) -> Dict[str, Any]:
    """
    向已标定的目标窗口与输入框位置执行图文注入。
    """
    import pyautogui
    from inject_to_ide import activate_window, robust_copy, _send_key_combination, find_window_by_aliases

    platform_id = str(target.get("platform_id") or target.get("platform_config_id") or "").lower()
    model_label = str(target.get("model_web_label") or "").strip()
    is_360 = "360" in str(target.get("process_name") or "").lower()
    if "jimeng" in platform_id and model_label:
        try:
            from cdp_browser import prepare_jimeng_video_dispatch
            prepared = prepare_jimeng_video_dispatch(
                int(target.get("cdp_port") or 9222),
                _target_launch_url(target),
                model_label,
                str(target.get("reference_mode") or "text"),
            )
        except Exception as exc:
            prepared = {"ok": False, "error": str(exc)}
        if not prepared.get("ok") and not is_360:
            return {"ok": False, "error": prepared.get("error") or "无法确认即梦模型与参考模式"}

    platform_target = bool(target.get("platform_config_id"))
    focus_strategy = str(target.get("focus_strategy") or "auto").lower()
    physical_mode = not platform_target or focus_strategy == "physical" or (focus_strategy == "auto" and is_360)
    ordered_image_paths = _dedupe_image_paths_by_content(
        list(image_paths or []) + ([image_path] if image_path else [])
    )
    # A multi-reference upload can take longer than the old fixed 15-second
    # acknowledgement window.  Once queued, a timeout is ambiguous and must
    # never invite an automatic resend of the same generation.
    extension_timeout_sec = min(180.0, max(45.0, 30.0 + 20.0 * len(ordered_image_paths)))
    # The current extension/UIA protocol carries one image path. Preserve that
    # path for single-image tasks; multi-reference tasks use the same calibrated
    # physical paste path so every ordered reference reaches Jimeng.
    if len(ordered_image_paths) > 1:
        physical_mode = True

    is_omni_mode = bool(target.get("multi_reference") or str(target.get("reference_mode") or "").lower() in ("omni", "multi") or "jimeng" in platform_id)
    if not allow_native_fallback and len(ordered_image_paths) > 1 and not is_omni_mode:
        return {
            "ok": False,
            "error": "视频图生视频当前要求每个镜头只绑定一张参考图；已拒绝多图派发，避免重复粘贴或错序",
            "details": {"reference_image_count": len(ordered_image_paths), "reference_image_paths": ordered_image_paths},
        }

    jimeng_cdp_upload = False

    # 360 目标通常没有可用 CDP，但只要账号页加载了 AideLink 扩展，仍然
    # 可以通过网页 DOM 队列完成单次图片上传、Prompt 回读和发送。必须先
    # 尝试这条工具通道；只有平台设置/人工排障显式允许时才可以落到坐标。
    extension_live = False
    if platform_target:
        try:
            from routes.web_injection_command_routes import is_web_target_extension_live
            extension_live = bool(
                is_web_target_extension_live(
                    str(target.get("id") or ""), min_protocol=4, max_age_sec=12.0
                )
            )
        except Exception:
            extension_live = False

    if platform_target and (is_360 or physical_mode) and (extension_live or not allow_native_fallback):
        result = dispatch_via_web_extension(
            target,
            prompt=prompt,
            image_path=ordered_image_paths[0] if ordered_image_paths else image_path,
            image_paths=ordered_image_paths,
            action="inject_and_send" if auto_send else "inject",
            allow_auto_open=False,
            timeout_sec=extension_timeout_sec,
            generation_type=generation_type,
            requested_duration_sec=requested_duration_sec,
            project_id=project_id,
            shot_id=shot_id,
        )
        if result.get("ok"):
            details = result.get("details") or {}
            image_details = details.get("image") if isinstance(details, dict) else None
            if ordered_image_paths and not (
                isinstance(image_details, dict) and image_details.get("injected")
            ):
                image_skipped = bool(
                    isinstance(image_details, dict)
                    and (image_details.get("skipped") or image_details.get("reason") == "image_upload_control_unavailable")
                )
                if details.get("promptInjected") and (details.get("sendSuppressed") or image_skipped):
                    return result
                return {"ok": False, "error": "网页扩展未确认参考图已上传，已阻止发送", "details": details}
            return result

        # The exact target queue is the authoritative account check. A
        # heartbeat snapshot may be stale while Chrome throttles a background
        # tab, so return the queue result instead of replacing it with a
        # misleading generic "offline" error.
        if not allow_native_fallback:
            return result

    if platform_target and (is_360 or physical_mode) and not allow_native_fallback:
        return {
            "ok": False,
            "error": (
                "视频派发已阻断：该目标没有在线 AideLink 网页扩展通道，"
                "不能使用坐标点击降级。请先让该账号页加载 AideLink 扩展，"
                "或配置可连通的 CDP 目标。"
            ),
            "details": {"extension_live": extension_live, "cdp_port": target.get("cdp_port")},
        }

    # 实际派发必须遵守平台设置里的聚焦策略：语义模式复用测试聚焦的
    # 扩展/UIA 语义路径；物理模式以及 auto 的物理回退则继续走下方统一坐标路径。
    if platform_target and not physical_mode:
        extension_live = False
        try:
            from routes.web_injection_command_routes import is_web_target_extension_live
            extension_live = bool(
                is_web_target_extension_live(
                    str(target.get("id") or ""), min_protocol=2, max_age_sec=12.0
                )
            )
        except Exception:
            extension_live = False

        if extension_live or not allow_native_fallback:
            # 优先尝试通过在线浏览器扩展执行 DOM 级免坐标注入
            result = dispatch_via_web_extension(
                target,
                prompt=prompt,
                image_path=ordered_image_paths[0] if ordered_image_paths else image_path,
                image_paths=ordered_image_paths,
                action="inject_and_send" if auto_send else "inject",
                allow_auto_open=False,
                timeout_sec=extension_timeout_sec,
                generation_type=generation_type,
                requested_duration_sec=requested_duration_sec,
            )
            if result.get("ok") or focus_strategy == "semantic" or not allow_native_fallback:
                return result
        elif focus_strategy == "semantic":
            if not is_360 and allow_native_fallback:
                result = dispatch_via_web_accessibility(
                    target,
                    prompt=prompt,
                    image_path=ordered_image_paths[0] if ordered_image_paths else image_path,
                    action="inject",
                    allow_auto_open=False,
                    auto_send=auto_send,
                )
                if result.get("ok"):
                    return result
            if not allow_native_fallback:
                return {
                    "ok": False,
                    "error": "视频派发已阻断：AideLink 网页扩展未连接，未执行坐标点击",
                }
        # auto 模式扩展未在线时，无缝走物理坐标派发，绝不在派发期间刷地址栏重载页面
        physical_mode = True

    win_title = target.get("window_title") or target.get("name") or ""
    proc_name = target.get("process_name") or ""

    # 1. 优先通过精确 HWND 激活，保障多账号多窗口 100% 绝对不串台
    import pygetwindow as gw
    win = None
    target_hwnd = target.get("hwnd")
    user32 = ctypes.windll.user32
    if platform_target:
        # 平台目标与“测试聚焦”共用唯一的窗口解析路径，禁止仅凭进程名
        # 或模糊标题认领窗口，避免多账号/多窗口串台。
        win, resolve_error = _resolve_platform_target_window(
            target,
            allow_auto_open=True,
            launch_timeout_sec=15.0,
        )
        if not win:
            return {"ok": False, "error": resolve_error}
    else:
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

    if not platform_target and not win:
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

    if platform_target and not _wait_for_target_page(target, int(win._hWnd), timeout_sec=8.0):
        return {"ok": False, "error": "目标页面尚未加载完成或页面地址不匹配，请等待页面稳定后重试"}
    # 非平台目标保留原有标题稳定等待逻辑。
    if not platform_target:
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
    # 页面打开后浏览器可能创建了新的顶层窗口；测试聚焦路径会回写
    # 新 HWND，视频派发也必须保持相同语义，否则平台设置与分镜工作台
    # 会分别命中旧句柄和同标题的另一个账号窗口。
    if platform_target:
        target["hwnd"] = int(hwnd)

    dom_focused = False
    if platform_target and not physical_mode:
        try:
            from cdp_browser import focus_prompt
            dom_focused = bool(focus_prompt(int(target.get("cdp_port") or 9222), _target_launch_url(target)))
        except (OSError, ValueError, TypeError):
            dom_focused = False
        except Exception:
            dom_focused = False
        # CDP 不可用时继续使用已保存的账号/平台相对坐标；不要写入新的默认坐标。

    # 2. 点击聚焦标定坐标；平台目标完全复用测试聚焦的视口/客户区坐标。
    if physical_mode:
        focus_result = _physical_focus_click(target, hwnd, log_prefix="INJECT")
        if not focus_result.get("ok"):
            return focus_result

    # 兼容非平台目标的旧客户区坐标路径。
    client_rect = RECT()
    if not physical_mode and not dom_focused and user32.GetClientRect(hwnd, ctypes.byref(client_rect)):
        win_w = max(client_rect.right - client_rect.left, 1)
        win_h = max(client_rect.bottom - client_rect.top, 1)
        coordinate = _scaled_coordinate_settings(target, hwnd, win_w, win_h)
        mode_x = coordinate.get("coord_mode_x") or "percent"
        mode_y = coordinate.get("coord_mode_y") or "percent"
        if mode_x == "margin":
            margin_x = int(round(coordinate.get("offset_x_scaled", 0)))
            edge_x = coordinate.get("margin_edge_x") or "left"
            click_x = margin_x if edge_x == "left" else (win_w - margin_x)
        else:
            click_x = int(float(coordinate.get("pct_x", 0.5)) * win_w)

        if mode_y == "margin":
            margin_y = int(round(coordinate.get("offset_y_scaled", 0)))
            edge_y = coordinate.get("margin_edge_y") or "top"
            click_y = margin_y if edge_y == "top" else (win_h - margin_y)
        else:
            pct_y = coordinate.get("pct_y", 0.5)
            if coordinate.get("percent_anchor_y") == "bottom":
                click_y = int(round(win_h - coordinate.get("anchor_offset_y_scaled", 0)))
            elif coordinate.get("percent_anchor_y") == "top":
                click_y = int(round(coordinate.get("anchor_offset_y_scaled", 0)))
            else:
                click_y = int(pct_y * win_h)

        screen_pt = POINT(click_x, click_y)
        user32.ClientToScreen(hwnd, ctypes.byref(screen_pt))

        print(f"[INJECT] Clicking calibrated input at screen ({screen_pt.x}, {screen_pt.y})", flush=True)
        pyautogui.click(screen_pt.x, screen_pt.y)
        time.sleep(0.25)

    VK_CONTROL, VK_V = 0x11, 0x56

    # 3. 贴图。即梦主表单提供了稳定的文件控件；优先用 CDP 语义上传，
    # 避免图片粘贴后页面异步重绘导致焦点回到错误编辑器。其它平台保留
    # 原有剪贴板协议。
    # 360 即梦目标不由 _launch_target_browser 启动 CDP，必须沿用已标定的
    # 物理坐标与剪贴板上传；只有普通 Chromium 即梦账号才走 CDP 文件控件。
    if "jimeng" in platform_id and target.get("cdp_port") and ordered_image_paths and not is_360:
        try:
            from cdp_browser import upload_jimeng_references
            upload_result = upload_jimeng_references(
                int(target.get("cdp_port") or 0),
                _target_launch_url(target),
                ordered_image_paths,
            )
        except Exception as exc:
            upload_result = {"ok": False, "error": str(exc)}
        if not upload_result.get("ok"):
            return {"ok": False, "error": upload_result.get("error") or "即梦参考图上传失败"}
        jimeng_cdp_upload = True
        time.sleep(1.0)
    else:
        for index, current_image_path in enumerate(ordered_image_paths):
            if not os.path.exists(current_image_path):
                return {"ok": False, "error": f"第 {index + 1} 张参考图不存在: {current_image_path}"}
            print(f"[INJECT] Pasting reference image {index + 1}/{len(ordered_image_paths)}: {current_image_path}", flush=True)
            if not set_image_to_clipboard(current_image_path):
                return {"ok": False, "error": f"第 {index + 1} 张参考图写入剪贴板失败，已停止派发"}
            time.sleep(0.15)
            _send_key_combination(VK_CONTROL, VK_V)
            time.sleep(1.2)

    # 4. 填词
    prompt_readback_verified = False
    if prompt:
        # 即梦在接收图片后会异步重绘提示词编辑器；这一步会让原来的
        # 物理焦点失效。若直接 Ctrl+V，提示词可能被粘到浏览器页面，
        # 但派发仍会被误报为成功。上传完图片后必须重新点击标定的
        # 提示词位置，再执行全选粘贴，确保替换的是编辑器内容。
        if physical_mode and ordered_image_paths:
            time.sleep(0.35)
            prompt_focus_result = _physical_focus_click(
                target,
                hwnd,
                log_prefix="INJECT-PROMPT",
            )
            if not prompt_focus_result.get("ok"):
                return {
                    "ok": False,
                    "error": "参考图已上传，但提示词编辑器重新聚焦失败: "
                    + str(prompt_focus_result.get("error") or "未知错误"),
                }
            time.sleep(0.2)
        print(f"[INJECT] Pasting prompt: {prompt[:30]}...", flush=True)
        robust_copy(prompt)
        time.sleep(0.15)
        _send_key_combination(VK_CONTROL, 0x41)  # Ctrl+A，替换编辑器中可能残留的文本
        time.sleep(0.1)
        _send_key_combination(VK_CONTROL, VK_V)
        time.sleep(0.35)

        # 360 即梦的物理坐标路径无法从键盘 API 得知焦点是否仍在
        # 编辑器。图片上传会异步重绘页面，若坐标落在页面其它区域，
        # 旧实现仍会返回成功并累加 daily_count。使用同一 CDP 页面回读
        # 可见编辑器，只有全文一致才允许后续提交。
        if physical_mode and "jimeng" in platform_id and target.get("cdp_port") and not is_360:
            try:
                from cdp_browser import read_prompt_value
                expected = str(prompt)
                actual = ""
                deadline = time.time() + 4.0
                while time.time() < deadline:
                    actual = read_prompt_value(
                        int(target.get("cdp_port") or 0),
                        _target_launch_url(target),
                    )
                    if actual == expected:
                        prompt_readback_verified = True
                        break
                    time.sleep(0.25)
                if not prompt_readback_verified:
                    return {
                        "ok": False,
                        "error": "参考图已上传，但即梦提示词未回读确认，已停止提交",
                        "details": {"prompt_readback": actual[:120], "prompt_length": len(expected)},
                    }
            except Exception as exc:
                return {"ok": False, "error": f"即梦提示词回读失败，已停止提交: {exc}"}

    if auto_send:
        if "jimeng" in platform_id and target.get("cdp_port") and not is_360:
            try:
                from cdp_browser import click_jimeng_submit
                submitted = click_jimeng_submit(
                    int(target.get("cdp_port") or 0),
                    _target_launch_url(target),
                )
            except Exception as exc:
                submitted = {"ok": False, "error": str(exc)}
            if not submitted.get("ok"):
                return {
                    "ok": False,
                    "error": submitted.get("error") or "即梦生成按钮不可用，已停止提交",
                    "details": {"prompt_readback_verified": prompt_readback_verified},
                }
            time.sleep(0.5)
        else:
            _send_key_combination(0x0D)
            time.sleep(0.35)

    # 自动累加当天生成计数
    cur_count = _increment_target_daily_count(target.get("id", ""))
    return {
        "ok": True,
        "message": f"已成功注入图文{'并发送' if auto_send else ''}到目标窗口！(今日已生成 {cur_count} 次)",
        "daily_count": cur_count,
        "details": {
            "auto_send": bool(auto_send),
            "reference_image_count": len(ordered_image_paths),
            "reference_upload_method": "cdp_file_input" if jimeng_cdp_upload else "clipboard",
            "prompt_readback_verified": prompt_readback_verified,
            "resolved_hwnd": int(hwnd) if hwnd else 0,
        },
    }


def test_focus_web_target(target: Dict[str, Any]) -> Dict[str, Any]:
    """
    测试聚焦目标窗口与输入框位置：激活窗口并执行聚焦（支持语义聚焦与坐标微调点击）。
    """
    if os.name != "nt":
        return {"ok": False, "error": "仅支持在 Windows 系统上运行"}

    import pyautogui
    from inject_to_ide import activate_window, _send_key_combination, find_window_by_aliases
    import pygetwindow as gw

    focus_strategy = target.get("focus_strategy") or "auto"
    allow_auto_open = bool(target.get("focus_test_auto_open", False))
    verify_focus_text = target.get("focus_test_verify_text", True) is not False

    # Smart hybrid and semantic focus should use the page that the extension
    # has already bound to this target before attempting native HWND/title
    # discovery.  Extension-registered targets may intentionally have no
    # process/profile/CDP metadata, while protocol 5 gives us an exact page
    # identity and a DOM-level acknowledgement.
    extension_focus_attempted = False
    extension_focus_error = ""
    if focus_strategy in {"auto", "semantic"} and str(target.get("id") or "").strip():
        extension_live = False
        try:
            from routes.web_injection_command_routes import is_web_target_extension_live
            extension_live = bool(
                is_web_target_extension_live(str(target.get("id") or ""), min_protocol=2)
            )
        except Exception:
            extension_live = False
        if extension_live:
            extension_focus_attempted = True
            extension_result = dispatch_via_web_extension(
                target,
                prompt="聚焦成功" if verify_focus_text else "",
                action="focus",
                timeout_sec=5.0,
                allow_auto_open=False,
                focus_text="聚焦成功" if verify_focus_text else "",
            )
            if extension_result.get("ok"):
                return {
                    "ok": True,
                    "message": "已通过 Web 扩展成功聚焦输入框",
                    "details": extension_result.get("details") or {},
                }
            extension_focus_error = str(extension_result.get("error") or "Web 扩展未响应")

    # 360 的纯语义模式仍保留主动扩展派发兼容路径；上面的在线快路径
    # 已覆盖正常绑定页面，下面只处理尚未产生协议心跳但允许自动打开的情况。
    if focus_strategy == "semantic" and target.get("platform_config_id") and "360" in str(target.get("process_name") or "").lower():
        if extension_focus_attempted:
            return {"ok": False, "error": extension_focus_error}
        existing_window = _find_target_focus_window(target, gw.getAllWindows())
        if not existing_window and not allow_auto_open:
            return {"ok": False, "error": "目标账号页面未打开或页面不匹配；请先点击“打开页面”，等待加载后再测试聚焦"}
        f_res = dispatch_via_web_extension(
            target,
            prompt="聚焦成功" if verify_focus_text else "",
            action="focus",
            timeout_sec=5.0,
            allow_auto_open=allow_auto_open,
            focus_text="聚焦成功" if verify_focus_text else "",
        )
        if f_res.get("ok"):
            return {"ok": True, "message": "已通过 Web 扩展成功聚焦输入框", "details": f_res.get("details")}
        if focus_strategy == "semantic":
            return {"ok": False, "error": f_res.get("error") or "Web 扩展未响应"}

    win_title = target.get("window_title") or target.get("name") or ""
    proc_name = target.get("process_name") or ""

    # 与真实图文派发共用同一目标窗口解析；测试只在此基础上执行聚焦
    # 点击，避免“平台设置测试一个窗口、工作台派发另一个窗口”。
    win, resolve_error = _resolve_platform_target_window(
        target,
        allow_auto_open=allow_auto_open,
        launch_timeout_sec=10.0,
    )
    if not win:
        return {"ok": False, "error": resolve_error}

    activate_window(win)
    time.sleep(0.3)
    hwnd = win._hWnd
    target["hwnd"] = int(hwnd)

    if not _wait_for_target_page(target, hwnd):
        return {"ok": False, "error": "目标页面尚未加载完成或页面地址不匹配，请等待页面稳定后重试"}

    dom_focused = False
    # 360 浏览器的 auto 模式与实际派发保持一致：不尝试 CDP/UIA，
    # 直接使用已测试过的物理坐标。否则 UIA 会扫描一个并不暴露网页控件
    # 的 360 窗口，长时间阻塞后才回退，表现为窗口反复调整并最终超时。
    is_dreamina_browser = str(target.get("platform_config_id") or target.get("platform_id") or "").lower() == "dreamina"
    if focus_strategy == "auto" and is_dreamina_browser:
        # Dreamina 的带图实际派发使用物理坐标；测试聚焦也必须点击同一
        # 坐标，否则“测试成功”只证明 UIA 找到了输入框，不能证明派发
        # 时参考图上传后的真实点击位置正确。
        return _physical_focus_click(target, hwnd, log_prefix="TEST-FOCUS")

    is_360_browser = "360" in str(target.get("process_name") or "").lower()
    if focus_strategy in {"auto", "semantic"} and target.get("platform_config_id") and not (focus_strategy == "auto" and is_360_browser):
        # A plugin-created target does not necessarily own a CDP endpoint.
        # Never guess port 9222: it may belong to another browser account and
        # would violate the same fail-closed identity rule used for HWNDs.
        if target.get("cdp_port"):
            try:
                from cdp_browser import focus_prompt
                dom_focused = bool(
                    focus_prompt(int(target["cdp_port"]), _target_launch_url(target))
                )
                if dom_focused:
                    return {"ok": True, "message": "已通过 CDP DOM 语义成功聚焦输入框"}
            except Exception:
                pass

        # 没有 CDP 时，使用 Windows UIA 读取浏览器暴露的网页控件，
        # 仍然是语义聚焦，不应直接退回物理坐标。
        try:
            uia_result = dispatch_via_web_accessibility(
                target,
                action="focus",
                allow_auto_open=False,
                verify_focus_text=verify_focus_text,
                # 上面已经完成了目标窗口和页面稳定等待，避免同一次测试重复等待 8 秒。
                wait_for_page=False,
                timeout_sec=4.0 if focus_strategy == "auto" else 8.0,
            )
            if uia_result.get("ok"):
                return {"ok": True, "message": uia_result.get("message") or "已通过网页语义成功聚焦输入框", "details": uia_result.get("details") or {}}
        except Exception:
            pass

    if focus_strategy == "semantic" and not dom_focused:
        return {"ok": False, "error": "语义聚焦失败，未找到匹配的输入框元素"}

    # 物理坐标点击聚焦：实际派发与测试聚焦共用同一实现。
    return _physical_focus_click(target, hwnd, log_prefix="TEST-FOCUS")
