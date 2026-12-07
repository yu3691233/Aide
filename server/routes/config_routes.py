import os
import json
from pathlib import Path
from flask import Blueprint, request, jsonify, send_file, send_from_directory
from paths import BRIDGE_DIR as BASE_DIR
from config import (
    load_settings as _load_settings,
    normalize_project_path,
    project_path_key,
    save_settings as _save_settings,
    SETTINGS_SCHEMA,
    is_ide_enabled,
    apply_ide_allow_change,
    desktop_ide_allowlist,
)
from android_project import inspect_android_project
from project_capabilities import enrich_project, inspect_project_capabilities

config_bp = Blueprint('config', __name__)


def _import_manager_utils():
    from manager_utils import load_config, save_config, get_sessions, get_chat_history
    return load_config, save_config, get_sessions, get_chat_history


# ============================================================
# Sessions & Chat History
# ============================================================

@config_bp.route("/api/sessions")
def api_sessions():
    """返回 IDE 会话列表"""
    _, _, get_sessions, _ = _import_manager_utils()
    return jsonify({"sessions": get_sessions()})


@config_bp.route("/sessions")
def legacy_sessions():
    """旧 Android 客户端兼容：返回裸 sessions 数组。"""
    _, _, get_sessions, _ = _import_manager_utils()
    return jsonify(get_sessions())


@config_bp.route("/api/chat/history")
def api_chat_history():
    """返回聊天历史"""
    _, _, _, get_chat_history = _import_manager_utils()
    limit = request.args.get("limit", 100, type=int)
    return jsonify({"history": get_chat_history(limit)})


# ============================================================
# Config
# ============================================================

@config_bp.route("/api/config", methods=["GET"])
def api_config_get():
    """返回当前配置（核心管理配置仅限电脑端本机查看）"""
    from pairing_auth import is_local_admin_request
    if not is_local_admin_request():
        return jsonify({"success": False, "message": "核心网络与服务配置仅限电脑端本机查看"}), 403
    load_config, _, _, _ = _import_manager_utils()
    return jsonify({"config": load_config()})


@config_bp.route("/api/config", methods=["POST"])
def api_config_post():
    """更新配置（核心服务仅限电脑端修改）"""
    from pairing_auth import is_local_admin_request
    if not is_local_admin_request():
        return jsonify({"success": False, "message": "核心网络与服务配置仅限电脑端修改"}), 403
    _, save_config, _, _ = _import_manager_utils()
    data = request.get_json(force=True)
    success, message = save_config(data)
    return jsonify({"success": success, "message": message})


# ============================================================
# Settings
# ============================================================

ADMIN_ONLY_SETTINGS_KEYS = {
    "trusted_extension_ids",
    "desktop_ide_path",
    "project_dir",
    "server_url",
    "opencode_web_username",
    "opencode_web_port",
}


@config_bp.route('/settings', methods=['GET'])
def get_settings():
    from pairing_auth import is_local_admin_request
    settings = _load_settings()
    if not is_local_admin_request():
        if settings.get("opencode_web_password"):
            settings["opencode_web_password"] = "******"
    return jsonify({"settings": settings, "schema": SETTINGS_SCHEMA})

@config_bp.route('/settings', methods=['PUT'])
def update_settings():
    from pairing_auth import is_local_admin_request
    data = request.json or {}
    if not is_local_admin_request():
        for k in ADMIN_ONLY_SETTINGS_KEYS:
            if k in data:
                return jsonify({"ok": False, "message": f"管理敏感配置 {k} 仅限电脑端修改"}), 403
        current = _load_settings()
        if data.get("opencode_web_password") == "******":
            data["opencode_web_password"] = current.get("opencode_web_password", "")
        elif "opencode_web_password" in data and data["opencode_web_password"] != current.get("opencode_web_password"):
            return jsonify({"ok": False, "message": "密码配置仅限电脑端修改"}), 403
    if _save_settings(data):
        return jsonify({"ok": True, "message": "Settings saved"})
    return jsonify({"ok": False, "message": "Failed to save settings"}), 500

