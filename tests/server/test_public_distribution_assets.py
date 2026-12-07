"""公开分发用的离线资源与安装平台门禁检查。

只做静态文件断言：不启动服务、不安装、不联网下载。
"""

import hashlib
import re
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
VENDOR_DIR = REPO_ROOT / "server" / "static" / "vendor" / "qrcodejs"
VENDOR_JS = VENDOR_DIR / "qrcode.min.js"
VENDOR_LICENSE = VENDOR_DIR / "LICENSE"
VENDOR_SOURCE = VENDOR_DIR / "SOURCE.md"
TEMPLATES_DIR = REPO_ROOT / "server" / "templates"
DASHBOARD_HTML = TEMPLATES_DIR / "dashboard.html"
INSTALLER_ISS = REPO_ROOT / "installer" / "AideLink.iss"

LOCAL_QR_REF = "/static/vendor/qrcodejs/qrcode.min.js"
EXTERNAL_QR_PATTERN = re.compile(r"(?i)(https?:)?//[^\"'\s>]*(qrcode|qr-code|qrcodejs)[^\"'\s>]*")

# 固定的上游构件校验值；qrcodejs 1.0.0 是 cdnjs 上该库的唯一发布版本。
EXPECTED_SHA256 = {
    "qrcode.min.js": "c541ef06327885a8415bca8df6071e14189b4855336def4f36db54bde8484f36",
    "qrcode.js": "f3f78b1fabdbaa28e135f2f46817f8ac6d19d05cde9cd6d86ee47657fcd221b1",
    "LICENSE": "aaa1f349028a59432eb00222b8ddfe4d2ccebdce04cf8348dcb8d41b7068107b",
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _setup_directives() -> dict:
    directives = {}
    in_setup = False
    for raw in INSTALLER_ISS.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("["):
            in_setup = line.lower() == "[setup]"
            continue
        if not in_setup or line.startswith(";") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        directives[key.strip().lower()] = value.strip()
    return directives


def test_vendored_qrcode_library_ships_with_the_repo():
    assert VENDOR_JS.is_file(), "本地二维码库缺失"
    assert VENDOR_JS.stat().st_size > 0
    source = VENDOR_JS.read_text(encoding="utf-8")
    assert "QRCode" in source
    assert "QRCode.CorrectLevel" in source
    # 管理页面依赖全局 QRCode 构造函数与纠错级别常量。
    assert "CorrectLevel" in source


def test_vendored_qrcode_library_matches_pinned_upstream_checksum():
    for name, expected in EXPECTED_SHA256.items():
        path = VENDOR_DIR / name
        assert path.is_file(), f"缺少随包资源: {name}"
        assert _sha256(path) == expected, f"随包资源被修改或版本漂移: {name}"


def test_vendored_qrcode_license_is_mit():
    assert VENDOR_LICENSE.is_file(), "缺少上游许可证文件"
    text = VENDOR_LICENSE.read_text(encoding="utf-8")
    assert "MIT License" in text
    assert "davidshimjs" in text
    assert "WITHOUT WARRANTY OF ANY KIND" in text


def test_vendor_source_document_records_version_and_origin():
    assert VENDOR_SOURCE.is_file(), "缺少第三方来源/版本说明"
    text = VENDOR_SOURCE.read_text(encoding="utf-8")
    assert "1.0.0" in text
    assert "https://github.com/davidshimjs/qrcodejs" in text
    for name, expected in EXPECTED_SHA256.items():
        assert expected in text, f"来源说明缺少 {name} 的校验值"


def test_dashboard_loads_qrcode_library_from_local_static_path():
    html = DASHBOARD_HTML.read_text(encoding="utf-8")
    assert LOCAL_QR_REF in html
    # 本地引用必须能落到真实文件，避免安装后二维码静默失效。
    assert VENDOR_JS.is_file()
    assert "cdnjs.cloudflare.com" not in html


def test_templates_never_reference_external_qrcode_resources():
    for template in sorted(TEMPLATES_DIR.glob("*.html")):
        html = template.read_text(encoding="utf-8")
        assert not EXTERNAL_QR_PATTERN.search(html), f"页面仍依赖外部二维码资源: {template.name}"


def test_installer_requires_64bit_windows_10_or_newer():
    directives = _setup_directives()
    min_version = directives.get("minversion", "")
    assert min_version, "安装器未声明最低系统版本"
    major, _, minor = min_version.partition(".")
    assert (int(major), int(minor or 0)) >= (10, 0)

    allowed = " ".join(directives.get("architecturesallowed", "").lower().split())
    assert "x64compatible" in allowed
    assert "x86compatible" not in allowed, "不应允许 32 位 Windows"
    assert "not arm64" in allowed, "本轮不承诺 ARM 支持，必须显式拒绝 ARM64"

    install_mode = " ".join(directives.get("architecturesinstallin64bitmode", "").lower().split())
    assert install_mode == "x64compatible"


def test_installer_platform_gate_is_documented_inline():
    text = INSTALLER_ISS.read_text(encoding="utf-8")
    assert "x64compatible and not arm64" in text
    assert "MinVersion=10.0" in text

