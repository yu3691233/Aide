"""
OC Web 代理 Blueprint
从 phone_chat_bridge.py 迁移的 /oc-web/* 路由
"""
import os
import re
import requests
from flask import Blueprint, request, Response, jsonify

from paths import SETTINGS_FILE
from json_utils import safe_read_json

oc_web_bp = Blueprint('oc_web', __name__)


class _MobileOpenCodeError(ValueError):
    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


def _mobile_project(settings, requested):
    from config import normalize_project_path, project_path_key
    if not isinstance(requested, str) or not requested.strip():
        raise _MobileOpenCodeError("请先选择项目", 400)
    configured = [item.get("path", "") for item in settings.get("projects", []) if isinstance(item, dict)]
    configured.append(settings.get("current_project", ""))
    for path in configured:
        if path and project_path_key(path) == project_path_key(requested):
            path = normalize_project_path(path)
            if os.path.isdir(path):
                return path
    raise _MobileOpenCodeError("项目未配置或目录不存在", 400)


def _mobile_oc_request(settings, project, method, path, **kwargs):
    try:
        port = int(settings.get("opencode_web_port", 4096))
        if not 1 <= port <= 65535:
            raise ValueError()
    except (TypeError, ValueError):
        raise _MobileOpenCodeError("OpenCode 服务端口配置无效", 400)
    password = settings.get("opencode_web_password") or os.environ.get("OPENCODE_SERVER_PASSWORD")
    username = settings.get("opencode_web_username") or os.environ.get("OPENCODE_SERVER_USERNAME") or "opencode"
    try:
        response = requests.request(method, f"http://127.0.0.1:{port}{path}",
                                    headers={"x-opencode-directory": project},
                                    params={"directory": project, **kwargs.pop("params", {})},
                                    auth=(username, password) if password else None,
                                    timeout=15, allow_redirects=False, **kwargs)
        if response.status_code in (401, 403):
            raise _MobileOpenCodeError("OpenCode 认证失败，请在电脑端核对服务认证配置", 409)
        if response.status_code == 404:
            raise _MobileOpenCodeError("OpenCode 会话或接口不存在", 404)
        if not 200 <= response.status_code < 300:
            raise _MobileOpenCodeError("OpenCode 服务未确认请求，请刷新核对后再决定是否重试")
        return response.json()
    except (requests.RequestException, ValueError) as exc:
        if isinstance(exc, _MobileOpenCodeError):
            raise
        raise _MobileOpenCodeError("OpenCode 连接或响应异常，请检查电脑端服务；不会自动重试") from None


def _mobile_session(session, project):
    from config import project_path_key
    if not isinstance(session, dict) or project_path_key(session.get("directory", "")) != project_path_key(project):
        raise _MobileOpenCodeError("会话不属于当前项目", 409)
    session_id = str(session.get("id") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session_id):
        raise _MobileOpenCodeError("OpenCode 会话标识无效")
    timing = session.get("time") if isinstance(session.get("time"), dict) else {}
    try:
        updated_at = int(timing.get("updated") or 0)
    except (TypeError, ValueError):
        updated_at = 0
    return {"id": session_id, "title": str(session.get("title") or "未命名会话"),
            "updated_at": updated_at}


@oc_web_bp.after_request
def mobile_opencode_no_store(response):
    if request.path.startswith('/api/mobile/opencode/'):
        response.headers['Cache-Control'] = 'no-store'
    return response


@oc_web_bp.route('/api/mobile/opencode/sessions', methods=['GET', 'POST'])
def mobile_opencode_sessions():
    """Same-origin mobile adapter for the PC-local service; credentials stay on PC."""
    try:
        settings = safe_read_json(str(SETTINGS_FILE), {}) or {}
        body = (request.get_json(silent=True) or {}) if request.method == 'POST' else {}
        if not isinstance(body, dict):
            raise _MobileOpenCodeError("会话请求格式无效", 400)
        project = _mobile_project(settings, body.get("project") if request.method == 'POST' else request.args.get("project"))
        if request.method == 'POST':
            title = str(body.get("title") or "新会话").strip()[:120] or "新会话"
            session = _mobile_oc_request(settings, project, 'POST', '/session', json={"title": title})
            return jsonify({"ok": True, "session": _mobile_session(session, project)})
        sessions = _mobile_oc_request(settings, project, 'GET', '/session', params={"roots": "true"})
        if not isinstance(sessions, list):
            raise _MobileOpenCodeError("OpenCode 会话列表响应无效")
        # Some versions return all projects even when directory is supplied.
        from config import project_path_key
        sessions = [_mobile_session(item, project) for item in sessions if isinstance(item, dict)
                    and project_path_key(item.get('directory', '')) == project_path_key(project)]
        sessions.sort(key=lambda item: item['updated_at'], reverse=True)
        return jsonify({"ok": True, "sessions": sessions[:100]})
    except _MobileOpenCodeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status


@oc_web_bp.get('/api/mobile/opencode/sessions/<session_id>')
def mobile_opencode_session(session_id):
    try:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session_id):
            raise _MobileOpenCodeError("会话标识无效", 400)
        settings = safe_read_json(str(SETTINGS_FILE), {}) or {}
        project = _mobile_project(settings, request.args.get('project'))
        session = _mobile_session(_mobile_oc_request(settings, project, 'GET', f'/session/{session_id}'), project)
        rows = _mobile_oc_request(settings, project, 'GET', f'/session/{session_id}/message', params={"limit": 30})
        if not isinstance(rows, list):
            raise _MobileOpenCodeError("OpenCode 消息响应无效")
        messages = []
        for row in rows[-30:]:
            if not isinstance(row, dict):
                continue
            parts = row.get('parts') if isinstance(row.get('parts'), list) else []
            info = row.get('info') if isinstance(row.get('info'), dict) else {}
            text = '\n'.join(str(part.get('text') or '') for part in parts
                             if isinstance(part, dict) and part.get('type') == 'text')
            if text:
                role = info.get('role') if info.get('role') in ('user', 'assistant') else 'unknown'
                messages.append({"role": role, "text": text})
        return jsonify({"ok": True, "session": session, "messages": messages})
    except _MobileOpenCodeError as exc:
        return jsonify({"ok": False, "error": str(exc)}), exc.status


@oc_web_bp.route('/oc-web/')
@oc_web_bp.route('/oc-web/<path:subpath>', methods=['GET', 'POST', 'PUT', 'DELETE', 'PATCH', 'OPTIONS'])
def oc_web_proxy(subpath=''):
    """OC Web 反向代理（供 FRP 模式访问本地 4096 端口）"""
    settings_file = str(SETTINGS_FILE)
    settings = safe_read_json(settings_file, {})
    port = settings.get("opencode_web_port", 4096)
    target = f"http://127.0.0.1:{port}/{subpath}"
    if request.query_string:
        target += f"?{request.query_string.decode()}"
    try:
        headers = {k: v for k, v in request.headers if k.lower() not in ('host', 'transfer-encoding')}
        body = request.get_data()
        resp = requests.request(
            method=request.method, url=target, headers=headers, data=body, timeout=30,
            allow_redirects=False,
        )
        excluded_headers = {'content-encoding', 'content-length', 'transfer-encoding', 'connection'}
        resp_headers = [(k, v) for k, v in resp.headers.items() if k.lower() not in excluded_headers]
        return Response(resp.content, status=resp.status_code, headers=resp_headers)
    except requests.ConnectionError:
        return Response("OC Web 未运行", status=502)
    except Exception as e:
        return Response(f"代理错误: {e}", status=502)
