import hashlib
import json
import secrets
import pytest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "server"))
import pairing_auth
from flask import Flask, jsonify, request
from flask import Response


# Test application registering pairing endpoints and guard
app = Flask(__name__)
app.before_request(pairing_auth.require_pairing)


@app.after_request
def _guard_sse(response):
    if response.mimetype == "text/event-stream":
        if not pairing_auth.is_local_admin_request():
            principal = pairing_auth.authenticated_device_id()
            if principal:
                orig_gen = response.response
                def _guarded_stream():
                    try:
                        for chunk in orig_gen:
                            if not pairing_auth.is_principal_active(principal):
                                break
                            yield chunk
                    finally:
                        if hasattr(orig_gen, "close"):
                            try:
                                orig_gen.close()
                            except Exception:
                                pass
                response.response = _guarded_stream()
    return response


@app.route("/api/mock_stream")
def mock_stream():
    def generate():
        for i in range(5):
            yield f"data: chunk_{i}\n\n".encode("utf-8")
    return Response(generate(), mimetype="text/event-stream")
app.add_url_rule("/api/pair", view_func=pairing_auth.pair_device, methods=["POST"])
app.add_url_rule("/api/pair/devices", view_func=pairing_auth.get_pairing_devices_admin, methods=["GET"])
app.add_url_rule("/api/pair/approve", view_func=pairing_auth.approve_pairing_admin, methods=["POST"])
app.add_url_rule("/api/pair/reject", view_func=pairing_auth.reject_pairing_admin, methods=["POST"])
app.add_url_rule("/api/pair/revoke", view_func=pairing_auth.revoke_pairing_admin, methods=["POST"])

@app.route("/ping")
def ping():
    return jsonify({"ok": True, "pong": True})

@app.route("/static/css/style.css")
def static_asset():
    return "/* css */"

@app.route("/static/uploads/secret.txt")
def static_upload():
    return "uploaded secret"

@app.route("/api/tasks")
def tasks():
    dev_id = pairing_auth.authenticated_device_id()
    return jsonify({"ok": True, "principal_id": dev_id})


@pytest.fixture
def clean_pairing_file(tmp_path, monkeypatch):
    pair_file = tmp_path / "paired_devices.json"
    legacy_file = tmp_path / "legacy_paired_device.json"
    monkeypatch.setattr(pairing_auth, "PAIRING_FILE", pair_file)
    monkeypatch.setattr(pairing_auth, "LEGACY_PAIRING_FILE", legacy_file)
    return pair_file


