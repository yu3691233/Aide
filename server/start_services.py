import os
import sys
import subprocess
import socket

# Python Embeddable Runtime uses a restrictive ``._pth`` file and may not
# add the script directory automatically when launched by wscript.exe.
# Ensure packaged startup resolves the server's local modules.
CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
if CURRENT_DIR not in sys.path:
    sys.path.insert(0, CURRENT_DIR)

from manager_utils import kill_existing_processes, load_config
from defaults import DEFAULT_FLASK_SERVICE_HOST, DEFAULT_FLASK_SERVICE_PORT


def check_bridge_port():
    config = load_config()
    bind_environment = dict(os.environ)
    env_file = bind_environment.get('AIDELINK_ENV_PATH') or os.path.join(CURRENT_DIR, '..', '.env')
    if os.path.isfile(env_file):
        with open(env_file, encoding='utf-8') as source:
            for line in source:
                key, separator, value = line.strip().partition('=')
                key = key.strip()
                if separator and key in {'AIDELINK_FLASK_SERVICE_HOST', 'AIDELINK_FLASK_SERVICE_PORT'} and not bind_environment.get(key):
                    bind_environment[key] = value.strip().strip('\"\'')
    host = bind_environment.get('AIDELINK_FLASK_SERVICE_HOST', config.get('flask_host', DEFAULT_FLASK_SERVICE_HOST))
    port = int(bind_environment.get('AIDELINK_FLASK_SERVICE_PORT', config.get('flask_port', DEFAULT_FLASK_SERVICE_PORT)))
    family = socket.AF_INET6 if ':' in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        if os.name == 'nt':
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        probe.bind((host, port))


def show_startup_error(error):
    message = ('AideLink 无法使用配置的服务地址或端口。请先检查是否有另一个安装、源码服务或其他程序占用端口，'
               '或在本安装配置中选择不同端口。现有服务不会被强制关闭。\n\n' + str(error))
    from paths import DATA_DIR
    (DATA_DIR / 'startup_error.txt').write_text(message, encoding='utf-8')
    if os.name == 'nt':
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, 'AideLink 启动未完成', 0x10)
    else:
        print(message, file=sys.stderr)


def start_services():
    kill_existing_processes()
    try:
        check_bridge_port()
    except (OSError, ValueError, TypeError) as error:
        show_startup_error(error)
        return 1

    curr_dir = os.path.dirname(os.path.abspath(__file__))
    python_exe = sys.executable

    flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW

    # 启动 watchdog（管理桥接服务生命周期）
    watchdog_path = os.path.join(curr_dir, "bridge_watchdog.py")
    subprocess.Popen(
        [python_exe, "-u", watchdog_path],
        cwd=curr_dir,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
    )
    print("Started bridge_watchdog.py daemon in background")

    # 启动系统托盘应用
    tray_path = os.path.join(curr_dir, "manager_tray.py")
    subprocess.Popen(
        [python_exe, "-u", tray_path],
        cwd=curr_dir,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
    )
    print("Started manager_tray.py daemon in background")
    return 0


if __name__ == "__main__":
    raise SystemExit(start_services())
