"""The dashboard page as each of the four roles sees it, end to end.

Real app, real login session, real SQL (against an in-memory database).
"""

import re
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import main

CARDIOLOGY = "Synthetic Cardiology"
RADIOLOGY = "Synthetic Radiology"
PHARMACY = "Synthetic Pharmacy"

SOON = (date.today() + timedelta(days=10)).isoformat()


@pytest.fixture
def site(fake_db, contracts_db):
    """Six people and five contracts. Dates are far past or far future (or ten days
    out), so each contract's status does not depend on the day the tests run."""

    def person(name, role, department=None, vp=()):
        uid = fake_db.add_user(
            f"{name}@example.test", name, role=role, department=department
        )
        contracts_db.add_user(
            name, role, fake_db.users[uid]["department_id"], user_id=uid
        )
        for d in vp:
            contracts_db.add_vp_department(uid, d)
        return uid

    ids = {
        "root": person("Rita Root", "Superadmin"),
        "mgr": person("Mona Manager", "Manager", CARDIOLOGY),
        "sup_a": person("Sam Supervisor", "Supervisor", CARDIOLOGY),
        "sup_b": person("Sue Supervisor", "Supervisor", CARDIOLOGY),
        "sup_c": person("Sid Supervisor", "Supervisor", RADIOLOGY),
        "vp": person("Vera VicePres", "Vice President", vp=(CARDIOLOGY, RADIOLOGY)),
        "vp_pharm": person("Vic VicePres", "Vice President", vp=(PHARMACY,)),
    }
    c = contracts_db.add_contract
    c(
        "Acme Supplies",
        CARDIOLOGY,
        ids["sup_a"],
        contract_type="supplies",
        value="1000.00",
        end="2099-01-01",
    )
    c(
        "Bolt Staffing",
        CARDIOLOGY,
        ids["sup_b"],
        contract_type="staffing agency",
        value="2000.00",
        start="1999-05-01",
        end="2000-01-01",
    )
    c(
        "Cobalt Lease",
        RADIOLOGY,
        ids["sup_c"],
        contract_type="equipment lease",
        value="4000.00",
        end=SOON,
    )
    c(
        "Delta Pharma",
        PHARMACY,
        ids["root"],
        contract_type="supplies",
        value="8000.00",
        end="2099-01-01",
    )
    c(
        "Echo Imaging",
        RADIOLOGY,
        ids["sup_a"],
        contract_type="consulting",
        value="16000.00",
        end="2099-01-01",
    )
    return ids


ALL = ["Acme Supplies", "Bolt Staffing", "Cobalt Lease", "Delta Pharma", "Echo Imaging"]


def open_as(fake_db, user_id, path="/dashboard"):
    client = TestClient(main.app, follow_redirects=False)
    client.cookies.set("session", fake_db.start_session(user_id))
    return client.get(path)


def table_vendors(html: str) -> list[str]:
    """Vendor names in the contracts table, in the order shown."""
    table = html[html.index('<table class="bank-table"') :]
    table = table[: table.index("</table>")]
    return [
        v for v in re.findall(r"<td>([A-Z][a-z]+ [A-Z][a-z]+)</td>", table) if v in ALL
    ]


def tile(html: str, label: str) -> str:
    m = re.search(
        rf'<div class="stat-number">([^<]*)</div>\s*<div class="stat-label">{label}</div>',
        html,
    )
    assert m, label
    return m.group(1)


# --- each role sees exactly its own contracts -----------------------------------------------


@pytest.mark.parametrize(
    "who, expected",
    [
        ("root", ALL),
        ("mgr", ["Acme Supplies", "Bolt Staffing"]),
        ("sup_a", ["Acme Supplies", "Echo Imaging"]),
        ("sup_b", ["Bolt Staffing"]),
        ("sup_c", ["Cobalt Lease"]),
        ("vp", ["Acme Supplies", "Bolt Staffing", "Cobalt Lease", "Echo Imaging"]),
        ("vp_pharm", ["Delta Pharma"]),
    ],
)
def test_each_role_sees_exactly_its_contracts(fake_db, site, who, expected):
    page = open_as(fake_db, site[who])
    assert page.status_code == 200
    assert sorted(table_vendors(page.text)) == sorted(expected)
    for hidden in set(ALL) - set(expected):
        assert hidden not in page.text  # not in the table, charts or anywhere else


