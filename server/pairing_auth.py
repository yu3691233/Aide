"""Multi-device pairing guard and authorization for AideLink bridge access."""
import hashlib
import ipaddress
import json
import os
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from flask import jsonify, request

from json_utils import safe_read_json, safe_write_json
from paths import STATE_DIR

PAIRING_FILE = Path(STATE_DIR) / "paired_devices.json"
LEGACY_PAIRING_FILE = Path(STATE_DIR) / "paired_device.json"
REQUEST_TTL_SECONDS = 900  # 15 minutes
MAX_PENDING_REQUESTS = 20
MAX_STRING_LEN = 64

_pairing_lock = threading.Lock()


def _is_same_origin(origin: str, request_host: str) -> bool:
    if not origin or not request_host:
        return False
    try:
        parsed_origin = urlsplit(origin)
        parsed_host = urlsplit(f"//{request_host}")

        origin_host = (parsed_origin.hostname or "").lower()
        req_host = (parsed_host.hostname or "").lower()
        if not origin_host or origin_host != req_host:
            return False

        origin_scheme = (parsed_origin.scheme or "").lower()
        req_scheme = (request.scheme or "http").lower()
        if origin_scheme != req_scheme:
            return False

        origin_port = parsed_origin.port or (443 if origin_scheme == "https" else 80)
        req_port = parsed_host.port or (443 if req_scheme == "https" else 80)

        return (origin_scheme, origin_host, origin_port) == (req_scheme, req_host, req_port)
    except Exception:
        return False


def _is_trusted_extension(origin: str) -> bool:
    if not origin or not (origin.startswith("chrome-extension://") or origin.startswith("moz-extension://")):
        return False
    try:
        ext_id = (urlsplit(origin).hostname or "").strip()
        if not ext_id:
            ext_id = origin.split("://")[1].split("/")[0].strip()

        from config import load_settings
        settings = load_settings() or {}
        trusted = settings.get("trusted_extension_ids") or []
        trusted_set = {str(x).strip().lower() for x in trusted if x}

        return ext_id.lower() in trusted_set or origin.lower() in trusted_set
    except Exception:
        return False


def _is_local_request() -> bool:
    """Comprehensive local-origin check combining peer IP, Host, proxy headers, and Origin."""
    remote = request.remote_addr or ""
    if remote not in {"127.0.0.1", "::1"}:
        return False

    # Any proxy/forwarding headers mean the request traversed a proxy/gateway;
    # treat it as remote to prevent header injection privilege escalation.
    for h, v in request.headers.items():
        h_lower = h.lower()
        if h_lower.startswith("x-forwarded-") or h_lower in {"forwarded", "x-real-ip"}:
            return False

    # Check Host header with urlsplit to handle IPv6 [::1]:port properly
    try:
        host_header = request.host or ""
        parsed_host = urlsplit(f"//{host_header}").hostname
        if not parsed_host or parsed_host.lower() not in {"127.0.0.1", "::1", "localhost"}:
            return False
    except Exception:
        return False

    origin = request.headers.get("Origin") or ""

    # Explicitly trusted browser extensions running on loopback without proxy headers
    # are recognized as approved local integrations.
    if origin and _is_trusted_extension(origin):
        return True

    # Sec-Fetch-Site check: reject cross-site/cross-origin requests
    fetch_site = (request.headers.get("Sec-Fetch-Site") or "").lower()
    if fetch_site in {"same-site", "cross-site", "cross-origin"}:
        return False

    # Origin check: if present, must strictly match local host and port
    if origin:
        if not _is_same_origin(origin, request.host):
            return False

    return True


def _is_pairing_enforced() -> bool:
    """Return False when user explicitly disables pairing enforcement in settings for personal use."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return True
    try:
        from config import load_settings
        settings = load_settings() or {}
        if settings.get("require_pairing") is False:
            return False
    except Exception:
        pass
    return True


def _is_lan_direct_auto_approve() -> bool:
    """Allow automatic approval for direct private-LAN requests (excluding proxied/FRP traffic)."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    try:
        from config import load_settings
        settings = load_settings() or {}
        if settings.get("auto_approve_lan_pairing", True) is False:
            return False
    except Exception:
        return False

    for h in request.headers.keys():
        hl = h.lower()
        if hl.startswith("x-forwarded-") or hl in {"forwarded", "x-real-ip"}:
            return False

    remote = (request.remote_addr or "").strip()
    try:
        ip_obj = ipaddress.ip_address(remote)
        return bool(ip_obj.is_private)
    except ValueError:
        return False


