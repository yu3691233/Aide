"""Loopback floating-window commands scoped to one installation."""
import os
import socket

from data_paths import profile_id

COMMANDS = frozenset({"activate", "activate_focus", "reload_web_targets", "close"})


def signal_port(bridge_dir, environ=None):
    env = os.environ if environ is None else environ
    return int(env.get("AIDELINK_FLOATING_WINDOW_PORT") or
               (50000 + int(profile_id(bridge_dir)[:8], 16) % 15000))


def encode_signal(bridge_dir, command):
    if command not in COMMANDS:
        raise ValueError("Unknown floating-window command")
    return f"{profile_id(bridge_dir)}:{command}".encode("ascii")


def decode_signal(bridge_dir, payload):
    try:
        identity, command = payload.decode("ascii").strip().split(":", 1)
    except (UnicodeError, ValueError):
        return None
    return command if identity == profile_id(bridge_dir) and command in COMMANDS else None


def send_signal(bridge_dir, command="activate", timeout=0.5, port=None):
    try:
        with socket.create_connection(("127.0.0.1", port or signal_port(bridge_dir)), timeout=timeout) as client:
            client.sendall(encode_signal(bridge_dir, command))
        return True
    except OSError:
        return False
