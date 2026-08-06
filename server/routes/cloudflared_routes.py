"""
Cloudflare Tunnel (cloudflared) 控制路由。

设计要点：
- 仅在用户主动调 start/stop/status 时操作 SCM 服务
- 不修改 SCM 服务的 StartType（保持 Automatic，与 DevSpace 行为一致）
- status 同时返回 SCM 状态、进程扫描、tunnel 公网健康检查结果
"""

import os
import subprocess
import tempfile
import time
import socket
import threading
from urllib import request as _urlrequest
from urllib.error import URLError

import psutil
from flask import Blueprint, jsonify

from manager_utils import logger

cloudflared_bp = Blueprint("cloudflared", __name__)

# cloudflared 安装路径（MSI 默认），可在环境变量中覆盖
CLOUDFLARED_EXE = os.environ.get(
    "AIDELINK_CLOUDFLARED_EXE",
    r"C:\Program Files (x86)\cloudflared\cloudflared.exe",
)

# DevSpace 公网地址（仅用于 status 健康检查）
DEVSPACE_PUBLIC_URL = os.environ.get(
    "AIDELINK_DEVSPACE_PUBLIC_URL", "https://devspace.cciv.eu.cc"
)

# 健康检查命中码：200/400/401/405 都算到达 DevSpace
_OK_STATUS = {200, 400, 401, 405}

_state_lock = threading.Lock()
_last_health = {
    "checked_at": None,
    "url": None,
    "status_code": None,
    "ok": None,
    "error": None,
}