# --- statistics only count what the user may see -------------------------------------------


def test_supervisor_statistics_cover_only_their_contracts(fake_db, site):
    html = open_as(fake_db, site["sup_a"]).text
    assert tile(html, "Active contracts") == "2"
    assert tile(html, "Expiring within 30 days") == "0"
    assert tile(html, "Expired contracts") == "0"
    assert tile(html, "Total contract value") == "$17,000"


def test_manager_statistics_cover_their_department(fake_db, site):
    html = open_as(fake_db, site["mgr"]).text
    assert tile(html, "Active contracts") == "1"
    assert tile(html, "Expired contracts") == "1"
    assert tile(html, "Total contract value") == "$3,000"


def test_vice_president_statistics_cover_their_departments(fake_db, site):
    html = open_as(fake_db, site["vp"]).text
    assert tile(html, "Active contracts") == "2"
    assert tile(html, "Expiring within 30 days") == "1"
    assert tile(html, "Expired contracts") == "1"
    assert tile(html, "Total contract value") == "$23,000"


def test_superadmin_statistics_cover_everything(fake_db, site):
    html = open_as(fake_db, site["root"]).text
    assert tile(html, "Active contracts") == "3"
    assert tile(html, "Total contract value") == "$31,000"


# --- the four different views ---------------------------------------------------------------


def test_supervisor_view(fake_db, site):
    html = open_as(fake_db, site["sup_a"]).text
    assert '<h1 class="h3 bank-title">My contracts</h1>' in html
    assert "Signed in as Supervisor. Showing: Contracts you loaded." in html
    assert "Spending by contract type" in html and "bar-list" in html
    assert "Total spending over time" in html
    assert "Loaded by" not in html
    assert 'name="department"' not in html  # no department filter


def test_manager_view(fake_db, site):
    html = open_as(fake_db, site["mgr"]).text
    assert "My department&#39;s contracts" in html
    assert "Showing: All contracts in Synthetic Cardiology." in html
    assert "Spending by supervisor" in html
    assert "Sam Supervisor" in html and "Sue Supervisor" in html
    assert "Total spending over time" in html
    assert ">Loaded by" in html
    assert 'name="department"' not in html


def test_vice_president_view(fake_db, site):
    html = open_as(fake_db, site["vp"]).text
    assert "My departments' contracts" in html.replace("&#39;", "'")
    assert f"Departments: {CARDIOLOGY}, {RADIOLOGY}" in html
    assert (
        "Spending by department" in html and "<svg" in html and "legend-table" in html
    )
    assert "Total spending over time" not in html
    assert 'name="department"' in html
    assert PHARMACY not in html


def test_superadmin_view(fake_db, site):
    html = open_as(fake_db, site["root"]).text
    assert "All contracts" in html and "Showing: All departments." in html
    assert "Spending by department" in html and "legend-table" in html
    assert html.count('<option value="Synthetic') == 3
    assert "Total spending over time" not in html


# --- department filter cannot reach outside a user's scope --------------------------------------


def test_vice_president_filter_lists_only_their_departments(fake_db, site):
    html = open_as(fake_db, site["vp"]).text
    options = re.findall(r'<option value="([^"]*)"', html)
    assert options == ["", CARDIOLOGY, RADIOLOGY]


def test_filter_wording_fits_the_role(fake_db, site):
    assert ">All of my departments</option>" in open_as(fake_db, site["vp"]).text
    assert ">All departments</option>" in open_as(fake_db, site["root"]).text


def test_vice_president_can_filter_to_one_department(fake_db, site):
    page = open_as(
        fake_db, site["vp"], f"/dashboard?department={RADIOLOGY.replace(' ', '%20')}"
    )
    assert sorted(table_vendors(page.text)) == ["Cobalt Lease", "Echo Imaging"]
    assert tile(page.text, "Total contract value") == "$20,000"
    assert f"(showing {RADIOLOGY} only)" in page.text


def test_vice_president_cannot_reach_another_department_by_editing_the_address(
    fake_db, site
):
    page = open_as(
        fake_db, site["vp"], f"/dashboard?department={PHARMACY.replace(' ', '%20')}"
    )
    assert "Delta Pharma" not in page.text and PHARMACY not in page.text
    assert len(table_vendors(page.text)) == 4  # the filter was ignored


