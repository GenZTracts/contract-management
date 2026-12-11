"""The Compliance and risk tiles on the Home tab. Pure functions, no database access.

The database does not yet record BAAs, insurance certificates, security reviews or a
risk rating, so only "Contracts without owners" can be counted from real data. The
other five come from app/fake_workflow.py until those fields exist.
"""

GOOD, WARN, BAD = "good", "warn", "bad"
BAA_GOOD_AT, BAA_WARN_AT = 95, 85  # percent


def count_tone(value: int, when_nonzero: str) -> str:
    return GOOD if value == 0 else when_nonzero


def baa_tone(percent: int) -> str:
    return GOOD if percent >= BAA_GOOD_AT else WARN if percent >= BAA_WARN_AT else BAD


def contracts_without_owners(contracts: list[dict]) -> int:
    return sum(1 for c in contracts if not c.get("loaded_by"))


def build_compliance(contracts: list[dict], figures: dict | None = None) -> list[dict]:
    """Six tiles. `figures` holds the numbers that cannot be counted yet (sample data)."""
    f = figures or {}
    tiles = []

    def add(label: str, value, tone: str, sample: bool, suffix: str = ""):
        tiles.append(
            {
                "label": label,
                "value": f"{value}{suffix}",
                "tone": tone,
                "sample": sample,
            }
        )

    if "baa_percent" in f:
        add(
            "Required BAA compliance",
            f["baa_percent"],
            baa_tone(f["baa_percent"]),
            True,
            "%",
        )
    if "missing_baas" in f:
        add(
            "Missing required BAAs",
            f["missing_baas"],
            count_tone(f["missing_baas"], BAD),
            True,
        )
    if "expired_insurance" in f:
        add(
            "Expired insurance certificates",
            f["expired_insurance"],
            count_tone(f["expired_insurance"], BAD),
            True,
        )
    if "security_pending" in f:
        add(
            "Security reviews pending",
            f["security_pending"],
            count_tone(f["security_pending"], WARN),
            True,
        )
    if "high_risk" in f:
        add(
            "High-risk contracts",
            f["high_risk"],
            count_tone(f["high_risk"], WARN),
            True,
        )
    owners = contracts_without_owners(contracts)
    add("Contracts without owners", owners, count_tone(owners, BAD), False)
    return tiles
