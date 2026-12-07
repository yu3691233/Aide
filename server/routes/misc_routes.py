import sys
from pathlib import Path
_server_dir = str(Path(__file__).parent.parent)
if _server_dir not in sys.path:
    sys.path.insert(0, _server_dir)

from flask import Blueprint, request, jsonify, Response
import json
import os
import socket
import time
import re
import uuid
from urllib.parse import urlparse, unquote
from paths import BRIDGE_DIR, CONFIG_FILE, STATE_DIR
from json_utils import safe_read_json, safe_write_json

misc_bp = Blueprint('misc', __name__)


def _refresh_connected_devices(remote_addr, device_ip=""):
    from connected_devices import track_app_heartbeat, track_ip, update_device_alias
    track_ip(remote_addr)
    if device_ip:
        update_device_alias(device_ip)
    track_app_heartbeat(device_ip or remote_addr)


def _get_event_bus():
    from event_bus import bus
    return bus


def _get_watcher():
    from notification_watcher import get_watcher
    return get_watcher()


def _platform_key_for_url(url):
    """Return a stable key for an unknown web platform instead of collapsing it into custom."""
    try:
        host = (urlparse(str(url or '')).hostname or '').lower().removeprefix('www.')
        if not host or host in {'localhost', '127.0.0.1'}:
            return ''
        slug = re.sub(r'[^a-z0-9]+', '_', host).strip('_')
        return f'auto_{slug}' if slug else ''
    except Exception:
        return ''


def _parse_event_types(raw):
    if not raw:
        return None
    return [item.strip() for item in raw.split(",") if item.strip()]


def _parse_event_types_from_args():
    raw_list = request.args.getlist("types")
    if not raw_list:
        return None
    result = []
    for raw in raw_list:
        result.extend(item.strip() for item in raw.split(",") if item.strip())
    return result if result else None


@misc_bp.route("/api/connected-devices")
def api_connected_devices():
    from connected_devices import get_app_heartbeats
    conn = get_app_heartbeats()
    now = time.time()
    cutoff = now - 300
    active = [ip for ip, ts in conn.items() if ts > cutoff]
    for ip in list(conn.keys()):
        if conn[ip] < cutoff:
            del conn[ip]
    return jsonify(active)


@misc_bp.route("/api/codex/quota")
def api_codex_quota():
    """返回 Codex 登账号的当前周额度。

    供手机 App 在顶栏展示。模块内部维护 5 分钟缓存，并在新完成任务≥3 个时
    提前刷新；本端点直接转发缓存结果，不阻塞请求。force=1 时强制刷新。
    """
    from codex_quota import get_current_codex_quota
    force = request.args.get("force", "0").strip() in {"1", "true", "yes"}
    # App 端没有任务执行基线概念，传空集合即可：缓存逻辑会按时间或 force 决定刷新。
    quota = get_current_codex_quota(force=force, executed_task_ids=None)
    return jsonify({"ok": True, "quota": quota})


@misc_bp.route('/events/stream')
def events_stream():
    bus = _get_event_bus()
    types = _parse_event_types_from_args()
    maxsize = max(10, min(2000, request.args.get("max_queue", type=int) or 200))
    idle_timeout = max(5, min(120, request.args.get("idle_timeout", type=int) or 20))
    client_info = {
        "remote_addr": request.remote_addr,
        "user_agent": request.headers.get("User-Agent", ""),
    }
    sub_id = bus.subscribe(filters=types, maxsize=maxsize, client_info=client_info)

    device_ip = request.headers.get("X-Device-IP", "").strip()
    remote_addr = request.remote_addr  # 在请求上下文中捕获，避免生成器中访问

    def generate():
        try:
            _refresh_connected_devices(remote_addr, device_ip)
            yield ": ping\n\n"
            while True:
                event = bus.get(sub_id, timeout=idle_timeout)
                if event is None:
                    _refresh_connected_devices(remote_addr, device_ip)
                    yield ": ping\n\n"
                    continue
                _refresh_connected_devices(remote_addr, device_ip)
                yield f"id: {event['id']}\n"
                yield f"event: {event['type']}\n"
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
        except GeneratorExit:
            pass
        finally:
            bus.unsubscribe(sub_id)

    headers = {
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
        "Connection": "keep-alive",
    }
    return Response(generate(), mimetype="text/event-stream", headers=headers)


@misc_bp.route('/events/recent')
def events_recent():
    bus = _get_event_bus()
    since_id = max(0, request.args.get("since_id", type=int) or 0)
    types = _parse_event_types_from_args()
    limit = max(1, min(500, request.args.get("limit", type=int) or 100))
    events = bus.recent(since_id=since_id, types=types, limit=limit)
    return jsonify({
        "ok": True,
        "events": events,
        "stats": bus.stats(),
    })


@misc_bp.route('/events/stats')
def events_stats():
    bus = _get_event_bus()
    return jsonify({"ok": True, **bus.stats()})


@misc_bp.route('/events/reset', methods=['POST'])
def events_reset():
    bus = _get_event_bus()
    bus.reset()
    return jsonify({"ok": True})


@misc_bp.route('/notifications/status')
def notifications_status():
    try:
        watcher = _get_watcher()
        if watcher:
            return jsonify({"ok": True, "status": watcher.get_status()})
        return jsonify({"ok": False, "error": "Watcher not initialized"}), 500
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@misc_bp.route('/server/ips')
def server_ips():
    try:
        from network_utils import is_physical_lan
        import socket
        ips = []
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if is_physical_lan(ip) and ip not in ips:
                ips.append(ip)
        return jsonify({"ok": True, "ips": ips, "hostname": hostname})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@misc_bp.route('/notifications/aumids')