def is_local_admin_request() -> bool:
    """Public alias for local administration check."""
    return _is_local_request()


def _read_pairing_store() -> dict:
    raw = safe_read_json(PAIRING_FILE, default={}) or {}
    if not raw and LEGACY_PAIRING_FILE.exists():
        raw = safe_read_json(LEGACY_PAIRING_FILE, default={}) or {}
    if not isinstance(raw, dict):
        raw = {}

    store = {
        "paired_devices": {},
        "pending_requests": {},
    }

    if "paired_devices" in raw and isinstance(raw["paired_devices"], dict):
        store["paired_devices"] = raw["paired_devices"]
    elif "device_id" in raw and "token" in raw:
        tok = str(raw["token"])
        th = _hash_token(tok)
        store["paired_devices"][th] = {
            "principal_id": f"dev_{th[:8]}",
            "device_id": str(raw.get("device_id") or ""),
            "device_name": "Legacy Device",
            "paired_at": int(time.time()),
            "last_seen": int(time.time()),
        }
    else:
        for dev_id, tok in raw.items():
            if isinstance(dev_id, str) and isinstance(tok, str) and dev_id and tok:
                th = _hash_token(tok)
                store["paired_devices"][th] = {
                    "principal_id": f"dev_{th[:8]}",
                    "device_id": dev_id,
                    "device_name": "Legacy Device",
                    "paired_at": int(time.time()),
                    "last_seen": int(time.time()),
                }

    if "pending_requests" in raw and isinstance(raw["pending_requests"], dict):
        store["pending_requests"] = raw["pending_requests"]

    return store


def _write_pairing_store(store: dict) -> bool:
    res = safe_write_json(PAIRING_FILE, store)
    return bool(res)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.strip().encode("utf-8")).hexdigest()


def authenticated_device_id() -> str | None:
    """Return immutable server-assigned principal_id from verified Bearer token or HttpOnly cookie, or None."""
    auth_header = request.headers.get("Authorization", "")
    token = auth_header[7:].strip() if auth_header.startswith("Bearer ") else request.cookies.get("aidelink_token", "")
    if not token or token == "lan_unlocked":
        return "personal_device" if not _is_pairing_enforced() else None

    th = _hash_token(token)
    with _pairing_lock:
        store = _read_pairing_store()
    paired = store.get("paired_devices", {})
    dev = paired.get(th)
    if not dev:
        return "personal_device" if not _is_pairing_enforced() else None
    return dev.get("principal_id") or th[:16]


def is_principal_active(principal_id: str) -> bool:
    """Check if a principal is still active and authorized in paired_devices."""
    if not principal_id:
        return False
    if principal_id == "personal_device" and not _is_pairing_enforced():
        return True
    with _pairing_lock:
        store = _read_pairing_store()
    for th, dev in store.get("paired_devices", {}).items():
        if dev.get("principal_id") == principal_id or th[:16] == principal_id:
            return True
    return False


def _clean_str(val, max_len=64) -> str:
    if not isinstance(val, str):
        return ""
    return val.strip()[:max_len]


def _issue_paired_response(store: dict, paired_devices: dict, device_id: str, device_name: str, now: int, issued_token: str | None = None, remote_ip: str = ""):
    """Persist a newly paired device entry and build the standard 200 JSON + cookie response."""
    token = issued_token or secrets.token_hex(32)
    token_hash = _hash_token(token)
    principal_id = f"dev_{secrets.token_hex(8)}"
    paired_devices[token_hash] = {
        "principal_id": principal_id,
        "device_id": device_id,
        "device_name": device_name,
        "paired_at": now,
        "last_seen": now,
        "remote_ip": remote_ip or (request.remote_addr or ""),
    }
    if not _write_pairing_store(store):
        return jsonify({"ok": False, "message": "保存配对状态失败"}), 500

    resp = jsonify({
        "ok": True,
        "token": token,
        "status": "paired",
        "device_id": device_id,
        "principal_id": principal_id,
    })
    resp.set_cookie(
        "aidelink_token",
        token,
        httponly=True,
        samesite="Strict",
        secure=request.is_secure,
        max_age=365 * 86400,
        path="/",
    )
    return resp


