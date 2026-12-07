"""Local command queue between the floating window and browser extension."""
from __future__ import annotations

import json
import os
import subprocess
import threading
import tempfile
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from flask import Blueprint, jsonify, request, send_file

from json_utils import safe_read_json, safe_write_json
from paths import STATE_DIR
from web_platform_profiles import profile_for_url

web_injection_command_bp = Blueprint("web_injection_command", __name__)
QUEUE_FILE = STATE_DIR / "web_injection_commands.json"
_LOCK = threading.Lock()
_CLAIM_TIMEOUT_SEC = 45.0
_ALLOWED_ACTIONS = {"focus", "inject", "inject_and_send", "inspect", "harvest_video", "harvest_image", "click_send", "reload_page", "confirm_dialogue"}
_TARGET_POLLS = {}
_PAGE_POLLS = {}


def _register_aide_video_asset(project_id, file_path, shot_id="", role="video_candidate", source="aidelink_harvest", actual_prompt=""):
    """Register a downloaded file through Aide Video's own asset manager.

    The historical function name is kept for existing callers.  Image harvest
    uses the same CLI/import contract with an explicit image role and source.
    """
    configured_root = str(os.environ.get("AIDE_VIDEO_ROOT") or "").strip()
    aide_video_root = Path(configured_root) if configured_root else Path(__file__).resolve().parents[3] / "aide-video"
    agent_script = aide_video_root / "scripts" / "aide-video-agent.cjs"
    if not agent_script.is_file():
        return {"ok": False, "error": f"未找到 Aide Video 素材导入程序: {agent_script}"}

    command = [
        "node", str(agent_script), "register-asset",
        "--file", str(file_path),
        "--role", str(role or "video_candidate"),
        "--source", str(source or "aidelink_harvest"),
    ]
    if project_id:
        command.extend(["--project", str(project_id)])
    if shot_id:
        command.extend(["--shot", str(shot_id)])
    prompt_path = None
    try:
        if actual_prompt:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", suffix=".txt", delete=False) as prompt_file:
                prompt_path = prompt_file.name
                prompt_file.write(str(actual_prompt))
            command.extend(["--source-prompt-file", prompt_path])
        completed = subprocess.run(
            command,
            cwd=str(aide_video_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception as exc:
        return {"ok": False, "error": f"调用 Aide Video 素材导入失败: {exc}"}
    finally:
        if prompt_path:
            Path(prompt_path).unlink(missing_ok=True)
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "未知错误").strip()
        return {"ok": False, "error": f"Aide Video 素材入库失败: {detail[-1000:]}"}
    stdout = (completed.stdout or "").strip()
    try:
        result = json.loads(stdout)
    except Exception:
        # Electron/SQLite 初始化日志偶尔会混入 stdout。CLI 的最终 JSON
        # 仍然有效时应提取它，不能把已下载素材误报为无法入库。
        result = None
        decoder = json.JSONDecoder()
        for index, char in enumerate(stdout):
            if char != "{":
                continue
            try:
                candidate, _ = decoder.raw_decode(stdout[index:])
            except Exception:
                continue
            if isinstance(candidate, dict):
                result = candidate
        if result is None:
            detail = (stdout or completed.stderr or "无输出").strip()
            return {
                "ok": False,
                "error": f"Aide Video 素材导入程序未返回有效结果: {detail[-500:]}",
            }
    return result if isinstance(result, dict) else {"ok": False, "error": "Aide Video 素材导入结果格式无效"}


def _command_lane(action):
    """Long-running media watchers must coexist with page injection commands."""
    return "harvest" if str(action or "").strip().lower() in {"harvest_video", "harvest_image"} else "page_action"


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
    page_id="",
    generation_type="",
    page_prepare=None,
    requested_duration_sec=0,
    project_id="",
    shot_id="",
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
        "page_id": str(page_id or ""),
        "action": action,
        "prompt": str(prompt or ""),
        "image_path": str(image_path or (all_image_paths[0] if all_image_paths else "")),
        "image_paths": all_image_paths,
        "chunks": list(chunks or []),
        "prompt_selectors": [str(item) for item in (prompt_selectors or []) if str(item).strip()],
        "focus_text": str(focus_text or ""),
        "harvest_rule": dict(harvest_rule or {}) if isinstance(harvest_rule, dict) else {},
        "generation_type": str(generation_type or "").strip().lower(),
        "page_prepare": dict(page_prepare or {}) if isinstance(page_prepare, dict) else {},
        "requested_duration_sec": max(0, float(requested_duration_sec or 0)),
        "project_id": str(project_id or "").strip(),
        "shot_id": str(shot_id or "").strip(),
        "min_protocol": 5 if page_id else (4 if action == "harvest_video" else (2 if prompt_selectors else 1)),
        "status": "pending",
        "created_at": time.time(),
    }
    with _LOCK:
        items = _read()
        command_lane = _command_lane(command["action"])
        command_identity = command.get("page_id") or command.get("target_id")
        for existing in items:
            if (
                (existing.get("page_id") or existing.get("target_id")) == command_identity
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
    tid = str(target_id or "").strip()
    if not tid:
        return False
    with _LOCK:
        state = dict(_TARGET_POLLS.get(tid) or {})
        if (
            state
            and int(state.get("protocol") or 0) >= int(min_protocol or 1)
            and time.time() - float(state.get("seen_at") or 0) <= float(max_age_sec)
        ):
            return True
        for page_state in _PAGE_POLLS.values():
            if (
                str(page_state.get("target_id") or "") == tid
                and int(page_state.get("protocol") or 0) >= int(min_protocol or 1)
                and time.time() - float(page_state.get("seen_at") or 0) <= float(max_age_sec)
            ):
                return True
    return False


def is_web_page_extension_live(page_id, min_protocol=5, max_age_sec=6.0):
    """Whether one exact browser tab has polled recently."""
    with _LOCK:
        state = dict(_PAGE_POLLS.get(str(page_id or "")) or {})
    return bool(
        state
        and int(state.get("protocol") or 0) >= int(min_protocol or 1)
        and time.time() - float(state.get("seen_at") or 0) <= float(max_age_sec)
    )


def list_open_extension_pages(min_protocol=5, max_age_sec=6.0):
    """Return supported media pages reported by live extension content scripts."""
    now = time.time()
    pages = []
    with _LOCK:
        for page_id in list(_PAGE_POLLS.keys()):
            state = dict(_PAGE_POLLS.get(page_id) or {})
            age = now - float(state.get("seen_at") or 0)
            if age > max(30.0, float(max_age_sec) * 5):
                _PAGE_POLLS.pop(page_id, None)
                continue
            if age > float(max_age_sec) or int(state.get("protocol") or 0) < int(min_protocol or 1):
                continue
            profile = profile_for_url(state.get("page_url") or "")
            if not profile:
                continue
            pages.append({
                "page_id": page_id,
                "page_url": str(state.get("page_url") or ""),
                "page_title": str(state.get("page_title") or ""),
                "target_id": str(state.get("target_id") or ""),
                "platform_id": str(profile.get("id") or ""),
                "protocol": int(state.get("protocol") or 0),
                "extension_version": str(state.get("extension_version") or ""),
                "seen_at": float(state.get("seen_at") or 0),
            })
    return sorted(pages, key=lambda page: page.get("seen_at") or 0, reverse=True)


def _resolve_live_page_id(target_id, requested_page_id, min_protocol=5, max_age_sec=6.0):
    """Replace an extension-reload-stale page id with this target's live tab."""
    target_id = str(target_id or "").strip()
    requested_page_id = str(requested_page_id or "").strip()
    now = time.time()
    with _LOCK:
        requested_state = dict(_PAGE_POLLS.get(requested_page_id) or {})
        requested_is_live = bool(
            requested_page_id
            and str(requested_state.get("target_id") or "") == target_id
            and int(requested_state.get("protocol") or 0) >= int(min_protocol or 1)
            and now - float(requested_state.get("seen_at") or 0) <= float(max_age_sec)
        )
        live_pages = [
            (page_id, dict(state or {}))
            for page_id, state in _PAGE_POLLS.items()
            if str((state or {}).get("target_id") or "") == target_id
            and int((state or {}).get("protocol") or 0) >= int(min_protocol or 1)
            and now - float((state or {}).get("seen_at") or 0) <= float(max_age_sec)
        ]
    if not live_pages:
        # A persisted page id can outlive its tab (or the extension service
        # worker session).  Keeping that stale id would prevent a newly
        # launched exact target from claiming the command; fall back to the
        # target lane until the fresh page begins polling.
        return requested_page_id if requested_is_live else ""
    if requested_is_live and ":" in requested_page_id:
        requested_tab_id = requested_page_id.rsplit(":", 1)[-1]
        same_tab_pages = [
            item for item in live_pages
            if str(item[0]).rsplit(":", 1)[-1] == requested_tab_id
        ]
        if same_tab_pages:
            live_pages = same_tab_pages
    def version_key(value):
        parts = []
        for part in str(value or "").split("."):
            try:
                parts.append(int(part))
            except (TypeError, ValueError):
                parts.append(0)
        return tuple(parts)

    live_pages.sort(
        key=lambda item: (
            version_key(item[1].get("extension_version")),
            float(item[1].get("seen_at") or 0),
        ),
        reverse=True,
    )
    return str(live_pages[0][0])


@web_injection_command_bp.route("/api/web-injection/open-pages", methods=["GET"])
def open_pages():
    pages = list_open_extension_pages()
    return jsonify({"ok": True, "pages": pages, "count": len(pages)})


@web_injection_command_bp.route("/api/web-injection/enqueue", methods=["POST"])
def enqueue_command_route():
    payload = request.get_json(silent=True) or {}
    target_id = str(payload.get("target_id") or "").strip()
    page_id = str(payload.get("page_id") or "").strip()
    action = str(payload.get("action") or "inject").strip().lower()
    image_path = str(payload.get("image_path") or "").strip()
    if not target_id and not page_id:
        return jsonify({"ok": False, "error": "缺少 target_id 或 page_id"}), 400
    if action not in _ALLOWED_ACTIONS:
        return jsonify({"ok": False, "error": f"不支持的网页指令: {action}"}), 400
    if target_id and page_id:
        page_id = _resolve_live_page_id(target_id, page_id)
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
        page_id=page_id,
        generation_type=payload.get("generation_type") or "",
        page_prepare=payload.get("page_prepare") or {},
        requested_duration_sec=payload.get("requested_duration_sec") or 0,
        project_id=payload.get("project_id") or "",
        shot_id=payload.get("shot_id") or "",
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
        "page_id": str(item.get("claimed_page_id") or ""),
    })


