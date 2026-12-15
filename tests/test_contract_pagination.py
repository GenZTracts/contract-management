import re
from datetime import date

from fastapi.testclient import TestClient

from app import main

USER = {
    "user_id": 1, "role": "Contract Admin", "department_ids": [], "department_names": [],
    "permissions": ("view",), "all_departments": True,
}


def fake_contracts(n):
    return [
        {
            "contract_id": i, "vendor": f"Vendor{i:02d}", "title": f"T{i}",
            "contract_type": "service", "end_date": date(2030, 1, 1), "start_date": date(2029, 1, 1),
            "status": "Approved", "value": 100, "department": "Cardiology", "pdf_path": None,
            "uploaded_by": 2, "version": 1, "rejection_reason": None, "loaded_by": "x",
        }
        for i in range(1, n + 1)
    ]


def page(monkeypatch, n, query=""):
    monkeypatch.setattr(main, "get_first_department", lambda: None)
    monkeypatch.setattr(main, "current_user", lambda request: USER)
    monkeypatch.setattr(main, "get_contracts", lambda user: fake_contracts(n))
    return TestClient(main.app).get("/contracts" + query).text


def test_ten_contracts_per_page_with_a_next_link(monkeypatch):
    html = page(monkeypatch, 25, "?sort=vendor&dir=asc")
    assert len(set(re.findall(r"Vendor\d\d", html))) == 10 and "1&ndash;10 of 25" in html
    assert 'aria-label="Next page"' in html and "page=2" in html


def test_later_pages_continue_and_the_last_has_the_remainder(monkeypatch):
    html = page(monkeypatch, 25, "?sort=vendor&dir=asc&page=3")
    assert len(set(re.findall(r"Vendor\d\d", html))) == 5 and "Vendor25" in html and "Vendor11" not in html
    assert 'aria-label="Previous page"' in html and "page=4" not in html


def test_bad_page_numbers_fall_back_and_short_lists_have_no_pager(monkeypatch):
    assert "21&ndash;25 of 25" in page(monkeypatch, 25, "?page=99")
    assert "1&ndash;10 of 25" in page(monkeypatch, 25, "?page=abc")
    short = page(monkeypatch, 10)
    assert "1&ndash;10 of 10" in short and "Next page" not in short


def test_the_per_page_dropdown_shows_more_or_all_contracts(monkeypatch):
    html = page(monkeypatch, 60, "?sort=vendor&dir=asc&per_page=25")
    assert len(set(re.findall(r"Vendor\d\d", html))) == 25 and "1&ndash;25 of 60" in html
    html = page(monkeypatch, 60, "?sort=vendor&dir=asc&per_page=all")
    assert len(set(re.findall(r"Vendor\d\d", html))) == 60 and "1&ndash;60 of 60" in html
    assert "All 60 contracts" in html and "Contract pages" in html
    assert "1&ndash;10 of 60" in page(monkeypatch, 60, "?per_page=7")
