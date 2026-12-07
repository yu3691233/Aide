import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))
from data_paths import (
    initialize_data_dir, managed_data_dir, profile_id, purge_managed_data,
    resolve_data_dir,
)


def test_source_and_explicit_bridge_isolation_are_preserved(tmp_path):
    bridge = tmp_path / "checkout" / "server"
    assert resolve_data_dir(bridge, executable=str(tmp_path / "python.exe"), environ={}) == bridge
    packaged_python = bridge.parent / "runtime" / "python.exe"
    assert resolve_data_dir(bridge, executable=str(packaged_python), environ={"BRIDGE_DIR": str(bridge)}) == bridge


def test_packaged_installations_use_independent_user_profiles(tmp_path):
    env = {"LOCALAPPDATA": str(tmp_path / "Local")}
    first = tmp_path / "app" / "server"
    second = tmp_path / "app-old" / "server"
    actual = resolve_data_dir(first, executable=str(first.parent / "runtime" / "python.exe"), environ=env)
    assert actual == managed_data_dir(first, env)
    assert actual != managed_data_dir(second, env)
    assert first not in actual.parents


def test_data_override_has_priority(tmp_path):
    bridge, target = tmp_path / "server", tmp_path / "isolated-state"
    assert resolve_data_dir(bridge, environ={"AIDELINK_DATA_DIR": str(target)}) == target


def test_migration_preserves_originals_and_newer_destination_data(tmp_path):
    bridge, data = tmp_path / "server", tmp_path / "data"
    (bridge / "state").mkdir(parents=True)
    (bridge / "static" / "uploads").mkdir(parents=True)
    (bridge / "config.json").write_text('{"theme":"old"}')
    (bridge / "state" / "chat_history.json").write_text('["history"]')
    (bridge / "static" / "uploads" / "attachment.txt").write_text("attachment")
    # User projects and arbitrary diagnostic files must never be migrated.
    (bridge / "project").mkdir()
    (bridge / "project" / "private.txt").write_text("project")
    data.mkdir()
    (data / "config.json").write_text('{"theme":"new"}')
    initialize_data_dir(bridge, data, migrate=True)
    assert json.loads((data / "config.json").read_text()) == {"theme": "new"}
    assert (data / "state" / "chat_history.json").read_text() == '["history"]'
    assert (bridge / "state" / "chat_history.json").read_text() == '["history"]'
    assert (data / "state" / "uploads" / "attachment.txt").read_text() == "attachment"
    assert not (data / "project").exists()
    (bridge / "state" / "chat_history.json").write_text('["changed"]')
    initialize_data_dir(bridge, data, migrate=True)
    assert (data / "state" / "chat_history.json").read_text() == '["history"]'


def test_migration_does_not_follow_source_links(tmp_path):
    bridge, data = tmp_path / "server", tmp_path / "data"
    bridge.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.json").write_text("{}")
    try:
        (bridge / "state").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Host does not permit directory symlinks")
    initialize_data_dir(bridge, data, migrate=True)
    assert not (data / "state" / "private.json").exists()


def test_purge_requires_own_managed_marker_and_preserves_legacy_data(tmp_path):
    env = {"LOCALAPPDATA": str(tmp_path / "Local")}
    bridge = tmp_path / "app" / "server"
    bridge.mkdir(parents=True)
    (bridge / "config.json").write_text("{}")
    data = managed_data_dir(bridge, env)
    initialize_data_dir(bridge, data, migrate=True)
    assert purge_managed_data(bridge, data, env)
    assert not data.exists()
    assert (bridge / "config.json").exists()
    custom = tmp_path / "user-project"
    custom.mkdir()
    with pytest.raises(ValueError):
        purge_managed_data(bridge, custom, env)
    assert custom.exists()


def test_unrecognized_or_another_profile_cannot_be_purged(tmp_path):
    env = {"LOCALAPPDATA": str(tmp_path / "Local")}
    bridge = tmp_path / "app" / "server"
    data = managed_data_dir(bridge, env)
    data.mkdir(parents=True)
    with pytest.raises(ValueError):
        purge_managed_data(bridge, data, env)
    (data / ".aidelink-profile.json").write_text(json.dumps({"profile_id": profile_id(tmp_path / "other")}))
    with pytest.raises(ValueError):
        purge_managed_data(bridge, data, env)
    assert data.exists()


def test_packaged_purge_removes_legacy_copies_without_touching_projects(tmp_path):
    env = {"LOCALAPPDATA": str(tmp_path / "Local")}
    bridge = tmp_path / "app" / "server"
    (bridge / "state").mkdir(parents=True)
    (bridge / "config.json").write_text("{}")
    project = bridge / "project"
    project.mkdir()
    (project / "important.txt").write_text("keep")
    data = managed_data_dir(bridge, env)
    initialize_data_dir(bridge, data, migrate=True)
    with pytest.raises(ValueError):
        purge_managed_data(bridge, data, env, clear_legacy=True,
                           executable=str(tmp_path / "source-python.exe"))
    assert data.exists() and (bridge / "config.json").exists()
    purge_managed_data(bridge, data, env, clear_legacy=True,
                       executable=str(bridge.parent / "runtime" / "python.exe"))
    assert not data.exists() and not (bridge / "config.json").exists()
    assert not (bridge / "state").exists()
    assert (project / "important.txt").read_text() == "keep"
