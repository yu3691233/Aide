"""Private upload ownership and explicit cleanup of expired, unreferenced files."""
from pathlib import Path
import time

from json_utils import safe_read_json, safe_write_json


SAFE_INLINE_IMAGES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"})


def _file_in(directory, filename):
    if not filename or Path(filename).name != filename or "\\" in filename:
        return None
    root = Path(directory).resolve()
    candidate = root / filename
    if candidate.is_symlink():
        return None
    try:
        candidate.resolve().relative_to(root)
    except ValueError:
        return None
    return candidate if candidate.is_file() else None


def record_upload(metadata_dir, filename, owner, now=None):
    directory = Path(metadata_dir)
    directory.mkdir(parents=True, exist_ok=True)
    if Path(filename).name != filename or "\\" in filename:
        raise ValueError("Invalid upload filename")
    record = {"owner": owner, "created_at": time.time() if now is None else now}
    if not safe_write_json(directory / (filename + ".json"), record):
        raise OSError("Could not save upload ownership")


def authorized_upload(directory, metadata_dir, filename, owner, local_admin=False):
    candidate = _file_in(directory, filename)
    if candidate is None:
        return None
    if local_admin:
        return candidate
    record = safe_read_json(Path(metadata_dir) / (filename + ".json"), default={})
    if not isinstance(record, dict) or not owner or record.get("owner") != owner:
        return None
    return candidate


def cleanup_uploads(directory, metadata_dir, reference_files, older_than_days=30, dry_run=True, now=None):
    """Unknown/legacy files and every referenced file are retained by default."""
    if isinstance(older_than_days, bool) or not isinstance(older_than_days, int) or not 1 <= older_than_days <= 3650:
        raise ValueError("Retention must be an integer from 1 to 3650 days")
    references = []
    for source in reference_files:
        source = Path(source)
        if source.exists():
            if source.is_symlink() or source.stat().st_size > 32 * 1024 * 1024:
                raise ValueError("Reference data needs manual review; no uploads were removed")
            # Refuse cleanup on unreadable references rather than guessing.
            references.append(source.read_text(encoding="utf-8"))
    cutoff = (time.time() if now is None else now) - older_than_days * 86400
    candidates = []
    directory, metadata_dir = Path(directory), Path(metadata_dir)
    if not directory.exists():
        return {"dry_run": dry_run, "files": [], "bytes": 0}
    for file in directory.iterdir():
        candidate = _file_in(directory, file.name)
        if candidate is None:
            continue
        record = safe_read_json(metadata_dir / (file.name + ".json"), default={})
        if not isinstance(record, dict):
            continue
        created = record.get("created_at")
        if isinstance(created, bool) or not isinstance(created, (int, float)) or created >= cutoff:
            continue
        if any(file.name in text for text in references):
            continue
        candidates.append(candidate)
    result = {"dry_run": dry_run, "files": [file.name for file in candidates], "bytes": sum(file.stat().st_size for file in candidates)}
    if not dry_run:
        for file in candidates:
            file.unlink()
            (metadata_dir / (file.name + ".json")).unlink(missing_ok=True)
    return result
