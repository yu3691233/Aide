"""Resolve installed user data without changing source-checkout storage."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
from contextlib import contextmanager


LEGACY_FILES = (
    "config.json", "aidelink_settings.json", "aidelink_models.json",
    "manual_ides.json", "scanned_ides.json", "disabled_ides.json",
    "ide_registry.json", "chat_history.json", "clipboard_history.json",
    "phone_in.txt", "task_context.json", "notification_watcher_config.json",
    "notification_watcher_state.json", "evolution_state.json",
    "failure_memory.json", "workaround_knowledge.json", "project_map.json",
)
LEGACY_DIRECTORIES = ("state", "queues", "results", "static/uploads")
PROFILE_MARKER = ".aidelink-profile.json"
LEGACY_CLEANUP_FILES = LEGACY_FILES + (
    "flask_new.log", "phone_app.log", "frpc_run.toml", "frpc_run.ini", "frpc_run.log",
    "frpc_sg.toml", "frpc_sg2.log", "frpc_sg_err.log", "frpc_sg_out.log",
)


def profile_id(bridge_dir: Path) -> str:
    normalized = os.path.normcase(str(Path(bridge_dir).resolve()))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def is_packaged_runtime(bridge_dir: Path, executable: str | None = None) -> bool:
    runtime = Path(bridge_dir).resolve().parent / "runtime"
    try:
        Path(executable or sys.executable).resolve().relative_to(runtime)
        return True
    except ValueError:
        return False


def managed_data_dir(bridge_dir: Path, environ=None) -> Path:
    env = os.environ if environ is None else environ
    local = env.get("LOCALAPPDATA")
    if not local:
        raise RuntimeError("Installed AideLink requires a per-user LOCALAPPDATA directory")
    return Path(local).expanduser().resolve() / "AideLinkData" / profile_id(bridge_dir)


def resolve_data_dir(bridge_dir: Path, executable=None, environ=None) -> Path:
    env = os.environ if environ is None else environ
    override = env.get("AIDELINK_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    # Explicit BRIDGE_DIR is the existing test/source isolation contract.
    if env.get("BRIDGE_DIR") or not is_packaged_runtime(bridge_dir, executable):
        return Path(bridge_dir).resolve()
    return managed_data_dir(bridge_dir, env)


def _copy_missing(source: Path, destination: Path) -> None:
    if (source.is_symlink() or destination.is_symlink()
            or getattr(source, "is_junction", lambda: False)()
            or getattr(destination, "is_junction", lambda: False)()):
        return
    if source.is_dir():
        destination.mkdir(parents=True, exist_ok=True)
        for child in source.iterdir():
            _copy_missing(child, destination / child.name)
    elif source.is_file() and not destination.exists():
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Commit a complete file without replacing newer data, even after a crash.
        temporary = None
        try:
            with source.open("rb") as incoming, tempfile.NamedTemporaryFile(
                dir=destination.parent, prefix=".migrate-", delete=False,
            ) as outgoing:
                temporary = Path(outgoing.name)
                shutil.copyfileobj(incoming, outgoing)
                outgoing.flush()
                os.fsync(outgoing.fileno())
            if os.name == "nt":
                os.rename(temporary, destination)  # Windows refuses an existing target.
            else:
                os.link(temporary, destination)
        except FileExistsError:
            pass
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


@contextmanager
def _migration_lock(path: Path):
    # OS locks are released if the first-start process crashes or is killed.
    with path.open("a+b") as handle:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        deadline = time.monotonic() + 120
        while True:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("AideLink data migration is busy; retry after the other instance exits")
                time.sleep(0.1)
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_UN)


def initialize_data_dir(bridge_dir: Path, data_dir: Path, migrate=False) -> None:
    bridge_dir, data_dir = Path(bridge_dir).resolve(), Path(data_dir).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    if not migrate or data_dir == bridge_dir:
        return
    marker = data_dir / PROFILE_MARKER
    if marker.exists():
        return
    with _migration_lock(data_dir / ".migration-lock"):
        if marker.exists():
            return
        for name in (*LEGACY_FILES, *LEGACY_DIRECTORIES):
            source = bridge_dir / name
            if source.exists():
                target = "state/uploads" if name == "static/uploads" else name
                _copy_missing(source, data_dir / target)
        temporary = data_dir / (PROFILE_MARKER + ".tmp")
        temporary.write_text(json.dumps({"profile_id": profile_id(bridge_dir), "version": 1}), encoding="utf-8")
        os.replace(temporary, marker)


def purge_managed_data(bridge_dir: Path, data_dir: Path, environ=None,
                       *, clear_legacy=False, executable=None) -> bool:
    """Delete only this installation's marked, default profile, never an override."""
    expected = managed_data_dir(bridge_dir, environ)
    data_dir = Path(data_dir)
    if (data_dir.is_symlink() or getattr(data_dir, "is_junction", lambda: False)()
            or data_dir.resolve() != expected):
        raise ValueError("Refusing to clear a custom or unrelated data directory")
    marker = data_dir / PROFILE_MARKER
    if not data_dir.exists():
        return False
    try:
        record = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("Refusing to clear an unrecognized data directory") from None
    if record.get("profile_id") != profile_id(bridge_dir):
        raise ValueError("Data directory belongs to another installation")
    if clear_legacy:
        # Only a packaged uninstaller may clear whitelisted old state. Keeping
        # these copies would otherwise restore deleted credentials on reinstall.
        if not is_packaged_runtime(bridge_dir, executable):
            raise ValueError("Legacy cleanup is restricted to the packaged runtime")
        bridge = Path(bridge_dir).resolve()
        for name in (*LEGACY_CLEANUP_FILES, *LEGACY_DIRECTORIES):
            target = bridge / name
            if not target.exists() or target.is_symlink() or getattr(target, "is_junction", lambda: False)():
                continue
            try:
                target.resolve().relative_to(bridge)
            except ValueError:
                raise ValueError("Legacy data resolves outside the installation") from None
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
    shutil.rmtree(data_dir)
    return True
