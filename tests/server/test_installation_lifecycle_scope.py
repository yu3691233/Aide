from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))
from process_scope import is_aidelink_child, process_belongs_to_installation
from startup_tasks import remove_owned_startup_tasks, startup_task_name, task_xml_belongs_to_installation
import stop_manager


def process(pid, script, cwd):
    command = ["python.exe", str(script)]
    return SimpleNamespace(
        pid=pid, info={"pid": pid, "cmdline": command},
        cmdline=lambda: command, cwd=lambda: str(cwd), exe=lambda: "python.exe",
        is_running=lambda: True, kill=Mock(), terminate=Mock(), wait=Mock(),
    )


def test_similar_installation_prefix_is_not_owned(tmp_path):
    own = tmp_path / "AideLink" / "server"
    other = tmp_path / "AideLink-old" / "server"
    proc = process(123, other / "manager_tray.py", other)
    assert not process_belongs_to_installation(proc, own)
    assert not is_aidelink_child(proc, own)


def test_quoted_paths_with_spaces_and_unrelated_programs(tmp_path):
    own = tmp_path / "Aide Link" / "server"
    proc = process(123, own / "manager_tray.py", own)
    assert process_belongs_to_installation(proc, own, f'python.exe "{own / "manager_tray.py"}"')
    unrelated = process(456, own / "user_ide.py", own)
    assert not is_aidelink_child(unrelated, own)


def test_editor_opening_aidelink_script_is_not_a_child(tmp_path):
    own = tmp_path / "app" / "server"
    editor = process(456, own / "manager_tray.py", own)
    editor.exe = lambda: "Code.exe"
    assert not is_aidelink_child(editor, own)


def test_foreign_absolute_entrypoint_wins_over_shared_working_directory(tmp_path):
    own, foreign = tmp_path / "app" / "server", tmp_path / "app-old" / "server"
    proc = process(456, foreign / "manager_tray.py", own)
    assert not is_aidelink_child(proc, own)


def test_stop_watchdog_only_targets_this_installation(tmp_path, monkeypatch):
    own, other = tmp_path / "app" / "server", tmp_path / "app-old" / "server"
    ours = process(101, own / "bridge_watchdog.py", own)
    theirs = process(202, other / "bridge_watchdog.py", other)
    monkeypatch.setattr(stop_manager, "BASE_DIR", own)
    monkeypatch.setattr(stop_manager.psutil, "process_iter", lambda **kwargs: iter([theirs, ours]))
    ok, _ = stop_manager.stop_watchdog()
    assert ok
    ours.terminate.assert_called_once()
    theirs.terminate.assert_not_called()
    theirs.kill.assert_not_called()


def test_stale_manager_pid_cannot_kill_foreign_installation(tmp_path, monkeypatch):
    own, other = tmp_path / "app" / "server", tmp_path / "other" / "server"
    pid_file = tmp_path / "manager.pid"
    pid_file.write_text("202")
    foreign = process(202, other / "manager_tray.py", other)
    monkeypatch.setattr(stop_manager, "BASE_DIR", own)
    monkeypatch.setattr(stop_manager, "PID_FILE", pid_file)
    monkeypatch.setattr(stop_manager.psutil, "Process", lambda pid: foreign)
    ok, _ = stop_manager.stop_manager(force=True)
    assert not ok
    foreign.kill.assert_not_called()
    assert not pid_file.exists()


def task_xml(bridge, extra=""):
    script = escape(str(bridge / "start_services.py"))
    return f'<Task xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task"><Actions><Exec><Command>pythonw.exe</Command><Arguments>"{script}"</Arguments></Exec>{extra}</Actions></Task>'


def test_startup_entry_requires_exact_installation_and_single_action(tmp_path):
    own, other = tmp_path / "app" / "server", tmp_path / "app-old" / "server"
    assert task_xml_belongs_to_installation(task_xml(own), own)
    assert not task_xml_belongs_to_installation(task_xml(other), own)
    assert not task_xml_belongs_to_installation(task_xml(own, "<Exec><Command>other.exe</Command></Exec>"), own)
    assert not task_xml_belongs_to_installation("invalid xml", own)


def test_startup_cleanup_leaves_another_installations_legacy_task(tmp_path):
    own, other = tmp_path / "app" / "server", tmp_path / "app-old" / "server"
    calls = []
    def run(*args):
        calls.append(args)
        if args[0] == "/Query":
            return SimpleNamespace(returncode=0, stdout=task_xml(own if args[2] == startup_task_name(own) else other))
        return SimpleNamespace(returncode=0, stdout="")
    remove_owned_startup_tasks(own, run=run)
    assert ("/Delete", "/TN", startup_task_name(own), "/F") in calls
    assert ("/Delete", "/TN", "AideLink", "/F") not in calls
