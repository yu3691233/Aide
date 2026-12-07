"""Identify AideLink processes by installation paths, never global window titles."""
from __future__ import annotations

import ntpath
import os
from pathlib import Path
import re
import shlex

OWNED_SCRIPTS = frozenset({
    "bridge_watchdog.py", "phone_chat_bridge.py", "manager.py",
    "manager_tray.py", "tray_app.py", "start_manager.py", "start_services.py",
    "floating_window_app.py", "mcp_server.py", "merge_daemon.py",
})


def _normalized(value) -> str:
    value = str(value or "").strip().strip('"')
    if re.match(r"^[a-zA-Z]:[\\/]|^\\\\", value):
        return ntpath.normcase(ntpath.normpath(value)).rstrip("\\/")
    return os.path.normcase(os.path.realpath(value)).rstrip("\\/") if value else ""


def _inside(candidate, directory) -> bool:
    value = str(candidate or "").strip().strip('"')
    if not (os.path.isabs(value) or re.match(r"^[a-zA-Z]:[\\/]|^\\\\", value)):
        return False
    path, base = _normalized(value), _normalized(directory)
    separator = "\\" if re.match(r"^[a-zA-Z]:|^\\\\", base) else os.sep
    return bool(base) and path.startswith(base + separator)


def process_belongs_to_installation(proc, bridge_dir, command=None) -> bool:
    if command is None:
        try:
            command = proc.cmdline()
        except Exception:
            command = []
    if isinstance(command, str):
        try:
            command = shlex.split(command, posix=False)
        except ValueError:
            command = []
    absolute_scripts = [argument for argument in (command or [])
                        if ntpath.basename(str(argument).strip('"')).lower() in OWNED_SCRIPTS
                        and (os.path.isabs(str(argument).strip('"'))
                             or re.match(r"^[a-zA-Z]:[\\/]|^\\\\", str(argument).strip('"')))]
    if absolute_scripts:
        return any(_inside(argument, bridge_dir) for argument in absolute_scripts)
    if any(_inside(argument, bridge_dir) for argument in (command or [])):
        return True
    try:
        if _normalized(proc.cwd()) == _normalized(bridge_dir):
            return True
    except Exception:
        pass
    try:
        runtime = Path(bridge_dir).parent / "runtime"
        if _inside(proc.exe(), runtime):
            return True
    except Exception:
        pass
    return False


def is_aidelink_child(proc, bridge_dir, scripts=OWNED_SCRIPTS) -> bool:
    try:
        command = proc.cmdline()
    except Exception:
        return False
    try:
        executable = proc.exe()
    except Exception:
        executable = command[0] if command else ""
    executable_name = ntpath.basename(str(executable)).lower()
    if not re.fullmatch(r"python(?:w|[0-9.]*)?(?:\.exe)?", executable_name):
        return False
    names = {ntpath.basename(str(argument).strip('"')).lower() for argument in command}
    return bool(names.intersection(scripts)) and process_belongs_to_installation(proc, bridge_dir, command)
