"""Clicking a section of a dashboard graph lists exactly the contracts it counts."""

import html
import re
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from app import main
from tests.test_home import (
    CONTRACT_ADMIN,
    MANAGER,
    SUPERVISOR,
    VP,
    db,  # noqa: F401 - fixtures
    detailed,  # noqa: F401
    open_page,
)

# detailed: today is 2026-12-08.
#   Pinewood  Cardiology  supplies     ends 2026-01-31  $100  expired
#   Quartz    Cardiology  consulting   ends 2026-12-20  $200  coming due
#   Rosewood  Radiology   maintenance  ends 2030-01-01  $300  active
ALL = {"Pinewood", "Quartz", "Rosewood"}


@pytest.fixture
def approved(detailed):  # noqa: F811
    detailed.execute("UPDATE contracts SET status = 'Approved'")
    return detailed


def drill_links(page: str) -> list[str]:
    """Every chart link on the dashboard, in page order."""
    found = re.findall(r'<a class="(?:[\w-]+ )*drill(?: [\w-]+)*"\s*(?:style="[^"]*"\s*)?href="([^"]+)"', page)
    return [html.unescape(h) for h in found]


def listed(monkeypatch, user, address: str) -> set[str]:
    """Vendor names in the Contracts list at this address."""
    page = open_page(monkeypatch, user, address)
    if 'class="contracts-table"' not in page:
        return set()
    table = page.split('class="contracts-table"')[1].split("</table>")[0]
    return {v for v in ALL if f"{v} Co" in table}


def rules(address: str) -> dict:
    return {k: v if k == "dept" else v[0] for k, v in parse_qs(urlsplit(address).query).items()}


def link_for(page: str, **wanted) -> str:
    matches = {a for a in drill_links(page) if all(rules(a).get(k) == v for k, v in wanted.items())}
    assert len(matches) >= 1, f"no link with {wanted}: {sorted(set(drill_links(page)))}"
    return sorted(matches, key=len)[0]


def check(monkeypatch, user, page, expected, **wanted):
    assert listed(monkeypatch, user, link_for(page, **wanted)) == expected, wanted


@pytest.fixture
def dashboard(approved, monkeypatch):
    return open_page(monkeypatch, CONTRACT_ADMIN, "/dashboard")


def test_status_donut_sections(dashboard, monkeypatch):
    for level, expected in [("ok", {"Rosewood"}), ("soon", {"Quartz"}), ("expired", {"Pinewood"})]:
        check(monkeypatch, CONTRACT_ADMIN, dashboard, expected, **{"from": "charts", "status": level})


def test_contract_type_slices(dashboard, monkeypatch):
    for kind, expected in [("supplies", {"Pinewood"}), ("consulting", {"Quartz"}), ("maintenance", {"Rosewood"})]:
        check(monkeypatch, CONTRACT_ADMIN, dashboard, expected, contract_type=kind)


def test_ending_year_columns(dashboard, monkeypatch):
    check(monkeypatch, CONTRACT_ADMIN, dashboard, {"Pinewood", "Quartz"}, ending="2026")
    check(monkeypatch, CONTRACT_ADMIN, dashboard, {"Rosewood"}, ending="2030")


def test_a_single_contract_bar(dashboard, monkeypatch):
    check(monkeypatch, CONTRACT_ADMIN, dashboard, {"Rosewood"}, contract="3")
    check(monkeypatch, CONTRACT_ADMIN, dashboard, {"Quartz"}, contract="2")


def test_heatmap_cells(dashboard, monkeypatch):
    check(monkeypatch, CONTRACT_ADMIN, dashboard, {"Quartz"}, contract_type="consulting", dept=["Cardiology Test"])
    check(monkeypatch, CONTRACT_ADMIN, dashboard, {"Rosewood"}, contract_type="maintenance", dept=["Radiology Test"])


@pytest.mark.parametrize("user", [SUPERVISOR, MANAGER, VP, CONTRACT_ADMIN])
def test_every_link_on_every_dashboard_lists_something_the_role_may_see(approved, monkeypatch, user):
    page = open_page(monkeypatch, user, "/dashboard")
    visible = listed(monkeypatch, user, "/contracts")
    links = set(drill_links(page))
    assert len(links) >= 5
    for address in links:
        found = listed(monkeypatch, user, address)
        assert found and found <= visible, address


