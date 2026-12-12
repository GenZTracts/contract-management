"""The reader must cope with contracts worded in many different ways.

Two rules matter. A field the reader gives must be right (a wrong value that looks
right is worse than an empty one), and as many fields as possible should be filled in.
The samples in sample_contracts/ are only 20 wordings, so these tests use two more
sources: a generated set of 400 contracts (tests/reader_corpus.py) and hand-written
contracts in unlike styles (tests/reader_styles.py).
"""

import re
from collections import Counter

import pytest

from app import contract_reader as reader
from tests.reader_corpus import make_corpus
from tests.reader_styles import FRESH, NO_CALENDAR_DATE, NA, STYLES, TRAPS

FIELDS = {
    "vendor": "vendor",
    "start": "start_date",
    "end": "end_date",
    "value": "value",
    "auto": "auto_renew",
    "notice": "notice_period_days",
}


def read(text: str) -> dict:
    return reader.read_fields(" ".join(text.split()))


def judge(found: dict, expected: dict) -> Counter:
    """Count each field as right, empty or wrong. NA fields are not counted."""
    tally = Counter()
    for key, field in FIELDS.items():
        want, got = expected[key], found[field]
        if want == NA:
            continue
        tally["right" if got == want else "empty" if got is None else "WRONG"] += 1
    return tally


# --- generated contracts ------------------------------------------------------------

# the corpus names these answers differently from the reader's fields
CORPUS_FIELDS = {
    "vendor": "vendor",
    "start_date": "start_date",
    "end_date": "end_date",
    "value": "value",
    "contract_type": "contract_type",
    "auto_renew": "auto_renew",
    "notice_period_days": "notice_period_days",
}


def same(got, want) -> bool:
    if isinstance(want, str) and isinstance(got, str):
        return got.lower() == want.lower()
    return got == want


def judge_corpus(noise: bool) -> tuple[Counter, list]:
    """(how many of each field were right, every wrong answer) over the 400 contracts."""
    rights, wrong = Counter(), []
    for doc in make_corpus(400, noise=noise):
        found = reader.read_fields(" ".join(doc["text"].split()))
        for field in CORPUS_FIELDS:
            want, got = doc["expect"][field], found[field]
            if same(got, want):
                rights[field] += 1
            elif got is not None:
                wrong.append((doc["id"], field, want, got))
    return rights, wrong


@pytest.mark.parametrize("noise", [False, True], ids=["clean text", "scan-like text"])
def test_generated_contracts_are_never_read_wrongly(noise):
    assert not judge_corpus(noise)[1][:5]


def test_generated_clean_contracts_are_read_in_full():
    rights, _ = judge_corpus(noise=False)
    assert all(count >= 396 for count in rights.values()), rights  # 99% of 400


def test_generated_scan_like_contracts_are_mostly_read():
    rights, _ = judge_corpus(noise=True)
    assert all(count >= 380 for count in rights.values()), rights  # 95% of 400


# --- hand-written contracts ---------------------------------------------------------


@pytest.mark.parametrize("label,text,expected", STYLES + FRESH + TRAPS + NO_CALENDAR_DATE,
                         ids=lambda v: v if isinstance(v, str) and len(v) < 40 else "")
def test_hand_written_contract_is_never_read_wrongly(label, text, expected):
    tally = judge(read(text), expected)
    assert tally["WRONG"] == 0, (label, read(text))


def test_hand_written_contracts_are_mostly_read():
    total = Counter()
    for _, text, expected in STYLES + FRESH + TRAPS + NO_CALENDAR_DATE:
        total += judge(read(text), expected)
    assert total["right"] / (total["right"] + total["empty"]) >= 0.95, total


def test_a_lease_with_no_calendar_date_leaves_the_dates_empty():
    found = read(NO_CALENDAR_DATE[0][1])
    assert found["start_date"] is None and found["end_date"] is None
    assert str(found["value"]) == "30600.00" and found["value_note"]


# --- details ------------------------------------------------------------------------


def numbered_page(sentence: str, first: int = 40, every: int = 8) -> str:
    """The sentence's words with a margin line number after every few of them."""
    words, out = sentence.split(), []
    for i, word in enumerate(words):
        out.append(word)
        if (i + 1) % every == 0:
            out.append(str(first + (i + 1) // every))
    return " ".join(out)


def test_margin_line_numbers_are_removed_but_figures_are_kept():
    sentence = (
        "The term of this lease is for a period of two long years and the tenant shall pay "
        "all invoices within 30 days of receipt or the landlord may charge interest on the "
        "late amount until it is paid in full by the tenant without any set off at all today"
    )
    page = numbered_page(sentence)
    assert re.search(r"\b4[1-9]\b", page)  # the numbers are there before cleaning
    cleaned = reader.strip_margin_numbers(page)
    assert cleaned == sentence


def test_a_figure_next_to_a_line_number_survives():
    sentence = (
        "The tenant shall give the landlord at least 60 days written notice before it ends "
        "this lease and shall pay all rent due within 30 days of each invoice it receives "
        "from the landlord during the original term of this lease agreement as stated above"
    )
    cleaned = reader.strip_margin_numbers(numbered_page(sentence, first=58, every=5))
    assert "60 days" in cleaned and "30 days" in cleaned


def test_few_numbers_are_not_taken_for_line_numbers():
    text = "Section 3 lasts 4 years and 5 renewals"
    assert reader.strip_margin_numbers(text) == text


@pytest.mark.parametrize(
    "text,year,month,day",
    [
        ("effective March 5, 2024.", 2024, 3, 5),
        ("effective March 5th, 2024.", 2024, 3, 5),
        ("effective 5 March 2024.", 2024, 3, 5),
        ("effective the 5th day of March, 2024.", 2024, 3, 5),
        ("effective 03/05/2024.", 2024, 3, 5),
        ("effective 2024-03-05.", 2024, 3, 5),
        ("effective Mar. 5, 2024.", 2024, 3, 5),
    ],
)
def test_every_date_style_is_read(text, year, month, day):
    found = reader.read_fields("Agreement " + text)
    assert (found["start_date"].year, found["start_date"].month, found["start_date"].day) == (year, month, day)


def test_a_term_in_words_gives_the_end_date():
    found = reader.read_fields(
        "Agreement effective January 15, 2025. The initial term is thirty-six (36) months."
    )
    assert str(found["end_date"]) == "2028-01-14"


def test_a_renewal_option_is_not_automatic_renewal():
    found = reader.read_fields(
        "Lease. Tenant may extend the term for two additional periods of five years by written notice."
    )
    assert found["auto_renew"] is False


def test_a_rent_times_the_term_is_worked_out_and_explained():
    found = reader.read_fields(
        "Equipment lease. Effective Date: February 1, 2025. Lease term: 48 months. Monthly rent: $2,150.00."
    )
    assert str(found["value"]) == "103200.00" and "per month" in found["value_note"]


def test_a_late_fee_is_not_the_contract_value():
    found = reader.read_fields(
        "Supplies Agreement. A late fee of $50 applies after 30 days. Insurance of $1,000,000 is required."
    )
    assert found["value"] is None
