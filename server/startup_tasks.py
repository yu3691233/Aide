"""Manage only login entries that point to this AideLink installation."""
import os
import ntpath
from pathlib import Path
import shlex
import subprocess
import xml.etree.ElementTree as ET

from data_paths import profile_id
from process_scope import _inside


def startup_task_name(bridge_dir):
    return "AideLink-" + profile_id(bridge_dir)


def _startup_arguments_owned(command, bridge_dir):
    try:
        arguments = shlex.split(str(command), posix=False)
    except ValueError:
        return False
    if not arguments or ntpath.basename(arguments[0].strip('"')).lower() not in {
        "python.exe", "pythonw.exe", "wscript.exe", "cscript.exe",
    }:
        return False
    for argument in arguments:
        value = argument.strip('"')
        if (ntpath.basename(value).lower() in {"start_services.py", "start_services.vbs", "manager_tray.py", "tray_app.py"}
                and _inside(value, bridge_dir)):
            return True
    return False


def task_xml_belongs_to_installation(document, bridge_dir):
    try:
        root = ET.fromstring(document)
        actions = root.findall(".//{*}Actions/{*}Exec")
        if len(actions) != 1:
            return False
        action = actions[0]
        command = action.findtext("{*}Command", "")
        arguments = action.findtext("{*}Arguments", "")
        return _startup_arguments_owned(command + " " + arguments, bridge_dir)
    except (ET.ParseError, TypeError, ValueError):
        return False


def _run(*arguments):
    return subprocess.run(
        ["schtasks", *arguments], capture_output=True, text=True,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )


def startup_is_enabled(bridge_dir, run=None):
    run = run or _run
    for name in (startup_task_name(bridge_dir), "AideLink"):
        result = run("/Query", "/TN", name, "/XML")
        if result.returncode == 0 and task_xml_belongs_to_installation(result.stdout, bridge_dir):
            return True
    return False


def remove_owned_startup_tasks(bridge_dir, run=None, legacy_only=False):
    run = run or _run
    names = ("AideLink",) if legacy_only else (startup_task_name(bridge_dir), "AideLink")
    for name in names:
        result = run("/Query", "/TN", name, "/XML")
        if result.returncode == 0 and task_xml_belongs_to_installation(result.stdout, bridge_dir):
            deleted = run("/Delete", "/TN", name, "/F")
            if deleted.returncode != 0:
                raise RuntimeError("Could not remove this installation's login startup task")


def remove_owned_legacy_run_value(bridge_dir):
    if os.name != "nt":
        return
    import winreg
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
            0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE,
        ) as key:
            value, _kind = winreg.QueryValueEx(key, "AideLink")
            if _startup_arguments_owned(value, bridge_dir):
                winreg.DeleteValue(key, "AideLink")
    except FileNotFoundError:
        pass