def _sc_state():
    """Return (presence, state). presence in {missing, present, unknown}."""
    try:
        out = subprocess.check_output(
            ["sc.exe", "query", "cloudflared"],
            stderr=subprocess.STDOUT,
            text=True,
            timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except subprocess.CalledProcessError:
        return "missing", None
    except Exception:
        return "unknown", None

    state = None
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("STATE"):
            parts = line.split(":", 1)[1].strip()
            tokens = parts.split()
            state = tokens[1] if len(tokens) >= 2 else tokens[0]
            break
    return ("present", state) if state else ("present", "unknown")


def _elevated_sc(action):
    """调用 sc.exe <action> cloudflared，通过 Start-Process -Verb RunAs 提权。

    Flask 通常以普通用户运行，sc.exe start/stop 要求管理员权限，
    所以通过 PowerShell 调度一个 RunAs 子进程。UAC 弹窗由 OS 决定。
    用临时 .ps1 文件 + -File 调用避免 -Command 多语句解析陷阱。
    """
    ps_script = (
        "param([string]$Action)\n"
        "$out = & sc.exe $Action cloudflared 2>&1 | Out-String\n"
        "Write-Host $out\n"
        "exit $LASTEXITCODE\n"
    )
    script_path = None
    try:
        fd, script_path = tempfile.mkstemp(suffix=".ps1", prefix="cf_sc_")
        os.close(fd)
        with open(script_path, "w", encoding="utf-8") as f:
            f.write(ps_script)
        # 内部脚本：用 Start-Process -Verb RunAs 调度 sc.exe 操作 cloudflared。
        # Start-Process 会触发 UAC；用户在弹窗里确认后子进程以管理员令牌运行。
        # 子进程退出后 Start-Process -Wait 返回其 ExitCode。
        # 用一个临时 .bat 包装 Start-Process -Verb RunAs 调起 sc.exe，
        # 避免 PowerShell -Command 多语句的引号转义陷阱。
        bat_lines = [
            "@echo off",
            "setlocal",
            "set ACTION=" + action,
            'powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "Start-Process -FilePath sc.exe -ArgumentList @(\'%ACTION%\',\'cloudflared\') -Verb RunAs -Wait -PassThru -WindowStyle Hidden | ForEach-Object { exit $_.ExitCode }"',
            "exit /b %ERRORLEVEL%",
        ]
        runner_script = "\r\n".join(bat_lines)
        runner_path = None
        try:
            fd, runner_path = tempfile.mkstemp(suffix=".bat", prefix="cf_runner_")
            os.close(fd)
            with open(runner_path, "w", encoding="utf-8") as f:
                f.write(runner_script)
            proc = subprocess.run(
                ["cmd.exe", "/c", runner_path],
                capture_output=True,
                text=True,
                timeout=60,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        finally:
            if runner_path and os.path.exists(runner_path):
                try:
                    os.unlink(runner_path)
                except Exception:
                    pass
        out = (proc.stdout or "").strip() or (proc.stderr or "").strip() or "(no output)"
        return proc.returncode == 0, out
    except subprocess.TimeoutExpired:
        return False, "sc action timed out (likely UAC prompt dismissed or runas hung)"
    except Exception as e:
        return False, str(e)
    finally:
        if script_path and os.path.exists(script_path):
            try:
                os.unlink(script_path)
            except Exception:
                pass


def _find_cloudflared_proc():
    for proc in psutil.process_iter(attrs=["name"]):
        try:
            if (proc.info.get("name") or "").lower() == "cloudflared.exe":
                return proc
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return None


@cloudflared_bp.route("/api/cloudflared/start", methods=["POST"])
def cloudflared_start():
    presence, state = _sc_state()
    if presence == "missing":
        return jsonify({
            "success": False,
            "message": "cloudflared service 未注册；请先 cloudflared service install <token>",
            "state": "missing",
        }), 409
    if state == "RUNNING":
        return jsonify({"success": True, "message": "Cloudflare Tunnel 已在运行", "state": state})

    ok, msg = _elevated_sc("start")
    if not ok:
        return jsonify({"success": False, "message": msg, "state": state or presence}), 500

    deadline = time.time() + 10
    final_state = state
    while time.time() < deadline:
        _, cur = _sc_state()
        final_state = cur
        if cur == "RUNNING":
            break
        time.sleep(0.5)

    return jsonify({
        "success": final_state == "RUNNING",
        "message": f"Cloudflare Tunnel 状态: {final_state}",
        "state": final_state,
    })


@cloudflared_bp.route("/api/cloudflared/stop", methods=["POST"])
def cloudflared_stop():
    presence, state = _sc_state()
    if presence == "missing":
        return jsonify({"success": False, "message": "cloudflared service 未注册", "state": "missing"}), 409
    if state == "STOPPED":
        return jsonify({"success": True, "message": "Cloudflare Tunnel 已停止", "state": state})

    ok, msg = _elevated_sc("stop")
    if not ok:
        return jsonify({"success": False, "message": msg, "state": state}), 500

    deadline = time.time() + 10
    final_state = state
    while time.time() < deadline:
        _, cur = _sc_state()
        final_state = cur
        if cur == "STOPPED":
            break
        time.sleep(0.5)

    return jsonify({
        "success": final_state == "STOPPED",
        "message": f"Cloudflare Tunnel 状态: {final_state}",
        "state": final_state,
    })


def _check_public_health(timeout=5):
    url = DEVSPACE_PUBLIC_URL.rstrip("/") + "/mcp"
    result = {
        "checked_at": time.time(),
        "url": url,
        "status_code": None,
        "ok": False,
        "error": None,
    }
    try:
        # POST /mcp 是 DevSpace MCP 的标准探测入口，会得到 401 (invalid_token)
        # 或 400 (bad request)，都被视为到达。GET /mcp 则可能被 Cloudflare
        # Bot Management 拦成 403，与 DevSpace 真实状态无关。
        # Cloudflare Bot Management 把 Python-urllib 视为可疑 UA，会直接 1010。
        # 使用一个常见 UA 让请求过 WAF，到达 DevSpace 后再判断状态码。
        req = _urlrequest.Request(url, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("User-Agent", "curl/8.4.0")
        req.data = b"{}"
        # Windows 本机经过透明代理时，Python urllib 偶发
        # SSL: UNEXPECTED_EOF_WHILE_READING；curl 使用系统 TLS 栈更稳定。
        # 先用 curl 探测，失败后再回退 urllib，避免一次 TLS 抖动误报 Tunnel 故障。
        if os.name == "nt":
            # 响应体输出到 stdout（-o -），状态码单独放最后一行，不落盘：
            # 避免 MSYS/git-bash 的 curl 把 -o NUL 当真文件名写入工作区。
            cmd = [
                "curl.exe", "-sS", "--http1.1", "--max-time", str(timeout),
                "-o", "-", "-w", "\n%{http_code}",
                "-X", "POST", "-H", "Content-Type: application/json",
                "-H", "User-Agent: curl/8.4.0", "--data", "{}", url,
            ]
            cp = subprocess.run(
                cmd, capture_output=True, text=True, timeout=timeout + 2,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            stdout_lines = (cp.stdout or "").splitlines()
            code_text = stdout_lines[-1].strip() if stdout_lines else ""
            if code_text.isdigit():
                result["status_code"] = int(code_text)
                result["ok"] = result["status_code"] in _OK_STATUS
            else:
                with _urlrequest.urlopen(req, timeout=timeout) as resp:
                    result["status_code"] = resp.getcode()
                    result["ok"] = resp.getcode() in _OK_STATUS
        else:
            with _urlrequest.urlopen(req, timeout=timeout) as resp:
                result["status_code"] = resp.getcode()
                result["ok"] = resp.getcode() in _OK_STATUS
    except _urlrequest.HTTPError as e:
        result["status_code"] = e.code
        result["ok"] = e.code in _OK_STATUS
    except (URLError, socket.timeout, ConnectionError, OSError) as e:
        result["error"] = str(e)
    with _state_lock:
        _last_health.update(result)
    return result


@cloudflared_bp.route("/api/cloudflared/status", methods=["GET"])
def cloudflared_status():
    presence, state = _sc_state()
    proc = _find_cloudflared_proc()
    proc_info = None
    if proc is not None:
        try:
            proc_info = {"pid": proc.pid, "create_time": proc.create_time()}
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            proc_info = None

    health = _check_public_health(timeout=5)

    return jsonify({
        "service": {"presence": presence, "state": state},
        "process": proc_info,
        "binary": CLOUDFLARED_EXE,
        "public_health": health,
    })
