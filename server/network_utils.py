import os
import shutil
import subprocess
import sys

_ADB_DEFAULT_PATH = os.environ.get("AIDELINK_ADB_PATH", "")

ADB_PATH = _ADB_DEFAULT_PATH if _ADB_DEFAULT_PATH and os.path.exists(_ADB_DEFAULT_PATH) else "adb"

_POPEN_FLAGS = {"creationflags": 0x08000000} if sys.platform == "win32" else {}

# 仅做路径判定，不启动 adb、不执行 adb 子命令。
_ADB_EXECUTABLE_SUFFIXES = (".exe", ".bat", ".cmd", ".com")


def _is_executable_file(path):
    """判断一个路径是否是可执行的 adb 程序（只读文件属性，不执行）。"""
    if not path:
        return False
    try:
        if not os.path.isfile(path):
            return False
    except OSError:
        return False
    if os.name == "nt":
        return os.path.splitext(path)[1].lower() in _ADB_EXECUTABLE_SUFFIXES
    return os.access(path, os.X_OK)


def resolve_adb_path():
    """定位 adb 可执行文件，返回 (路径, 来源)。

    来源取值：custom（AIDELINK_ADB_PATH 指定且存在）、path（PATH 中找到）、
    missing（未找到）。不联网、不下载、不执行任何 adb 命令。
    """
    custom = (os.environ.get("AIDELINK_ADB_PATH") or "").strip()
    if custom and _is_executable_file(custom):
        return custom, "custom"
    found = shutil.which("adb")
    if found and _is_executable_file(found):
        return found, "path"
    return "", "missing"


def adb_available():
    """本机是否存在可用的 adb。纯路径判定，不启动 adb 服务。"""
    return bool(resolve_adb_path()[0])


def get_adb_status():
    """给界面用的 ADB 依赖说明。

    只返回布尔状态、来源标记和一段简短说明，不包含本机路径、内网地址或密钥。
    """
    path, source = resolve_adb_path()
    if path:
        return {
            "available": True,
            "source": source,
            "detail": "已检测到 ADB 工具；无线调试、启动 App 与 APK 安装仍需设备连接及授权。手机网页与普通 App 的局域网连接不依赖 ADB。",
        }
    return {
        "available": False,
        "source": source,
        "detail": "未检测到 ADB 工具：无线调试、启动 App 与 APK 安装不可用；手机网页与普通 App 的局域网连接仍可正常使用。",
    }


def get_local_ip():
    try:
        s = __import__("socket").socket(__import__("socket").AF_INET, __import__("socket").SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def get_all_local_ips():
    import psutil
    import socket
    ips = []
    try:
        for interface, addrs in psutil.net_if_addrs().items():
            for addr in addrs:
                if addr.family == socket.AF_INET:
                    ip = addr.address
                    if not ip.startswith("127.") and ip not in ips:
                        ips.append(ip)
    except Exception:
        pass
    if not ips:
        try:
            hostname = socket.gethostname()
            for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
                ip = info[4][0]
                if not ip.startswith("127.") and ip not in ips:
                    ips.append(ip)
        except Exception:
            pass
    if not ips:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ips.append(s.getsockname()[0])
            s.close()
        except Exception:
            ips.append("127.0.0.1")
    return ips


def is_physical_lan(ip):
    if ip.startswith("127."):
        return False
    if ip.startswith("172."):
        try:
            parts = ip.split(".")
            if len(parts) >= 2:
                second = int(parts[1])
                if 16 <= second <= 31:
                    return False
        except Exception:
            pass
    if ip.startswith("169.254."):
        return False
    if ip.startswith("10."):
        return False
    return True


def get_adb_devices():
    devices = []
    try:
        result = subprocess.run(
            [ADB_PATH, "devices"], stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, timeout=3, **_POPEN_FLAGS
        )
        if result.returncode == 0:
            for line in result.stdout.splitlines():
                line = line.strip()
                if not line or line.startswith("List of devices"):
                    continue
                parts = line.split()
                if len(parts) >= 2 and parts[1] == "device":
                    devices.append(parts[0])
    except Exception:
        pass
    return devices