@config_bp.route('/settings', methods=['POST'])
def patch_settings():
    from pairing_auth import is_local_admin_request
    data = request.json or {}
    if not is_local_admin_request():
        for k in ADMIN_ONLY_SETTINGS_KEYS:
            if k in data:
                return jsonify({"ok": False, "message": f"管理敏感配置 {k} 仅限电脑端修改"}), 403
        current = _load_settings()
        if data.get("opencode_web_password") == "******":
            data["opencode_web_password"] = current.get("opencode_web_password", "")
        elif "opencode_web_password" in data and data["opencode_web_password"] != current.get("opencode_web_password"):
            return jsonify({"ok": False, "message": "密码配置仅限电脑端修改"}), 403
    else:
        current = _load_settings()
    current.update(data)
    if _save_settings(current):
        return jsonify({"ok": True, "message": "Settings patched"})
    return jsonify({"ok": False, "message": "Failed to patch settings"}), 500

@config_bp.route('/settings.html', methods=['GET'])
def settings_page():
    from pairing_auth import is_local_admin_request
    from flask import redirect
    if not is_local_admin_request():
        return redirect('/mobile/')
    return send_from_directory(os.path.join(BASE_DIR, "static"), "settings.html")


# ============================================================
# Active Models
# ============================================================

@config_bp.route('/api/active-models', methods=['GET'])
def get_active_models():
    import model_registry
    models = model_registry.get_active_models()
    return jsonify({
        "models": [
            {"key": k, "description": v.get("description", k)}
            for k, v in models.items()
        ]
    })


# ============================================================
# Desktop IDEs
# ============================================================

def _with_executable_icon_urls(ides):
    base = request.host_url.rstrip("/")
    return [
        {
            **ide,
            "icon_url": f"{base}/api/desktop-ides/{ide.get('key', '')}/icon"
            if ide.get("path") and ide.get("key") else "",
        }
        for ide in ides
    ]


def _with_enabled_flags(ides):
    """按 settings.desktop_ide_list 为每个 ide 注入 enabled 字段。

    白名单为空（未初始化）→ 全部 True；
    白名单非空 → 仅 True if ide.key in allow。
    """
    settings = _load_settings()
    return [
        {**ide, "enabled": is_ide_enabled(settings, ide.get("key", ""))}
        for ide in ides
    ]


@config_bp.route('/api/desktop-ides', methods=['GET'])
def get_desktop_ides():
    import ide_scanner
    from ide_profiles import enrich_ides
    ides = ide_scanner.get_all_ides()
    # 只有 web 型条目时，说明本地桌面 IDE 缓存可能是空的；
    # 这时补一次真实扫描，避免页面只剩 MiniMax Code。
    has_desktop_ide = any(ide.get("type") != "web" for ide in ides)
    # 已有扫描缓存（即使用户刚删除后为空）时不要立即重新扫描，
    # 否则删除的 IDE 会在页面刷新时立刻回来。
    scanned_cache_exists = os.path.exists(str(ide_scanner.SCANNED_IDES_FILE))
    if not has_desktop_ide and not scanned_cache_exists:
        ides = ide_scanner.scan_installed_ides()
    enriched = enrich_ides(ides)
    return jsonify({
        "ides": _with_enabled_flags(_with_executable_icon_urls(enriched)),
        "allowlist_initialized": desktop_ide_allowlist(_load_settings()) is not None,
    })


