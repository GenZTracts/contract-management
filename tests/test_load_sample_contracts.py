import csv
import os

import pytest

from db.connection import get_connection
from scripts import load_sample_contracts as loader

# --- Pure logic: no database needed ---


def test_title_is_counterparty_comma_space_type():
    assert loader.build_title("Pinegrove Meridian Corp.", "equipment lease") == (
        "Pinegrove Meridian Corp., equipment lease"
    )


def test_auto_renew_yes_no_to_bit():
    assert loader.parse_auto_renew("yes") == 1
    assert loader.parse_auto_renew("no") == 0


def test_auto_renew_rejects_other_values():
    with pytest.raises(ValueError):
        loader.parse_auto_renew("maybe")


def test_empty_notice_period_is_none():
    assert loader.parse_notice_period("") is None
    assert loader.parse_notice_period("90") == 90


def test_answer_key_has_20_rows_and_valid_fields():
    with loader.CSV_PATH.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 20
    for row in rows:
        loader.parse_auto_renew(row["auto_renew"])
        loader.parse_notice_period(row["notice_period_days"])


# --- Database tests: skipped without a connection string. Always rolled back. ---

needs_db = pytest.mark.skipif(
    not os.environ.get("DB_CONNECTION_STRING"), reason="DB_CONNECTION_STRING not set"
)


def _row(n, **overrides):
    row = {
        "filename": f"test_load_{n}.pdf",
        "counterparty": f"Test Counterparty {n}",
        "contract_type": "consulting",
        "services": "Synthetic services",
        "start_date": "2025-01-01",
        "end_date": "2025-12-31",
        "auto_renew": "no",
        "notice_period_days": "",
        "value": "1000",
        "department": "Synthetic Test Department",
    }
    row.update(overrides)
    return row


@pytest.fixture
def conn():
    connection = get_connection()
    try:
        yield connection
    finally:
        connection.rollback()
        connection.close()


@needs_db
def test_load_inserts_then_skips_on_rerun(conn):
    cursor = conn.cursor()
    rows = [_row(1), _row(2, auto_renew="yes", notice_period_days="30")]
    assert loader.load_rows(cursor, rows) == (2, 0)
    assert loader.load_rows(cursor, rows) == (0, 2)
    stored = cursor.execute(
        "SELECT status, auto_renew, notice_period_days FROM contracts "
        "WHERE pdf_path = ?",
        "test_load_2.pdf",
    ).fetchone()
    assert (stored.status, stored.auto_renew, stored.notice_period_days) == (
        "Approved",
        True,
        30,
    )


@needs_db
def test_failure_midway_leaves_nothing_after_rollback(conn):
    cursor = conn.cursor()
    with pytest.raises(ValueError):
        loader.load_rows(cursor, [_row(10), _row(11, auto_renew="bad")])
    conn.rollback()
    count = cursor.execute(
        "SELECT COUNT(*) FROM contracts WHERE pdf_path LIKE 'test_load_1%'"
    ).fetchone()[0]
    assert count == 0
