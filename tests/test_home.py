import pytest
from fastapi.testclient import TestClient

from app import main


@pytest.fixture(autouse=True)
def _as_logged_in_user(logged_in_client):
    """These tests are about the page, not login (see tests/test_login.py)."""


def test_home_page_shows_row_read_from_database(monkeypatch):
    # Fake the query function so the test needs no SQL Server.
    monkeypatch.setattr(
        main,
        "get_first_department",
        lambda: {"department_id": 1, "name": "Synthetic Cardiology"},
    )

    response = TestClient(main.app).get("/")

    assert response.status_code == 200
    assert "Synthetic Cardiology" in response.text
