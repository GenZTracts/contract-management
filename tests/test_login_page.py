from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main


CSS_DIR = Path(__file__).parent.parent / "app" / "static" / "css"


@pytest.fixture
def client():
    return TestClient(main.app, follow_redirects=False)


def test_login_page_has_one_logo_and_no_sign_up_link(client, fake_db):
    html = client.get("/login").text
    assert html.count('alt="Gifford Health Care"') == 1  # header only
    assert 'href="/signup"' not in html  # new users are made by a User Admin
    assert 'href="/login"' not in html  # already on the login page
    assert 'href="/about"' not in html  # there is no About page yet


@pytest.mark.parametrize("path", ["/signup", "/request-access", "/approvals"])
def test_sign_up_and_account_request_pages_are_gone(client, fake_db, path):
    assert client.get(path).status_code == 404
    assert client.post(path, data={"email": "a@example.test"}).status_code == 404


def test_no_page_links_to_sign_up_or_account_requests(client, fake_db):
    guest = client.get("/login").text
    assert "/signup" not in guest and "/approvals" not in guest
    uid = fake_db.add_user("a@example.test", role="User Admin", department=None)
    client.cookies.set("session", fake_db.start_session(uid))
    for path in ("/", "/admin/users"):
        page = client.get(path).text
        assert "/signup" not in page and "/approvals" not in page
        assert "Account requests" not in page


# --- the new layout ----------------------------------------------------------------------------


def test_login_page_has_the_requested_layout_pieces(client, fake_db):
    html = client.get("/login").text
    assert "Welcome back" in html and "Every contract, in one place." in html
    assert "Work email" in html and 'placeholder="name@yourorganization.org"' in html
    assert 'placeholder="Enter your password"' in html
    assert html.count("<li>") == 4  # the four ticks
    assert "<svg" in html  # the illustration, drawn inline (no image service)
    assert "Authorized users only. Activity on this system may be monitored." in html
    assert "Forgot password?" in html and "Contact IT support" in html
    assert "Request access" not in html and "Need an account" not in html


def test_show_password_works_without_javascript(client, fake_db):
    html = client.get("/login").text
    assert "<script" not in html.lower() and "onclick" not in html.lower()
    # A hidden tick box and a label do the toggling (see banking.css).
    assert 'id="show-password"' in html and 'for="show-password"' in html
    assert 'name="password"' in html and 'autocomplete="current-password"' in html


def test_footer_has_copyright_and_the_disclaimer(client, fake_db):
    html = client.get("/login").text
    assert "Contract Management" in html and "&copy;" in html
    for label in ("Privacy", "Accessibility"):  # no pages for these yet
        assert label not in html
    assert "Student project using sample data. Not an official Gifford" in html


def test_it_support_stays_plain_text_until_an_address_is_set(
    client, fake_db, monkeypatch
):
    monkeypatch.delenv("IT_SUPPORT_URL", raising=False)
    plain = client.get("/login").text
    assert 'href="mailto' not in plain and ">Contact IT support</a>" not in plain
    monkeypatch.setenv("IT_SUPPORT_URL", "mailto:helpdesk@example.test")
    linked = client.get("/login").text
    assert 'href="mailto:helpdesk@example.test">Contact IT support</a>' in linked


@pytest.mark.parametrize(
    "bad",
    ["javascript:alert(1)", "data:text/html,hi", "//evil.example.test", "ftp://x", ""],
)
def test_only_web_and_email_addresses_become_links(client, fake_db, monkeypatch, bad):
    monkeypatch.setenv("IT_SUPPORT_URL", bad)
    html = client.get("/login").text
    assert "javascript:" not in html and "data:text" not in html
    assert ">Contact IT support</a>" not in html


def test_email_and_password_fields_have_decorative_icons(client, fake_db):
    html = client.get("/login").text
    assert html.count('class="field-icon"') == 2
    for icon in html.split('class="field-icon"')[1:]:  # not read aloud
        assert 'aria-hidden="true"' in icon.split(">")[0]
    assert (
        'autocomplete="username"' in html and 'autocomplete="current-password"' in html
    )


def test_motion_only_plays_when_the_visitor_has_not_asked_for_less():
    css = (CSS_DIR / "banking.css").read_text(encoding="utf-8")
    after_start = css.split("@media (prefers-reduced-motion: no-preference) {")[1]
    block = after_start.split("\n}\n")[0]
    assert "animation: rise-in" in block and "@keyframes rise-in" in block
    # Every animation lives inside that block, so reduced motion turns them all off.
    assert css.count("animation:") == block.count("animation:")


def test_password_toggle_names_the_current_state(client, fake_db):
    html = client.get("/login").text
    assert ">Hidden</span>" in html and ">Showing</span>" in html
    assert "pw-eye-off" in html and "pw-eye-on" in html  # slashed eye / plain eye
    assert ">Show</span>" not in html and ">Hide</span>" not in html
