from datetime import date, timedelta
from decimal import Decimal

import pyodbc
from fastapi.testclient import TestClient

from app import contract_status, dashboard, main
from db import queries

REQUEST_ACCESS = "/request-access/aditi-load-contracts/contracts"
LOGOUT = "/logout/aditi-load-contracts/contracts"


def _row(vendor, days, approval="Approved", department="Synthetic Cardiology"):
    return {
        "contract_id": 1,
        "vendor": vendor,
        "contract_type": "consulting",
        "start_date": date(2025, 1, 1),
        "end_date": date.today() + timedelta(days=days),
        "auto_renew": False,
        "notice_period_days": None,
        "value": Decimal("1000"),
        "department": department,
        "approval_status": approval,
    }


def _two_departments():
    return [
        _row("Cardio Vendor", 10, department="Synthetic Cardiology"),
        _row("Radio Vendor", -5, department="Synthetic Radiology"),
    ]


def _fake_list(rows):
    return lambda sort="end_date", direction="asc": list(rows)


def _home(monkeypatch, rows, **params):
    monkeypatch.setattr(queries, "get_contract_list", _fake_list(rows))
    return TestClient(main.app).get("/", params=params)


# --- Status rule ---


def test_status_rule_has_no_overlap():
    today = date(2026, 12, 4)
    assert contract_status.classify(date(2026, 12, 3), today) == "Expired"
    assert contract_status.classify(date(2026, 12, 4), today) == "Coming Due"
    assert contract_status.classify(date(2027, 1, 4), today) == "Coming Due"
    assert contract_status.classify(date(2027, 1, 5), today) == "Active"


# --- Page content ---


def test_home_has_every_heading(monkeypatch):
    html = _home(monkeypatch, [_row("A Vendor", 10)]).text
    for heading in (
        "All contracts",
        "Expired",
        "Due Soon",
        "Active",
        "Next contracts to expire",
        "Pending Approval",
    ):
        assert heading in html


def test_home_counts_each_status(monkeypatch):
    rows = [_row("Old", -5), _row("Soon", 10), _row("Later", 200), _row("Later 2", 300)]
    html = " ".join(_home(monkeypatch, rows).text.split())
    assert 'stat-label">Expired</div> <div class="display-6">1</div>' in html
    assert 'stat-label">Active</div> <div class="display-6">2</div>' in html
    assert "$4,000 in total value" in html


def test_home_welcomes_the_default_user_by_name(monkeypatch):
    html = _home(monkeypatch, [_row("A Vendor", 10)]).text
    assert "Welcome" in html
    assert "[User]" not in html


def test_home_has_no_hero_panel(monkeypatch):
    html = _home(monkeypatch, [_row("A Vendor", 10)]).text
    assert "Every contract, in one place." not in html


def test_pending_approval_is_shown_even_when_empty(monkeypatch):
    html = _home(monkeypatch, [_row("A Vendor", 10)]).text
    assert "Pending Approval" in html
    assert "Nothing is waiting for approval right now." in html


def test_pending_approval_lists_waiting_contracts(monkeypatch):
    html = _home(monkeypatch, [_row("Waiting Vendor", 90, "Pending Approval")]).text
    assert "Waiting Vendor" in html
    assert "Nothing is waiting for approval" not in html


def test_pending_approval_function():
    rows = [
        _row("B", 50, "Pending Approval"),
        _row("A", 5, "Pending Approval"),
        _row("C", 5),
    ]
    result = dashboard.pending_approval(rows)
    assert result["count"] == 2
    assert [r["vendor"] for r in result["rows"]] == ["A", "B"]
    assert dashboard.pending_approval([]) == {"count": 0, "rows": []}


# --- Department filter ---


def test_department_filter_lists_departments_all_checked(monkeypatch):
    html = _home(monkeypatch, _two_departments()).text
    boxes = html.split('name="department"')[1:]
    assert len(boxes) == 2
    assert all("checked" in box.split(">")[0] for box in boxes)
    assert "Departments: All" in " ".join(html.split())


def test_department_filter_narrows_statistics(monkeypatch):
    both = _home(monkeypatch, _two_departments()).text
    one = _home(monkeypatch, _two_departments(), department="Synthetic Radiology").text
    assert "Cardio Vendor" in both
    assert "Cardio Vendor" not in one
    assert "Synthetic Radiology" in one


def test_every_box_checked_is_no_filter(monkeypatch):
    html = _home(
        monkeypatch,
        _two_departments(),
        department=["Synthetic Radiology", "Synthetic Cardiology"],
    ).text
    assert "Cardio Vendor" in html and "Departments: All" in " ".join(html.split())


