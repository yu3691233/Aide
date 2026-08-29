"""Local command queue between the floating window and browser extension."""
from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path

from flask import Blueprint, jsonify, request, send_file

from json_utils import safe_read_json, safe_write_json
from paths import STATE_DIR

web_injection_command_bp = Blueprint("web_injection_command", __name__)
QUEUE_FILE = STATE_DIR / "web_injection_commands.json"
_LOCK = threading.Lock()
_CLAIM_TIMEOUT_SEC = 45.0
_ALLOWED_ACTIONS = {"focus", "inject", "inject_and_send", "inspect", "harvest_video"}
_TARGET_POLLS = {}


def _command_lane(action):
    """Long-running video watchers must coexist with page injection commands."""
    return "harvest" if str(action or "").strip().lower() == "harvest_video" else "page_action"


def _read():
    data = safe_read_json(QUEUE_FILE, default=[])
    return data if isinstance(data, list) else []


def _write(items):
    safe_write_json(QUEUE_FILE, items[-200:])


def enqueue_web_command(
    target_id,
    prompt="",
    image_path="",
    image_paths=None,
    chunks=None,
    action="inject",
    prompt_selectors=None,
    focus_text="",
    harvest_rule=None,
):
    action = str(action or "inject").strip().lower()
    if action not in _ALLOWED_ACTIONS:
        raise ValueError(f"不支持的网页指令: {action}")
    all_image_paths = []
    for candidate in list(image_paths or []) + ([image_path] if image_path else []):
        val = str(candidate or "").strip()
        if val and val not in all_image_paths:
            all_image_paths.append(val)
    command = {
        "id": uuid.uuid4().hex,
        "target_id": str(target_id),
        "action": action,
        "prompt": str(prompt or ""),
        "image_path": str(image_path or (all_image_paths[0] if all_image_paths else "")),
        "image_paths": all_image_paths,
        "chunks": list(chunks or []),
        "prompt_selectors": [str(item) for item in (prompt_selectors or []) if str(item).strip()],
        "focus_text": str(focus_text or ""),
        "harvest_rule": dict(harvest_rule or {}) if isinstance(harvest_rule, dict) else {},
        "min_protocol": 4 if action == "harvest_video" else (2 if prompt_selectors else 1),
        "status": "pending",
        "created_at": time.time(),
    }
    with _LOCK:
        items = _read()
        command_lane = _command_lane(command["action"])
        for existing in items:
            if (
                existing.get("target_id") == command["target_id"]
                and existing.get("status") in {"pending", "claimed"}
                and _command_lane(existing.get("action")) == command_lane
            ):
                existing["status"] = "failed"
                existing["error"] = "已被同一目标同类型的新指令替换"
                existing["finished_at"] = time.time()
        items.append(command)
        _write(items)
    return command


def wait_web_command(command_id, timeout=25.0, claim_timeout=None):
    deadline = time.time() + timeout
    claim_deadline = time.time() + float(claim_timeout) if claim_timeout else None
    while time.time() < deadline:
        with _LOCK:
            item = next((x for x in _read() if x.get("id") == command_id), None)
        if item and item.get("status") in {"done", "failed"}:
            return item
        if item and item.get("status") == "pending" and claim_deadline and time.time() >= claim_deadline:
            return {
                "id": command_id,
                "status": "failed",
                "error": "浏览器页面未绑定该账号；请从平台设置点击打开页面后重试",
            }
        time.sleep(0.25)
    return {"id": command_id, "status": "failed", "error": "浏览器插件等待超时"}


def consume_web_command_details(command_id):
    """Return command details once and scrub signed media URLs from disk."""
    with _LOCK:
        items = _read()
        item = next((x for x in items if x.get("id") == command_id), None)
        if not item:
            return {}
        details = item.get("details") if isinstance(item.get("details"), dict) else {}
        item["details"] = {
            "consumed": True,
            "source": str(details.get("source") or ""),
            "baseline_count": int(details.get("baseline_count") or 0),
        }
        _write(items)
    return dict(details)


def is_web_target_extension_live(target_id, min_protocol=1, max_age_sec=4.0):
    """Whether the account-bound content script has polled recently."""
    with _LOCK:
        state = dict(_TARGET_POLLS.get(str(target_id or "")) or {})
    return bool(
        state
        and int(state.get("protocol") or 0) >= int(min_protocol or 1)
        and time.time() - float(state.get("seen_at") or 0) <= float(max_age_sec)
    )


