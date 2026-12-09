from fastapi.testclient import TestClient

from app import main


def test_health_page_shows_row_read_from_database(monkeypatch):
    # Fake the query function so the test needs no SQL Server.
    monkeypatch.setattr(
        main,
        "get_first_department",
        lambda: {"department_id": 1, "name": "Synthetic Cardiology"},
    )

    response = TestClient(main.app).get("/health")

    assert response.status_code == 200
    assert "Synthetic Cardiology" in response.text