@web_injection_command_bp.route("/api/web-injection/next", methods=["GET"])
def next_command():
    target_id = str(request.args.get("target_id") or "")
    page_id = str(request.args.get("page_id") or "").strip()
    page_url = str(request.args.get("page_url") or "")[:4096]
    page_title = str(request.args.get("page_title") or "")[:512]
    extension_version = str(request.args.get("extension_version") or "")[:64]
    try:
        protocol = int(request.args.get("protocol") or 1)
    except (TypeError, ValueError):
        protocol = 1
    with _LOCK:
        if target_id:
            _TARGET_POLLS[target_id] = {
                "seen_at": time.time(),
                "protocol": protocol,
                "extension_version": extension_version,
            }
        if page_id:
            _PAGE_POLLS[page_id] = {
                "seen_at": time.time(),
                "protocol": protocol,
                "target_id": target_id,
                "page_url": page_url,
                "page_title": page_title,
                "extension_version": extension_version,
            }
        items = _read()
        now = time.time()
        def matches_page(candidate):
            candidate_page_id = str(candidate.get("page_id") or "")
            if candidate_page_id:
                return bool(page_id and candidate_page_id == page_id)
            return bool(target_id and candidate.get("target_id") == target_id)
        for candidate in items:
            claim_timeout = _CLAIM_TIMEOUT_SEC
            if candidate.get("action") in {"harvest_video", "harvest_image"}:
                rule = candidate.get("harvest_rule") if isinstance(candidate.get("harvest_rule"), dict) else {}
                claim_timeout = max(_CLAIM_TIMEOUT_SEC, float(rule.get("wait_timeout_sec") or 0) + 15.0)
            if (
                matches_page(candidate)
                and candidate.get("status") == "claimed"
                and now - float(candidate.get("claimed_at") or 0) >= claim_timeout
            ):
                candidate["status"] = "pending"
                candidate.pop("claimed_at", None)
        item = next((
            x for x in items
            if matches_page(x)
            and x.get("status") == "pending"
            and protocol >= int(x.get("min_protocol") or 1)
        ), None)
        if item:
            item["status"] = "claimed"
            item["claimed_at"] = now
            item["claimed_page_id"] = page_id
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
    # Protocol 5 background relays use command_id while older content scripts
    # post id directly.  Accept both so an extension upgrade cannot strand a
    # command forever in the claimed state.
    command_id = str(payload.get("id") or payload.get("command_id") or "")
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