@config_bp.route('/api/desktop-ides/<key>/enabled', methods=['PATCH'])
def set_desktop_ide_enabled(key):
    """切换某个桌面 IDE 的"启用"标记。

    仅写 settings.desktop_ide_list；不改动本地 IDE 扫描 / 手动条目。
    """
    import ide_scanner

    key = (key or "").strip()
    if not key:
        return jsonify({"ok": False, "message": "缺少 key"}), 400

    data = request.get_json(silent=True) or {}
    if "enabled" not in data:
        return jsonify({"ok": False, "message": "缺少 enabled 字段"}), 400
    enabled = bool(data.get("enabled"))

    all_known = [item.get("key", "") for item in ide_scanner.get_all_ides() if item.get("key")]
    current = _load_settings()
    new_allow = apply_ide_allow_change(current, all_known, key, enabled)
    current["desktop_ide_list"] = new_allow
    if not _save_settings(current):
        return jsonify({"ok": False, "message": "保存失败"}), 500
    return jsonify({
        "ok": True,
        "key": key,
        "enabled": enabled,
        "allowlist_initialized": new_allow is not None,
        "allowlist": new_allow,
    })

@config_bp.route('/api/scan-ides', methods=['POST'])
def scan_ides():
    import ide_scanner
    from ide_profiles import enrich_ides
    ides = ide_scanner.scan_installed_ides()
    return jsonify({
        "success": True,
        "message": f"扫描完成，发现 {len(ides)} 个 IDE",
        "ides": _with_executable_icon_urls(enrich_ides(ides)),
        "count": len(ides),
    })


@config_bp.route('/api/desktop-ides/<key>/icon', methods=['GET'])
def get_desktop_ide_icon(key):
    import ide_scanner
    from ide_icon_cache import cached_ide_icon

    ide = next((item for item in ide_scanner.get_all_ides() if item.get("key") == key), None)
    icon_path = cached_ide_icon(ide.get("path")) if ide else None
    if not icon_path:
        return "", 404
    return send_file(icon_path, mimetype="image/png", max_age=86400)

@config_bp.route('/api/manual-ides', methods=['GET'])
def get_manual_ides():
    import ide_scanner
    ides = ide_scanner.load_manual_ides()
    return jsonify({"ides": ides})

@config_bp.route('/api/manual-ides', methods=['POST'])
def add_manual_ide():
    from pairing_auth import is_local_admin_request
    if not is_local_admin_request():
        return jsonify({"ok": False, "message": "登记可执行文件路径仅限电脑端本机执行"}), 403
    import ide_scanner
    data = request.json or {}
    key = data.get("key", "").strip()
    name = data.get("name", "").strip()
    path = data.get("path", "").strip()
    if not key or not name:
        return jsonify({"ok": False, "message": "缺少 key 或 name"}), 400
    exe_key = ide_scanner._generic_exe_key(path) if path else key
    ide = {"key": key, "name": name, "path": path, "exe_key": exe_key, "source": "manual"}
    ide_scanner.add_manual_ide(ide)
    return jsonify({"ok": True, "message": "已保存"})

@config_bp.route('/api/manual-ides', methods=['DELETE'])
def delete_manual_ide():
    from pairing_auth import is_local_admin_request
    if not is_local_admin_request():
        return jsonify({"ok": False, "message": "登记可执行文件路径仅限电脑端本机执行"}), 403
    import ide_scanner
    data = request.json or {}
    key = data.get("key", "").strip()
    if not key:
        return jsonify({"ok": False, "message": "缺少 key"}), 400
    ide_scanner.remove_manual_ide(key)
    return jsonify({"ok": True, "message": "已删除"})

@config_bp.route('/api/desktop-ides/<key>', methods=['DELETE'])
def delete_desktop_ide(key):
    """删除扫描/手动 IDE 的本地条目，不删除内置注册表模板。"""
    import ide_scanner
    key = (key or "").strip()
    if not key:
        return jsonify({"ok": False, "message": "缺少 key"}), 400
    removed = ide_scanner.remove_scanned_ide(key) or bool(ide_scanner.remove_manual_ide(key))
    return jsonify({"ok": True, "removed": removed, "message": "已删除本地 IDE 条目"})


@config_bp.route('/api/desktop-ides/rename', methods=['POST'])
def rename_desktop_ide_key():
    import ide_scanner
    data = request.json or {}
    old_key = data.get("key", "").strip()
    new_key = data.get("new_key", "").strip()
    if not old_key or not new_key:
        return jsonify({"ok": False, "message": "缺少旧 key 或新 key"}), 400
    ok, message = ide_scanner.rename_ide_key(old_key, new_key)
    if ok:
        return jsonify({"ok": True, "message": message})
    return jsonify({"ok": False, "message": message}), 400


