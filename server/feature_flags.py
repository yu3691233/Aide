"""Small, dependency-free feature flag reader for optional AideLink modules."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Mapping, Optional

from json_utils import safe_read_json
from paths import STATE_DIR


FEATURE_FLAGS_FILE = Path(STATE_DIR) / "feature_flags.json"
_TRUE_VALUES = {"1", "true", "yes", "on", "enabled"}
_FALSE_VALUES = {"0", "false", "no", "off", "disabled"}


def _environment_key(name: str) -> str:
    normalized = re.sub(r"[^A-Za-z0-9]+", "_", str(name)).strip("_").upper()
    return f"AIDELINK_FEATURE_{normalized}"


def _coerce_bool(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    normalized = str(value or "").strip().lower()
    if normalized in _TRUE_VALUES:
        return True
    if normalized in _FALSE_VALUES:
        return False
    return default


def is_feature_enabled(
    name: str,
    *,
    default: bool = False,
    environ: Optional[Mapping[str, str]] = None,
    state_path: Optional[Path] = None,
) -> bool:
    """Read a flag without creating state files.

    Environment variables override persisted state. For example,
    ``video-workflow-plugin`` maps to
    ``AIDELINK_FEATURE_VIDEO_WORKFLOW_PLUGIN``.
    """
    env = os.environ if environ is None else environ
    env_key = _environment_key(name)
    if env_key in env:
        return _coerce_bool(env[env_key], default)

    data = safe_read_json(state_path or FEATURE_FLAGS_FILE, default={}) or {}
    flags = data.get("flags", data) if isinstance(data, dict) else {}
    if isinstance(flags, dict) and name in flags:
        return _coerce_bool(flags[name], default)
    return default
