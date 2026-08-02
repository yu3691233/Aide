"""Persistent APK install queue used by the Windows floating window.

The queue deliberately owns arbitrary, user-selected APK files.  It is kept
separate from ``/api/adb/project-install``, whose contract only permits APKs
discovered under configured projects.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from json_utils import atomic_write_json, safe_read_json
from network_utils import ADB_PATH
from paths import APK_INSTALL_QUEUE_FILE, STATE_DIR


SCHEMA_VERSION = 1
_QUEUE_LOCK = threading.RLock()
_PACKAGE_RE = re.compile(r"^[A-Za-z0-9_.]+$")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _creation_flags() -> int:
    return subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def _run_adb(args: list[str], timeout: int = 15) -> subprocess.CompletedProcess:
    return subprocess.run(
        [ADB_PATH, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=_creation_flags(),
    )


def _load_state() -> dict[str, Any]:
    raw = safe_read_json(APK_INSTALL_QUEUE_FILE, {"schema_version": SCHEMA_VERSION, "items": []})
    if not isinstance(raw, dict):
        raw = {}
    items = raw.get("items")
    if not isinstance(items, list):
        items = []
    changed = False
    for item in items:
        if isinstance(item, dict) and item.get("status") == "installing":
            item["status"] = "failed"
            item["error"] = "安装过程被中断，请重试"
            item["updated_at"] = _now()
            changed = True
    state = {"schema_version": SCHEMA_VERSION, "items": [item for item in items if isinstance(item, dict)]}
    if changed:
        _save_state(state)
    return state


def _save_state(state: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    atomic_write_json(APK_INSTALL_QUEUE_FILE, state)


def _adjacent_build_metadata(path: Path) -> dict[str, str]:
    metadata_path = path.with_name("output-metadata.json")
    if not metadata_path.is_file():
        return {}
    try:
        payload = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    elements = payload.get("elements") if isinstance(payload, dict) else None
    if not isinstance(elements, list):
        return {}
    match = next(
        (
            item for item in elements
            if isinstance(item, dict) and item.get("outputFile") == path.name
        ),
        elements[0] if elements and isinstance(elements[0], dict) else {},
    )
    return {
        "package_name": str(payload.get("applicationId") or ""),
        "version_name": str(match.get("versionName") or ""),
        "version_code": str(match.get("versionCode") or ""),
    }


def _parse_apk_metadata(path: Path) -> dict[str, str]:
    """Parse package, version and label through the small pyaxmlparser library."""
    build_metadata = _adjacent_build_metadata(path)
    try:
        from pyaxmlparser import APK
    except ImportError as exc:
        raise ValueError("APK 解析组件不可用，请重新安装或修复 AideLink") from exc

    try:
        apk = APK(str(path))
        package_name = str(getattr(apk, "package", "") or build_metadata.get("package_name") or "").strip()
        version_name = str(getattr(apk, "version_name", "") or build_metadata.get("version_name") or "").strip()
        version_code = str(getattr(apk, "version_code", "") or build_metadata.get("version_code") or "").strip()
        application = str(getattr(apk, "application", "") or "").strip()
        app_name = application if application and not application.startswith("@") else ""
    except Exception as exc:
        raise ValueError(f"无法解析 APK 元数据：{exc}") from exc
    finally:
        try:
            apk.zip.close()
        except Exception:
            pass

    if not package_name or not _PACKAGE_RE.fullmatch(package_name):
        raise ValueError("APK 中未识别到有效包名")
    return {
        "app_name": app_name or package_name,
        "package_name": package_name,
        "version_name": version_name or "未知",
        "version_code": version_code,
    }


def inspect_apk(path: str) -> dict[str, Any]:
    normalized = os.path.abspath(os.path.expandvars(os.path.expanduser(str(path or "").strip())))
    file_path = Path(normalized)
    if file_path.suffix.lower() != ".apk":
        raise ValueError("第一版仅支持 APK 文件，不支持 AAB 或其他格式")
    if not file_path.is_file():
        raise ValueError(f"APK 文件不存在：{normalized}")
    try:
        with zipfile.ZipFile(file_path) as archive:
            if "AndroidManifest.xml" not in archive.namelist():
                raise ValueError("文件不是有效 APK：缺少 AndroidManifest.xml")
    except zipfile.BadZipFile as exc:
        raise ValueError("文件不是有效 APK：压缩包已损坏") from exc
    stat = file_path.stat()
    metadata = _parse_apk_metadata(file_path)
    return {
        **metadata,
        "path": normalized,
        "file_name": file_path.name,
        "file_size": int(stat.st_size),
        "file_modified_at": int(stat.st_mtime),
        "file_valid": True,
        "validity_message": "APK 文件有效",
    }


def list_adb_devices() -> list[dict[str, Any]]:
    try:
        result = _run_adb(["devices", "-l"], timeout=4)
    except Exception:
        return []
    if result.returncode != 0:
        return []
    try:
        from device_manager import find_alias_by_ip, find_alias_by_serial, load_device_aliases

        aliases = load_device_aliases()
    except Exception:
        aliases = {}
        find_alias_by_ip = lambda _aliases, _ip: None
        find_alias_by_serial = lambda _aliases, _serial: None

    devices = []
    for line in (result.stdout or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) < 2:
            continue
        serial, state = parts[0], parts[1]
        attributes = dict(
            token.split(":", 1) for token in parts[2:] if ":" in token
        )
        ip = serial.rsplit(":", 1)[0] if ":" in serial else ""
        alias = find_alias_by_ip(aliases, ip) if ip else find_alias_by_serial(aliases, serial)
        model = (attributes.get("model") or "").replace("_", " ")
        display_name = alias or model or serial
        devices.append({
            "serial": serial,
            "state": state,
            "authorized": state == "device",
            "alias": alias or "",
            "model": model,
            "display_name": display_name,
            "label": f"{display_name} ({serial})" if display_name != serial else serial,
        })
    return devices


def _refresh_file_state(item: dict[str, Any]) -> bool:
    path = Path(str(item.get("path") or ""))
    if not path.is_file():
        changed = item.get("file_valid") is not False or item.get("validity_message") != "APK 文件已移动或删除"
        item["file_valid"] = False
        item["validity_message"] = "APK 文件已移动或删除"
        return changed
    try:
        stat = path.stat()
    except OSError:
        item["file_valid"] = False
        item["validity_message"] = "无法读取 APK 文件"
        return True
    unchanged = (
        int(item.get("file_size") or -1) == int(stat.st_size)
        and int(item.get("file_modified_at") or -1) == int(stat.st_mtime)
    )
    if unchanged and item.get("file_valid") is True:
        return False
    try:
        refreshed = inspect_apk(str(path))
    except ValueError as exc:
        item["file_valid"] = False
        item["validity_message"] = str(exc)
        return True
    item.update(refreshed)
    item["updated_at"] = _now()
    return True


def _present_item(item: dict[str, Any], devices: list[dict[str, Any]]) -> dict[str, Any]:
    presented = dict(item)
    authorized = [device for device in devices if device.get("authorized")]
    status = item.get("status") or "pending"
    if not item.get("file_valid"):
        display_status = "missing"
        status_message = item.get("validity_message") or "APK 文件无效"
    elif status == "completed":
        display_status = "completed"
        status_message = item.get("result_message") or "安装完成"
    elif status == "failed":
        display_status = "failed"
        status_message = item.get("error") or "安装失败，可重试"
    elif status == "installing":
        display_status = "installing"
        status_message = "正在安装"
    elif authorized:
        display_status = "ready"
        status_message = "可安装，请选择目标设备"
    else:
        display_status = "waiting_device"
        status_message = "等待安卓设备连接并授权"
    presented.update({
        "display_status": display_status,
        "status_message": status_message,
        "ready_to_install": bool(item.get("file_valid") and authorized and status != "installing"),
    })
    return presented


def get_queue_snapshot() -> dict[str, Any]:
    devices = list_adb_devices()
    with _QUEUE_LOCK:
        state = _load_state()
        changed = False
        for item in state["items"]:
            changed = _refresh_file_state(item) or changed
        if changed:
            _save_state(state)
        items = [_present_item(item, devices) for item in state["items"]]
    return {
        "schema_version": SCHEMA_VERSION,
        "items": items,
        "devices": devices,
        "authorized_devices": [device for device in devices if device.get("authorized")],
    }


def add_apk(path: str) -> dict[str, Any]:
    inspected = inspect_apk(path)
    with _QUEUE_LOCK:
        state = _load_state()
        normalized_key = os.path.normcase(inspected["path"])
        duplicate = next(
            (item for item in state["items"] if os.path.normcase(str(item.get("path") or "")) == normalized_key),
            None,
        )
        if duplicate:
            duplicate.update(inspected)
            duplicate["status"] = "pending"
            duplicate["error"] = ""
            duplicate["updated_at"] = _now()
            item = duplicate
        else:
            timestamp = _now()
            item = {
                "id": uuid.uuid4().hex,
                **inspected,
                "status": "pending",
                "target_device": "",
                "target_device_label": "",
                "error": "",
                "result_message": "",
                "created_at": timestamp,
                "updated_at": timestamp,
            }
            state["items"].insert(0, item)
        _save_state(state)
    return _present_item(item, list_adb_devices())


def reselect_apk(item_id: str, path: str) -> dict[str, Any]:
    inspected = inspect_apk(path)
    with _QUEUE_LOCK:
        state = _load_state()
        item = next((entry for entry in state["items"] if entry.get("id") == item_id), None)
        if not item:
            raise KeyError("待安装任务不存在")
        item.update(inspected)
        item.update({
            "status": "pending",
            "target_device": "",
            "target_device_label": "",
            "error": "",
            "result_message": "",
            "updated_at": _now(),
        })
        _save_state(state)
    return _present_item(item, list_adb_devices())


def remove_item(item_id: str) -> bool:
    with _QUEUE_LOCK:
        state = _load_state()
        remaining = [item for item in state["items"] if item.get("id") != item_id]
        if len(remaining) == len(state["items"]):
            return False
        state["items"] = remaining
        _save_state(state)
        return True


def _find_item(state: dict[str, Any], item_id: str) -> dict[str, Any]:
    item = next((entry for entry in state["items"] if entry.get("id") == item_id), None)
    if not item:
        raise KeyError("待安装任务不存在")
    return item


def _device_label(serial: str, devices: list[dict[str, Any]]) -> str:
    device = next((entry for entry in devices if entry.get("serial") == serial), None)
    return str((device or {}).get("label") or serial)


def install_item(item_id: str, target_device: str, confirm_update: bool = False) -> dict[str, Any]:
    devices = list_adb_devices()
    target = next((device for device in devices if device.get("serial") == target_device), None)
    if not target or not target.get("authorized"):
        raise ValueError("目标设备未连接或尚未授权")

    with _QUEUE_LOCK:
        state = _load_state()
        item = _find_item(state, item_id)
        _refresh_file_state(item)
        if not item.get("file_valid"):
            _save_state(state)
            raise ValueError(item.get("validity_message") or "APK 文件无效")
        package_name = str(item.get("package_name") or "")
        if not _PACKAGE_RE.fullmatch(package_name):
            raise ValueError("APK 包名无效，无法安全检查覆盖更新")

    try:
        installed_check = _run_adb(
            ["-s", target_device, "shell", "pm", "path", package_name],
            timeout=12,
        )
    except Exception as exc:
        raise ValueError(f"无法检查目标设备上的同包名应用：{exc}") from exc
    if installed_check.returncode != 0:
        detail = (installed_check.stderr or installed_check.stdout or "").strip()
        # ``adb shell pm path`` returns exit code 1 with no output when the
        # package is simply absent.  Transport/authorization failures include
        # an error message and must still be reported instead of being treated
        # as a safe install target.
        if detail:
            raise ValueError(f"无法检查目标设备上的同包名应用：{detail}")
    existing = "package:" in (installed_check.stdout or "")
    if existing and not confirm_update:
        return {
            "ok": False,
            "requires_update_confirmation": True,
            "message": f"{target['label']} 已安装同包名应用，将执行覆盖更新",
            "target_device": target_device,
            "target_device_label": target["label"],
            "package_name": package_name,
        }

    with _QUEUE_LOCK:
        state = _load_state()
        item = _find_item(state, item_id)
        item.update({
            "status": "installing",
            "target_device": target_device,
            "target_device_label": target["label"],
            "error": "",
            "updated_at": _now(),
        })
        apk_path = str(item["path"])
        _save_state(state)

    try:
        result = _run_adb(
            ["-s", target_device, "install", "-r", "-d", apk_path],
            timeout=120,
        )
        if result.returncode != 0:
            raise RuntimeError((result.stderr or result.stdout or "ADB 安装失败").strip())
        action = "覆盖更新" if existing else "安装"
        message = f"已在 {target['label']} 完成{action}"
        with _QUEUE_LOCK:
            state = _load_state()
            item = _find_item(state, item_id)
            item.update({
                "status": "completed",
                "result_message": message,
                "error": "",
                "completed_at": _now(),
                "updated_at": _now(),
            })
            _save_state(state)
        return {
            "ok": True,
            "message": message,
            "item": _present_item(item, devices),
            "can_open": True,
            "was_update": existing,
        }
    except Exception as exc:
        error = str(exc)
        with _QUEUE_LOCK:
            state = _load_state()
            item = _find_item(state, item_id)
            item.update({"status": "failed", "error": error, "updated_at": _now()})
            _save_state(state)
        raise RuntimeError(error) from exc


def open_installed_app(item_id: str, target_device: str = "") -> dict[str, Any]:
    with _QUEUE_LOCK:
        state = _load_state()
        item = _find_item(state, item_id)
        serial = target_device or str(item.get("target_device") or "")
        package_name = str(item.get("package_name") or "")
    devices = list_adb_devices()
    target = next((device for device in devices if device.get("serial") == serial and device.get("authorized")), None)
    if not target:
        raise ValueError("安装目标设备当前未连接或尚未授权")
    if not _PACKAGE_RE.fullmatch(package_name):
        raise ValueError("APK 包名无效，无法打开应用")
    resolved = _run_adb(
        ["-s", serial, "shell", "cmd", "package", "resolve-activity", "--brief", package_name],
        timeout=12,
    )
    component = next(
        (line.strip() for line in (resolved.stdout or "").splitlines() if "/" in line),
        "",
    )
    if not component:
        raise ValueError("应用已安装，但未找到可启动的入口 Activity")
    launched = _run_adb(["-s", serial, "shell", "am", "start", "-n", component], timeout=12)
    if launched.returncode != 0:
        raise RuntimeError((launched.stderr or launched.stdout or "打开应用失败").strip())
    return {"ok": True, "message": f"已在 {_device_label(serial, devices)} 打开应用"}