# ============================================================
# Browse Path (Windows native file dialog)
# ============================================================

def _resolve_windows_shortcut(path):
    """将桌面 .lnk 解析为真实目标；解析失败时保留原路径。"""
    if not path.lower().endswith(".lnk"):
        return path
    try:
        import subprocess
        escaped = path.replace("'", "''")
        script = "$s=New-Object -ComObject WScript.Shell; $s.CreateShortcut('" + escaped + "').TargetPath"
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        target = (result.stdout or "").strip()
        if target and os.path.isfile(target):
            return target
    except Exception:
        pass
    return path

@config_bp.route('/api/browse-path', methods=['POST'])
def browse_path():
    if os.name != 'nt':
        return jsonify({"ok": False, "message": "仅 Windows 支持"}), 400
    data = request.json or {}
    title = data.get("title") or "选择文件"
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    start_dir = data.get("start_dir") or (desktop if os.path.isdir(desktop) else os.path.expanduser("~"))
    # Embeddable Python does not ship tkinter. Use the native Windows picker
    # and hide the helper console window.
    try:
        import tkinter as tk
        from tkinter import filedialog
    except ImportError:
        import subprocess
        ps = ("Add-Type -AssemblyName System.Windows.Forms; "
              "$d=New-Object System.Windows.Forms.OpenFileDialog; "
              f"$d.Title={title!r}; $d.InitialDirectory={start_dir!r}; "
              "$d.Filter='IDE入口|*.lnk;*.exe;*.cmd;*.bat|所有文件|*.*'; "
              "if($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK){$d.FileName}")
        try:
            si = subprocess.STARTUPINFO(); si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            result = subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-WindowStyle", "Hidden", "-Command", ps], capture_output=True, text=True, timeout=120, startupinfo=si, creationflags=subprocess.CREATE_NO_WINDOW)
            path = (result.stdout or "").strip()
            resolved = _resolve_windows_shortcut(path) if path else path
            return jsonify({"ok": bool(path), "path": resolved, "selected_path": path, "cancelled": not bool(path), "message": "未选择文件" if not path else ""})
        except Exception as exc:
            return jsonify({"ok": False, "message": f"无法打开 Windows 文件选择器: {exc}"}), 500

    try:
        root = tk.Tk()
        root.withdraw()
        root.attributes('-topmost', True)
        path = filedialog.askopenfilename(
            title=title,
            initialdir=start_dir,
            filetypes=[("IDE入口", "*.lnk *.exe *.cmd *.bat"), ("所有文件", "*.*")],
        )
        try:
            root.destroy()
        except Exception:
            pass
        if not path:
            return jsonify({"ok": False, "cancelled": True, "message": "用户取消"})
        resolved = _resolve_windows_shortcut(path)
        return jsonify({"ok": True, "path": resolved, "selected_path": path, "message": "已选择"})
    except Exception as e:
        return jsonify({"ok": False, "message": f"打开对话框失败: {e}"}), 500


# ============================================================
# Projects (目标项目列表)
# ============================================================

@config_bp.route('/api/projects', methods=['GET'])
def get_projects():
    settings = _load_settings()
    projects = []
    for project in settings.get("projects", []):
        projects.append(enrich_project(project))
    return jsonify({
        "projects": projects,
        "current_project": settings.get("current_project", ""),
    })


@config_bp.route('/api/projects', methods=['POST'])
def add_project():
    data = request.json or {}
    path = normalize_project_path(data.get("path", ""))
    if not path:
        return jsonify({"ok": False, "message": "缺少 path"}), 400
    if not os.path.isdir(path):
        return jsonify({"ok": False, "message": f"路径不存在或不是目录: {path}"}), 400
    settings = _load_settings()
    projects = settings.get("projects", [])
    if any(project_path_key(p.get("path", "")) == project_path_key(path) for p in projects):
        return jsonify({"ok": False, "message": "项目已存在"})
    name = os.path.basename(path)
    projects.append({"path": path, "name": name, "last_used": ""})
    settings["projects"] = projects
    _save_settings(settings)
    return jsonify({"ok": True, "projects": projects, "android": inspect_android_project(path)})