@web_injection_command_bp.route("/api/web-injection/enqueue", methods=["POST"])
def enqueue_command_route():
    payload = request.get_json(silent=True) or {}
    target_id = str(payload.get("target_id") or "").strip()
    action = str(payload.get("action") or "inject").strip().lower()
    image_path = str(payload.get("image_path") or "").strip()
    if not target_id:
        return jsonify({"ok": False, "error": "缺少 target_id"}), 400
    if action not in _ALLOWED_ACTIONS:
        return jsonify({"ok": False, "error": f"不支持的网页指令: {action}"}), 400
    if image_path and not Path(image_path).is_file():
        return jsonify({"ok": False, "error": "待派发图片不存在"}), 400
    command = enqueue_web_command(
        target_id,
        prompt=payload.get("prompt") or "",
        image_path=image_path,
        image_paths=payload.get("image_paths") or [],
        chunks=payload.get("chunks") or [],
        action=action,
        prompt_selectors=payload.get("prompt_selectors") or [],
        focus_text=payload.get("focus_text") or "",
        harvest_rule=payload.get("harvest_rule") or {},
    )
    return jsonify({"ok": True, "command_id": command["id"]})


@web_injection_command_bp.route("/api/web-injection/status/<command_id>", methods=["GET"])
def command_status(command_id):
    with _LOCK:
        item = next((x for x in _read() if x.get("id") == command_id), None)
    if not item:
        return jsonify({"ok": False, "error": "命令不存在"}), 404
    return jsonify({
        "ok": True,
        "status": item.get("status"),
        "error": item.get("error") or "",
        "details": item.get("details") or {},
    })


@web_injection_command_bp.route("/api/web-injection/next", methods=["GET"])
def next_command():
    target_id = str(request.args.get("target_id") or "")
    try:
        protocol = int(request.args.get("protocol") or 1)
    except (TypeError, ValueError):
        protocol = 1
    with _LOCK:
        if target_id:
            _TARGET_POLLS[target_id] = {"seen_at": time.time(), "protocol": protocol}
        items = _read()
        now = time.time()
        for candidate in items:
            claim_timeout = _CLAIM_TIMEOUT_SEC
            if candidate.get("action") == "harvest_video":
                rule = candidate.get("harvest_rule") if isinstance(candidate.get("harvest_rule"), dict) else {}
                claim_timeout = max(_CLAIM_TIMEOUT_SEC, float(rule.get("wait_timeout_sec") or 0) + 15.0)
            if (
                candidate.get("target_id") == target_id
                and candidate.get("status") == "claimed"
                and now - float(candidate.get("claimed_at") or 0) >= claim_timeout
            ):
                candidate["status"] = "pending"
                candidate.pop("claimed_at", None)
        item = next((
            x for x in items
            if x.get("target_id") == target_id
            and x.get("status") == "pending"
            and protocol >= int(x.get("min_protocol") or 1)
        ), None)
        if item:
            item["status"] = "claimed"
            item["claimed_at"] = now
            _write(items)
    if not item:
        return jsonify({"ok": True, "command": None})
    public = {k: v for k, v in item.items() if k not in ("image_path", "image_paths")}
    img_paths = list(item.get("image_paths") or ([item.get("image_path")] if item.get("image_path") else []))
    public["image_url"] = f"http://localhost:5000/api/web-injection/media/{item['id']}" if img_paths else ""
    public["image_urls"] = [
        f"http://localhost:5000/api/web-injection/media/{item['id']}?index={idx}"
        for idx in range(len(img_paths))
    ]
    public["image_names"] = [
        Path(p).name for p in img_paths
    ]
    return jsonify({"ok": True, "command": public})


@web_injection_command_bp.route("/api/web-injection/result", methods=["POST"])
def command_result():
    payload = request.get_json(silent=True) or {}
    command_id = str(payload.get("id") or "")
    with _LOCK:
        items = _read()
        item = next((x for x in items if x.get("id") == command_id), None)
        if not item:
            return jsonify({"ok": False, "error": "命令不存在"}), 404
        item["status"] = "done" if payload.get("ok") else "failed"
        item["error"] = str(payload.get("error") or "")
        details = payload.get("details")
        item["details"] = details if isinstance(details, dict) else {}
        item["finished_at"] = time.time()
        _write(items)
    return jsonify({"ok": True})


@web_injection_command_bp.route("/api/web-injection/media/<command_id>", methods=["GET"])
def command_media(command_id):
    index_param = request.args.get("index")
    item = next((x for x in _read() if x.get("id") == command_id), None)
    if not item:
        return jsonify({"ok": False, "error": "图片不存在"}), 404
    img_paths = list(item.get("image_paths") or ([item.get("image_path")] if item.get("image_path") else []))
    if index_param is not None:
        try:
            idx = int(index_param)
            path = Path(img_paths[idx])
        except Exception:
            path = Path(str(item.get("image_path") or ""))
    else:
        path = Path(str(item.get("image_path") or (img_paths[0] if img_paths else "")))
    if not path.is_file():
        return jsonify({"ok": False, "error": "图片不存在"}), 404
    return send_file(path, as_attachment=True, download_name=path.name)
