"""The dashboard page as each of the four roles sees it, end to end.

Real app, real login session, real SQL (against an in-memory database).
The dashboard shows statistics and charts only, never an individual contract.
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


VENDORS = [
    "Acme Supplies",
    "Bolt Staffing",
    "Cobalt Lease",
    "Delta Pharma",
    "Echo Imaging",
]


def open_as(fake_db, user_id, path="/dashboard"):
    client = TestClient(main.app, follow_redirects=False)
    client.cookies.set("session", fake_db.start_session(user_id))
    return client.get(path)


def tile(html: str, label: str) -> str:
    m = re.search(
        rf'<div class="stat-label">{label}</div>\s*<div class="(?:display-6|money-figure)">([^<]*)</div>',
        html,
    )
    assert m, label
    return m.group(1)


def stats(html: str) -> tuple[str, str, str, str]:
    return (
        tile(html, "Active contracts"),
        tile(html, "Expiring within 30 days"),
        tile(html, "Expired contracts"),
        tile(html, "Total contract value"),
    )


# --- no individual contracts, for any position ----------------------------------------------


@pytest.mark.parametrize(
    "who", ["root", "mgr", "sup_a", "sup_b", "sup_c", "vp", "vp_pharm"]
)
def test_no_individual_contract_is_shown_to_anyone(fake_db, site, who):
    html = open_as(fake_db, site[who]).text
    for vendor in VENDORS:
        assert vendor not in html
    assert "contracts-table" not in html
    assert "status-badge" not in html and "sort-link" not in html
    assert "Loaded by" not in html and "End date" not in html and "Vendor" not in html


def test_sort_addresses_are_gone_and_harmless(fake_db, site):
    plain = open_as(fake_db, site["sup_a"]).text
    for query in ("?sort=value&order=desc", "?sort=vendor", "?order=asc"):
        page = open_as(fake_db, site["sup_a"], "/dashboard" + query)
        assert page.status_code == 200 and stats(page.text) == stats(plain)


# --- statistics only count what the user may see ----------------------------------------------
# (Who may see which contract is proven against the real SQL in test_dashboard_visibility.)


@pytest.mark.parametrize(
    "who, expected",
    [
        # active, expiring, expired, total value
        ("root", ("3", "1", "1", "$31,000")),
        ("mgr", ("1", "0", "1", "$3,000")),
        ("sup_a", ("2", "0", "0", "$17,000")),
        ("sup_b", ("0", "0", "1", "$2,000")),
        ("sup_c", ("0", "1", "0", "$4,000")),
        ("vp", ("2", "1", "1", "$23,000")),
        ("vp_pharm", ("1", "0", "0", "$8,000")),
    ],
)
def test_each_role_statistics_cover_only_its_contracts(fake_db, site, who, expected):
    assert stats(open_as(fake_db, site[who]).text) == expected


@pytest.mark.parametrize(
    "who, count",
    [
        ("root", 5),
        ("mgr", 2),
        ("sup_a", 2),
        ("sup_b", 1),
        ("sup_c", 1),
        ("vp", 4),
        ("vp_pharm", 1),
    ],
)
def test_contract_count_is_shown_under_the_total(fake_db, site, who, count):
    html = open_as(fake_db, site[who]).text
    noun = "contract" if count == 1 else "contracts"
    assert f'<div class="kpi-sub">{count} {noun}</div>' in html


# --- the four different views --------------------------------------------------------------------


def test_supervisor_view(fake_db, site):
    html = open_as(fake_db, site["sup_a"]).text
    assert '<h1 class="page-title mb-1">My contracts</h1>' in html
    assert "Signed in as Supervisor. Showing: Contracts you loaded." in html
    assert "Spending by contract type" in html and "bar-table" in html
    assert "supplies" in html and "consulting" in html
    assert "equipment lease" not in html  # someone else's contract type
    assert "Total spending over time" in html
    assert 'name="department"' not in html  # no department filter


def test_manager_view(fake_db, site):
    html = open_as(fake_db, site["mgr"]).text
    assert "My department&#39;s contracts" in html
    assert "Showing: All contracts in Synthetic Cardiology." in html
    assert "Spending by supervisor" in html
    assert "Sam Supervisor" in html and "Sue Supervisor" in html
    assert "Sid Supervisor" not in html  # loads for Radiology
    assert "Total spending over time" in html
    assert 'name="department"' not in html


def test_vice_president_view(fake_db, site):
    html = open_as(fake_db, site["vp"]).text
    assert "My departments&#39; contracts" in html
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


def test_charts_only_name_what_the_user_may_see(fake_db, site):
    cardiology_manager = open_as(fake_db, site["mgr"]).text
    assert RADIOLOGY not in cardiology_manager and PHARMACY not in cardiology_manager
    pharmacy_vp = open_as(fake_db, site["vp_pharm"]).text
    assert PHARMACY in pharmacy_vp
    assert CARDIOLOGY not in pharmacy_vp and RADIOLOGY not in pharmacy_vp


# --- department filter cannot reach outside a user's scope ------------------------------------------


def test_vice_president_filter_lists_only_their_departments(fake_db, site):
    html = open_as(fake_db, site["vp"]).text
    assert re.findall(r'<option value="([^"]*)"', html) == ["", CARDIOLOGY, RADIOLOGY]


def test_filter_wording_fits_the_role(fake_db, site):
    assert ">All of my departments</option>" in open_as(fake_db, site["vp"]).text
    assert ">All departments</option>" in open_as(fake_db, site["root"]).text


def test_vice_president_can_filter_to_one_department(fake_db, site):
    page = open_as(
        fake_db, site["vp"], f"/dashboard?department={RADIOLOGY.replace(' ', '%20')}"
    )
    assert stats(page.text) == ("1", "1", "0", "$20,000")  # Cobalt + Echo
    assert f"(showing {RADIOLOGY} only)" in page.text
    assert RADIOLOGY in page.text and PHARMACY not in page.text
    assert 'class="swatch"' in page.text and page.text.count('class="swatch"') == 1


def test_filter_form_has_no_leftover_sort_fields(fake_db, site):
    html = open_as(fake_db, site["root"]).text
    assert 'name="sort"' not in html and 'name="order"' not in html


def test_vice_president_cannot_reach_another_department_by_editing_the_address(
    fake_db, site
):
    plain = open_as(fake_db, site["vp"]).text
    page = open_as(
        fake_db, site["vp"], f"/dashboard?department={PHARMACY.replace(' ', '%20')}"
    )
    assert PHARMACY not in page.text
    assert stats(page.text) == stats(plain)  # the filter was ignored


@pytest.mark.parametrize("who", ["sup_a", "mgr"])
def test_department_parameter_does_nothing_for_supervisors_and_managers(
    fake_db, site, who
):
    plain = open_as(fake_db, site[who]).text
    tricked = open_as(
        fake_db, site[who], f"/dashboard?department={PHARMACY.replace(' ', '%20')}"
    ).text
    assert stats(plain) == stats(tricked) and PHARMACY not in tricked


@pytest.mark.parametrize(
    "query",
    [
        "?user_id=1",
        "?role=Superadmin",
        "?created_by=1",
        "?scope=all",
        "?department=",
        "?as=root",
    ],
)
def test_no_address_parameter_can_widen_a_supervisors_view(fake_db, site, query):
    page = open_as(fake_db, site["sup_b"], "/dashboard" + query)
    assert page.status_code == 200
    assert stats(page.text) == ("0", "0", "1", "$2,000")


# --- access ----------------------------------------------------------------------------------------------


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
    assert stats(html) == ("0", "0", "0", "$0")
    assert "No spend data" in html
    assert not any(v in html for v in VENDORS)


def test_vice_president_without_departments_sees_nothing(fake_db, contracts_db, site):
    uid = fake_db.add_user("v@example.test", "Vera Nodepts", role="Vice President")
    contracts_db.add_user("Vera Nodepts", "Vice President", None, user_id=uid)
    html = open_as(fake_db, uid).text
    assert "No departments assigned" in html and stats(html) == ("0", "0", "0", "$0")


# --- page furniture ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["root", "mgr", "sup_a", "vp"])
def test_no_javascript_on_any_view(fake_db, site, who):
    assert "<script" not in open_as(fake_db, site[who]).text.lower()


def test_navigation_shows_dashboard_and_only_superadmins_see_approval(fake_db, site):
    assert '<a href="/dashboard">Dashboard</a>' in open_as(fake_db, site["sup_a"]).text
    assert "Approve users" not in open_as(fake_db, site["mgr"]).text
    assert "Approve users" not in open_as(fake_db, site["vp"]).text
    assert "Approve users" in open_as(fake_db, site["root"]).text


def test_header_shows_name_and_role(fake_db, site):
    html = open_as(fake_db, site["vp"]).text
    assert '<span class="app-user-name">Vera VicePres</span>' in html
    assert '<span class="app-user-role">Vice President</span>' in html