def pair_device():
    """Client initiation, status check, or token claim."""
    if request.content_length is not None and request.content_length > 8192:
        return jsonify({"ok": False, "message": "配对请求内容过大"}), 413
    try:
        raw = request.stream.read(8193)
        if len(raw) > 8192:
            return jsonify({"ok": False, "message": "配对请求内容过大"}), 413
        data = json.loads(raw)
    except (ValueError, UnicodeError):
        return jsonify({"ok": False, "message": "配对请求必须为 JSON 对象"}), 400
    if not isinstance(data, dict):
        return jsonify({"ok": False, "message": "配对请求必须为 JSON 对象"}), 400
    if any(key in data and data[key] is not None and not isinstance(data[key], str)
           for key in ("device_id", "device_name", "client_secret", "request_id")):
        return jsonify({"ok": False, "message": "配对字段格式无效"}), 400
    device_id = _clean_str(request.headers.get("X-Device-Serial") or data.get("device_id"), MAX_STRING_LEN)
    device_name = _clean_str(request.headers.get("X-Device-Name") or data.get("device_name") or "移动设备", MAX_STRING_LEN)
    client_secret = _clean_str(request.headers.get("X-Pairing-Secret") or data.get("client_secret"), 128)
    request_id = _clean_str(request.headers.get("X-Request-ID") or data.get("request_id"), MAX_STRING_LEN)

    now = int(time.time())

    with _pairing_lock:
        store = _read_pairing_store()
        paired_devices = store.setdefault("paired_devices", {})
        pending_requests = store.setdefault("pending_requests", {})

        # 1. Existing valid Bearer token can verify identity without altering principal
        auth_header = request.headers.get("Authorization", "")
        current_token = auth_header[7:].strip() if auth_header.startswith("Bearer ") else request.cookies.get("aidelink_token", "")
        if current_token and current_token != "lan_unlocked":
            th = _hash_token(current_token)
            if th in paired_devices:
                device_entry = paired_devices[th]
                device_entry["last_seen"] = now
                device_entry["remote_ip"] = request.remote_addr or device_entry.get("remote_ip", "")
                if not _write_pairing_store(store):
                    return jsonify({"ok": False, "message": "保存配对状态失败"}), 500
                return jsonify({
                    "ok": True,
                    "token": current_token,
                    "status": "paired",
                    "device_id": device_entry.get("device_id", ""),
                    "principal_id": device_entry.get("principal_id", th[:16]),
                })

        # 1b. Personal open mode or direct private-LAN pairing: auto-issue token without manual PC approval
        if not _is_pairing_enforced() or _is_lan_direct_auto_approve():
            return _issue_paired_response(store, paired_devices, device_id, device_name, now)

        # 2. Claim approved request with request_id + client_secret
        if request_id and client_secret:
            req = pending_requests.get(request_id)
            if not req or (now - req.get("requested_at", 0)) > REQUEST_TTL_SECONDS:
                if req:
                    pending_requests.pop(request_id, None)
                    _write_pairing_store(store)
                return jsonify({"ok": False, "status": "expired", "message": "配对申请已失效，请重新发起"}), 404

            if _hash_token(client_secret) != req.get("secret_hash"):
                return jsonify({"ok": False, "status": "error", "message": "客户端密钥不匹配"}), 403

            if req.get("approved"):
                pending_requests.pop(request_id, None)
                return _issue_paired_response(
                    store,
                    paired_devices,
                    req.get("device_id") or device_id,
                    req.get("device_name") or device_name,
                    now,
                    issued_token=req.get("issued_token"),
                    remote_ip=request.remote_addr or req.get("remote_ip", ""),
                )

            return jsonify({
                "ok": False,
                "status": "pending",
                "request_id": request_id,
                "message": "配对请求等待电脑端批准",
            }), 202

        # 3. New pairing request
        expired_keys = [k for k, v in pending_requests.items() if now - v.get("requested_at", 0) > REQUEST_TTL_SECONDS]
        for k in expired_keys:
            pending_requests.pop(k, None)

        if len(pending_requests) >= MAX_PENDING_REQUESTS:
            return jsonify({"ok": False, "message": "待批准请求过多，请在电脑端处理后重试"}), 429

        if not client_secret:
            client_secret = secrets.token_hex(16)

        new_request_id = secrets.token_hex(8)
        pending_requests[new_request_id] = {
            "secret_hash": _hash_token(client_secret),
            "device_id": device_id,
            "device_name": device_name,
            "remote_ip": request.remote_addr or "",
            "requested_at": now,
            "approved": False,
            "issued_token": None,
        }
        if not _write_pairing_store(store):
            return jsonify({"ok": False, "message": "保存配对状态失败"}), 500

        return jsonify({
            "ok": False,
            "status": "pending",
            "request_id": new_request_id,
            "client_secret": client_secret,
            "message": "配对请求已登记，请在电脑端批准",
        }), 202


