"""Persisted platform-level rules used by browser injection and media harvest."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict

from flask import Blueprint, jsonify, request

from json_utils import safe_read_json, safe_write_json
from web_platform_profiles import PLATFORM_PROFILES


web_platform_rule_bp = Blueprint("web_platform_rules", __name__)
PLATFORM_RULES_FILE = Path(__file__).parent.parent / "state" / "web_platform_rules.json"
ALLOWED_MODES = {"download_directory", "video_src", "download_button", "network_resource", "manual"}
ALLOWED_URL_ATTRIBUTES = {"currentSrc", "src", "href"}
ALLOWED_FETCH_MODES = {"server", "browser_download"}


def _default_rule(platform_id: str) -> Dict[str, Any]:
    profile = PLATFORM_PROFILES.get(platform_id) or {}
    defaults = dict(profile.get("harvest_defaults") or {})
    return _normalize_rule(platform_id, defaults)


def _normalize_string_list(value: Any) -> list[str]:
    if isinstance(value, str):
        value = value.splitlines()
    if not isinstance(value, (list, tuple)):
        return []
    return list(dict.fromkeys(str(item).strip() for item in value if str(item).strip()))


def _normalize_rule(platform_id: str, value: Dict[str, Any] | None = None) -> Dict[str, Any]:
    incoming = dict(value or {})
    fallback = dict((PLATFORM_PROFILES.get(platform_id) or {}).get("harvest_defaults") or {})
    mode = str(incoming.get("mode") or fallback.get("mode") or "download_directory").strip()
    if mode not in ALLOWED_MODES:
        mode = str(fallback.get("mode") or "download_directory")
    attribute = str(incoming.get("video_url_attribute") or fallback.get("video_url_attribute") or "currentSrc").strip()
    if attribute not in ALLOWED_URL_ATTRIBUTES:
        attribute = "currentSrc"
    fetch_mode = str(incoming.get("fetch_mode") or fallback.get("fetch_mode") or "server").strip()
    if fetch_mode not in ALLOWED_FETCH_MODES:
        fetch_mode = "server"

    def positive_int(key: str, default: int, maximum: int) -> int:
        try:
            number = int(incoming.get(key, default))
        except (TypeError, ValueError):
            number = default
        return max(0, min(number, maximum))

    return {
        "platform_id": platform_id,
        "mode": mode,
        "video_selectors": _normalize_string_list(incoming.get("video_selectors", fallback.get("video_selectors", ()))) or ["video"],
        "video_url_attribute": attribute,
        "fetch_mode": fetch_mode,
        "download_selectors": _normalize_string_list(incoming.get("download_selectors", fallback.get("download_selectors", ()))),
        "resource_url_patterns": _normalize_string_list(incoming.get("resource_url_patterns", fallback.get("resource_url_patterns", ()))),
        "wait_timeout_sec": positive_int("wait_timeout_sec", int(fallback.get("wait_timeout_sec", 120)), 3600),
        "settle_ms": positive_int("settle_ms", int(fallback.get("settle_ms", 1500)), 30000),
        "updated_at": str(incoming.get("updated_at") or time.strftime("%Y-%m-%d %H:%M:%S")),
    }


def _read_rules() -> Dict[str, Dict[str, Any]]:
    raw = safe_read_json(PLATFORM_RULES_FILE, default={})
    raw = raw if isinstance(raw, dict) else {}
    return {str(platform_id): _normalize_rule(str(platform_id), rule if isinstance(rule, dict) else {}) for platform_id, rule in raw.items()}


def _write_rules(rules: Dict[str, Dict[str, Any]]) -> None:
    PLATFORM_RULES_FILE.parent.mkdir(parents=True, exist_ok=True)
    safe_write_json(PLATFORM_RULES_FILE, rules)


@web_platform_rule_bp.route("/api/web-platform-rules", methods=["GET"])
def api_get_web_platform_rules():
    rules = _read_rules()
    # Built-in profiles are always visible even before the user customizes them.
    for platform_id in PLATFORM_PROFILES:
        rules.setdefault(platform_id, _default_rule(platform_id))
    return jsonify({"ok": True, "rules": rules})


@web_platform_rule_bp.route("/api/web-platform-rules/save", methods=["POST"])
def api_save_web_platform_rule():
    payload = request.get_json(silent=True) or {}
    platform_id = str(payload.get("platform_id") or "").strip()
    if not platform_id:
        return jsonify({"ok": False, "error": "platform_id is required"}), 400
    rule = _normalize_rule(platform_id, payload)
    rules = _read_rules()
    rules[platform_id] = rule
    _write_rules(rules)
    return jsonify({"ok": True, "rule": rule, "rules": rules})
