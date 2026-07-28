import os
import socket
import subprocess
import signal
import psutil
from flask import Blueprint, jsonify

from paths import BRIDGE_DIR

# 合并用户 PATH 和系统 PATH，确保子进程能找到 npm 全局命令
_USER_PATH = None
def _get_user_path():
    global _USER_PATH
    if _USER_PATH is None:
        user_path = os.environ.get("PATH", "")
        try:
            user_path = subprocess.check_output(
                ["cmd", "/c", "echo", "%PATH%"],
                shell=False, timeout=5, text=True
            ).strip()
        except Exception:
            pass
        _USER_PATH = user_path
    return _USER_PATH

devspace_bp = Blueprint('devspace_mcp', __name__)

_devspace_proc = None  # subprocess.Popen or psutil.Process
_frpc_sg_proc = None
SG_FRPS_HOST = os.environ.get("AIDELINK_FRPS_HOST", "")
SG_FRPS_PORT = 7000
DEVSPACE_PORT = 7676


def _is_devspace_proc(proc):
    """Check if a process object is still the tracked devspace."""
    if proc is None:
        return False
    try:
        if isinstance(proc, subprocess.Popen):
            return proc.poll() is None
        return proc.is_running() and proc.status() != "zombie"
    except Exception:
        return False


def _find_running_devspace_proc():
    """Find a running devspace process: either tracked externally."""
    global _devspace_proc

    if _is_devspace_proc(_devspace_proc):
        return _devspace_proc

    # Scan for external DevSpace: listener must belong to the official npm package command.
    for pid in _netstat_pids_for_port(DEVSPACE_PORT):
        try:
            proc = psutil.Process(int(pid))
            cmdline = " ".join(proc.cmdline()).lower()
            name = proc.name().lower()
            if "devspace" in cmdline and ("@waishnav/devspace" in cmdline or "devspace" in name):
                _devspace_proc = proc
                return proc
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    return None


def _find_running_frpc_sg_proc():
    """Adopt the DevSpace FRPC after Flask reloads so status/start/stop stay accurate."""
    global _frpc_sg_proc

    if _is_devspace_proc(_frpc_sg_proc):
        return _frpc_sg_proc

    config_path = os.path.normcase(
        os.path.abspath(os.path.join(str(BRIDGE_DIR), "frpc_sg.toml"))
    )
    for proc in psutil.process_iter(attrs=["pid", "name", "cmdline"]):
        try:
            name = (proc.info.get("name") or "").lower()
            cmdline = os.path.normcase(" ".join(proc.info.get("cmdline") or []))
            if name in {"frpc.exe", "frpc"} and config_path in cmdline:
                _frpc_sg_proc = proc
                return proc
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            continue
    return None


def _find_devspace_cmd():
    possible = ["devspace", "npx"]
    for cmd in possible:
        try:
            r = subprocess.run(["where", cmd] if os.name == 'nt' else ["which", cmd],
                              capture_output=True, text=True, shell=False, timeout=5)
            if r.returncode == 0 and r.stdout.strip():
                paths = [p.strip() for p in r.stdout.strip().split("\n")]
                # Windows: prefer .cmd over extensionless shell script
                if os.name == 'nt':
                    cmd_path = next((p for p in paths if p.lower().endswith(".cmd")), paths[0])
                else:
                    cmd_path = paths[0]
                if cmd == "npx":
                    return [cmd_path, "@waishnav/devspace", "serve"]
                return [cmd_path, "serve"]
        except Exception:
            pass
    return None


def _is_port_listening(port):
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(1)
        s.connect(("127.0.0.1", port))
        s.close()
        return True
    except (ConnectionRefusedError, OSError):
        return False