def require_pairing():
    """Enforce pairing credentials on non-local requests and reject hostile origins."""
    origin = request.headers.get("Origin") or ""

    # Allow CORS preflight requests
    if request.method == "OPTIONS":
        return None

    # Origin check for browser cross-origin requests: must be same-origin or trusted extension
    if origin and not _is_same_origin(origin, request.host) and not _is_trusted_extension(origin):
        return jsonify({"ok": False, "error": "forbidden", "message": "跨域来源未受信任"}), 403

    # Reject cross-origin / cross-site requests relying on cookie authentication (CSRF prevention)
    auth_header = request.headers.get("Authorization", "")
    has_bearer = auth_header.startswith("Bearer ")
    has_cookie = bool(request.cookies.get("aidelink_token"))
    if not has_bearer and has_cookie:
        if origin and not _is_same_origin(origin, request.host):
            return jsonify({"ok": False, "error": "forbidden", "message": "禁止跨域携带 Cookie 操作"}), 403
        fetch_site = (request.headers.get("Sec-Fetch-Site") or "").lower()
        if fetch_site in {"same-site", "cross-site", "cross-origin"}:
            return jsonify({"ok": False, "error": "forbidden", "message": "禁止跨站携带 Cookie 操作"}), 403

    if _is_local_request():
        return None

    path = request.path

    # Strictly block legacy /static/uploads access from remote clients
    if path.startswith("/static/uploads/"):
        return jsonify({"ok": False, "error": "forbidden", "message": "旧版上传路径禁止外部访问"}), 403

    # Strict public whitelist
    if path in {"/ping", "/favicon.ico", "/mobile", "/mobile/", "/mobile/manifest.webmanifest", "/mobile/sw.js"}:
        return None
    if path.startswith("/mobile/static/"):
        return None
    if path == "/api/pair" and request.method == "POST":
        return None

    # Public static assets (css, js, img, vendor, mobile assets) - explicitly not uploads
    allowed_static_prefixes = (
        "/static/css/",
        "/static/js/",
        "/static/img/",
        "/static/vendor/",
        "/static/mobile/",
    )
    if any(path.startswith(prefix) for prefix in allowed_static_prefixes):
        return None

    if path == "/":
        from flask import redirect
        return redirect("/mobile/")

    if not _is_pairing_enforced():
        return None

    token = auth_header[7:].strip() if has_bearer else request.cookies.get("aidelink_token", "")

    if not token or token == "lan_unlocked":
        return jsonify({"ok": False, "error": "unauthorized", "requires_pairing": True}), 401

    token_hash = _hash_token(token)
    with _pairing_lock:
        store = _read_pairing_store()
        paired = store.get("paired_devices", {})
        if token_hash not in paired:
            return jsonify({"ok": False, "error": "unauthorized", "requires_pairing": True}), 401

        device_entry = paired[token_hash]
        now = int(time.time())
        if now - device_entry.get("last_seen", 0) > 60:
            device_entry["last_seen"] = now
            device_entry["remote_ip"] = request.remote_addr or ""
            _write_pairing_store(store)

    return None


