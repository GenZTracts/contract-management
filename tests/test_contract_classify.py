from datetime import date

from app.contract_status import (
    ACTIVE,
    COMING_DUE,
    EXPIRED,
    classify,
    days_label,
    one_month_after,
)

TODAY = date(2026, 12, 4)


def test_past_end_date_is_expired():
    assert classify(date(2026, 12, 3), TODAY) == EXPIRED


def test_ending_today_is_coming_due_not_expired():
    assert classify(TODAY, TODAY) == COMING_DUE


def test_last_day_of_window_is_coming_due():
    assert classify(date(2027, 1, 4), TODAY) == COMING_DUE


def test_day_after_window_is_active():
    assert classify(date(2027, 1, 5), TODAY) == ACTIVE


def test_one_month_after_clamps_short_months():
    assert one_month_after(date(2027, 1, 31)) == date(2027, 2, 28)
    assert one_month_after(date(2026, 12, 31)) == date(2027, 1, 31)


def test_days_label_expired():
    assert days_label(date(2026, 11, 30), TODAY) == "Expired 4 days ago"
    assert days_label(date(2026, 12, 3), TODAY) == "Expired 1 day ago"


def test_days_label_today_and_future():
    assert days_label(TODAY, TODAY) == "Ends today"
    assert days_label(date(2026, 12, 5), TODAY) == "Expires in 1 day"
    assert days_label(date(2026, 12, 31), TODAY) == "Expires in 27 days"
    assert days_label(date(2031, 9, 30), TODAY) == "Expires in 1,761 days"