@web_injection_command_bp.route("/api/web-injection/harvest-image", methods=["POST"])
def harvest_image_file():
    """Persist one authenticated ChatGPT library image for the image service.

    The browser extension owns the authenticated download.  It sends the
    resulting bytes here, while the normal Aide Video image-generation service
    remains responsible for asset import/binding and status transitions.
    """
    payload = request.get_json(silent=True) or {}
    encoded = str(payload.get("base64") or "").strip()
    if not encoded:
        return jsonify({"ok": False, "error": "缺少图片数据"}), 400
    mime = str(payload.get("mime") or "image/png").split(";", 1)[0].strip().lower()
    if not mime.startswith("image/"):
        return jsonify({"ok": False, "error": "资料库条目不是图片"}), 400
    if "," in encoded and encoded.startswith("data:"):
        encoded = encoded.split(",", 1)[1].strip()
    # 生成图片通常远小于这个上限；限制请求体解码后的大小，避免扩展
    # 误把页面资源或无限增长的响应送入本地服务。
    try:
        import base64
        raw = base64.b64decode(encoded, validate=True)
    except Exception:
        return jsonify({"ok": False, "error": "图片数据不是有效 Base64"}), 400
    if not raw or len(raw) > 25 * 1024 * 1024:
        return jsonify({"ok": False, "error": "图片大小超出 25MB 安全上限"}), 400

    configured_root = str(os.environ.get("AIDE_VIDEO_ROOT") or "").strip()
    aide_video_root = Path(configured_root) if configured_root else Path(__file__).resolve().parents[3] / "aide-video"
    requested_path = str(payload.get("target_path") or "").strip()
    if requested_path:
        target = Path(requested_path).expanduser()
        if not target.is_absolute():
            target = (aide_video_root / target).resolve()
        else:
            target = target.resolve()
    else:
        output_dir = str(payload.get("output_dir") or "").strip()
        target_dir = Path(output_dir).expanduser() if output_dir else aide_video_root / ".generation" / "browser-image-harvest"
        if not target_dir.is_absolute():
            target_dir = aide_video_root / target_dir
        target_dir = target_dir.resolve()
        raw_name = str(payload.get("file_name") or "").strip()
        safe_name = Path(raw_name).name if raw_name else ""
        safe_name = "".join(char if char.isalnum() or char in "._-" else "_" for char in safe_name).strip(". ")
        ext = {"image/jpeg": ".jpg", "image/webp": ".webp", "image/avif": ".avif", "image/gif": ".gif"}.get(mime, ".png")
        if not safe_name or "." not in safe_name:
            safe_name = f"generated_{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}{ext}"
        elif not Path(safe_name).suffix:
            safe_name += ext
        target = (target_dir / safe_name).resolve()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
    except Exception as exc:
        return jsonify({"ok": False, "error": f"图片写入本地失败: {exc}"}), 500
    return jsonify({
        "ok": True,
        "target_path": str(target),
        "file_name": target.name,
        "mime": mime,
        "size": len(raw),
    })