def notifications_aumids():
    try:
        watcher = _get_watcher()
        if watcher:
            return jsonify({"ok": True, "handlers": watcher.list_known_aumids()})
        return jsonify({"ok": False, "error": "Watcher not initialized"}), 500
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@misc_bp.route('/notifications/aumid', methods=['POST'])
def notifications_update_aumid():
    try:
        data = request.json or {}
        aumid = data.get("aumid", "").strip()
        ide_key = data.get("ide", "").strip()
        if not aumid or not ide_key:
            return jsonify({"ok": False, "error": "Missing aumid or ide"}), 400
        watcher = _get_watcher()
        if watcher:
            watcher.update_aumid_map(aumid, ide_key)
            return jsonify({"ok": True})
        return jsonify({"ok": False, "error": "Watcher not initialized"}), 500
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@misc_bp.route('/api/frp/status', methods=['GET'])
def api_frp_status():
    try:
        from frp_service import get_frp_status
        return jsonify({"ok": True, **get_frp_status()})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@misc_bp.route('/api/frp/start', methods=['POST'])
def api_frp_start():
    try:
        from frp_service import start_frp_client, get_frp_status
        ok = start_frp_client(force=True)
        return jsonify({"ok": ok, **get_frp_status()})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@misc_bp.route('/api/frp/stop', methods=['POST'])
def api_frp_stop():
    try:
        from frp_service import stop_frp_client, get_frp_status
        stop_frp_client()
        return jsonify({"ok": True, **get_frp_status()})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@misc_bp.route('/api/frp/proxies', methods=['GET'])
def api_frp_get_proxies():
    try:
        cfg = safe_read_json(CONFIG_FILE, {})
        if not isinstance(cfg, dict):
            cfg = {}
        frp_cfg = cfg.get("frp", {})
        proxies = frp_cfg.get("proxies", [])
        if not proxies:
            proxies = [{
                "name": frp_cfg.get("name", "mengling-bridge"),
                "type": frp_cfg.get("type", "http"),
                "local_ip": "127.0.0.1",
                "local_port": cfg.get("flask_port", 5000),
                "custom_domains": frp_cfg.get("custom_domains", ""),
                "remote_port": frp_cfg.get("remote_port", 5000),
            }]
        return jsonify({"ok": True, "proxies": proxies})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@misc_bp.route('/api/frp/proxies', methods=['POST'])
def api_frp_add_proxy():
    try:
        data = request.json or {}
        name = data.get("name", "").strip()
        if not name:
            return jsonify({"ok": False, "error": "代理名称不能为空"})
        cfg = safe_read_json(CONFIG_FILE, {})
        if not isinstance(cfg, dict):
            cfg = {}
        frp_cfg = cfg.setdefault("frp", {})
        proxies = frp_cfg.get("proxies", [])
        if any(p.get("name") == name for p in proxies):
            return jsonify({"ok": False, "error": f"代理 '{name}' 已存在"})
        proxies.append({
            "name": name,
            "type": data.get("type", "tcp"),
            "local_ip": data.get("local_ip", "127.0.0.1"),
            "local_port": int(data.get("local_port", 5000)),
            "custom_domains": data.get("custom_domains", ""),
            "remote_port": int(data.get("remote_port", 5000)),
        })
        frp_cfg["proxies"] = proxies
        safe_write_json(CONFIG_FILE, cfg)
        return jsonify({"ok": True, "proxies": proxies})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@misc_bp.route('/api/frp/proxies/<name>', methods=['DELETE'])
def api_frp_delete_proxy(name):
    try:
        cfg = safe_read_json(CONFIG_FILE, {})
        if not isinstance(cfg, dict):
            cfg = {}
        frp_cfg = cfg.setdefault("frp", {})
        proxies = frp_cfg.get("proxies", [])
        new_proxies = [p for p in proxies if p.get("name") != name]
        if len(new_proxies) == len(proxies):
            return jsonify({"ok": False, "error": f"未找到代理 '{name}'"})
        frp_cfg["proxies"] = new_proxies
        safe_write_json(CONFIG_FILE, cfg)
        return jsonify({"ok": True, "proxies": new_proxies})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@misc_bp.route('/api/frp/proxies/save', methods=['POST'])
def api_frp_save_proxies():
    try:
        data = request.json or {}
        proxies = data.get("proxies", [])
        cfg = safe_read_json(CONFIG_FILE, {})
        if not isinstance(cfg, dict):
            cfg = {}
        cfg.setdefault("frp", {})["proxies"] = proxies
        safe_write_json(CONFIG_FILE, cfg)
        from frp_service import is_frp_running, stop_frp_client, start_frp_client
        was_running = is_frp_running()
        if was_running:
            stop_frp_client()
        ok = start_frp_client(force=True) if was_running else True
        return jsonify({"ok": True, "restarted": was_running, "frp_running": is_frp_running()})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@misc_bp.route('/scheduler/stats')
def scheduler_stats():
    return jsonify({"status": "active", "scheduler": "free_model_scheduler"})


# ============================================================
# 从 phone_chat_bridge.py 迁移的路由（Step 1.4）
# ============================================================

@misc_bp.route('/api/debug/connected')
def debug_connected():
    import time
    from connected_devices import get_app_heartbeats
    now = time.time()
    return jsonify({ip: f"{now-ts:.0f}s ago" for ip, ts in get_app_heartbeats().items()})


@misc_bp.route('/debug/notify', methods=['POST'])
def debug_notify():
    """调试：直接发布 task.pending_test 事件"""
    from event_bus import bus
    bus.publish("task.pending_test", {
        "task_id": "debug-test",
        "target_ide": "mimo",
        "summary": "调试通知测试",
        "title": "🔔 调试通知",
    })
    return jsonify({"ok": True, "message": "Debug event published"})


@misc_bp.route('/api/media/copy-image', methods=['POST'])
def api_copy_image():
    payload = request.get_json(silent=True) or {}
    image_path = (payload.get('image_path') or '').strip()
    if not image_path:
        return jsonify({'ok': False, 'error': 'image_path required'}), 400
    if image_path.lower().startswith('file://'):
        parsed = urlparse(image_path)
        image_path = unquote(parsed.path or '')
        if re.match(r'^/[A-Za-z]:/', image_path):
            image_path = image_path[1:]
    try:
        from media_watcher import set_image_to_clipboard
        ok = set_image_to_clipboard(image_path)
        if ok:
            return jsonify({'ok': True, 'message': 'image copied to clipboard'})
        return jsonify({'ok': False, 'error': 'failed to set image to clipboard'}), 500
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


