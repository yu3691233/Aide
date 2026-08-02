import time

_connected_devices = {}
_app_heartbeats = {}


def track_ip(ip):
    if ip and ip != "127.0.0.1" and ip != "::1":
        _connected_devices[ip] = time.time()


def get_connected():
    return _connected_devices


def track_app_heartbeat(ip):
    """Record only evidence from the App's live SSE stream."""
    if ip and ip != "127.0.0.1" and ip != "::1":
        now = time.time()
        _app_heartbeats[ip] = now
        _connected_devices[ip] = now


def get_app_heartbeats():
    return _app_heartbeats


def get_active_ips(timeout=120):
    now = time.time()
    return [ip for ip, ts in _connected_devices.items() if ts > now - timeout]


def update_device_alias(device_ip, device_serial=None, device_model=None, port=None):
    if not device_ip:
        return None
    _connected_devices[device_ip] = time.time()
    try:
        from device_manager import load_device_aliases, find_alias_by_ip, add_alias_ip
        aliases = load_device_aliases()
        # 1. 按 IP 匹配
        alias = find_alias_by_ip(aliases, device_ip)
        if alias:
            add_alias_ip(alias, device_ip, port=port)
            return alias
        # 2. 按 serial 精确匹配
        if device_serial:
            for a, info in aliases.items():
                if info.get("serial") == device_serial:
                    add_alias_ip(a, device_ip, port=port)
                    return a
        # 3. Android 无权读取 ADB 硬件序列号，IP 变化后用唯一型号恢复别名。
        # 同型号有多个别名时不猜测，避免把另一台设备覆盖到目标别名。
        if device_model:
            model_matches = [
                a for a, info in aliases.items()
                if str(info.get("model") or "").casefold() == str(device_model).casefold()
            ]
            if len(model_matches) == 1:
                alias = model_matches[0]
                add_alias_ip(alias, device_ip, port=port)
                return alias
        # 4. 无 IP 的唯一别名用于首次连接兜底。
        empty_aliases = [a for a, info in aliases.items() if not info.get("ip")]
        if len(empty_aliases) == 1:
            alias = empty_aliases[0]
            add_alias_ip(alias, device_ip, port=port)
            return alias
    except Exception:
        pass
    return None
