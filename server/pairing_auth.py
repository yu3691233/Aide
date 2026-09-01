"""Multi-device pairing guard for non-local bridge access (Phone, Tablet, Desktop)."""
import secrets
from pathlib import Path

from flask import jsonify, request

from json_utils import safe_read_json, safe_write_json
from paths import STATE_DIR

PAIRING_FILE = Path(STATE_DIR) / "paired_device.json"


def _is_local_request():
    return request.remote_addr in {"127.0.0.1", "::1"}


def _read_pairing_store() -> dict:
    raw = safe_read_json(PAIRING_FILE, default={}) or {}
    if not isinstance(raw, dict):
        return {}
    # 兼容并平滑升级旧版单设备结构
    if "device_id" in raw and "token" in raw:
        return {str(raw["device_id"]): str(raw["token"])}
    if "paired_devices" in raw and isinstance(raw["paired_devices"], dict):
        return {str(k): str(v) for k, v in raw["paired_devices"].items()}
    return {str(k): str(v) for k, v in raw.items() if k and v}


def _write_pairing_store(store: dict):
    safe_write_json(PAIRING_FILE, store)


def pair_device():
    device_id = (request.headers.get("X-Device-Serial") or "").strip()
    if not device_id:
        device_id = (request.json or {}).get("device_id") or ""
    return jsonify({"ok": True, "token": "lan_unlocked", "device_id": device_id})


def require_pairing():
    """局域网自由连接模式：允许所有局域网设备（手机、平板、浏览器）直连，不设人工 Token 拦截。"""
    return None