@config_bp.route('/api/projects/<int:idx>', methods=['DELETE'])
def delete_project(idx):
    settings = _load_settings()
    projects = settings.get("projects", [])
    if idx < 0 or idx >= len(projects):
        return jsonify({"ok": False, "message": "索引越界"}), 400
    removed = projects.pop(idx)
    settings["projects"] = projects
    # 如果删除的是当前项目，清空 current_project
    removed_current = project_path_key(settings.get("current_project", "")) == project_path_key(removed.get("path", ""))
    if removed_current:
        # Keep a usable current project when removing the active entry.
        settings["current_project"] = projects[0].get("path", "") if projects else ""
        settings["project_dir"] = settings["current_project"]
    _save_settings(settings)
    if removed_current and settings["current_project"]:
        try:
            import project_scanner
            project_scanner.scan_and_save()
        except Exception as e:
            print(f"[delete_project] scan failed: {e}", flush=True)
    return jsonify({
        "ok": True,
        "projects": projects,
        "current_project": settings.get("current_project", ""),
    })


@config_bp.route('/api/projects/select', methods=['POST'])
def select_project():
    data = request.json or {}
    path = normalize_project_path(data.get("path", ""))
    if not path:
        return jsonify({"ok": False, "message": "缺少 path"}), 400
    if not os.path.isdir(path):
        return jsonify({"ok": False, "message": "路径不存在"}), 400
    settings = _load_settings()
    projects = settings.get("projects", [])
    if not any(project_path_key(p.get("path", "")) == project_path_key(path) for p in projects):
        name = os.path.basename(path)
        projects.append({"path": path, "name": name, "last_used": ""})
        settings["projects"] = projects
    settings["current_project"] = path
    settings["project_dir"] = path
    _save_settings(settings)

    # 触发项目地图扫描
    try:
        import project_scanner
        project_scanner.scan_and_save()
    except Exception as e:
        print(f"[select_project] scan failed: {e}", flush=True)

    # 广播 SSE 通知
    try:
        from routes.project_routes import _broadcast_sse
        _broadcast_sse({
            "type": "project_changed",
            "path": path,
            "name": os.path.basename(path),
        })
    except Exception:
        pass

    return jsonify({
        "ok": True,
        "current_project": path,
        "name": os.path.basename(path),
        **inspect_project_capabilities(path),
    })


@config_bp.route('/api/projects/android/scan', methods=['POST'])
def scan_android_project():
    data = request.json or {}
    path = normalize_project_path(data.get("path", ""))
    if not path:
        path = _load_settings().get("current_project", "")
    if not path or not os.path.isdir(path):
        return jsonify({"ok": False, "message": "目标项目路径不存在"}), 400
    return jsonify({"ok": True, "path": path, "android": inspect_android_project(path)})


@config_bp.route('/api/browse-folder', methods=['POST'])
def browse_folder():
    if os.name != 'nt':
        return jsonify({"ok": False, "message": "仅 Windows 支持"}), 400
    data = request.json or {}
    start_dir = data.get("start_dir") or os.path.expanduser("~")
    try:
        import tkinter as tk
        from tkinter import filedialog
    except ImportError:
        # Embeddable Python intentionally omits tkinter. Use the native Windows
        # dialog instead of forcing users to type a path manually.
        import subprocess
        ps = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$d=New-Object System.Windows.Forms.FolderBrowserDialog; "
            "$d.Description='选择项目文件夹'; "
            f"$d.SelectedPath={start_dir!r}; "
            "if($d.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK){$d.SelectedPath}"
        )
        try:
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-STA", "-WindowStyle", "Hidden", "-Command", ps],
                capture_output=True, text=True, timeout=120,
                startupinfo=startupinfo, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            path = (result.stdout or "").strip()
            if path and not os.path.isdir(path):
                path = ""
            return jsonify({"ok": bool(path), "path": path, "message": "未选择项目文件夹" if not path else ""})
        except Exception as exc:
            return jsonify({"ok": False, "message": f"无法打开 Windows 文件夹选择器: {exc}"}), 500

    try:
        root = tk.Tk()
        root.withdraw()
        root.attributes('-topmost', True)
        path = filedialog.askdirectory(
            title="选择项目文件夹",
            initialdir=start_dir,
        )
        try:
            root.destroy()
        except Exception:
            pass
        if not path:
            return jsonify({"ok": False, "cancelled": True, "message": "用户取消"})
        return jsonify({"ok": True, "path": path})
    except Exception as e:
        return jsonify({"ok": False, "message": f"打开对话框失败: {e}"}), 500