# ------------------------------------------------------------


# ------------------------------------------------------------
# 动态 Web 标定目标与精准派发 API
# ------------------------------------------------------------
WEB_TARGETS_FILE = STATE_DIR / "web_targets.json"

def _read_web_targets():
    return safe_read_json(WEB_TARGETS_FILE, default=[])

def _write_web_targets(data):
    safe_write_json(WEB_TARGETS_FILE, data)

@misc_bp.route('/api/web-targets', methods=['GET'])
def api_get_web_targets():
    targets = _read_web_targets()
    try:
        from web_target_quota import apply_daily_generation_quota
        changed = False
        for target in targets:
            changed = apply_daily_generation_quota(target) or changed
        if changed:
            _write_web_targets(targets)
    except Exception:
        pass
    return jsonify({"ok": True, "targets": targets})


def _web_target_host(target):
    return (urlparse(str(target.get("launch_url") or target.get("url") or "")).hostname or "").lower().removeprefix("www.")


def _extension_identity_match(target, payload):
    instance_id = str(payload.get("browser_instance_id") or "").strip()
    host = (urlparse(str(payload.get("page_url") or "")).hostname or "").lower().removeprefix("www.")
    target_host = _web_target_host(target)
    if not instance_id or not host or not target_host or host != target_host:
        return False, "host_or_instance_mismatch"
    if str(target.get("browser_instance_id") or "").strip() != instance_id:
        return False, "browser_profile_mismatch"
    page_email = str(payload.get("account_email") or "").strip().lower()
    target_email = str(target.get("account_email") or "").strip().lower()
    if page_email and target_email and page_email != target_email:
        return False, "account_mismatch"
    window_id = payload.get("browser_window_id")
    tab_id = payload.get("browser_tab_id")
    exact_tab = target.get("browser_window_id") == window_id and target.get("browser_tab_id") == tab_id
    same_account = bool(page_email and target_email and page_email == target_email)
    return True, "exact_tab" if exact_tab else ("account_email" if same_account else "browser_profile")


@misc_bp.route('/api/web-targets/extension-status', methods=['POST'])
def api_extension_web_target_status():
    """Return existing targets that belong to the active extension/profile.

    This is deliberately read-only.  The extension side panel can show the
    saved account before offering an explicit in-place rebind operation.
    """
    payload = request.get_json(silent=True) or {}
    matches = []
    for target in _read_web_targets():
        matched, reason = _extension_identity_match(target, payload)
        if not matched:
            continue
        matches.append({
            "id": str(target.get("id") or ""),
            "name": str(target.get("name") or ""),
            "account_email": str(target.get("account_email") or ""),
            "account_name": str(target.get("account_name") or ""),
            "platform_id": str(target.get("platform_id") or target.get("platform_config_id") or ""),
            "bound_page_url": str(target.get("launch_url") or target.get("url") or ""),
            "bound_window_id": target.get("browser_window_id"),
            "bound_tab_id": target.get("browser_tab_id"),
            "match_reason": reason,
        })
    matches.sort(key=lambda item: {"exact_tab": 0, "account_email": 1, "browser_profile": 2}.get(item["match_reason"], 3))
    return jsonify({
        "ok": True,
        "matches": matches,
        "recommended_target_id": matches[0]["id"] if len(matches) == 1 or (matches and matches[0]["match_reason"] != "browser_profile") else "",
    })


@misc_bp.route('/api/web-targets/rebind-extension', methods=['POST'])
def api_rebind_extension_web_target():
    """Move one existing extension target to the current page, never create one."""
    payload = request.get_json(silent=True) or {}
    target_id = str(payload.get("target_id") or "").strip()
    if not target_id:
        return jsonify({"ok": False, "error": "缺少已有目标 ID，已拒绝新增目标"}), 400
    targets = _read_web_targets()
    target = next((item for item in targets if str(item.get("id") or "") == target_id), None)
    if target is None:
        return jsonify({"ok": False, "error": "原目标不存在，已拒绝新增目标"}), 404
    matched, reason = _extension_identity_match(target, payload)
    if not matched:
        return jsonify({"ok": False, "error": f"当前页面与原账号不匹配（{reason}），已拒绝重绑定"}), 409
    page_url = str(payload.get("page_url") or "").strip()
    window_id = payload.get("browser_window_id")
    tab_id = payload.get("browser_tab_id")
    page_id = str(payload.get("page_id") or "").strip()
    if not page_url or window_id is None or tab_id is None or not page_id:
        return jsonify({"ok": False, "error": "当前页面身份信息不完整，已拒绝重绑定"}), 400
    host = (urlparse(page_url).hostname or "").lower().removeprefix("www.")
    target["browser_window_id"] = window_id
    target["browser_tab_id"] = tab_id
    target["account_key"] = f"extension:{target.get('browser_instance_id')}:{host}:window:{window_id}:tab:{tab_id}"
    target["web_page_id"] = page_id
    target["url"] = page_url
    target["launch_url"] = page_url
    target["window_title"] = str(payload.get("page_title") or target.get("window_title") or "")
    target["selector"] = str(payload.get("selector") or target.get("selector") or "")
    target["prompt_selectors"] = payload.get("prompt_selectors") or target.get("prompt_selectors") or []
    target["prompt_element_tag"] = str(payload.get("prompt_element_tag") or target.get("prompt_element_tag") or "")
    target["prompt_placeholder"] = str(payload.get("prompt_placeholder") or target.get("prompt_placeholder") or "")
    target["prompt_classes"] = payload.get("prompt_classes") or target.get("prompt_classes") or []
    target["focus_verified"] = True
    target["calibration_status"] = "verified"
    target["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    if payload.get("browser_user_agent"):
        target["browser_user_agent"] = str(payload["browser_user_agent"])
    if payload.get("account_email") and not target.get("account_email"):
        target["account_email"] = str(payload["account_email"]).strip()
    if payload.get("account_name") and not target.get("account_name"):
        target["account_name"] = str(payload["account_name"]).strip()
    _write_web_targets(targets)
    try:
        from floating_ipc import send_signal
        send_signal(BRIDGE_DIR, "reload_web_targets", timeout=0.25)
    except OSError:
        pass
    return jsonify({"ok": True, "target": target, "match_reason": reason})


@misc_bp.route('/api/web-extension/version', methods=['GET'])
def api_get_web_extension_version():
    """Expose the bundled unpacked-extension version for safe local hot reloads."""
    extension_kind = str(request.args.get("extension") or "").strip().lower()
    if extension_kind in {"locator", "aide-video"}:
        from paths import PROJECT_ROOT
        configured = os.environ.get("AIDELINK_LOCATOR_EXTENSION_DIR", "").strip()
        extension_dir = Path(configured) if configured else Path(str(PROJECT_ROOT)) / "tools" / "locator-extension"
        manifest_path = extension_dir / "manifest.json"
    else:
        manifest_path = Path(__file__).resolve().parents[2] / "tools" / "aidelink-ide-extension" / "manifest.json"
    manifest = safe_read_json(manifest_path, default={})
    return jsonify({"ok": True, "version": str(manifest.get("version") or "")})


@misc_bp.route('/api/monitors', methods=['GET'])
def api_get_monitors():
    try:
        import screenshot_engine
        monitors = screenshot_engine.get_all_monitors()
        return jsonify({"ok": True, "monitors": monitors})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e), "monitors": []}), 500


