import pytest
from fastapi.testclient import TestClient

from app import main


@pytest.fixture
def client():
    return TestClient(main.app, follow_redirects=False)


def test_login_page_has_one_logo_and_one_sign_up_link(client, fake_db):
    html = client.get("/login").text
    assert html.count('alt="Gifford Health Care"') == 1  # header only
    assert html.count('href="/signup"') == 1  # under the form only
    assert 'href="/login"' not in html  # already on the login page
    assert 'href="/about"' in html


def test_other_pages_keep_the_full_guest_header(client, fake_db):
    html = client.get("/signup").text
    assert 'href="/login"' in html and 'href="/about"' in html