@config_bp.route("/api/media/preview", methods=["GET"])
def api_media_preview():
    """提供本地媒体图片安全预览服务（限制受支持媒体与已授权目录）"""
    path_str = request.args.get("path")
    if not path_str:
        return jsonify({"ok": False, "error": "缺少 path 参数"}), 400
    try:
        from pathlib import Path
        p = Path(path_str).resolve()
        if not p.is_file():
            return jsonify({"ok": False, "error": "文件不存在"}), 404

        allowed_suffixes = {
            ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico",
            ".mp3", ".wav", ".m4a", ".ogg", ".mp4", ".webm", ".mov",
        }
        if p.suffix.lower() not in allowed_suffixes:
            return jsonify({"ok": False, "error": "非受支持的媒体预览类型"}), 403

        import paths
        from pairing_auth import is_local_admin_request
        legacy_upload_roots = [Path(paths.BRIDGE_DIR / "static" / "uploads").resolve(),
                               Path(paths.DATA_DIR / "static" / "uploads").resolve()]
        if not is_local_admin_request() and any(p.is_relative_to(root) for root in legacy_upload_roots):
            return jsonify({"ok": False, "error": "旧版上传文件仅限本机访问"}), 403
        from config import load_settings
        settings = load_settings()
        allowed_roots = [
            Path(paths.UPLOAD_FOLDER).resolve(),
            Path(paths.ASSETS_DIR).resolve(),
            Path(paths.BRIDGE_DIR / "static" / "img").resolve(),
        ]
        for prj in settings.get("projects", []):
            if isinstance(prj, dict) and prj.get("path"):
                try:
                    allowed_roots.append(Path(prj["path"]).resolve())
                except Exception:
                    pass
        cur = settings.get("current_project")
        if cur:
            try:
                allowed_roots.append(Path(cur).resolve())
            except Exception:
                pass

        if not any(p.is_relative_to(root) for root in allowed_roots):
            return jsonify({"ok": False, "error": "禁止访问项目与素材目录之外的文件"}), 403

        upload_folder = Path(paths.UPLOAD_FOLDER).resolve()
        if p.is_relative_to(upload_folder):
            if p.parent != upload_folder:
                return jsonify({"ok": False, "error": "不支持嵌套上传文件预览"}), 403
            import upload_store
            from pairing_auth import authenticated_device_id, is_local_admin_request
            metadata_dir = Path(paths.STATE_DIR) / "upload_metadata"
            auth_file = upload_store.authorized_upload(
                directory=upload_folder,
                metadata_dir=metadata_dir,
                filename=p.name,
                owner=authenticated_device_id(),
                local_admin=is_local_admin_request(),
            )
            if not auth_file:
                return jsonify({"ok": False, "error": "无权访问此上传文件"}), 403
            p = auth_file.resolve()

        import mimetypes
        mime, _ = mimetypes.guess_type(str(p))
        response = send_file(str(p), mimetype=mime or "application/octet-stream")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "sandbox; default-src 'none'; img-src 'self' data:; media-src 'self'"
        response.headers["Cache-Control"] = "private, no-store"
        return response
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
