"""TEMPORARY sample data, only to preview how the Home page shows a pending contract's
workflow status. Nothing here is real.

To remove it, delete this file and tests/test_fake_workflow.py, and delete the two
lines marked "TEMPORARY" in app/main.py (the import and the add_samples call).
"""

import random
from datetime import date, timedelta

from app.home_summary import deadline_info

from app import workflow as wf

# Made-up names, picked at random each time the app starts (all synthetic).
NAMES = {
    "equipment_lease": (
        ("MRI Scanner Lease", "Ultrasound Equipment Lease", "Infusion Pump Lease", "CT Imaging Lease"),
        ("Harborview Medical Leasing", "Cedar Ridge Equipment Finance", "Northwind Imaging Partners"),
    ),
    "staffing_agency": (
        ("Travel Nurse Staffing Agreement", "Locum Physician Coverage", "Per Diem Staffing Agreement"),
        ("Bluepine Staffing Group", "Meadowlark Clinical Staffing", "Summit Care Personnel"),
    ),
    "maintenance": (
        ("HVAC Maintenance Contract", "Elevator Service Agreement", "Generator Maintenance Contract"),
        ("Ironwood Facility Services", "Redfield Mechanical", "Lakeshore Building Systems"),
    ),
    "software_license": (
        ("Patient Scheduling Software License", "Billing Platform Subscription", "Telehealth Software License"),
        ("Brightpath Software", "Quillstone Systems", "Orchard Health Technologies"),
    ),
    "supplies": (
        ("Surgical Supplies Agreement", "Laboratory Reagents Supply", "Medical Gloves Supply Agreement"),
        ("Juniper Medical Supply", "Stonebridge Distribution", "Evergreen Clinical Products"),
    ),
}


def pick_name(kind: str) -> dict:
    titles, vendors = NAMES[kind]
    return {"title": random.choice(titles), "vendor": random.choice(vendors)}


# Compliance tiles that the database cannot supply yet (see app/compliance.py).
COMPLIANCE_FIGURES = {
    "baa_percent": 96,
    "missing_baas": 6,
    "expired_insurance": 4,
    "security_pending": 9,
    "high_risk": 12,
}

SAMPLES = (
    {
        "contract_id": -1,
        **pick_name("equipment_lease"),
        "contract_type": "equipment_lease",
        "department": "Synthetic Radiology",
        "end_date": date.today() + timedelta(days=75),
        # Pre-contract, waiting on the Department VP.
        "workflow": wf.track(wf.PRE_CONTRACT, 2),
    },
    {
        "contract_id": -2,
        **pick_name("staffing_agency"),
        "contract_type": "staffing_agency",
        "department": "Synthetic Emergency",
        "end_date": date.today() + timedelta(days=150),
        # Pre-contract, four reviews in parallel; two still to answer.
        "workflow": wf.track(
            wf.PRE_CONTRACT,
            3,
            {"Biomed": wf.APPROVED, "Facilities": wf.APPROVED},
        ),
    },
    {
        "contract_id": -3,
        **pick_name("maintenance"),
        "contract_type": "maintenance",
        "department": "Synthetic Laboratory",
        "end_date": date.today() + timedelta(days=30),
        # Pre-contract, declined by the Department VP.
        "workflow": wf.track(wf.PRE_CONTRACT, 2, declined_by="Department VP"),
    },
    {
        "contract_id": -4,
        **pick_name("software_license"),
        "contract_type": "software_license",
        "department": "Synthetic Cardiology",
        "end_date": date.today() + timedelta(days=400),
        # Contract workflow, Finance has priced it and Contracts admin is reviewing.
        "workflow": wf.track(
            wf.CONTRACT, 2, {"Finance schedule pricing": wf.APPROVED}
        ),
    },
    {
        "contract_id": -5,
        **pick_name("supplies"),
        "contract_type": "supplies",
        "department": "Synthetic Pharmacy",
        "end_date": date.today() + timedelta(days=240),
        # Contract workflow, waiting on the Gifford CEO signature.
        "workflow": wf.track(wf.CONTRACT, 6),
    },
    # Far-off deadlines, so they sort last and make a second page to try the pager on.
    {
        "contract_id": -6,
        **pick_name("equipment_lease"),
        "contract_type": "equipment_lease",
        "department": "Synthetic Oncology",
        "end_date": date.today() + timedelta(days=500),
        "workflow": wf.track(wf.PRE_CONTRACT, 1),
    },
    {
        "contract_id": -7,
        **pick_name("maintenance"),
        "contract_type": "maintenance",
        "department": "Synthetic Oncology",
        "end_date": date.today() + timedelta(days=560),
        "workflow": wf.track(wf.CONTRACT, 3),
    },
    {
        "contract_id": -8,
        **pick_name("supplies"),
        "contract_type": "supplies",
        "department": "Synthetic Pharmacy",
        "end_date": date.today() + timedelta(days=620),
        "workflow": wf.track(wf.PRE_CONTRACT, 2),
    },
)


def add_samples(
    pending: dict, departments: list[str] | None = None, today: date | None = None
) -> dict:
    """The pending-approval block with the sample contracts added after the real ones.

    `departments` is the Home page's department filter (empty means all).
    """
    wanted = [
        {
            "contract_id": s["contract_id"],
            "title": s["title"],
            "vendor": s["vendor"],
            "contract_type": s["contract_type"],
            "department": s["department"],
            "end_date": s["end_date"].isoformat(),
            "workflow": s["workflow"],
            "sample": True,
            **deadline_info(s["end_date"], today or date.today()),
        }
        for s in SAMPLES
        if not departments or s["department"] in departments
    ]
    rows = sorted(
        [*pending["rows"], *wanted], key=lambda r: (r["rank"], r.get("days", 10**6))
    )
    return {
        "count": pending["count"] + len(wanted),
        "rows": rows,
        "has_samples": bool(wanted),
    }
