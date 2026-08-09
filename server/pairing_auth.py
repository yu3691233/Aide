"""Small, single-device pairing guard for non-local bridge access."""
import secrets
from pathlib import Path

from flask import jsonify, request

from json_utils import safe_read_json, safe_write_json
from paths import STATE_DIR

PAIRING_FILE = Path(STATE_DIR) / "paired_device.json"


def _is_local_request():
    return request.remote_addr in {"127.0.0.1", "::1"}


def _read_pairing():
    return safe_read_json(PAIRING_FILE, default={}) or {}


def pair_device():
    device_id = (request.headers.get("X-Device-Serial") or "").strip()
    if not device_id:
        return jsonify({"ok": False, "error": "missing device identity"}), 400
    pairing = _read_pairing()
    if pairing and pairing.get("device_id") != device_id:
        return jsonify({"ok": False, "error": "another device is already paired"}), 403
    if not pairing:
        pairing = {"device_id": device_id, "token": secrets.token_urlsafe(32)}
        safe_write_json(PAIRING_FILE, pairing)
    return jsonify({"ok": True, "token": pairing["token"]})


def require_pairing():
    """Allow local desktop traffic; require the paired token from LAN clients."""
    if _is_local_request() or request.path.startswith("/static/") or request.path == "/api/pair":
        return None
    pairing = _read_pairing()
    # Preserve first-run compatibility until the Android client claims the device.
    if not pairing:
        return None
    token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    if token and secrets.compare_digest(token, str(pairing.get("token", ""))):
        return None
    return jsonify({"ok": False, "error": "device pairing required"}), 401