@misc_bp.route('/api/web-targets/open', methods=['POST'])
def api_open_web_target():
    """在指定账号实例的浏览器配置中打开扩展管理页。"""
    payload = request.get_json(silent=True) or {}
    target = dict(payload.get("target") or payload)
    from media_watcher import _launch_target_browser, _navigate_browser_url, _navigate_foreground_browser_url
    ok = False
    if target.get("cdp_port"):
        try:
            from cdp_browser import navigate_to_url
            ok = navigate_to_url(int(target["cdp_port"]), "chrome://extensions/")
        except Exception:
            ok = False
    if not ok:
        ok = _navigate_browser_url(int(target.get("hwnd") or 0), "chrome://extensions/")
    if not ok:
        target["launch_url"] = "chrome://extensions/"
        ok = _launch_target_browser(target)
        if ok:
            time.sleep(0.8)
            ok = _navigate_foreground_browser_url("chrome://extensions/")
    return jsonify({"ok": bool(ok), "error": "" if ok else "无法使用该账号的浏览器配置打开扩展页"})


@misc_bp.route('/api/web-targets/open-page', methods=['POST'])
def api_open_web_target_page():
    """打开目标平台页面，不执行聚焦或输入测试文字。"""
    payload = request.get_json(silent=True) or {}
    target = dict(payload.get("target") or payload)
    target_id = str(payload.get("target_id") or payload.get("id") or target.get("id") or "").strip()
    if target_id:
        stored = next((t for t in _read_web_targets() if t.get("id") == target_id), None)
        if stored:
            target = {**stored, **target}
        try:
            from routes.web_injection_command_routes import list_open_extension_pages, _resolve_live_page_id
            live_pages = [
                page for page in list_open_extension_pages()
                if str(page.get("target_id") or "") == target_id
            ]
            if live_pages:
                live_page_id = _resolve_live_page_id(target_id, target.get("web_page_id") or "")
                live_page = next(
                    (page for page in live_pages if str(page.get("page_id") or "") == live_page_id),
                    live_pages[0],
                )
                return jsonify({
                    "ok": True,
                    "reused": True,
                    "message": "已使用当前打开页面",
                    "page_id": live_page.get("page_id") or "",
                    "url": live_page.get("page_url") or "",
                })
        except Exception:
            pass
    try:
        from media_watcher import open_target_page
        return jsonify(open_target_page(target))
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@misc_bp.route('/api/web-targets/open-devtools', methods=['POST'])
def api_open_web_target_devtools():
    payload = request.get_json(silent=True) or {}
    target = dict(payload.get("target") or payload)
    from media_watcher import _open_browser_devtools
    ok = _open_browser_devtools(int(target.get("hwnd") or 0))
    return jsonify({"ok": bool(ok), "error": "当前账号没有可用的窗口句柄，请先激活并重新标定账号" if not ok else ""})


