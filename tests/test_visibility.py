"""Department visibility: the rules that matter most (CLAUDE.md rule 9)."""

import re

import pytest
from fastapi.testclient import TestClient

from app import main
from db.queries import (
    contract_status_counts,
    list_contracts_for_table,
    spend_by_department,
    visible_departments,
)

CARDIOLOGY = "Synthetic Cardiology"


def user(role, department=CARDIOLOGY):
    return {"role": role, "department_name": department}


@pytest.mark.parametrize("role", ["Legal", "Finance", "Admin"])
def test_privileged_roles_see_every_department(role):
    assert visible_departments(user(role)) is None
    assert visible_departments(user(role, None)) is None


@pytest.mark.parametrize("role", ["Employee", "Department Head"])
def test_other_roles_see_only_their_own_department(role):
    assert visible_departments(user(role)) == [CARDIOLOGY]


@pytest.mark.parametrize("role", ["Employee", "Department Head"])
def test_no_department_means_no_access(role):
    assert visible_departments(user(role, None)) == []
    assert visible_departments(user(role, "")) == []


def test_unknown_role_gets_no_privileges():
    assert visible_departments(user("Superuser", None)) == []


def test_every_query_respects_the_department_limit():
    everything = list_contracts_for_table()
    mine = list_contracts_for_table(departments=[CARDIOLOGY])
    assert 0 < len(mine) < len(everything)
    assert {c["department"] for c in mine} == {CARDIOLOGY}
    assert [r["department"] for r in spend_by_department(departments=[CARDIOLOGY])] == [
        CARDIOLOGY
    ]
    assert sum(contract_status_counts(departments=[CARDIOLOGY]).values()) == len(mine)
    assert sum(contract_status_counts().values()) == len(everything)


def test_empty_department_list_returns_nothing():
    assert list_contracts_for_table(departments=[]) == []
    assert spend_by_department(departments=[]) == []
    assert contract_status_counts(departments=[]) == {
        "active": 0,
        "expiring": 0,
        "expired": 0,
    }


def _page(fake_db, role, department, path="/contracts"):
    uid = fake_db.add_user(
        "u@example.test", "Synthetic Viewer", role=role, department=department
    )
    client = TestClient(main.app, follow_redirects=False)
    client.cookies.set("session", fake_db.start_session(uid))
    return client.get(path)


def _departments_in_table(html):
    table = html[html.index('<table class="bank-table"') :]
    table = table[: table.index("</table>")]
    return set(re.findall(r"<td>(Synthetic [A-Za-z]+)</td>", table))


def test_employee_page_shows_only_own_department_everywhere(fake_db):
    table_page = _page(fake_db, "Employee", CARDIOLOGY)
    visual_page = _page(fake_db, "Employee", CARDIOLOGY, "/dashboard")
    assert table_page.status_code == visual_page.status_code == 200
    assert _departments_in_table(table_page.text) == {CARDIOLOGY}
    for page in (table_page, visual_page):  # both tabs obey the limit
        assert "Showing: Synthetic Cardiology" in page.text
        for other in ("Radiology", "Pharmacy", "Laboratory", "Emergency"):
            assert f"Synthetic {other}" not in page.text
    assert "$332,100.00" in visual_page.text  # Cardiology's own total in the pie legend


def test_department_head_page_is_limited_too(fake_db):
    page = _page(fake_db, "Department Head", "Synthetic Radiology")
    assert _departments_in_table(page.text) == {"Synthetic Radiology"}


@pytest.mark.parametrize("role", ["Legal", "Finance", "Admin"])
def test_privileged_page_shows_all_departments(fake_db, role):
    page = _page(fake_db, role, None)
    assert len(_departments_in_table(page.text)) == 5
    assert "Showing: All departments" in page.text


def test_user_without_department_sees_an_empty_page(fake_db):
    table_page = _page(fake_db, "Employee", None)
    visual_page = _page(fake_db, "Employee", None, "/dashboard")
    assert table_page.status_code == visual_page.status_code == 200
    assert "No contracts found" in table_page.text
    assert "No spend data" in visual_page.text
    for page in (table_page, visual_page):
        assert "Synthetic Radiology" not in page.text
        assert "No department assigned" in page.text


def test_sort_parameters_cannot_bypass_the_department_limit(fake_db):
    uid = fake_db.add_user("u@example.test", role="Employee", department=CARDIOLOGY)
    client = TestClient(main.app, follow_redirects=False)
    client.cookies.set("session", fake_db.start_session(uid))
    for query in (
        "?sort=value&order=desc",
        "?department=Synthetic%20Radiology",
        "?sort=department",
    ):
        assert _departments_in_table(client.get("/contracts" + query).text) == {
            CARDIOLOGY
        }
