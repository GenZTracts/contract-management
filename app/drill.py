"""Drill-down from a dashboard chart to the Contracts list.

Each chart section links to /contracts with the rules for the contracts it counts.
This only ever NARROWS the list get_contracts() returned for the user, so a crafted
address cannot show anything the user may not already see. A value that makes no
sense matches nothing.
"""

from urllib.parse import quote, urlencode

# The two sets of contracts the dashboard draws from. The dashboard itself uses
# these too, so a chart and its list can never disagree.
POPULATIONS = {
    # Supervisor / Manager bars: dated contracts that have a value.
    "valued": lambda c: bool(c["state"]) and c["value"] is not None,
    # Most charts: also a real value and a vendor.
    "charts": lambda c: (
        bool(c["state"]) and c["value"] is not None and c["value"] > 0 and bool(c["vendor"])
    ),
}

# Query names used only by drill-down. Status and contract type reuse the list's own
# `status` and `contract_type` filters, so its dropdowns show them.
KEYS = ("from", "dept", "ending", "contract", "loader", "type_group")


def population(contracts: list[dict], name: str) -> list[dict]:
    rule = POPULATIONS.get(name)
    return [c for c in contracts if rule(c)] if rule else []


def link(source: str, picked: list[str] | None = None, **criteria) -> str:
    """The Contracts list address for one chart section.

    `picked` are the departments ticked on the dashboard; a section that is about one
    department passes `dept` itself instead.
    """
    params = {"from": source, **criteria}
    if "dept" not in params and picked:
        params["dept"] = picked
    return "/contracts?" + urlencode(params, doseq=True, quote_via=quote)


def read(query) -> dict:
    """The drill-down rules in a request's query string ({} if there are none)."""
    rules = {}
    for key in KEYS:
        values = [v.strip()[:100] for v in query.getlist(key) if v.strip()]
        if values:
            rules[key] = values if key == "dept" else values[0]
    return rules


def apply(contracts: list[dict], rules: dict, known_types) -> list[dict]:
    """The contracts (already carrying "state") that match every rule."""
    rows = population(contracts, rules["from"]) if "from" in rules else list(contracts)
    if "dept" in rules:
        rows = [c for c in rows if c["department"] in rules["dept"]]
    if "ending" in rules:
        rows = [c for c in rows if c["end_date"] and str(c["end_date"].year) == rules["ending"]]
    if "contract" in rules:
        rows = [c for c in rows if str(c["contract_id"]) == rules["contract"]]
    if "loader" in rules:
        rows = [c for c in rows if (c["loaded_by"] or "Unknown") == rules["loader"]]
    if "type_group" in rules:
        group = rules["type_group"]
        rows = [
            c for c in rows
            if (group == "none" and not c["contract_type"])
            or (group == "other" and c["contract_type"] not in known_types)
        ]
    return rows


def describe(rules: dict, status_label: str, contract_type: str) -> str:
    """One line saying what was clicked."""
    parts = []
    if status_label:
        parts.append(status_label)
    if contract_type:
        parts.append(contract_type.title())
    if "type_group" in rules:
        parts.append("Other contract types" if rules["type_group"] == "other" else "No contract type")
    if "ending" in rules:
        parts.append(f"Ending in {rules['ending']}")
    if "contract" in rules:
        parts.append("One contract")
    if "loader" in rules:
        parts.append(f"Loaded by {rules['loader']}")
    if "dept" in rules:
        parts.append(", ".join(rules["dept"]))
    return " · ".join(parts) or "All contracts in the chart"
