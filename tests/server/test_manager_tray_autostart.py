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

    args = run.call_args.args
    assert args[:6] == ("/Create", "/TN", "AideLink", "/SC", "ONLOGON", "/RL")
    assert "/TR" in args
    remove_legacy.assert_called_once()


def test_disabling_auto_start_removes_task_and_legacy_run_key():
    result = SimpleNamespace(returncode=0, stdout="", stderr="")
    with patch.object(manager_tray.os, "name", "nt"), \
            patch.object(manager_tray, "_run_schtasks", return_value=result) as run, \
            patch.object(manager_tray, "_remove_legacy_startup_value") as remove_legacy, \
            patch.object(manager_tray, "refresh_tray_menu"):
        manager_tray._set_auto_start(False)

    assert run.call_args.args == ("/Delete", "/TN", "AideLink", "/F")
    remove_legacy.assert_called_once()


def test_scheduled_task_probe_never_opens_a_console_window():
    result = SimpleNamespace(returncode=0, stdout="", stderr="")
    with patch.object(manager_tray.os, "name", "nt"), \
            patch.object(manager_tray.subprocess, "run", return_value=result) as run:
        manager_tray._run_schtasks("/Query", "/TN", "AideLink")

    assert run.call_args.kwargs["creationflags"] == manager_tray.subprocess.CREATE_NO_WINDOW
