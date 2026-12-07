from types import SimpleNamespace
from unittest.mock import patch

import manager_tray


def test_enabling_auto_start_creates_logon_task_and_removes_legacy_run_key():
    result = SimpleNamespace(returncode=0, stdout="", stderr="")
    with patch.object(manager_tray.os, "name", "nt"), \
            patch.object(manager_tray, "_run_schtasks", return_value=result) as run, \
            patch.object(manager_tray, "_remove_legacy_startup_value") as remove_legacy, \
            patch.object(manager_tray, "refresh_tray_menu"):
        manager_tray._set_auto_start(True)

    args = next(call.args for call in run.call_args_list if call.args[0] == "/Create")
    assert args[:6] == ("/Create", "/TN", manager_tray.STARTUP_TASK_NAME, "/SC", "ONLOGON", "/RL")
    assert manager_tray.STARTUP_TASK_NAME.startswith("AideLink-")
    assert "/TR" in args
    remove_legacy.assert_called_once()


def test_disabling_auto_start_removes_task_and_legacy_run_key():
    from xml.sax.saxutils import escape
    script = escape(str(manager_tray.BASE_DIR / "start_services.py"))
    document = f'<Task><Actions><Exec><Command>pythonw.exe</Command><Arguments>"{script}"</Arguments></Exec></Actions></Task>'
    def result(*args):
        return SimpleNamespace(returncode=0, stdout=document if args[0] == "/Query" and args[2] == manager_tray.STARTUP_TASK_NAME else "", stderr="")
    with patch.object(manager_tray.os, "name", "nt"), \
            patch.object(manager_tray, "_run_schtasks", side_effect=result) as run, \
            patch.object(manager_tray, "_remove_legacy_startup_value") as remove_legacy, \
            patch.object(manager_tray, "refresh_tray_menu"):
        manager_tray._set_auto_start(False)

    assert any(call.args == ("/Delete", "/TN", manager_tray.STARTUP_TASK_NAME, "/F") for call in run.call_args_list)
    assert not any(call.args == ("/Delete", "/TN", "AideLink", "/F") for call in run.call_args_list)
    remove_legacy.assert_called_once()


def test_scheduled_task_probe_never_opens_a_console_window():
    result = SimpleNamespace(returncode=0, stdout="", stderr="")
    with patch.object(manager_tray.os, "name", "nt"), \
            patch.object(manager_tray.subprocess, "run", return_value=result) as run:
        manager_tray._run_schtasks("/Query", "/TN", "AideLink")

    assert run.call_args.kwargs["creationflags"] == manager_tray.subprocess.CREATE_NO_WINDOW
