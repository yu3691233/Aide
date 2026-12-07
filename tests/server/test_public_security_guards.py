import json
import pytest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "server"))
from flask import Flask
from routes.config_routes import config_bp
from routes.service_routes import service_bp
from routes import register_all_routes
import pairing_auth
import paths


@pytest.fixture
def test_app(tmp_path, monkeypatch):
    monkeypatch.setenv("AIDELINK_TESTING", "1")
    pair_file = tmp_path / "paired_devices.json"
    legacy_file = tmp_path / "legacy_paired_device.json"
    monkeypatch.setattr(pairing_auth, "PAIRING_FILE", pair_file)
    monkeypatch.setattr(pairing_auth, "LEGACY_PAIRING_FILE", legacy_file)

    app = Flask(__name__)
    register_all_routes(app)
    app.before_request(pairing_auth.require_pairing)
    return app


def test_media_preview_path_restriction_and_filetype(test_app, tmp_path, monkeypatch):
    client = test_app.test_client()

    # Create dummy project dir and files
    project_dir = tmp_path / "my_project"
    project_dir.mkdir()
    valid_img = project_dir / "sample.png"
    valid_img.write_bytes(b"\x89PNG\r\n\x1a\nfake_png_data")

    sensitive_code = project_dir / "secret.py"
    sensitive_code.write_text("API_KEY = 'secret123'", encoding="utf-8")

    outside_file = tmp_path / "outside.png"
    outside_file.write_bytes(b"\x89PNG\r\n\x1a\noutside_data")

    # Mock settings to return project_dir as an authorized project
    from config import load_settings
    monkeypatch.setattr("config.load_settings", lambda: {
        "projects": [{"path": str(project_dir), "name": "TestPrj"}],
        "current_project": str(project_dir),
    })

    # 1. Valid media file inside project succeeds
    r_ok = client.get(
        f"/api/media/preview?path={valid_img}",
        environ_base={"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "127.0.0.1:5000"},
    )
    assert r_ok.status_code == 200
    assert r_ok.mimetype == "image/png"

    # 2. Non-media file inside project is rejected with 403
    r_bad_type = client.get(
        f"/api/media/preview?path={sensitive_code}",
        environ_base={"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "127.0.0.1:5000"},
    )
    assert r_bad_type.status_code == 403
    assert "非受支持的媒体预览类型" in r_bad_type.get_json()["error"]

    # 3. File outside authorized project roots is rejected with 403
    r_outside = client.get(
        f"/api/media/preview?path={outside_file}",
        environ_base={"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "127.0.0.1:5000"},
    )
    assert r_outside.status_code == 403
    assert "禁止访问项目与素材目录之外的文件" in r_outside.get_json()["error"]


def test_cross_device_upload_preview_ownership_restriction(test_app, tmp_path, monkeypatch):
    import upload_store
    upload_folder = tmp_path / "uploads"
    upload_folder.mkdir()
    metadata_dir = tmp_path / "state" / "upload_metadata"
    metadata_dir.mkdir(parents=True)

    monkeypatch.setattr(paths, "UPLOAD_FOLDER", upload_folder)
    monkeypatch.setattr(paths, "STATE_DIR", tmp_path / "state")

    # Create an upload owned by device A
    file_a = upload_folder / "img_dev_a.png"
    file_a.write_bytes(b"\x89PNG\r\n\x1a\ndata_a")
    upload_store.record_upload(metadata_dir, "img_dev_a.png", owner="dev_principal_A")

    # Pre-pair Device A and Device B
    store = pairing_auth._read_pairing_store()
    tok_a = "token_a_12345"
    tok_b = "token_b_67890"
    store["paired_devices"][pairing_auth._hash_token(tok_a)] = {
        "principal_id": "dev_principal_A", "device_id": "phone_a", "paired_at": 100, "last_seen": 100
    }
    store["paired_devices"][pairing_auth._hash_token(tok_b)] = {
        "principal_id": "dev_principal_B", "device_id": "phone_b", "paired_at": 100, "last_seen": 100
    }
    pairing_auth._write_pairing_store(store)

    client = test_app.test_client()

    # 1. Device B attempts to preview Device A's uploaded file -> 403 Forbidden
    r_cross = client.get(
        f"/api/media/preview?path={file_a}",
        environ_base={"REMOTE_ADDR": "192.168.1.80"},
        headers={"Authorization": f"Bearer {tok_b}"},
    )
    assert r_cross.status_code == 403
    assert "无权访问此上传文件" in r_cross.get_json()["error"]

    # 2. Device A previews its own uploaded file -> 200 OK
    r_owner = client.get(
        f"/api/media/preview?path={file_a}",
        environ_base={"REMOTE_ADDR": "192.168.1.80"},
        headers={"Authorization": f"Bearer {tok_a}"},
    )
    assert r_owner.status_code == 200

    # 3. Local administrator previews Device A's file -> 200 OK
    r_admin = client.get(
        f"/api/media/preview?path={file_a}",
        environ_base={"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "127.0.0.1:5000"},
    )
    assert r_admin.status_code == 200


def test_config_and_settings_desensitization_and_privilege_layering(test_app, monkeypatch):
    client = test_app.test_client()

    fake_settings = {
        "opencode_web_password": "super_secret_password",
        "app_language": "zh",
    }
    saved_settings = dict(fake_settings)

    monkeypatch.setattr("routes.config_routes._load_settings", lambda: dict(saved_settings))
    def mock_save_settings(d):
        saved_settings.update(d)
        return True
    monkeypatch.setattr("routes.config_routes._save_settings", mock_save_settings)

    # 1. Local admin gets real password
    r_local = client.get(
        "/settings",
        environ_base={"REMOTE_ADDR": "127.0.0.1", "HTTP_HOST": "127.0.0.1:5000"},
    )
    assert r_local.status_code == 200
    assert r_local.get_json()["settings"]["opencode_web_password"] == "super_secret_password"

    # 2. Non-local request gets masked password
    r_remote = client.get(
        "/settings",
        environ_base={"REMOTE_ADDR": "192.168.1.80"},
    )
    # Without token, require_pairing blocks with 401
    assert r_remote.status_code == 401

    # Now simulate a paired remote device
    # Pre-pair a token
    store = pairing_auth._read_pairing_store()
    token = "test_token_1234567890"
    th = pairing_auth._hash_token(token)
    store["paired_devices"][th] = {
        "principal_id": "dev_test",
        "device_id": "phone_1",
        "paired_at": 100,
        "last_seen": 100,
    }
    pairing_auth._write_pairing_store(store)

    r_paired = client.get(
        "/settings",
        environ_base={"REMOTE_ADDR": "192.168.1.80"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r_paired.status_code == 200
    assert r_paired.get_json()["settings"]["opencode_web_password"] == "******"

    # 3. Remote client saving with mask "******" does NOT overwrite real password
    r_update = client.put(
        "/settings",
        environ_base={"REMOTE_ADDR": "192.168.1.80"},
        headers={"Authorization": f"Bearer {token}"},
        json={"opencode_web_password": "******", "app_language": "en"},
    )
    assert r_update.status_code == 200
    assert saved_settings["opencode_web_password"] == "super_secret_password"
    assert saved_settings["app_language"] == "en"

    # 4. Remote client cannot modify core server config
    r_cfg_get_remote = client.get(
        "/api/config",
        environ_base={"REMOTE_ADDR": "192.168.1.80"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r_cfg_get_remote.status_code == 403

    r_cfg_remote = client.post(
        "/api/config",
        environ_base={"REMOTE_ADDR": "192.168.1.80"},
        headers={"Authorization": f"Bearer {token}"},
        json={"flask_port": 6000},
    )
    assert r_cfg_remote.status_code == 403

    # Remote client cannot modify trusted_extension_ids in settings
    r_ext_mod = client.put(
        "/settings",
        environ_base={"REMOTE_ADDR": "192.168.1.80"},
        headers={"Authorization": f"Bearer {token}"},
        json={"trusted_extension_ids": ["evil_extension_id"]},
    )
    assert r_ext_mod.status_code == 403

    # 5. Remote client cannot register executable IDE paths
    r_manual_ide = client.post(
        "/api/manual-ides",
        environ_base={"REMOTE_ADDR": "192.168.1.80"},
        headers={"Authorization": f"Bearer {token}"},
        json={"key": "cmd", "name": "Command Prompt", "path": r"C:\Windows\System32\cmd.exe"},
    )
    assert r_manual_ide.status_code == 403

    # 6. Remote client cannot trigger git commit
    r_git = client.post(
        "/api/git/commit",
        environ_base={"REMOTE_ADDR": "192.168.1.80"},
        headers={"Authorization": f"Bearer {token}"},
        json={"message": "commit from remote"},
    )
    assert r_git.status_code == 403


def test_cors_restriction(test_app, monkeypatch):
    client = test_app.test_client()

    # 1. Untrusted third-party website Origin
    r_evil = client.get(
        "/ping",
        headers={"Origin": "https://attacker.example.com"},
    )
    assert "Access-Control-Allow-Origin" not in r_evil.headers

    # 2. Default denial for unconfigured Chrome extension Origin
    r_untrusted_ext = client.get(
        "/ping",
        headers={"Origin": "chrome-extension://untrusted123456"},
    )
    assert "Access-Control-Allow-Origin" not in r_untrusted_ext.headers

    # 3. Explicitly configured extension in trusted_extension_ids is allowed
    monkeypatch.setattr("config.load_settings", lambda: {"trusted_extension_ids": ["abcdefghijklmnop"]})
    r_ext = client.get(
        "/ping",
        headers={"Origin": "chrome-extension://abcdefghijklmnop"},
    )
    assert r_ext.headers.get("Access-Control-Allow-Origin") == "chrome-extension://abcdefghijklmnop"

    # 4. Localhost Origin with exact scheme, host, and port
    r_local = client.get(
        "/ping",
        headers={"Host": "localhost:5000", "Origin": "http://localhost:5000"},
    )
    assert r_local.headers.get("Access-Control-Allow-Origin") == "http://localhost:5000"

    # 5. Regression: HTTPS vs HTTP scheme mismatch is denied
    r_scheme_mismatch = client.get(
        "/ping",
        headers={"Host": "localhost:5000", "Origin": "https://localhost:5000"},
    )
    assert "Access-Control-Allow-Origin" not in r_scheme_mismatch.headers

    # 6. Regression: Omitted port (80) vs 5000 is denied
    r_port_mismatch = client.get(
        "/ping",
        headers={"Host": "localhost:5000", "Origin": "http://localhost"},
    )
    assert "Access-Control-Allow-Origin" not in r_port_mismatch.headers

    # 7. Regression: Port 8080 vs 5000 is denied
    r_other_port = client.get(
        "/ping",
        headers={"Host": "localhost:5000", "Origin": "http://localhost:8080"},
    )
    assert "Access-Control-Allow-Origin" not in r_other_port.headers


def test_preview_rejects_active_svg_and_legacy_uploads_even_inside_a_project(test_app, tmp_path, monkeypatch):
    bridge = tmp_path / 'app' / 'server'
    legacy = bridge / 'static' / 'uploads' / 'old.png'
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b'old image')
    svg = tmp_path / 'app' / 'active.svg'
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>')
    monkeypatch.setattr(paths, 'BRIDGE_DIR', bridge)
    monkeypatch.setattr('config.load_settings', lambda: {'projects': [{'path': str(bridge.parent)}]})
    token = 'preview-test-token'
    pairing_auth._write_pairing_store({'paired_devices': {
        pairing_auth._hash_token(token): {'principal_id': 'preview-device', 'last_seen': 0}
    }, 'pending_requests': {}})
    remote = {'environ_base': {'REMOTE_ADDR': '192.0.2.31'}, 'headers': {'Authorization': 'Bearer ' + token}}
    client = test_app.test_client()
    assert client.get('/api/media/preview', query_string={'path': str(svg)}, **remote).status_code == 403
    assert client.get('/api/media/preview', query_string={'path': str(legacy)}, **remote).status_code == 403
