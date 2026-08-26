"""
注册所有 Blueprint 到 Flask app。
"""

import sys
from pathlib import Path
_server_dir = str(Path(__file__).parent.parent)
if _server_dir not in sys.path:
    sys.path.insert(0, _server_dir)


def register_all_routes(app):
    # Chrome 扩展 sidepanel/content script 访问本地 AideLink API。
    # 仅开放本地服务的跨域读取，不涉及外网服务。
    @app.after_request
    def _extension_cors(response):
        response.headers.setdefault("Access-Control-Allow-Origin", "*")
        response.headers.setdefault("Access-Control-Allow-Headers", "Content-Type")
        response.headers.setdefault("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        return response

    from .log_routes import log_bp
    from .config_routes import config_bp
    from .model_routes import model_bp
    from .service_routes import service_bp
    from .project_routes import project_bp
    from .task_routes import task_bp
    from .ide_routes import ide_bp
    from .phone_routes import phone_bp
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
