"""Every page uses the site's shared theme from main: Bootstrap, app.css, the
self-hosted Libre Franklin font, and the Gifford logo and icons.

(main's own tests/test_theme.py checks that those files exist and that app.css
loads nothing from outside. These check that our pages actually use them.)
"""

import re
from pathlib import Path
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient

from app import main

APP_DIR = Path(main.APP_DIR)
STATIC = APP_DIR / "static"
CORE = ["/static/css/bootstrap.min.css", "/static/css/app.css"]


def stylesheet_paths(html: str, host: str = "testserver") -> list[str]:
    """Paths of a page's stylesheets, in order. Fails if any is on another host."""
    paths = []
    for href in re.findall(r'<link rel="stylesheet" href="([^"]+)"', html):
        parts = urlparse(href)
        assert parts.netloc in ("", host), f"stylesheet from another host: {href}"
        paths.append(parts.path)
    return paths


@pytest.fixture(autouse=True)
def _home_without_sql_server(monkeypatch):
    # Like tests/test_home.py: the home page's one query is SQL Server syntax, so stub it.
    monkeypatch.setattr(
        main, "get_first_department", lambda: {"department_id": 1, "name": "Synthetic"}
    )


@pytest.fixture
def signed_in(fake_db):
    admin = fake_db.add_user("a@example.test", "Synthetic Admin", role="Superadmin")
    client = TestClient(main.app, follow_redirects=False)
    client.cookies.set("session", fake_db.start_session(admin))
    return client


def test_the_old_navy_look_is_gone():
    assert not (STATIC / "css" / "banking.css").exists()
    assert not (APP_DIR / "templates" / "bank_base.html").exists()
    for template in (APP_DIR / "templates").glob("*.html"):
        text = template.read_text()
        assert "banking" not in text and "bank_base" not in text, template.name


@pytest.mark.parametrize("path", ["/", "/login", "/signup"])
def test_public_pages_load_bootstrap_then_app_css(path):
    html = TestClient(main.app).get(path).text
    assert stylesheet_paths(html) == CORE


def test_dashboard_and_approval_pages_add_only_dashboard_css(signed_in):
    for path in ("/dashboard", "/admin/users"):
        html = signed_in.get(path).text
        assert stylesheet_paths(html) == CORE + ["/static/css/dashboard.css"]


@pytest.mark.parametrize("path", ["/", "/login", "/signup"])
def test_every_page_has_the_header_logo_icons_and_font_preloads(path):
    html = TestClient(main.app).get(path).text
    assert 'class="app-header"' in html
    assert "img/gifford-logo-white.png" in html
    for icon in ("favicon.ico", "favicon-32x32.png", "apple-touch-icon.png"):
        assert f"img/{icon}" in html
    assert html.count('rel="preload" as="font"') == 2
    assert "<script" not in html.lower()


@pytest.mark.parametrize("path", ["/login", "/signup"])
def test_sign_in_pages_show_the_gifford_logo(path):
    html = TestClient(main.app).get(path).text
    assert 'class="login-logo"' in html and "img/gifford-logo.png" in html


def test_signed_in_header_has_nav_user_and_sign_out(signed_in):
    html = signed_in.get("/dashboard").text
    assert '<nav class="app-nav" aria-label="Main">' in html
    assert '<a href="/admin/users">Approve users</a>' in html
    assert '<span class="app-user-name">Synthetic Admin</span>' in html
    assert 'name="csrf_token"' in html and ">Sign out</button>" in html


def test_signed_out_header_offers_log_in_and_sign_up():
    html = TestClient(main.app).get("/login").text
    assert (
        '<a href="/login">Log in</a>' in html
        and '<a href="/signup">Sign up</a>' in html
    )
    assert "Sign out" not in html


@pytest.mark.parametrize("path", ["/", "/login", "/signup"])
def test_public_pages_use_the_themes_components(path):
    html = TestClient(main.app).get(path).text
    assert "page-title" in html
    assert 'class="card app-card' in html or "info-panel" in html


@pytest.mark.parametrize("path", ["/dashboard", "/admin/users"])
def test_signed_in_pages_use_the_themes_components(path, signed_in):
    html = signed_in.get(path).text
    assert "page-title" in html and "app-card" in html


def test_every_font_file_in_the_css_exists_and_is_served():
    client = TestClient(main.app)
    css = (STATIC / "css" / "app.css").read_text()
    urls = re.findall(r'url\("\.\./([^"]+)"\)', css)
    assert len(urls) == 4
    for url in urls:
        response = client.get(f"/static/{url}")
        assert response.status_code == 200 and response.content[:4] == b"wOF2", url


def test_dashboard_css_uses_only_the_themes_colours():
    """No new colours: every colour in dashboard.css is a variable from app.css."""
    theme = (STATIC / "css" / "app.css").read_text()
    root = theme[theme.index(":root {") : theme.index("\n}", theme.index(":root {"))]
    defined = set(re.findall(r"(--[a-z0-9-]+)\s*:", root))
    css = re.sub(
        r"/\*.*?\*/", "", (STATIC / "css" / "dashboard.css").read_text(), flags=re.S
    )
    assert not re.findall(
        r"#[0-9a-fA-F]{3,8}\b", css
    ), "colour literal in dashboard.css"
    assert not re.search(r"\b(?:rgb|rgba|hsl)\(", css)
    used = set(re.findall(r"var\((--[a-z0-9-]+)\)", css))
    assert used and used <= defined, used - defined
    assert "url(" not in css and "@import" not in css


def test_no_template_loads_anything_from_outside():
    for template in (APP_DIR / "templates").glob("*.html"):
        text = template.read_text()
        assert not re.search(r'(?:src|href)="https?://', text), template.name
        assert "googleapis" not in text and "typekit" not in text, template.name


def test_chart_palette_is_valid_unique_hex():
    from app.charts import PALETTE

    assert len(PALETTE) == len(set(PALETTE)) >= 5
    assert all(re.fullmatch(r"#[0-9a-f]{6}", c) for c in PALETTE)
