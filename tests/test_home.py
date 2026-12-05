from fastapi.testclient import TestClient

from app import main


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


def test_home_page_has_brand_in_header_and_links_to_contracts(monkeypatch):
    monkeypatch.setattr(main, "get_first_department", lambda: None)

    html = TestClient(main.app).get("/").text

    assert 'class="brand" href="https://www.giffordhealthcare.org/"' in html
    assert ">Gifford Healthcare Contract Management</a>" in html
    assert html.count('rel="noopener noreferrer"') == 2  # brand and footer links
    assert "<title>Gifford Healthcare Contract Management</title>" in html
    assert 'href="/contracts"' in html
    assert "departments table is empty" in html


def test_home_page_still_renders_when_database_is_down(monkeypatch):
    import pyodbc

    def down():
        raise pyodbc.Error("down")

    monkeypatch.setattr(main, "get_first_department", down)

    response = TestClient(main.app).get("/")

    assert response.status_code == 503
    assert "Gifford Healthcare Contract Management" in response.text
    assert "Cannot reach the database" in response.text


def test_contracts_page_keeps_its_own_navigation(monkeypatch):
    monkeypatch.setattr(main, "get_contract_list", lambda *a, **k: [])

    html = TestClient(main.app).get("/contracts").text

    assert "navbar" in html
    assert 'class="brand"' not in html
