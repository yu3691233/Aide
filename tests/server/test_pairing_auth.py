import json
import secrets
import pytest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "server"))
import pairing_auth
from phone_chat_bridge import app


@pytest.fixture
def clean_pairing_file(tmp_path, monkeypatch):
    pair_file = tmp_path / "paired_device.json"
    monkeypatch.setattr(pairing_auth, "PAIRING_FILE", pair_file)
    return pair_file


def test_multi_device_pairing_and_auth(clean_pairing_file):
    client = app.test_client()

    # 1. Pair Phone
    phone_serial = "phone_serial_123"
    r1 = client.post("/api/pair", headers={"X-Device-Serial": phone_serial})
    assert r1.status_code == 200
    phone_data = r1.get_json()
    assert phone_data["ok"] is True

    # 2. Pair Tablet
    tablet_serial = "tablet_serial_456"
    r2 = client.post("/api/pair", headers={"X-Device-Serial": tablet_serial})
    assert r2.status_code == 200
    tablet_data = r2.get_json()
    assert tablet_data["ok"] is True

    # 3. Test non-local requests from LAN clients (Phone & Tablet) - always allowed
    with app.test_request_context("/events/stream", environ_base={"REMOTE_ADDR": "192.168.3.31"}, headers={"X-Device-Serial": phone_serial}):
        assert pairing_auth.require_pairing() is None

    with app.test_request_context("/events/stream", environ_base={"REMOTE_ADDR": "192.168.3.52"}, headers={"X-Device-Serial": tablet_serial}):
        assert pairing_auth.require_pairing() is None