@misc_bp.route('/api/web-targets/register', methods=['POST'])
def api_register_web_target():
    payload = request.get_json(silent=True) or {}
    all_existing = _read_web_targets()
    target_id = str(payload.get("id") or "").strip()
    existing = next((item for item in all_existing if item.get("id") == target_id), {}) if target_id else {}
    if not target_id:
        # 浏览器扩展拾取时通常拿不到原目标 ID；优先按账号身份复用，
        # 再按同平台窗口标题复用，避免每次拾取都新增一个账号。
        launch_url = str(payload.get("launch_url") or payload.get("url") or "")
        platform_key = ""
        try:
            from web_platform_profiles import profile_for_url
            platform_key = str((profile_for_url(launch_url) or {}).get("id") or "") or _platform_key_for_url(launch_url)
        except Exception:
            platform_key = _platform_key_for_url(launch_url)
        account_key = str(payload.get("account_key") or "").strip().lower()
        user_data = str(payload.get("browser_user_data_dir") or "").strip().lower()
        profile_dir = str(payload.get("browser_profile_directory") or "").strip().lower()
        window_title = str(payload.get("window_title") or "").strip().lower()
        candidate = next((item for item in all_existing if (
            account_key and str(item.get("account_key") or "").strip().lower() == account_key
            and (
                not platform_key
                or item.get("platform_id") == platform_key
                or item.get("platform_config_id") == platform_key
            )
        ) or (
            user_data and profile_dir and
            str(item.get("browser_user_data_dir") or "").strip().lower() == user_data and
            str(item.get("browser_profile_directory") or "").strip().lower() == profile_dir and
            (not platform_key or item.get("platform_id") == platform_key or item.get("platform_config_id") == platform_key)
        ) or (
            not account_key and platform_key and window_title and
            str(item.get("window_title") or "").strip().lower() == window_title and
            (item.get("platform_id") == platform_key or item.get("platform_config_id") == platform_key)
        )), None)
        if candidate:
            target_id = str(candidate.get("id") or "")
            existing = candidate
    target_id = target_id or f"web_{uuid.uuid4().hex[:12]}"
    user_given_name = str(payload.get("name") or payload.get("account_email") or "").strip()
    if user_given_name:
        name = user_given_name
    else:
        name = str(existing.get("name") or payload.get("window_title") or "Web 输入框").strip()
        try:
            from media_watcher import _disambiguate_target_name
            name = _disambiguate_target_name(name, payload.get("hwnd", 0), payload.get("process_name", ""), payload.get("window_title", ""), _read_web_targets())
        except Exception:
            pass

    try:
        page_prepare_wait_ms = max(0, min(30000, int(payload.get("page_prepare_wait_ms", existing.get("page_prepare_wait_ms", 500)) or 0)))
    except (TypeError, ValueError):
        page_prepare_wait_ms = 500
    duration_mode = str(payload.get("page_prepare_duration_mode", existing.get("page_prepare_duration_mode", "none")) or "none").strip().lower()
    if duration_mode not in {"none", "text", "select"}:
        duration_mode = "none"

    target = {
        **existing,
        "id": target_id,
        "name": name,
        "account_email": str(
            payload.get("account_email")
            or (payload.get("name") if "@" in str(payload.get("name") or "") else "")
            or existing.get("account_email")
            or ""
        ).strip(),
        "account_name": payload.get("account_name") or existing.get("account_name", ""),
        "account_key": payload.get("account_key") or existing.get("account_key", ""),
        "window_title": payload.get("window_title") or existing.get("window_title") or name,
        "process_name": payload.get("process_name") or existing.get("process_name") or "",
        "hwnd": payload.get("hwnd") or existing.get("hwnd") or 0,
        "cdp_port": payload.get("cdp_port") or existing.get("cdp_port"),
        "browser_executable": payload.get("browser_executable") or existing.get("browser_executable") or "",
        "browser_user_data_dir": payload.get("browser_user_data_dir") or existing.get("browser_user_data_dir") or "",
        "browser_profile_directory": payload.get("browser_profile_directory") or existing.get("browser_profile_directory") or "",
        # Extensions cannot read Chrome's native User Data/Profile path, but
        # chrome.storage.local is isolated per Chrome Profile.  Persist its
        # generated instance id so identical accounts/pages remain distinct.
        "browser_instance_id": payload.get("browser_instance_id") or existing.get("browser_instance_id") or "",
        "browser_instance_label": payload.get("browser_instance_label") or existing.get("browser_instance_label") or "",
        "browser_window_id": payload.get("browser_window_id") if payload.get("browser_window_id") is not None else existing.get("browser_window_id"),
        "browser_tab_id": payload.get("browser_tab_id") if payload.get("browser_tab_id") is not None else existing.get("browser_tab_id"),
        "browser_user_agent": payload.get("browser_user_agent") or existing.get("browser_user_agent") or "",
        # launch_url 保留完整路径及 query string；兼容扩展旧字段 url。
        "launch_url": (payload.get("launch_url") if payload.get("launch_url") is not None else (existing.get("launch_url") or payload.get("url") or existing.get("url") or "")) or existing.get("launch_url") or existing.get("url") or "",
        "download_dir": payload.get("download_dir") or str(Path.home() / "Downloads"),
        # CLI 绑定是账号实例级配置；仅保存命令、模型和本地 Cookie 文件路径，
        # 不把 Cookie 或 Token 内容写入平台目标注册表。
        "driver": payload.get("driver") or existing.get("driver") or "browser_injection",
        "cliCommand": payload.get("cliCommand") or existing.get("cliCommand") or "",
        "cookieFile": (payload.get("cookieFile") if "cookieFile" in payload else existing.get("cookieFile")) or "",
        "model": payload.get("model") or existing.get("model") or "",
        "customModelKey": (payload.get("customModelKey") if "customModelKey" in payload else existing.get("customModelKey")) or "",
        "remaining_credits": (payload.get("remaining_credits") if "remaining_credits" in payload else existing.get("remaining_credits")),
        "last_credit_checked_at": (payload.get("last_credit_checked_at") if "last_credit_checked_at" in payload else existing.get("last_credit_checked_at")) or "",
        "account_tier": payload.get("account_tier") or existing.get("account_tier") or "",
        "daily_credit_limit": (payload.get("daily_credit_limit") if "daily_credit_limit" in payload else existing.get("daily_credit_limit")),
        "model_profile_id": payload.get("model_profile_id") or existing.get("model_profile_id") or "",
        "estimated_cost_credits": (payload.get("estimated_cost_credits") if "estimated_cost_credits" in payload else existing.get("estimated_cost_credits")),
        "pct_x": (float(payload.get("pct_x")) if payload.get("pct_x") not in (None, "") else existing.get("pct_x")),
        "pct_y": (float(payload.get("pct_y")) if payload.get("pct_y") not in (None, "") else existing.get("pct_y")),
        "coord_mode_x": payload.get("coord_mode_x") or existing.get("coord_mode_x"),
        "coord_mode_y": payload.get("coord_mode_y") or existing.get("coord_mode_y"),
        "offset_x": (int(payload.get("offset_x")) if payload.get("offset_x") not in (None, "") else existing.get("offset_x")),
        "offset_y": (int(payload.get("offset_y")) if payload.get("offset_y") not in (None, "") else existing.get("offset_y")),
        "margin_edge_x": payload.get("margin_edge_x") or existing.get("margin_edge_x") or "left",
        "margin_edge_y": payload.get("margin_edge_y") or existing.get("margin_edge_y") or "top",
        "focus_strategy": payload.get("focus_strategy") or existing.get("focus_strategy") or "auto",
        "focus_test_verify_text": (bool(payload.get("focus_test_verify_text")) if "focus_test_verify_text" in payload else existing.get("focus_test_verify_text", True)),
        "focus_test_auto_open": (bool(payload.get("focus_test_auto_open")) if "focus_test_auto_open" in payload else existing.get("focus_test_auto_open", False)),
        "selector": payload.get("selector") or "",
        "prompt_selectors": payload.get("prompt_selectors") or existing.get("prompt_selectors") or [],
        "prompt_element_tag": payload.get("prompt_element_tag") or "",
        "prompt_placeholder": payload.get("prompt_placeholder") or "",
        "prompt_classes": payload.get("prompt_classes") or [],
        "prompt_rect": payload.get("prompt_rect") or existing.get("prompt_rect") or {},
        "page_prepare_enabled": (bool(payload.get("page_prepare_enabled")) if "page_prepare_enabled" in payload else bool(existing.get("page_prepare_enabled", False))),
        "page_prepare_mode_label": (str(payload.get("page_prepare_mode_label") or "").strip() if "page_prepare_mode_label" in payload else str(existing.get("page_prepare_mode_label") or "")),
        "page_prepare_mode_selector": (str(payload.get("page_prepare_mode_selector") or "").strip() if "page_prepare_mode_selector" in payload else str(existing.get("page_prepare_mode_selector") or "")),
        "page_prepare_wait_ms": page_prepare_wait_ms,
        "page_prepare_duration_mode": duration_mode,
        "page_prepare_duration_selector": (str(payload.get("page_prepare_duration_selector") or "").strip() if "page_prepare_duration_selector" in payload else str(existing.get("page_prepare_duration_selector") or "")),
        "page_prepare_duration_template": (str(payload.get("page_prepare_duration_template") or "").strip() if "page_prepare_duration_template" in payload else str(existing.get("page_prepare_duration_template") or "{seconds}秒")),
        "viewport_width": payload.get("viewport_width") or existing.get("viewport_width"),
        "viewport_height": payload.get("viewport_height") or existing.get("viewport_height"),
        "coordinate_reference": payload.get("coordinate_reference") or existing.get("coordinate_reference"),
        "coordinate_profiles": {**(existing.get("coordinate_profiles") or {}), **(payload.get("coordinate_profiles") or {})},
        "uia_prompt_terms": payload.get("uia_prompt_terms") or [],
        "focus_verified": bool(payload.get("focus_verified")),
        "calibration_status": payload.get("calibration_status") or ("verified" if payload.get("focus_verified") else existing.get("calibration_status") or ""),
        "url": payload.get("url") or "",
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")
    }
    # Reuse the proven PixVerse account map. The same Google account must use
    # the same Chrome User Data/Profile/CDP identity on every web platform.
    account_email_key = str(target.get("account_email") or "").strip().lower()
    if account_email_key:
        identity_source = next((
            item for item in all_existing
            if str(item.get("account_email") or "").strip().lower() == account_email_key
            and item.get("browser_user_data_dir")
            and item.get("browser_profile_directory")
        ), None)
        if identity_source:
            for identity_key in ("browser_executable", "browser_user_data_dir", "browser_profile_directory", "cdp_port"):
                if identity_source.get(identity_key) not in (None, ""):
                    target[identity_key] = identity_source.get(identity_key)
    else:
        user_data_key = str(target.get("browser_user_data_dir") or "").strip().lower().replace("\\", "/")
        profile_key = str(target.get("browser_profile_directory") or "").strip().lower()
        if user_data_key and profile_key:
            identity_source = next((
                item for item in all_existing
                if str(item.get("browser_user_data_dir") or "").strip().lower().replace("\\", "/") == user_data_key
                and str(item.get("browser_profile_directory") or "").strip().lower() == profile_key
                and str(item.get("account_email") or "").strip()
            ), None)
            if identity_source:
                target["account_email"] = identity_source.get("account_email") or ""
                target["account_name"] = identity_source.get("account_name") or str(target["account_email"]).split("@", 1)[0]
    # Saving a target is also a safe opportunity to snapshot the current
    # monitor/window geometry. Re-saving it after moving to another display
    # adds that display's profile without invalidating the earlier one.
    try:
        from media_watcher import update_coordinate_profiles
        update_coordinate_profiles(target)
    except Exception:
        pass
    try:
        from web_platform_profiles import profile_for_url
        profile = profile_for_url(target["launch_url"]) or {}
        explicit_platform = str(payload.get("platform_config_id") or payload.get("platform_id") or '').strip()
        inferred_platform = _platform_key_for_url(target["launch_url"])
        # 用户在平台设置中明确选择的平台优先。否则自定义平台（即使其
        # URL 恰好是 Gemini/Flow 等已知域名）会被 URL 规则强制改归内置平台，
        # 导致插件拾取的选择器出现在另一个平台账号下。
        platform_id = explicit_platform or existing.get("platform_id") or existing.get("platform_config_id") or profile.get("id") or inferred_platform or "custom"
        target["platform_id"] = platform_id
        target["platform_config_id"] = platform_id

        # Doubao multi-account targets must have the same durable Chrome
        # identity contract as the proven PixVerse accounts. Reject partial
        # HWND-only records because they inevitably fall back to the most
        # recently used Chrome profile after a restart.
        if platform_id in {"doubao", "auto_doubao_com"}:
            missing_identity = [
                field for field in ("account_email", "browser_user_data_dir", "browser_profile_directory")
                if not str(target.get(field) or "").strip()
            ]
            if missing_identity:
                return jsonify({
                    "ok": False,
                    "error": "豆包账号未保存完整 Chrome 身份（缺少 " + ", ".join(missing_identity) + "）；已拒绝录入，避免串到最近浏览器",
                }), 400
        # 修复历史记录：旧版曾把 360 浏览器中的 Gemini 页面命名成即梦。
        # 仅在 URL 明确是 Gemini 且名称明显是旧误判时改名，不覆盖用户自定义名称。
        if profile.get("id") == "gemini" and "即梦" in str(target.get("name") or ""):
            browser_hint = str(target.get("process_name") or "").lower()
            browser_name = "360" if "360" in browser_hint else ""
            target["name"] = f"Google Gemini{f' ({browser_name})' if browser_name else ''}"

        # Extension-bound targets are named from the page that is actually
        # registered now. Never retain a former site's name merely because
        # Chrome reused the same native HWND.
        if str(target.get("account_key") or "").startswith("extension:"):
            current_host = (urlparse(str(target.get("launch_url") or target.get("url") or "")).hostname or "").lower()
            current_host = re.sub(r"^www\.", "", current_host)
            if current_host:
                process_name = str(target.get("process_name") or "").lower()
                browser_name = "Edge" if "edge" in process_name else ("Brave" if "brave" in process_name else "Chrome")
                account_prefix = str(target.get("account_name") or "").strip()
                if not account_prefix:
                    email = str(target.get("account_email") or "").strip()
                    account_prefix = email.split("@", 1)[0] if "@" in email else ""
                suffix = f"{account_prefix}-{browser_name}" if account_prefix else browser_name
                target["name"] = f"{current_host}（{suffix}）"
    except Exception:
        pass

    try:
        from web_target_quota import apply_daily_generation_quota
        apply_daily_generation_quota(target)
    except Exception:
        pass

    targets = _read_web_targets()
    targets = [t for t in targets if t.get("id") != target_id]
    targets.insert(0, target)
    # 如果更新了平台坐标配置，且该目标属于特定平台类型，则同步更新给该平台下的所有同类账号目标
    platform_key = target.get("platform_config_id") or target.get("platform_id")
    if platform_key and platform_key != "custom":
        for t in targets:
            if t.get("id") != target_id and (t.get("platform_config_id") == platform_key or t.get("platform_id") == platform_key):
                t["coord_mode_x"] = target["coord_mode_x"]
                t["coord_mode_y"] = target["coord_mode_y"]
                t["offset_x"] = target["offset_x"]
                t["offset_y"] = target["offset_y"]
                t["margin_edge_x"] = target["margin_edge_x"]
                t["margin_edge_y"] = target["margin_edge_y"]
                t["pct_x"] = target["pct_x"]
                t["pct_y"] = target["pct_y"]
                t["focus_strategy"] = target["focus_strategy"]
                t["focus_test_verify_text"] = target["focus_test_verify_text"]
                t["focus_test_auto_open"] = target["focus_test_auto_open"]
                t["page_prepare_enabled"] = target["page_prepare_enabled"]
                t["page_prepare_mode_label"] = target["page_prepare_mode_label"]
                t["page_prepare_mode_selector"] = target["page_prepare_mode_selector"]
                t["page_prepare_wait_ms"] = target["page_prepare_wait_ms"]
                t["page_prepare_duration_mode"] = target["page_prepare_duration_mode"]
                t["page_prepare_duration_selector"] = target["page_prepare_duration_selector"]
                t["page_prepare_duration_template"] = target["page_prepare_duration_template"]
                if target.get("coordinate_profiles"):
                    t["coordinate_profiles"] = target["coordinate_profiles"]
                if target.get("coordinate_reference"):
                    t["coordinate_reference"] = target["coordinate_reference"]
                if target.get("prompt_selectors"):
                    t["prompt_selectors"] = target["prompt_selectors"]
    _write_web_targets(targets)
    try:
        from floating_ipc import send_signal
        send_signal(BRIDGE_DIR, "reload_web_targets", timeout=0.25)
    except OSError:
        pass
    return jsonify({"ok": True, "target": target, "targets": targets})