@web_injection_command_bp.route("/api/web-injection/harvest-now", methods=["POST"])
def harvest_now_route():
    payload = request.get_json(silent=True) or {}
    video_url = str(payload.get("video_url") or "").strip()
    if not video_url:
        return jsonify({"ok": False, "error": "缺少 video_url 参数"}), 400

    target_path = str(payload.get("target_path") or "").strip()
    shot_index = payload.get("shot_index")
    project_id = str(payload.get("project_id") or "").strip()
    shot_id = str(payload.get("shot_id") or "").strip()
    import_scope = str(payload.get("import_scope") or ("shot" if shot_id else "unassigned")).strip().lower()
    if import_scope not in {"shot", "unassigned"}:
        return jsonify({"ok": False, "error": "import_scope 只支持 shot 或 unassigned"}), 400

    from shared_runtime import runtime
    all_tasks = runtime.read_tasks() if hasattr(runtime, "read_tasks") else []

    matched_task = None
    if shot_id:
        matched_task = next((t for t in all_tasks if str((t.get("metadata") or {}).get("shot_id") or t.get("shot_id") or "") == shot_id), None)
    if not matched_task and shot_index is not None:
        matched_task = next((t for t in all_tasks if int((t.get("metadata") or {}).get("shot_index") or t.get("shot_index") or 0) == int(shot_index)), None)
    if not matched_task and import_scope == "shot":
        matched_task = next((t for t in all_tasks if str(t.get("task_type") or (t.get("metadata") or {}).get("task_type") or "") == "media_shot" and str(t.get("status") or "") != "completed"), None)

    if matched_task:
        matched_meta = matched_task.get("metadata") or {}
        if not project_id:
            project_id = str(matched_meta.get("project_id") or matched_task.get("project_id") or "").strip()
        if import_scope == "shot" and not shot_id:
            shot_id = str(matched_meta.get("shot_id") or matched_task.get("shot_id") or "").strip()

    if import_scope == "unassigned":
        shot_id = ""
        target_path = ""

    # register-asset falls back to the first project when --project is omitted.
    # A browser page without a bound project must not silently import there.
    if not project_id:
        return jsonify({"ok": False, "error": "当前浏览器页面未绑定 Aide Video 项目，请从目标项目重新派发或关联页面后抓取"}), 400

    platform_name = str(payload.get("platform") or "").lower()
    page_url = str(payload.get("page_url") or payload.get("referer") or "").lower()
    if "dola" in platform_name or "dola.com" in page_url:
        query = parse_qs(urlparse(video_url).query)
        has_clean_source = any(
            str(value).lower() == "unwatermarked"
            for key in ("lr", "logo_type") for value in query.get(key, [])
        )
        if not has_clean_source:
            return jsonify({"ok": False, "error": "Dola 仅发现带水印播放流，未解析到无水印母版，已阻止导入"}), 422

    import media_watcher
    if import_scope == "shot" and not target_path and matched_task:
        target_path = str((matched_task.get("metadata") or {}).get("video_target_path") or (matched_task.get("metadata") or {}).get("target_path") or "")

    if not target_path:
        if shot_index is not None:
            try:
                target_path = str(media_watcher.media_shot_video_path(int(shot_index)))
            except Exception:
                pass
        if not target_path:
            default_path = Path(media_watcher.media_shot_video_path(1))
            target_path = str(default_path.with_name(f"captured_{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}.mp4"))

    from cdp_browser import download_video_url
    res = download_video_url(
        video_url,
        target_path,
        referer=str(payload.get("referer") or payload.get("page_url") or ""),
        source="extension_harvest_now",
        timeout=60.0,
    )
    if res.get("ok"):
        # Auto clean watermark for Dola platform videos without cropping.
        # When the browser extension has already resolved the hidden
        # lr=unwatermarked mother file, preserve it byte-for-byte instead of
        # running delogo over a clean lower-right corner.
        platform_name = str(payload.get("platform") or "").lower()
        page_url = str(payload.get("page_url") or payload.get("referer") or "").lower()
        video_url_lower = video_url.lower()
        watermark_free_source = payload.get("watermark_free_source") is True or (
            "lr=unwatermarked" in video_url_lower
            or "logo_type=unwatermarked" in video_url_lower
        )
        if ("dola" in platform_name or "dola.com" in page_url) and not watermark_free_source:
            from cdp_browser import clean_dola_script_candidates
            candidate_scripts = clean_dola_script_candidates()
            clean_script = next((p for p in candidate_scripts if p.is_file()), None)
            if clean_script and clean_script.is_file():
                cleaned_target = str(Path(target_path).with_name(Path(target_path).stem + "_clean.mp4"))
                try:
                    py_exe = sys.executable if sys.executable else "python"
                    delogo_proc = subprocess.run(
                        [py_exe, str(clean_script), str(target_path), str(cleaned_target), "--method", "delogo"],
                        capture_output=True,
                        text=True,
                        timeout=45,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    if delogo_proc.returncode == 0 and os.path.isfile(cleaned_target) and os.path.getsize(cleaned_target) > 1000:
                        os.replace(cleaned_target, target_path)
                except Exception as delogo_err:
                    pass

        captured_prompt = str(payload.get("actual_prompt") or "").strip()
        prompt_options = {"actual_prompt": captured_prompt} if captured_prompt else {}
        import_result = _register_aide_video_asset(project_id, target_path, shot_id if import_scope == "shot" else "", **prompt_options)
        if not import_result.get("ok"):
            return jsonify({
                "ok": False,
                "downloaded": True,
                "target_path": target_path,
                "error": import_result.get("error") or "视频已下载，但写入素材中心失败",
            }), 500

        if import_scope == "shot" and matched_task and hasattr(runtime, "update_task"):
            task_id = matched_task.get("id") or matched_task.get("task_id")
            meta = dict(matched_task.get("metadata") or {})
            meta["video_path"] = target_path
            meta["video_url"] = video_url
            try:
                runtime.update_task(task_id, status="completed", metadata=meta)
            except Exception:
                pass

        try:
            sync_fn = getattr(media_watcher, "sync_completed_media_shot_tasks", None)
            if import_scope == "shot" and callable(sync_fn):
                sync_fn(runtime=runtime, tasks=all_tasks)
        except Exception:
            pass

        return jsonify({
            "ok": True,
            "target_path": target_path,
            "asset_id": import_result.get("asset_id"),
            "relative_path": import_result.get("relative_path"),
            "duplicate": bool(import_result.get("duplicate")),
            "import_scope": import_scope,
            "message": (
                "该视频已在待分配素材池，无需重复导入。"
                if import_scope == "unassigned" and import_result.get("duplicate")
                else "视频已成功导入待分配素材池！"
                if import_scope == "unassigned"
                else "该视频已绑定当前分镜，无需重复导入。"
                if import_result.get("duplicate")
                else "视频已成功下载并导入当前分镜！"
            ),
        })
    else:
        return jsonify({
            "ok": False,
            "error": res.get("error") or "下载视频失败",
        }), 500