def test_supervisor_type_bars_and_manager_loader_bars(approved, monkeypatch):
    page = open_page(monkeypatch, SUPERVISOR, "/dashboard")
    check(monkeypatch, SUPERVISOR, page, {"Pinewood"}, contract_type="supplies", **{"from": "valued"})
    page = open_page(monkeypatch, MANAGER, "/dashboard")
    loaders = [a for a in drill_links(page) if "loader" in rules(a)]
    assert {rules(a)["loader"] for a in loaders} == {"Sam Supervisor", "Pat Other"}
    by_loader = [listed(monkeypatch, MANAGER, a) for a in sorted(set(loaders))]
    assert sorted(by_loader, key=sorted) == [{"Pinewood"}, {"Quartz"}]


def test_links_carry_the_departments_ticked_on_the_dashboard(approved, monkeypatch):
    page = open_page(monkeypatch, CONTRACT_ADMIN, "/dashboard?department=Cardiology+Test")
    links = drill_links(page)
    assert links and all(rules(a)["dept"] == ["Cardiology Test"] for a in links)
    for address in set(links):
        assert listed(monkeypatch, CONTRACT_ADMIN, address) <= {"Pinewood", "Quartz"}, address


def test_charts_that_skip_missing_values_list_the_same(approved, monkeypatch):
    approved.execute("UPDATE contracts SET value = 0 WHERE contract_id = 1")
    page = open_page(monkeypatch, CONTRACT_ADMIN, "/dashboard")
    # The charts leave out the contract with no value (Pinewood), and so does the list.
    check(monkeypatch, CONTRACT_ADMIN, page, {"Quartz"}, ending="2026")


def test_the_list_says_what_was_clicked_and_keeps_it_when_sorting(approved, monkeypatch):
    page = open_page(monkeypatch, CONTRACT_ADMIN, "/contracts?from=charts&status=ok&dept=Radiology+Test")
    assert "From the dashboard:</strong> Active · Radiology Test." in page and "Showing 1 contract." in page
    assert '<a href="/dashboard">Back to dashboard</a>' in page  # the filter is remembered
    assert '<input type="hidden" name="dept" value="Radiology Test">' in page
    sort_links = re.findall(r'<a href="(/contracts\?sort=[^"]+)"', page)
    assert sort_links
    for address in sort_links:
        assert listed(monkeypatch, CONTRACT_ADMIN, html.unescape(address)) == {"Rosewood"}
    assert "From the dashboard" not in open_page(monkeypatch, CONTRACT_ADMIN, "/contracts")


@pytest.mark.parametrize(
    "query",
    [
        "from=everything", "from=charts&dept=Nowhere", "ending=soon",
        "contract=1%20OR%201=1", "type_group=all",
    ],
)
def test_nonsense_rules_match_nothing(approved, monkeypatch, query):
    assert listed(monkeypatch, CONTRACT_ADMIN, "/contracts?" + query) == set()


def test_a_crafted_address_cannot_show_another_departments_contracts(approved, monkeypatch):
    for query in ("contract=3", "from=charts&dept=Radiology+Test", "from=charts", "ending=2030"):
        assert "Rosewood" not in listed(monkeypatch, SUPERVISOR, "/contracts?" + query), query


def test_the_list_still_needs_a_login():
    response = TestClient(main.app, follow_redirects=False).get("/contracts?from=charts&status=ok")
    assert response.status_code == 303 and response.headers["location"] == "/login"


def test_removed_graphs_and_table_views_are_gone(dashboard):
    for gone in ("View as table", "table-view", "Contracts in force over time", "Time left against value"):
        assert gone not in dashboard, gone


def test_contracts_ending_each_year_is_a_line_with_a_point_per_year(dashboard):
    card = dashboard.split(">Contracts ending each year</h3>")[1].split("</figure>")[0]
    assert '<polyline class="series-line"' in card and "col-bar" not in card
    # 2026 to 2030, including the empty years in between; only years with contracts link.
    assert card.count('class="year-dot"') == 5
    assert card.count('<a class="drill"') == 2


def box_link(page: str, label: str) -> str | None:
    """The address a summary box links to, or None if it is not a link."""
    for address, inside in re.findall(r'<a class="stat-link drill" href="([^"]+)"[^>]*>(.*?)</a>', page, re.S):
        if f'<div class="stat-label">{label}</div>' in inside:
            return html.unescape(address)
    return None