@misc_bp.route('/api/web-targets/resolve-extension', methods=['POST'])
def api_resolve_extension_web_target():
    """Resolve the saved account target for one Chrome Profile extension."""
    payload = request.get_json(silent=True) or {}
    instance_id = str(payload.get("browser_instance_id") or "").strip()
    page_url = str(payload.get("url") or "").strip()
    account_email = str(payload.get("account_email") or "").strip().lower()
    window_id = payload.get("browser_window_id")
    tab_id = payload.get("browser_tab_id")
    host = (urlparse(page_url).hostname or "").lower().removeprefix("www.")
    if not instance_id or not host:
        return jsonify({"ok": False, "error": "缺少浏览器实例或页面地址"}), 400
    account_key = f"extension:{instance_id}:{host}:window:{window_id}:tab:{tab_id}".lower()
    matches = [
        target for target in _read_web_targets()
        if str(target.get("account_key") or "").strip().lower() == account_key
        or (
            str(target.get("browser_instance_id") or "").strip() == instance_id
            and target.get("browser_window_id") == window_id
            and target.get("browser_tab_id") == tab_id
        )
    ]
    # A Chrome restart creates a new extension instance ID and tab ID.  When
    # the page has no target marker yet, use the signed-in Chrome account as a
    # durable resolver—but only when exactly one saved target owns that email
    # on this host.  Ambiguous same-email profiles fail closed instead of
    # silently routing a generation to the wrong browser profile.
    if not matches and account_email:
        account_matches = []
        for candidate in _read_web_targets():
            candidate_email = str(candidate.get("account_email") or "").strip().lower()
            candidate_host = (urlparse(str(candidate.get("launch_url") or candidate.get("url") or "")).hostname or "").lower().removeprefix("www.")
            if candidate_email == account_email and candidate_host == host:
                account_matches.append(candidate)
        if len(account_matches) == 1:
            matches = account_matches
    target = matches[0] if matches else None
    if not target:
        return jsonify({"ok": True, "target": None})
    launch_host = (urlparse(str(target.get("launch_url") or target.get("url") or "")).hostname or "").lower()
    launch_host = launch_host.removeprefix("www.")
    if launch_host and launch_host != host:
        return jsonify({"ok": True, "target": None})
    return jsonify({
        "ok": True,
        "target": {
            "id": str(target.get("id") or ""),
            "name": str(target.get("name") or ""),
            "platform_id": str(target.get("platform_id") or target.get("platform_config_id") or ""),
        },
    })

