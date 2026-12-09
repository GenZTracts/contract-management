"""The project's own stylesheets and self-hosted font files.

The app must run inside the hospital's network with no outside services, so the
font is files in app/static/fonts and the CSS only ever points at local files.
"""

import re
from pathlib import Path
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient

from app import main

STATIC = Path(main.APP_DIR) / "static"
CSS = STATIC / "css" / "banking.css"
WEIGHTS = (400, 500, 600, 700)


BOOTSTRAP_THEN_BANKING = ["/static/css/bootstrap.min.css", "/static/css/banking.css"]


def stylesheet_paths(html: str, host: str = "testserver") -> list[str]:
    """Paths of the page's stylesheets, in order. Fails if any is on another host."""
    paths = []
    for href in re.findall(r'<link rel="stylesheet" href="([^"]+)"', html):
        parts = urlparse(href)
        assert parts.netloc in ("", host), f"stylesheet from another host: {href}"
        paths.append(parts.path)
    return paths


def css_text() -> str:
    return CSS.read_text(encoding="utf-8")


@pytest.mark.parametrize("weight", WEIGHTS)
def test_font_files_exist_and_are_real_woff2(weight):
    data = (STATIC / "fonts" / f"LibreFranklin-{weight}.woff2").read_bytes()
    assert data[:4] == b"wOF2" and len(data) > 5_000


def test_font_license_ships_with_the_files():
    text = (STATIC / "fonts" / "OFL.txt").read_text(encoding="utf-8")
    assert "SIL Open Font License" in text


def test_every_weight_is_declared_and_points_at_an_existing_file():
    css = css_text()
    for weight in WEIGHTS:
        rule = re.search(
            rf'@font-face\s*\{{[^}}]*font-family:\s*"Libre Franklin";'
            rf"[^}}]*font-weight:\s*{weight};[^}}]*url\(\"([^\"]+)\"\)",
            css,
        )
        assert rule, f"no @font-face for weight {weight}"
        assert (CSS.parent / rule.group(1)).resolve().is_file(), rule.group(1)


def test_css_points_only_at_local_files():
    urls = re.findall(r"url\(\s*[\"']?([^\"')]+)", css_text())
    assert urls, "expected the @font-face urls"
    for url in urls:
        assert not re.match(r"(https?:)?//", url), f"external url: {url}"
    assert "@import" not in css_text()


def test_body_text_uses_the_font_with_system_fallbacks():
    css = css_text()
    font = re.search(r"--font:\s*([^;]+);", css).group(1)
    assert font.startswith('"Libre Franklin",')
    assert "system-ui" in font and font.rstrip().endswith("sans-serif")
    assert re.search(r"body\s*\{[^}]*font-family:\s*var\(--font\)", css)
    assert "--bs-body-font-family: var(--font)" in css  # Bootstrap text too


def test_server_serves_the_stylesheets_and_fonts():
    client = TestClient(main.app)
    for path in ("css/bootstrap.min.css", "css/banking.css"):
        assert client.get(f"/static/{path}").status_code == 200
    font = client.get("/static/fonts/LibreFranklin-400.woff2")
    assert font.status_code == 200 and font.content[:4] == b"wOF2"


@pytest.mark.parametrize("path", ["/login", "/signup"])
def test_pages_load_bootstrap_then_banking_css_from_this_server(path):
    html = TestClient(main.app).get(path).text
    assert stylesheet_paths(html) == BOOTSTRAP_THEN_BANKING


def test_dashboard_and_admin_pages_use_the_same_stylesheets(fake_db):
    admin = fake_db.add_user("a@example.test", "Synthetic Admin", role="Superadmin")
    client = TestClient(main.app, follow_redirects=False)
    client.cookies.set("session", fake_db.start_session(admin))
    for path in ("/dashboard", "/admin/users"):
        html = client.get(path).text
        assert stylesheet_paths(html) == BOOTSTRAP_THEN_BANKING
        assert "<script" not in html.lower()
