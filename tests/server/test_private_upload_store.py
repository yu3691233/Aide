import io
from pathlib import Path
import sys

import pytest
from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "server"))
from upload_store import authorized_upload, cleanup_uploads, record_upload


def test_download_requires_owner_or_local_admin(tmp_path):
    uploads, metadata = tmp_path / "uploads", tmp_path / "metadata"
    uploads.mkdir()
    file = uploads / "unique_notes.txt"
    file.write_text("private attachment")
    record_upload(metadata, file.name, "device-a", now=100)
    assert authorized_upload(uploads, metadata, file.name, "device-a") == file
    assert authorized_upload(uploads, metadata, file.name, "device-b") is None
    assert authorized_upload(uploads, metadata, file.name, None) is None
    assert authorized_upload(uploads, metadata, file.name, None, local_admin=True) == file
    assert authorized_upload(uploads, metadata, "../unique_notes.txt", "device-a") is None


def test_unowned_legacy_upload_is_local_only(tmp_path):
    file = tmp_path / "legacy.txt"
    file.write_text("legacy")
    assert authorized_upload(tmp_path, tmp_path / "metadata", file.name, "device-a") is None
    assert authorized_upload(tmp_path, tmp_path / "metadata", file.name, None, local_admin=True) == file


def test_cleanup_is_preview_by_default_and_preserves_references(tmp_path):
    uploads, metadata = tmp_path / "uploads", tmp_path / "metadata"
    uploads.mkdir()
    for name in ("expired.txt", "referenced.txt", "recent.txt", "legacy.txt"):
        (uploads / name).write_text(name)
    for name in ("expired.txt", "referenced.txt"):
        record_upload(metadata, name, "device-a", now=1)
    record_upload(metadata, "recent.txt", "device-a", now=1000000)
    reference = tmp_path / "tasks.json"
    reference.write_text('[{"text":"/uploads/referenced.txt"}]')
    result = cleanup_uploads(uploads, metadata, [reference], older_than_days=1, now=1000001)
    assert result["dry_run"] is True
    assert result["files"] == ["expired.txt"]
    assert (uploads / "expired.txt").exists()
    cleanup_uploads(uploads, metadata, [reference], older_than_days=1, dry_run=False, now=1000001)
    assert not (uploads / "expired.txt").exists()
    for name in ("referenced.txt", "recent.txt", "legacy.txt"):
        assert (uploads / name).exists()


@pytest.mark.parametrize("days", [0, -1, True, "30", 3651])
def test_cleanup_rejects_invalid_retention(tmp_path, days):
    with pytest.raises(ValueError):
        cleanup_uploads(tmp_path, tmp_path / "metadata", [], older_than_days=days)


def test_upload_route_prevents_collisions_and_serves_active_content_as_attachment(tmp_path, monkeypatch):
    import pairing_auth
    from routes import phone_routes

    monkeypatch.setattr(pairing_auth, "is_local_admin_request", lambda: True, raising=False)
    monkeypatch.setattr(pairing_auth, "authenticated_device_id", lambda: None, raising=False)
    monkeypatch.setattr(phone_routes, "UPLOAD_FOLDER", tmp_path / "uploads")
    monkeypatch.setattr(phone_routes, "STATE_DIR", tmp_path / "state")
    app = Flask(__name__)
    app.register_blueprint(phone_routes.phone_bp)
    client = app.test_client()
    first = client.post("/upload", data={"file": (io.BytesIO(b"<script>window.test=1</script>"), "sample.html")})
    second = client.post("/upload", data={"file": (io.BytesIO(b"second"), "sample.html")})
    assert first.status_code == second.status_code == 200
    assert first.json["url"] != second.json["url"]
    result = client.get(first.json["url"])
    assert result.status_code == 200
    assert result.headers["Content-Disposition"].startswith("attachment;")
    assert result.headers["X-Content-Type-Options"] == "nosniff"
    assert "sandbox" in result.headers["Content-Security-Policy"]
    monkeypatch.setattr(pairing_auth, "is_local_admin_request", lambda: False)
    monkeypatch.setattr(pairing_auth, "authenticated_device_id", lambda: "other-device")
    assert client.get(first.json["url"]).status_code == 404