@misc_bp.route('/api/web-targets/calibrate', methods=['POST'])
def api_calibrate_web_target():
    payload = request.get_json(silent=True) or {}
    timeout_sec = float(payload.get("timeout") or 8.0)
    try:
        from media_watcher import start_native_calibration
        res = start_native_calibration(timeout_sec=timeout_sec)
        if not res.get("ok"):
            return jsonify(res), 400

        target = res["target"]
        targets = _read_web_targets()
        targets.insert(0, target)
        _write_web_targets(targets)
        return jsonify({"ok": True, "target": target, "targets": targets})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@misc_bp.route('/api/web-targets/delete', methods=['POST'])
def api_delete_web_target():
    payload = request.get_json(silent=True) or {}
    target_id = str(payload.get("id") or "").strip()
    targets = _read_web_targets()
    targets = [t for t in targets if t.get("id") != target_id]
    _write_web_targets(targets)
    return jsonify({"ok": True, "targets": targets})

@misc_bp.route('/api/web-targets/test-focus', methods=['POST'])
def api_test_focus_target():
    payload = request.get_json(silent=True) or {}
    target_id = payload.get("target_id")
    target = payload.get("target")
    if target_id:
        targets = _read_web_targets()
        stored_target = next((t for t in targets if t.get("id") == target_id), None)
        if stored_target:
            # Settings saves edits before testing.  The registry is therefore
            # the source of truth; a stale renderer snapshot must not replace
            # the just-saved per-monitor profile or resolved HWND.
            target = {**(target or {}), **stored_target}
    if not target:
        return jsonify({"ok": False, "error": "未指定目标或目标不存在"}), 400
    try:
        from media_watcher import test_focus_web_target
        res = test_focus_web_target(target)
        if res.get("ok") and target_id and target.get("hwnd"):
            # 测试过程中允许通过页面标题修复已失效的窗口句柄，避免后续
            # 再次测试/派发误启动第二个浏览器实例。
            targets = _read_web_targets()
            stored_target = next((item for item in targets if item.get("id") == target_id), None)
            if stored_target is not None:
                stored_target["hwnd"] = int(target["hwnd"])
                try:
                    from media_watcher import update_coordinate_profiles
                    update_coordinate_profiles(stored_target)
                except Exception:
                    pass
                _write_web_targets(targets)
        return jsonify(res)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@misc_bp.route('/api/web-targets/inject', methods=['POST'])