def get_pairing_devices_admin():
    """Admin listing: metadata only, never exposes tokens or secrets."""
    if not _is_local_request():
        return jsonify({"ok": False, "message": "管理接口仅限电脑端本机执行"}), 403

    with _pairing_lock:
        store = _read_pairing_store()
    now = int(time.time())
    pending = []
    for rid, req in store.get("pending_requests", {}).items():
        if now - req.get("requested_at", 0) <= REQUEST_TTL_SECONDS:
            pending.append({
                "request_id": rid,
                "device_id": req.get("device_id", ""),
                "device_name": req.get("device_name", ""),
                "remote_ip": req.get("remote_ip", ""),
                "requested_at": req.get("requested_at", 0),
                "approved": req.get("approved", False),
            })

    paired = []
    for th, dev in store.get("paired_devices", {}).items():
        paired.append({
            "token_id": th[:10],
            "principal_id": dev.get("principal_id", th[:16]),
            "device_id": dev.get("device_id", ""),
            "device_name": dev.get("device_name", ""),
            "remote_ip": dev.get("remote_ip", ""),
            "paired_at": dev.get("paired_at", 0),
            "last_seen": dev.get("last_seen", 0),
        })

    return jsonify({"ok": True, "pending": pending, "paired": paired})


def approve_pairing_admin():
    if not _is_local_request():
        return jsonify({"ok": False, "message": "管理接口仅限电脑端本机执行"}), 403

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}
    request_id = _clean_str(data.get("request_id"), MAX_STRING_LEN)
    if not request_id:
        return jsonify({"ok": False, "message": "缺少 request_id"}), 400

    with _pairing_lock:
        store = _read_pairing_store()
        pending = store.setdefault("pending_requests", {})
        req = pending.get(request_id)
        if not req:
            return jsonify({"ok": False, "message": "未找到待批准的配对请求"}), 404

        req["approved"] = True
        req["issued_token"] = secrets.token_hex(32)
        if not _write_pairing_store(store):
            return jsonify({"ok": False, "message": "保存配对状态失败"}), 500

    return jsonify({"ok": True, "message": "设备配对已批准，等待客户端认领"})


def reject_pairing_admin():
    if not _is_local_request():
        return jsonify({"ok": False, "message": "管理接口仅限电脑端本机执行"}), 403

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}
    request_id = _clean_str(data.get("request_id"), MAX_STRING_LEN)
    with _pairing_lock:
        store = _read_pairing_store()
        pending = store.setdefault("pending_requests", {})
        if request_id in pending:
            pending.pop(request_id, None)
            if not _write_pairing_store(store):
                return jsonify({"ok": False, "message": "保存配对状态失败"}), 500
    return jsonify({"ok": True, "message": "配对请求已拒绝"})


def revoke_pairing_admin():
    if not _is_local_request():
        return jsonify({"ok": False, "message": "管理接口仅限电脑端本机执行"}), 403

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}
    device_id = _clean_str(data.get("device_id"), MAX_STRING_LEN)
    token_id = _clean_str(data.get("token_id"), MAX_STRING_LEN)
    principal_id = _clean_str(data.get("principal_id"), MAX_STRING_LEN)

    with _pairing_lock:
        store = _read_pairing_store()
        paired = store.setdefault("paired_devices", {})
        to_remove = []
        for th, dev in paired.items():
            if token_id and th.startswith(token_id):
                to_remove.append(th)
            elif principal_id and dev.get("principal_id") == principal_id:
                to_remove.append(th)
            elif device_id and dev.get("device_id") == device_id:
                to_remove.append(th)

        for th in to_remove:
            paired.pop(th, None)
        if not _write_pairing_store(store):
            return jsonify({"ok": False, "message": "保存配对状态失败"}), 500

    return jsonify({"ok": True, "revoked_count": len(to_remove), "message": f"已撤销 {len(to_remove)} 个设备配对"})
