"""Check the extractor against sample_contracts/answer_key.csv, field by field.

    python -m scripts.evaluate_extraction            # all 20 samples (OCR needs Tesseract)
    python -m scripts.evaluate_extraction --text-only

Prints one line per contract with any field that differs, then a score per field.
Reads only the sample PDFs; it does not touch the database.
"""

import csv
import sys
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

from app.extraction import ExtractionError, extract_pdf

SAMPLES = Path(__file__).resolve().parent.parent / "sample_contracts"
ANSWER_KEY = SAMPLES / "answer_key.csv"
FIELDS = (
    "counterparty", "contract_type", "services", "start_date", "end_date",
    "auto_renew", "notice_period_days", "value", "department",
)


def expected(row: dict) -> dict:
    notice = row["notice_period_days"].strip()
    return {
        "counterparty": row["counterparty"],
        "contract_type": row["contract_type"],
        "services": row["services"],
        "start_date": date.fromisoformat(row["start_date"]),
        "end_date": date.fromisoformat(row["end_date"]),
        "auto_renew": row["auto_renew"].strip().lower() == "yes",
        "notice_period_days": int(notice) if notice else None,
        "value": Decimal(row["value"]),
        "department": row["department"],
    }


def evaluate(text_only: bool = False) -> tuple[Counter, int, list[str]]:
    rows = list(csv.DictReader(ANSWER_KEY.open(newline="", encoding="utf-8")))
    departments = sorted({r["department"] for r in rows})
    correct, total, lines = Counter(), 0, []
    for row in rows:
        try:
            result = extract_pdf(SAMPLES / row["filename"], departments)
        except ExtractionError as exc:
            if text_only:
                continue
            lines.append(f"{row['filename']}: FAILED ({exc})")
            total += 1
            continue
        if text_only and result.method != "text":
            continue
        total += 1
        got = result.values()
        got["department"] = result.fields.department.value
        misses = []
        for name, want in expected(row).items():
            have = got.get(name)
            if isinstance(want, Decimal) and have is not None:
                have = Decimal(have)
            if have == want:
                correct[name] += 1
            else:
                misses.append(f"{name}: got {have!r}, expected {want!r}")
        status = "ok" if not misses else "; ".join(misses)
        lines.append(f"{row['filename']} [{result.method}]: {status}")
    return correct, total, lines


def main() -> None:
    text_only = "--text-only" in sys.argv[1:]
    correct, total, lines = evaluate(text_only)
    print("\n".join(lines))
    print(f"\nScore over {total} contracts:")
    for name in FIELDS:
        print(f"  {name:20} {correct[name]:3}/{total}")


if __name__ == "__main__":
    main()