def api_inject_to_target():
    payload = request.get_json(silent=True) or {}
    target_id = payload.get("target_id")
    target = payload.get("target")
    prompt = payload.get("prompt") or ""
    image_path = payload.get("image_path")
    chunks = payload.get("chunks") if isinstance(payload.get("chunks"), list) else []
    image_paths = []
    for chunk in chunks:
        if not isinstance(chunk, dict) or str(chunk.get("type") or "").lower() != "image":
            continue
        candidate = str(chunk.get("path") or chunk.get("image_path") or "").strip()
        if candidate and candidate not in image_paths:
            image_paths.append(candidate)
    if image_path and str(image_path) not in image_paths:
        image_paths.insert(0, str(image_path))
    raw_image_paths = payload.get("image_paths") if isinstance(payload.get("image_paths"), list) else []
    for candidate in raw_image_paths:
        cand_str = str(candidate or "").strip()
        if cand_str and cand_str not in image_paths:
            image_paths.append(cand_str)
    auto_send = bool(payload.get("auto_send", False))
    generation_type = str(payload.get("generation_type") or "").strip().lower()
    project_id = str(payload.get("project_id") or "").strip()
    shot_id = str(payload.get("shot_id") or "").strip()
    try:
        requested_duration_sec = max(0.0, float(payload.get("requested_duration_sec") or 0))
    except (TypeError, ValueError):
        requested_duration_sec = 0.0
    # 视频工作台默认要求 Web 扩展/CDP 工具通道；保留显式 native fallback
    # 仅供平台设置/人工排障调用，不能由正常生产派发静默触发。
    allow_native_fallback = bool(payload.get("allow_native_fallback", True))

    if target_id:
        targets = _read_web_targets()
        stored_target = next((t for t in targets if t.get("id") == target_id), None)
        if stored_target:
            # Workbench objects are UI snapshots and may lag behind a settings
            # save.  Persisted identity, HWND and monitor coordinates must win
            # so dispatch reuses the exact platform-settings path.
            client_opts = {k: v for k, v in (target or {}).items() if k in ("multi_reference", "reference_mode", "image_paths", "auto_send", "injection_only")}
            target = {**(target or {}), **stored_target, **client_opts}

    if not target:
        return jsonify({"ok": False, "error": "未指定目标或目标不存在"}), 400

    try:
        from media_watcher import inject_to_native_target
        res = inject_to_native_target(
            target,
            prompt=prompt,
            image_path=image_path,
            image_paths=image_paths,
            auto_send=auto_send,
            allow_native_fallback=allow_native_fallback,
            generation_type=generation_type,
            requested_duration_sec=requested_duration_sec,
            project_id=project_id,
            shot_id=shot_id,
        )
        # 与测试聚焦保持一致：若派发期间按账号配置找到并使用了新窗口，
        # 立即持久化 HWND，避免下一次按同标题在多个 Dreamina 窗口间串台。
        if res.get("ok") and target_id:
            resolved_hwnd = int((res.get("details") or {}).get("resolved_hwnd") or target.get("hwnd") or 0)
            if resolved_hwnd:
                targets = _read_web_targets()
                stored_target = next((item for item in targets if item.get("id") == target_id), None)
                if stored_target is not None:
                    stored_target["hwnd"] = resolved_hwnd
                    try:
                        from media_watcher import update_coordinate_profiles
                        update_coordinate_profiles(stored_target)
                    except Exception:
                        pass
                    _write_web_targets(targets)
        return jsonify(res)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
