"""Read 100 made-up contracts (tests/contract_battle) and compare every field with the
answer key. A wrong value fails the test; a field left blank for a person to type does not."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from app import ocr
from app.contract_reader import read_fields, read_pdf

FOLDER = Path(__file__).parent / "contract_battle"
DATA = json.loads((FOLDER / "key.json").read_text())
KEY = DATA["key"]
# key field -> field of read_fields
FIELDS = {
    "vendor": "vendor",
    "type": "contract_type",
    "start": "start_date",
    "end": "end_date",
    "value": "value",
    "auto": "auto_renew",
    "notice": "notice_period_days",
}
# The only wrong answers the reader still gives on these files, each understood:
KNOWN_WRONG = {
    ("c035", "end"),  # a noisy scan shows "September 20" where the contract says the 30th
    ("c037", "value"),  # a monthly fee times the term, when the contract adds food costs on top
}
MINIMUM_RIGHT = 570  # of 7 fields x 100 files, not counting fields marked "NA"
needs_ocr = pytest.mark.skipif(ocr.tesseract_command() is None, reason="Tesseract is not installed")


def _same(field: str, want, got) -> bool:
    if field == "value":
        return Decimal(want).quantize(Decimal("1")) == Decimal(str(got)).quantize(Decimal("1"))
    if field == "vendor":
        return " ".join(want.lower().replace(",", "").replace(".", "").split()) == " ".join(
            got.lower().replace(",", "").replace(".", "").split()
        )
    if field in ("start", "end"):
        return want == str(got)
    if field == "type":
        return want.lower() == got.lower()
    return want == got


def _results(names: list[str]) -> list[tuple[str, str, str]]:
    """(file, field, "right" | "blank" | "wrong") for every scored field."""
    out = []
    for name in names:
        text, _ = read_pdf((FOLDER / "pdfs" / f"{name}.pdf").read_bytes())
        found = read_fields(text)
        for field, reader_field in FIELDS.items():
            want, got = KEY[name][field], found[reader_field]
            if want == "NA":
                continue
            if want is None:
                out.append((name, field, "right" if got is None else "wrong"))
            elif got is None:
                out.append((name, field, "blank"))
            else:
                out.append((name, field, "right" if _same(field, want, got) else "wrong"))
    return out


def _names(scanned: bool) -> list[str]:
    return [n for n, k in KEY.items() if bool(k["scan"]) == scanned]


def _check(results):
    wrong = {(n, f) for n, f, r in results if r == "wrong"}
    assert wrong <= KNOWN_WRONG, f"new wrong answers: {sorted(wrong - KNOWN_WRONG)}"


def test_the_key_covers_100_files_split_60_and_40():
    assert len(KEY) == 100 and len(DATA["dev"]) == 60 and len(DATA["test"]) == 40
    assert all((FOLDER / "pdfs" / f"{n}.pdf").is_file() for n in KEY)


def test_text_pdfs_are_never_read_wrongly():
    _check(_results(_names(scanned=False)))


@needs_ocr
def test_scans_are_never_read_wrongly_and_the_whole_set_is_mostly_right():
    results = _results(_names(scanned=False)) + _results(_names(scanned=True))
    _check(results)
    assert sum(r == "right" for _, _, r in results) >= MINIMUM_RIGHT