def test_each_summary_box_lists_the_contracts_it_counts(dashboard, monkeypatch):
    for label, expected in [
        ("Active contracts", {"Rosewood"}),
        ("Coming due within 30 days", {"Quartz"}),
        ("Expired contracts", {"Pinewood"}),
        ("Total contract value", ALL),
    ]:
        assert listed(monkeypatch, CONTRACT_ADMIN, box_link(dashboard, label)) == expected, label


def test_summary_boxes_keep_the_ticked_departments(approved, monkeypatch):
    page = open_page(monkeypatch, CONTRACT_ADMIN, "/dashboard?department=Cardiology+Test")
    address = box_link(page, "Total contract value")
    assert rules(address)["dept"] == ["Cardiology Test"]
    assert listed(monkeypatch, CONTRACT_ADMIN, address) == {"Pinewood", "Quartz"}
    # nothing is active in Cardiology, so that box is not a link
    assert box_link(page, "Active contracts") is None


def test_contract_type_pie_colours_are_distinct():
    css = (main.APP_DIR / "static" / "css" / "app.css").read_text()
    colours = re.findall(r"--slot-[1-7]:\s*(#[0-9a-f]{6})", css)
    assert len(colours) == len(set(colours)) == 7


# --- the ticked departments are remembered ------------------------------------------------


def browser(monkeypatch, user=CONTRACT_ADMIN) -> TestClient:
    """One browser that keeps its cookies from page to page."""
    monkeypatch.setattr(main, "current_user", lambda request: user)
    return TestClient(main.app)


def ticked(page: str) -> list[str]:
    return re.findall(r'name="department" value="([^"]+)" id="[^"]+"\s*checked>', page)


BOTH = ["Cardiology Test", "Radiology Test"]


def test_filter_is_still_ticked_after_drilling_down_and_coming_back(approved, monkeypatch):
    web = browser(monkeypatch)
    page = web.get("/dashboard?apply=1&department=Cardiology+Test").text
    assert ticked(page) == ["Cardiology Test"]
    for address in sorted(set(drill_links(page))):
        assert web.get(address).status_code == 200
    back = web.get("/dashboard").text  # the Dashboard tab and "Back to dashboard"
    assert ticked(back) == ["Cardiology Test"]
    assert all(rules(a)["dept"] == ["Cardiology Test"] for a in drill_links(back))


def test_clicking_a_one_department_section_does_not_change_the_filter(approved, monkeypatch):
    web = browser(monkeypatch)
    web.get("/dashboard")
    web.get("/contracts?from=charts&contract_type=consulting&dept=Cardiology+Test")  # a heat map cell
    assert ticked(web.get("/dashboard").text) == BOTH


@pytest.mark.parametrize("clear", ["/dashboard?apply=1", "/dashboard?apply=1&department=Cardiology+Test&department=Radiology+Test"])
def test_show_all_or_ticking_everything_forgets_the_filter(approved, monkeypatch, clear):
    web = browser(monkeypatch)
    web.get("/dashboard?apply=1&department=Radiology+Test")
    assert ticked(web.get("/dashboard").text) == ["Radiology Test"]
    assert ticked(web.get(clear).text) == BOTH
    assert ticked(web.get("/dashboard").text) == BOTH


def test_the_form_and_show_all_mark_a_new_choice(approved, monkeypatch):
    page = browser(monkeypatch).get("/dashboard").text
    assert '<input type="hidden" name="apply" value="1">' in page
    assert '<a href="/dashboard?apply=1">Show all</a>' in page


def test_another_user_on_the_same_computer_does_not_get_the_filter(approved, monkeypatch):
    web = browser(monkeypatch)
    web.get("/dashboard?apply=1&department=Radiology+Test")
    monkeypatch.setattr(main, "current_user", lambda request: {**CONTRACT_ADMIN, "user_id": 4242})
    assert ticked(web.get("/dashboard").text) == BOTH


def test_a_tampered_cookie_cannot_reveal_another_department(approved, monkeypatch):
    web = browser(monkeypatch, VP)  # sees Radiology only
    web.cookies.set("dashboard_departments", f"u={VP['user_id']}&d=Cardiology+Test")
    page = web.get("/dashboard").text
    assert "Pinewood" not in page and "Quartz" not in page and "Rosewood" in page