def test_several_departments_show_a_count(monkeypatch):
    rows = _two_departments() + [_row("Lab Vendor", 20, department="Synthetic Lab")]
    html = _home(
        monkeypatch, rows, department=["Synthetic Lab", "Synthetic Radiology"]
    ).text
    assert "2 selected" in html and "Cardio Vendor" not in html


def test_unknown_department_is_ignored(monkeypatch):
    html = _home(monkeypatch, _two_departments(), department="'; DROP TABLE x;--").text
    assert "DROP TABLE" not in html and "Cardio Vendor" in html


# --- Header, footer, logo, styles ---


def test_header_has_logo_tabs_and_user_label(monkeypatch):
    html = _home(monkeypatch, []).text
    header = html.split("<header")[1].split("</header>")[0]
    assert "gifford-logo-white.png" in header and 'href="/"' in header
    for label, url in (
        ("Dashboard", "/dashboard/aditi-load-contracts/contracts"),
        ("Contracts", "/aditi-load-contracts/contracts"),
        ("Request Access", REQUEST_ACCESS),
        ("Uploads", "/uploads/aditi-load-contracts/contracts"),
    ):
        assert label in header and f'href="{url}"' in header
    assert "Log out" in header
    assert f'method="post" action="{LOGOUT}"' in header


def test_the_four_status_panels_are_compact(monkeypatch):
    html = _home(monkeypatch, [_row("A Vendor", 10)]).text
    assert html.count("card app-card stat-card") == 4
    assert html.count("card-body py-2") == 4


def test_listed_contracts_link_to_a_placeholder_page(monkeypatch):
    rows = [{**_row("Linked Vendor", 10), "contract_id": 7}]
    html = _home(monkeypatch, rows).text
    url = "/contract/7/aditi-load-contracts/contracts"
    assert f'href="{url}"' in html
    page = TestClient(main.app).get(url)
    assert page.status_code == 200 and "not built yet" in page.text


def test_pending_contracts_link_to_the_placeholder_page(monkeypatch):
    rows = [{**_row("Waiting Vendor", 90, "Pending Approval"), "contract_id": 9}]
    html = _home(monkeypatch, rows).text
    assert html.count('href="/contract/9/aditi-load-contracts/contracts"') == 2


def test_access_request_badge_shows_the_count(monkeypatch):
    html = _home(monkeypatch, []).text
    assert "New access requests: 0" in html
    monkeypatch.setattr(main, "new_access_request_count", lambda: 3)
    html = _home(monkeypatch, []).text
    assert "New access requests: 3" in html and "due-badge due-30" in html


def test_logo_is_served_from_this_app_as_png():
    response = TestClient(main.app).get("/static/img/gifford-logo-white.png")
    assert response.status_code == 200
    assert response.content.startswith(b"\x89PNG")


def test_page_uses_only_the_two_shared_stylesheets(monkeypatch):
    html = _home(monkeypatch, [_row("A Vendor", 10)]).text
    assert html.count('rel="stylesheet"') == 2
    assert "css/bootstrap.min.css" in html and "css/app.css" in html
    assert "<style" not in html and "style=" not in html
    assert "<script" not in html
    outside = html.replace("http://testserver", "")
    assert "http://" not in outside and "https://" not in outside


def test_page_follows_the_app_css_specification(monkeypatch):
    html = _home(monkeypatch, [_row("A Vendor", 10)]).text
    css = (main.APP_DIR / "static" / "css" / "app.css").read_text(encoding="utf-8")
    for name in (
        "app-header",
        "app-logo",
        "app-nav",
        "app-user",
        "app-main",
        "page-title",
        "section-title",
        "app-card",
        "stat-card",
        "stat-label",
        "kpi-sub",
        "attention-list",
        "status-badge",
        "info-panel",
    ):
        assert f"{name}" in html, name
        assert f".{name}" in css, name


# --- Other pages and errors ---


def test_request_access_and_logout_pages():
    client = TestClient(main.app)
    page = client.get(REQUEST_ACCESS)
    assert page.status_code == 200 and "Request Access" in page.text
    out = client.post(LOGOUT)
    assert out.status_code == 200 and "logged out" in out.text
    assert client.get(LOGOUT).status_code == 405


def test_home_without_database_shows_error(monkeypatch):
    def boom(*args, **kwargs):
        raise pyodbc.Error("down")

    monkeypatch.setattr(queries, "get_contract_list", boom)
    response = TestClient(main.app).get("/")
    assert response.status_code == 503
    assert "Cannot load contracts" in response.text
