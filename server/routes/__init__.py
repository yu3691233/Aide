"""
注册所有 Blueprint 到 Flask app。
"""

import sys
from pathlib import Path
from urllib.parse import urlparse
from flask import request

_server_dir = str(Path(__file__).parent.parent)
if _server_dir not in sys.path:
    sys.path.insert(0, _server_dir)


def register_all_routes(app):
    # 收敛跨域来源：仅允许受信任的扩展与严格同源来源
    @app.after_request
    def _extension_cors(response):
        origin = request.headers.get("Origin")
        if not origin:
            return response

        from pairing_auth import _is_same_origin, _is_trusted_extension
        allowed = False
        if _is_trusted_extension(origin) or _is_same_origin(origin, request.host):
            allowed = True

        if allowed:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Access-Control-Allow-Credentials"] = "true"
            response.headers["Access-Control-Allow-Headers"] = (
                "Content-Type, Authorization, X-Device-Serial, X-Device-IP, X-Device-Name, "
                "X-Pairing-Secret, X-Request-ID"
            )
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"

        return response

    # 实时终止已撤销授权的远端 SSE 长连接（无论客户端是否带有 Origin 头，如原生 Android）
    @app.after_request
    def _guard_revocation_sse(response):
        if response.mimetype == "text/event-stream":
            from pairing_auth import is_local_admin_request, authenticated_device_id, is_principal_active
            if not is_local_admin_request():
                principal = authenticated_device_id()
                if principal:
                    orig_gen = response.response
                    def _guarded_stream():
                        try:
                            for chunk in orig_gen:
                                if not is_principal_active(principal):
                                    break
                                yield chunk
                        finally:
                            if hasattr(orig_gen, "close"):
                                try:
                                    orig_gen.close()
                                except Exception:
                                    pass
                    response.response = _guarded_stream()

        return response

    from .log_routes import log_bp
    from .config_routes import config_bp
    from .model_routes import model_bp
    from .service_routes import service_bp
    from .project_routes import project_bp
    from .task_routes import task_bp
    from .ide_routes import ide_bp
    from .phone_routes import phone_bp
    from .mobile_routes import mobile_bp
    from .screenshot_routes import screenshot_bp
    from .device_routes import device_bp
    from .misc_routes import misc_bp
    from .mimo_routes import mimo_bp
    from window_layout import layout_bp
    from .ui_locator_routes import ui_locator_bp
    from .evolution_routes import evolution_bp
    from .oc_web_routes import oc_web_bp
    from .prompt_routes import prompt_bp
    from .floating_window_routes import floating_window_bp
    from .web_injection_command_routes import web_injection_command_bp
    from . import task_routes_flow  # noqa: F401
    from . import task_routes_management  # noqa: F401
    from . import task_routes_workflow  # noqa: F401

    # Media harvest HTTP bridge: thin async wrapper around media_watcher.watch_and_harvest_download.
    from .media_harvest_routes import media_harvest_bp
    app.register_blueprint(media_harvest_bp)
    from .web_platform_rule_routes import web_platform_rule_bp
    app.register_blueprint(web_platform_rule_bp)
    from .image_generation_routes import image_generation_bp
    app.register_blueprint(image_generation_bp)

    app.register_blueprint(log_bp)
    app.register_blueprint(config_bp)
    app.register_blueprint(model_bp)
    app.register_blueprint(service_bp)
    app.register_blueprint(project_bp)
    app.register_blueprint(task_bp)
    app.register_blueprint(ide_bp)
    app.register_blueprint(phone_bp)
    app.register_blueprint(mobile_bp)
    app.register_blueprint(screenshot_bp)
    app.register_blueprint(device_bp)
    app.register_blueprint(misc_bp)
    app.register_blueprint(mimo_bp)
    app.register_blueprint(layout_bp)
    app.register_blueprint(ui_locator_bp)
    app.register_blueprint(evolution_bp)
    app.register_blueprint(oc_web_bp)
    app.register_blueprint(prompt_bp)
    app.register_blueprint(floating_window_bp)
    app.register_blueprint(web_injection_command_bp)

    # Cloudflare Tunnel 控制路由
    from .cloudflared_routes import cloudflared_bp
    app.register_blueprint(cloudflared_bp)

    # <AIDE> 浏览器指令协议
    from .browser_command_routes import browser_command_bp
    app.register_blueprint(browser_command_bp)

    # Optional plugins are fail-closed and disabled unless explicitly enabled.
    from plugin_loader import load_enabled_plugins
    app.extensions["aidelink_plugins"] = load_enabled_plugins(app=app)
