import pytest
from fastapi.testclient import TestClient

from app import main


@pytest.fixture
def client():
    return TestClient(main.app, follow_redirects=False)


def test_login_page_has_one_logo_and_no_sign_up_link(client, fake_db):
    html = client.get("/login").text
    assert html.count('alt="Gifford Health Care"') == 1  # header only
    assert 'href="/signup"' not in html  # new users are made by a User Admin
    assert 'href="/login"' not in html  # already on the login page
    assert 'href="/about"' in html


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