def test_complete_pairing_lifecycle_and_principal_isolation(clean_pairing_file):
    client = app.test_client()

    # 1. Non-local request without token is rejected
    r = client.get("/api/tasks", environ_base={"REMOTE_ADDR": "192.168.1.50"})
    assert r.status_code == 401
    assert r.get_json()["requires_pairing"] is True

    # 2. Public whitelist endpoints are accessible without token
    r_ping = client.get("/ping", environ_base={"REMOTE_ADDR": "192.168.1.50"})
    assert r_ping.status_code == 200
    r_static = client.get("/static/css/style.css", environ_base={"REMOTE_ADDR": "192.168.1.50"})
    assert r_static.status_code == 200

    # 3. /static/uploads/* is strictly blocked for non-local requests
    r_upload = client.get("/static/uploads/secret.txt", environ_base={"REMOTE_ADDR": "192.168.1.50"})
    assert r_upload.status_code == 403

    # 4. Device initiates pairing
    secret_phone = "client_secret_phone_xyz_123"
    r_pair = client.post(
        "/api/pair",
        environ_base={"REMOTE_ADDR": "192.168.1.50"},
        json={"device_id": "phone_hw_1", "device_name": "Pixel 8", "client_secret": secret_phone},
    )
    assert r_pair.status_code == 202
    req_data = r_pair.get_json()
    assert req_data["status"] == "pending"
    req_id = req_data["request_id"]
    assert req_id

    # 5. Remote client cannot access admin approval endpoint (rejected at auth guard or admin check)
    r_unauth_appr = client.post(
        "/api/pair/approve",
        environ_base={"REMOTE_ADDR": "192.168.1.50"},
        json={"request_id": req_id},
    )
    assert r_unauth_appr.status_code in {401, 403}

    # 6. Local admin lists pending devices and approves
    r_list = client.get(
        "/api/pair/devices",
        environ_base={"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "127.0.0.1:5000"},
    )
    assert r_list.status_code == 200
    list_data = r_list.get_json()
    assert any(p["request_id"] == req_id for p in list_data["pending"])

    r_appr = client.post(
        "/api/pair/approve",
        environ_base={"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "127.0.0.1:5000"},
        json={"request_id": req_id},
    )
    assert r_appr.status_code == 200

    # 7. Device claims token with wrong secret -> rejected 403
    r_claim_bad = client.post(
        "/api/pair",
        environ_base={"REMOTE_ADDR": "192.168.1.50"},
        json={"request_id": req_id, "client_secret": "wrong_secret"},
    )
    assert r_claim_bad.status_code == 403

    # 8. Device claims token with correct secret -> success
    r_claim = client.post(
        "/api/pair",
        environ_base={"REMOTE_ADDR": "192.168.1.50"},
        json={"request_id": req_id, "client_secret": secret_phone},
    )
    assert r_claim.status_code == 200
    claim_data = r_claim.get_json()
    assert claim_data["status"] == "paired"
    token = claim_data["token"]
    assert token
    principal_id = claim_data["principal_id"]
    assert principal_id

    # Check HttpOnly cookie was set with SameSite=Strict
    cookie_header = r_claim.headers.get("Set-Cookie", "")
    assert "aidelink_token=" in cookie_header
    assert "HttpOnly" in cookie_header
    assert "SameSite=Strict" in cookie_header

    # 9. Device makes authenticated request with Bearer token
    r_auth = client.get(
        "/api/tasks",
        environ_base={"REMOTE_ADDR": "192.168.1.50"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r_auth.status_code == 200
    assert r_auth.get_json()["principal_id"] == principal_id

    # 10. Attempt to spoof another device_id with X-Device-Serial header does NOT change authenticated principal
    r_spoof = client.get(
        "/api/tasks",
        environ_base={"REMOTE_ADDR": "192.168.1.50"},
        headers={"Authorization": f"Bearer {token}", "X-Device-Serial": "someone_elses_device_serial"},
    )
    assert r_spoof.status_code == 200
    assert r_spoof.get_json()["principal_id"] == principal_id

    # Paired remote client trying to call admin approval endpoint gets 403
    r_paired_appr = client.post(
        "/api/pair/approve",
        environ_base={"REMOTE_ADDR": "192.168.1.50"},
        headers={"Authorization": f"Bearer {token}"},
        json={"request_id": req_id},
    )
    assert r_paired_appr.status_code == 403

    # 11. Legacy "lan_unlocked" token is strictly rejected
    r_legacy = client.get(
        "/api/tasks",
        environ_base={"REMOTE_ADDR": "192.168.1.50"},
        headers={"Authorization": "Bearer lan_unlocked"},
    )
    assert r_legacy.status_code == 401

    # 12. Local admin revokes device
    r_revoke = client.post(
        "/api/pair/revoke",
        environ_base={"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "127.0.0.1:5000"},
        json={"principal_id": principal_id},
    )
    assert r_revoke.status_code == 200

    # 13. Revoked token is immediately rejected
    r_after_revoke = client.get(
        "/api/tasks",
        environ_base={"REMOTE_ADDR": "192.168.1.50"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r_after_revoke.status_code == 401


def test_local_admin_origin_and_forwarding_checks(clean_pairing_file):
    client = app.test_client()

    # Legitimate local IPv4
    with app.test_request_context("/api/pair/devices", environ_base={"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "127.0.0.1:5000"}):
        assert pairing_auth.is_local_admin_request() is True

    # Legitimate local IPv6 [::1]:5000
    with app.test_request_context("/api/pair/devices", environ_base={"REMOTE_ADDR": "::1", "HTTP_HOST": "[::1]:5000"}):
        assert pairing_auth.is_local_admin_request() is True

    # Malicious request with X-Forwarded-For header pretending to be local
    with app.test_request_context(
        "/api/pair/devices",
        environ_base={"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "127.0.0.1:5000"},
        headers={"X-Forwarded-For": "127.0.0.1"},
    ):
        assert pairing_auth.is_local_admin_request() is False

    # Malicious request with X-Real-IP
    with app.test_request_context(
        "/api/pair/devices",
        environ_base={"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "127.0.0.1:5000"},
        headers={"X-Real-IP": "192.168.1.100"},
    ):
        assert pairing_auth.is_local_admin_request() is False

    # Malicious request with X-Forwarded-Prefix
    with app.test_request_context(
        "/api/pair/devices",
        environ_base={"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "127.0.0.1:5000"},
        headers={"X-Forwarded-Prefix": "/proxy"},
    ):
        assert pairing_auth.is_local_admin_request() is False

    # Malicious request with X-Forwarded-Port
    with app.test_request_context(
        "/api/pair/devices",
        environ_base={"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "127.0.0.1:5000"},
        headers={"X-Forwarded-Port": "443"},
    ):
        assert pairing_auth.is_local_admin_request() is False

    # Malicious request with cross-site Sec-Fetch-Site
    with app.test_request_context(
        "/api/pair/devices",
        environ_base={"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "127.0.0.1:5000"},
        headers={"Sec-Fetch-Site": "cross-site"},
    ):
        assert pairing_auth.is_local_admin_request() is False

    # Malicious request with external Origin
    with app.test_request_context(
        "/api/pair/devices",
        environ_base={"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "127.0.0.1:5000"},
        headers={"Origin": "https://evil.com"},
    ):
        assert pairing_auth.is_local_admin_request() is False


def test_legacy_pairing_migration_and_cookie_csrf(tmp_path, monkeypatch):
    pair_file = tmp_path / "paired_devices.json"
    legacy_file = tmp_path / "legacy_paired_device.json"
    monkeypatch.setattr(pairing_auth, "PAIRING_FILE", pair_file)
    monkeypatch.setattr(pairing_auth, "LEGACY_PAIRING_FILE", legacy_file)

    # Create legacy single-device pairing file
    legacy_token = "legacy_token_secret_abc123"
    legacy_data = {"device_id": "phone_old_1", "token": legacy_token}
    legacy_file.write_text(json.dumps(legacy_data), encoding="utf-8")

    client = app.test_client()

    # 1. Device can authenticate with migrated legacy token
    r = client.get(
        "/api/tasks",
        environ_base={"REMOTE_ADDR": "192.168.1.80"},
        headers={"Authorization": f"Bearer {legacy_token}"},
    )
    assert r.status_code == 200
    assert r.get_json()["principal_id"]

    # 2. Cookie authentication works for same-origin
    client.set_cookie("aidelink_token", legacy_token, domain="192.168.1.80")
    r_cookie_ok = client.get(
        "/api/tasks",
        environ_base={"REMOTE_ADDR": "192.168.1.80", "HTTP_HOST": "192.168.1.80:5000"},
        headers={"Host": "192.168.1.80:5000", "Origin": "http://192.168.1.80:5000"},
    )
    assert r_cookie_ok.status_code == 200

    # 3. CSRF attack: Cross-origin request using cookie is rejected with 403
    r_cookie_evil = client.get(
        "/api/tasks",
        environ_base={"REMOTE_ADDR": "192.168.1.80", "HTTP_HOST": "192.168.1.80:5000"},
        headers={"Origin": "https://evil-attacker.com"},
    )
    assert r_cookie_evil.status_code == 403

    # 4. Cross-site Sec-Fetch-Site with cookie is rejected with 403
    r_fetch_site = client.get(
        "/api/tasks",
        environ_base={"REMOTE_ADDR": "192.168.1.80", "HTTP_HOST": "192.168.1.80:5000"},
        headers={"Host": "192.168.1.80:5000", "Sec-Fetch-Site": "cross-site"},
    )
    assert r_fetch_site.status_code == 403


def test_sse_revocation_stops_subsequent_chunks(tmp_path, monkeypatch):
    pair_file = tmp_path / "paired_devices.json"
    legacy_file = tmp_path / "legacy_paired_device.json"
    monkeypatch.setattr(pairing_auth, "PAIRING_FILE", pair_file)
    monkeypatch.setattr(pairing_auth, "LEGACY_PAIRING_FILE", legacy_file)

    token = "test_stream_token_12345"
    th = pairing_auth._hash_token(token)
    principal_id = "dev_stream_test"
    store = {
        "paired_devices": {
            th: {"principal_id": principal_id, "device_id": "stream_phone", "paired_at": 100, "last_seen": 100}
        },
        "pending_requests": {},
    }
    pairing_auth._write_pairing_store(store)

    client = app.test_client()

    # 1. Connect remote client to SSE stream
    r = client.get(
        "/api/mock_stream",
        environ_base={"REMOTE_ADDR": "192.168.1.80", "HTTP_HOST": "192.168.1.80:5000"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 200
    assert r.mimetype == "text/event-stream"

    stream_iter = iter(r.response)
    # Chunk 0 received successfully
    chunk0 = next(stream_iter)
    assert b"chunk_0" in chunk0

    # 2. Administrator revokes device authorization while stream is still open
    store["paired_devices"].clear()
    pairing_auth._write_pairing_store(store)

    # 3. Next iteration detects revocation and immediately terminates stream
    remaining_chunks = list(stream_iter)
    assert len(remaining_chunks) == 0  # Chunks 1, 2, 3, 4 are withheld!

    # 4. Repeat for browser client with Origin header (both native and web long streams verified)
    pairing_auth._write_pairing_store({
        "paired_devices": {th: {"principal_id": principal_id, "device_id": "browser_pwa", "paired_at": 100, "last_seen": 100}},
        "pending_requests": {},
    })
    r_browser = client.get(
        "/api/mock_stream",
        environ_base={"REMOTE_ADDR": "192.168.1.80", "HTTP_HOST": "192.168.1.80:5000"},
        headers={"Host": "192.168.1.80:5000", "Origin": "http://192.168.1.80:5000", "Authorization": f"Bearer {token}"},
    )
    assert r_browser.status_code == 200
    browser_iter = iter(r_browser.response)
    assert b"chunk_0" in next(browser_iter)
    pairing_auth._write_pairing_store({"paired_devices": {}, "pending_requests": {}})
    assert len(list(browser_iter)) == 0


def test_trusted_extension_local_integration_and_remote_rejection(tmp_path, monkeypatch):
    pair_file = tmp_path / "paired_devices.json"
    legacy_file = tmp_path / "legacy_paired_device.json"
    monkeypatch.setattr(pairing_auth, "PAIRING_FILE", pair_file)
    monkeypatch.setattr(pairing_auth, "LEGACY_PAIRING_FILE", legacy_file)

    ext_id = "trusted_locator_ext_123"
    monkeypatch.setattr("config.load_settings", lambda: {"trusted_extension_ids": [ext_id]})

    client = app.test_client()

    # 1. Local loopback request from explicitly trusted extension succeeds without Bearer token
    r_local_ext = client.get(
        "/api/tasks",
        environ_base={"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "localhost:5000"},
        headers={
            "Host": "localhost:5000",
            "Origin": f"chrome-extension://{ext_id}",
            "Sec-Fetch-Site": "cross-site",
        },
    )
    assert r_local_ext.status_code == 200

    # 2. Local loopback request from unknown/untrusted extension is rejected with 403
    r_untrusted_ext = client.get(
        "/api/tasks",
        environ_base={"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "localhost:5000"},
        headers={
            "Host": "localhost:5000",
            "Origin": "chrome-extension://malicious_unknown_ext",
            "Sec-Fetch-Site": "cross-site",
        },
    )
    assert r_untrusted_ext.status_code == 403

    # 3. Remote request claiming trusted extension Origin is NOT local admin (requires pairing)
    r_remote_ext = client.get(
        "/api/tasks",
        environ_base={"REMOTE_ADDR": "192.168.1.80", "HTTP_HOST": "192.168.1.80:5000"},
        headers={
            "Host": "192.168.1.80:5000",
            "Origin": f"chrome-extension://{ext_id}",
        },
    )
    assert r_remote_ext.status_code == 401
    assert r_remote_ext.get_json()["requires_pairing"] is True

    # 4. Forwarded request on loopback with trusted extension Origin is treated as remote
    r_forwarded_ext = client.get(
        "/api/tasks",
        environ_base={"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "localhost:5000"},
        headers={
            "Host": "localhost:5000",
            "Origin": f"chrome-extension://{ext_id}",
            "X-Forwarded-For": "203.0.113.195",
        },
    )
    assert r_forwarded_ext.status_code == 401


@pytest.mark.parametrize("headers", [
    {"X-Forwarded-Prefix": ""},
    {"Sec-Fetch-Site": "same-site"},
])
def test_empty_forwarding_and_other_localhost_site_are_not_admin(clean_pairing_file, headers):
    response = app.test_client().get('/api/tasks', base_url='http://127.0.0.1:5000',
                                     environ_base={'REMOTE_ADDR': '127.0.0.1'}, headers=headers)
    assert response.status_code == 401


def test_pair_input_bounds_and_save_failure_do_not_grant_access(clean_pairing_file, monkeypatch):
    client = app.test_client()
    remote = {'environ_base': {'REMOTE_ADDR': '192.0.2.30'}}
    assert client.post('/api/pair', json=['invalid'], **remote).status_code == 400
    assert client.post('/api/pair', json={'client_secret': {'invalid': True}}, **remote).status_code == 400
    assert client.post('/api/pair', json={'device_name': 'x' * 9000}, **remote).status_code == 413
    monkeypatch.setattr(pairing_auth, '_write_pairing_store', lambda store: False)
    assert client.post('/api/pair', json={'client_secret': 'a' * 64}, **remote).status_code == 500
    assert client.get('/api/tasks', **remote).status_code == 401