def _netstat_lines():
    """Return TCP netstat output without invoking a shell pipeline."""
    try:
        result = subprocess.run(
            ["netstat", "-ano"],
            capture_output=True,
            text=True,
            timeout=5,
            encoding="utf-8",
            errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        return result.stdout.splitlines()
    except Exception:
        return []


def _netstat_pids_for_port(port):
    endpoint = f":{port}"
    pids = []
    for line in _netstat_lines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(endpoint) and parts[-2].upper() == "LISTENING":
            pid = parts[-1]
            if pid.isdigit() and pid not in pids:
                pids.append(pid)
    return pids


def _find_orphan_devspace():
    if _is_port_listening(DEVSPACE_PORT):
        return bool(_netstat_pids_for_port(DEVSPACE_PORT))
    return False


def _find_orphan_frpc_sg():
    if not SG_FRPS_HOST:
        return False
    try:
        target = f"{SG_FRPS_HOST}:{SG_FRPS_PORT}"
        if any(target in line for line in _netstat_lines()):
            return True
    except Exception:
        pass
    return False


@devspace_bp.route("/api/devspace/start", methods=["POST"])
def devspace_start():
    global _devspace_proc, _frpc_sg_proc

    msgs = []

    # Adopt external devspace if found (e.g. started manually or by another IDE)
    existing = _find_running_devspace_proc()
    if existing:
        _devspace_proc = existing

    # Only treat port as conflict if NOT a devspace process
    if not _is_devspace_proc(_devspace_proc) and _is_port_listening(DEVSPACE_PORT):
        return jsonify({
            "success": False,
            "message": f"端口 {DEVSPACE_PORT} 已被其他进程占用，请关闭占用它的项目或修改 DevSpace 配置",
        }), 409

    # 1. 启动 DevSpace
    if _is_devspace_proc(_devspace_proc):
        msgs.append("DevSpace MCP 已在运行中")
    else:
        cmd = _find_devspace_cmd()
        if not cmd:
            return jsonify({"success": False, "message": "未找到 devspace 命令，请安装: npm install -g @waishnav/devspace"}), 400
        try:
            _devspace_proc = subprocess.Popen(
                cmd,
                cwd=BRIDGE_DIR,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
                env={**os.environ, "PATH": _get_user_path()},
            )
            msgs.append(f"DevSpace MCP 已启动 (PID: {_devspace_proc.pid})")
        except Exception as e:
            return jsonify({"success": False, "message": f"DevSpace 启动失败: {e}"}), 500

    # 2. 启动或接管新加坡 frpc
    frpc_cfg = os.path.join(BRIDGE_DIR, "frpc_sg.toml")
    frpc_bin = os.path.join(BRIDGE_DIR, "frpc.exe")
    if os.path.exists(frpc_bin) and os.path.exists(frpc_cfg):
        existing_frpc = _find_running_frpc_sg_proc()
        if existing_frpc is None:
            _frpc_sg_proc = subprocess.Popen(
                [frpc_bin, "-c", frpc_cfg],
                cwd=BRIDGE_DIR,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
                env={**os.environ, "PATH": _get_user_path()},
            )
            msgs.append(f"新加坡 FRPC 已启动 (PID: {_frpc_sg_proc.pid})")
        else:
            msgs.append("新加坡 FRPC 已在运行中")

    return jsonify({"success": True, "message": " | ".join(msgs)})


@devspace_bp.route("/api/devspace/stop", methods=["POST"])
def devspace_stop():
    global _devspace_proc, _frpc_sg_proc

    devspace_proc = _find_running_devspace_proc()
    if devspace_proc is not None:
        try:
            subprocess.call(["taskkill", "/F", "/T", "/PID", str(devspace_proc.pid)],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass
    _devspace_proc = None

    frpc_proc = _find_running_frpc_sg_proc()
    if frpc_proc is not None:
        try:
            frpc_proc.terminate()
        except Exception:
            pass
    _frpc_sg_proc = None

    return jsonify({"success": True, "message": "DevSpace MCP 和新加坡 FRPC 已停止"})


@devspace_bp.route("/api/devspace/status", methods=["GET"])
def devspace_status():
    global _devspace_proc, _frpc_sg_proc

    devspace_proc = _find_running_devspace_proc()
    devspace_running = devspace_proc is not None

    frpc_proc = _find_running_frpc_sg_proc()
    frpc_running = frpc_proc is not None

    devspace_pid = None
    if devspace_running:
        try:
            devspace_pid = devspace_proc.pid
        except Exception:
            pass

    return jsonify({
        "devspace": {"running": devspace_running, "pid": devspace_pid},
        "frpc_sg": {"running": frpc_running, "pid": frpc_proc.pid if frpc_running else None},
    })
