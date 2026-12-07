from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))
from floating_ipc import decode_signal, encode_signal, signal_port


def test_even_a_port_collision_does_not_accept_another_installations_command(tmp_path):
    own, other = tmp_path / "app" / "server", tmp_path / "other" / "server"
    message = encode_signal(own, "close")
    assert decode_signal(own, message) == "close"
    assert decode_signal(other, message) is None
    assert decode_signal(own, b"close") is None
    assert decode_signal(own, b"\xff:close") is None


def test_signal_ports_are_stable_and_allow_explicit_override(tmp_path):
    own = tmp_path / "app" / "server"
    assert 50000 <= signal_port(own, {}) < 65000
    assert signal_port(own, {}) == signal_port(own, {})
    assert signal_port(own, {"AIDELINK_FLOATING_WINDOW_PORT": "51231"}) == 51231
