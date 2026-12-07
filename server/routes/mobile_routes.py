"""Mobile shell and PWA metadata; all operations reuse existing bridge APIs."""

from pathlib import Path
import hashlib
import json
import os
import uuid

from flask import Blueprint, jsonify, redirect, render_template, request, send_from_directory, url_for


mobile_bp = Blueprint("mobile", __name__)
_MOBILE_ASSETS = Path(__file__).resolve().parents[1] / "static" / "mobile"


@mobile_bp.before_app_request
def prefer_mobile_entry():
    """Phone browsers use the mobile entry; the desktop panel remains explicit."""
    if request.path != "/" or request.method != "GET" or request.args.get("desktop") == "1":
        return None
    agent = request.headers.get("User-Agent", "").lower()
    if any(device in agent for device in ("iphone", "ipod", "ipad", "android")):
        response = redirect(url_for("mobile.index"))
        response.headers["Cache-Control"] = "no-store"
        response.headers["Vary"] = "User-Agent"
        return response
    return None


@mobile_bp.after_app_request
def vary_entry_by_browser(response):
    if request.path == "/":
        response.vary.add("User-Agent")
    return response


@mobile_bp.get("/mobile/")
def index():
    response = render_template("mobile.html")
    return response, {"Cache-Control": "no-cache"}


@mobile_bp.get("/mobile/manifest.webmanifest")
def manifest():
    response = jsonify({
        "id": "/mobile/",
        "name": "AideLink",
        "short_name": "AideLink",
        "description": "在手机上与电脑 IDE 对话、管理任务和查看截图",
        "lang": "zh-CN",
        "start_url": "/mobile/",
        "scope": "/mobile/",
        "display": "standalone",
        "background_color": "#f7f8fc",
        "theme_color": "#6E5BFF",
        "icons": [
            {"src": "/static/mobile/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/static/mobile/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": "/static/mobile/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    })
    response.mimetype = "application/manifest+json"
    response.headers["Cache-Control"] = "no-cache"
    return response


@mobile_bp.get("/mobile/sw.js")
def service_worker():
    response = send_from_directory(_MOBILE_ASSETS, "sw.js", mimetype="application/javascript")
    response.headers["Cache-Control"] = "no-cache"
    response.headers["Service-Worker-Allowed"] = "/mobile/"
    return response


@mobile_bp.post("/api/mobile/offline-tasks/import")
def import_offline_task():
    """Explicit, repeatable import into a project draft; never dispatch or call a model."""
    from config import load_settings, project_path_key
    from shared_runtime import runtime

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(ok=False, message="同步内容格式无效"), 400
    project = data.get("project")
    text = data.get("text")
    import_id = data.get("client_request_id")
    target = data.get("preferred_target_ide", "")
    if not all(isinstance(value, str) for value in (project, text, import_id, target)):
        return jsonify(ok=False, message="缺少项目、内容或同步编号"), 400
    try:
        if str(uuid.UUID(import_id)) != import_id:
            raise ValueError()
    except ValueError:
        return jsonify(ok=False, message="同步编号无效"), 400
    if not text.strip() or len(text) > 200000 or len(target) > 100:
        return jsonify(ok=False, message="任务内容为空或过长"), 400
    settings = load_settings()
    configured = [item.get("path", "") for item in settings.get("projects", []) if isinstance(item, dict)]
    configured += [settings.get("current_project", ""), settings.get("project_dir", "")]
    canonical = next((path for path in configured if path and project_path_key(path) == project_path_key(project)), None)
    if not canonical or not os.path.isdir(canonical):
        return jsonify(ok=False, message="原项目已移除或不可用，请保留本机任务并检查电脑项目设置"), 409
    fingerprint = hashlib.sha256(json.dumps([project_path_key(canonical), text, target], ensure_ascii=False).encode("utf-8")).hexdigest()
    try:
        task = runtime.create_task(text=text, title=text.strip()[:60], source="web", project=canonical,
            client_request_id=import_id, metadata={"surface": "web", "created_from": "mobile_offline",
                "mobile_import_id": import_id, "mobile_import_hash": fingerprint, "preferred_target_ide": target})
    except ValueError as error:
        return jsonify(ok=False, message=str(error)), 409
    except OSError as error:
        return jsonify(ok=False, message=str(error)), 503
    response = jsonify(ok=True, task_id=task["task_id"], project=task["project"], status=task["status"])
    response.headers["Cache-Control"] = "no-store"
    return response
