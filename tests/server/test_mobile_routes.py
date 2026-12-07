"""Exercise the mobile blueprint without starting bridge services or real tasks."""

import sys
from pathlib import Path

import pytest
from flask import Flask
from PIL import Image

SERVER_DIR = Path(__file__).resolve().parents[2] / "server"
sys.path.insert(0, str(SERVER_DIR))
from routes.mobile_routes import mobile_bp


@pytest.fixture
def client():
    app = Flask(__name__, template_folder=str(SERVER_DIR / "templates"), static_folder=str(SERVER_DIR / "static"))
    app.register_blueprint(mobile_bp)
    app.add_url_rule("/", view_func=lambda: "desktop panel")
    return app.test_client()


@pytest.mark.parametrize("device", ["iPhone", "iPad", "Android", "iPod"])
def test_phone_entry_redirects_to_canonical_mobile_url(client, device):
    response = client.get("/", headers={"User-Agent": f"Mozilla/5.0 ({device})"})
    assert response.status_code == 302
    assert response.headers["Location"] == "/mobile/"
    assert response.headers["Cache-Control"] == "no-store"
    assert "User-Agent" in response.headers["Vary"]


def test_explicit_desktop_and_other_routes_are_preserved(client):
    assert client.get("/?desktop=1", headers={"User-Agent": "iPhone"}).data == b"desktop panel"
    desktop = client.get("/", headers={"User-Agent": "Windows NT"})
    assert desktop.data == b"desktop panel"
    assert "User-Agent" in desktop.headers["Vary"]
    assert client.get("/missing", headers={"User-Agent": "iPhone"}).status_code == 404


def test_mobile_shell_has_install_metadata_and_local_assets(client):
    response = client.get("/mobile/", headers={"User-Agent": "iPhone"})
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'viewport-fit=cover' in html
    assert 'apple-mobile-web-app-capable' in html
    assert '/mobile/manifest.webmanifest' in html
    assert '/static/mobile/icon-180.png' in html
    assert 'https://cdn.' not in html
    assert client.get('/mobile').status_code == 308


def test_manifest_scope_and_icons_are_usable(client):
    response = client.get("/mobile/manifest.webmanifest")
    assert response.mimetype == "application/manifest+json"
    manifest = response.get_json()
    assert manifest["display"] == "standalone"
    assert manifest["scope"] == manifest["start_url"] == manifest["id"] == "/mobile/"
    for icon in manifest["icons"]:
        result = client.get(icon["src"])
        assert result.status_code == 200
        with Image.open(SERVER_DIR / icon["src"].removeprefix('/')) as image:
            assert f"{image.width}x{image.height}" == icon["sizes"]


def test_service_worker_is_revalidated_and_cannot_control_desktop(client):
    response = client.get("/mobile/sw.js")
    assert response.status_code == 200
    assert response.mimetype == "application/javascript"
    assert response.headers["Service-Worker-Allowed"] == "/mobile/"
    assert response.headers["Cache-Control"] == "no-cache"