@pytest.mark.parametrize("who", ["sup_a", "mgr"])
def test_department_parameter_does_nothing_for_supervisors_and_managers(
    fake_db, site, who
):
    plain = open_as(fake_db, site[who]).text
    tricked = open_as(
        fake_db, site[who], f"/dashboard?department={PHARMACY.replace(' ', '%20')}"
    ).text
    assert table_vendors(plain) == table_vendors(tricked)
    assert "Delta Pharma" not in tricked


@pytest.mark.parametrize(
    "query",
    [
        "?sort=value&order=desc",
        "?sort=department",
        "?user_id=1",
        "?role=Superadmin",
        "?created_by=1",
        "?scope=all",
        "?department=",
        "?sort=loaded_by",
    ],
)
def test_no_address_parameter_can_widen_a_supervisors_view(fake_db, site, query):
    page = open_as(fake_db, site["sup_b"], "/dashboard" + query)
    assert page.status_code == 200
    assert table_vendors(page.text) == ["Bolt Staffing"]


# --- access ------------------------------------------------------------------------------------------


def test_signed_out_visitors_are_sent_to_log_in(site):
    page = TestClient(main.app, follow_redirects=False).get("/dashboard")
    assert page.status_code == 303 and page.headers["location"] == "/login"


def test_a_role_with_no_dashboard_gets_forbidden(fake_db, site):
    old = fake_db.add_user("old@example.test", "Old Role", role="Employee")
    assert open_as(fake_db, old).status_code == 403


def test_user_who_loaded_nothing_sees_an_empty_dashboard(fake_db, contracts_db, site):
    uid = fake_db.add_user("new@example.test", "New Supervisor", role="Supervisor")
    contracts_db.add_user("New Supervisor", "Supervisor", 1, user_id=uid)
    html = open_as(fake_db, uid).text
    assert "No contracts found" in html and "No spend data" in html
    assert tile(html, "Total contract value") == "$0"
    assert not any(v in html for v in ALL)


def test_vice_president_without_departments_sees_nothing(fake_db, contracts_db, site):
    uid = fake_db.add_user("v@example.test", "Vera Nodepts", role="Vice President")
    contracts_db.add_user("Vera Nodepts", "Vice President", None, user_id=uid)
    html = open_as(fake_db, uid).text
    assert "No departments assigned" in html and "No contracts found" in html


# --- table ------------------------------------------------------------------------------------------


def test_default_order_is_soonest_end_date_first(fake_db, site):
    assert table_vendors(open_as(fake_db, site["root"]).text)[:2] == [
        "Bolt Staffing",
        "Cobalt Lease",
    ]


def test_clicking_a_heading_sorts_by_it_and_keeps_the_department(fake_db, site):
    html = open_as(
        fake_db, site["vp"], f"/dashboard?department={CARDIOLOGY.replace(' ', '%20')}"
    ).text
    assert (
        f"/dashboard?sort=value&amp;order=asc&amp;department={CARDIOLOGY.replace(' ', '%20')}"
        in html
    )
    by_value = open_as(fake_db, site["root"], "/dashboard?sort=value&order=desc").text
    assert table_vendors(by_value) == [
        "Echo Imaging",
        "Delta Pharma",
        "Cobalt Lease",
        "Bolt Staffing",
        "Acme Supplies",
    ]


def test_status_words_are_shown_not_just_colors(fake_db, site):
    html = open_as(fake_db, site["root"]).text
    for word in ("Active", "Expiring", "Expired"):
        assert f'class="status-badge status-{word.lower()}">{word}</span>' in html


# --- page furniture -------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["root", "mgr", "sup_a", "vp"])
def test_no_javascript_on_any_view(fake_db, site, who):
    assert "<script" not in open_as(fake_db, site[who]).text.lower()


def test_navigation_shows_dashboard_and_only_superadmins_see_approval(fake_db, site):
    assert '<a href="/dashboard">Dashboard</a>' in open_as(fake_db, site["sup_a"]).text
    assert "Approve users" not in open_as(fake_db, site["mgr"]).text
    assert "Approve users" not in open_as(fake_db, site["vp"]).text
    assert "Approve users" in open_as(fake_db, site["root"]).text


def test_header_shows_name_and_role(fake_db, site):
    assert "Vera VicePres &middot; Vice President" in open_as(
        fake_db, site["vp"]
    ).text.replace("·", "&middot;")
