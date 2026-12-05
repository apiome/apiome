"""The rules of renewing an agreement — CAG-2.3 (#6983).

Pure functions and request bodies of :mod:`app.agreement_renewal_model`: the next period, the decision
deadline, the opt-out window, the notice due and what the settings body accepts.
"""

from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from app.agreement_renewal_model import (
    DEFAULT_DECISION_DAYS,
    DEFAULT_NOTICE_DAYS,
    OPT_OUT_WINDOW_DAYS,
    RenewalConfigBody,
    RenewalOptOutBody,
    RenewalRequestBody,
    add_months,
    decision_deadline,
    next_period,
    notice_due,
    opt_out_until,
)


@pytest.mark.parametrize(
    "day, months, expected",
    [
        (date(2026, 1, 31), 1, date(2026, 2, 28)),
        (date(2028, 1, 31), 1, date(2028, 2, 29)),
        (date(2026, 11, 15), 3, date(2027, 2, 15)),
        (date(2026, 3, 31), -1, date(2026, 2, 28)),
        (date(2026, 12, 1), 12, date(2027, 12, 1)),
    ],
)
def test_add_months_clamps_to_a_shorter_month(day: date, months: int, expected: date) -> None:
    assert add_months(day, months) == expected


@pytest.mark.parametrize(
    "start, end, expected",
    [
        # A calendar year renews for the next calendar year, leap day included.
        ((2027, 1, 1), (2027, 12, 31), ((2028, 1, 1), (2028, 12, 31))),
        ((2028, 1, 1), (2028, 12, 31), ((2029, 1, 1), (2029, 12, 31))),
        # A quarter from mid-month renews for the next quarter.
        ((2026, 3, 15), (2026, 6, 14), ((2026, 6, 15), (2026, 9, 14))),
        # A month ending on the last day renews to the next month's last day.
        ((2026, 1, 1), (2026, 1, 31), ((2026, 2, 1), (2026, 2, 28))),
        # Anything else renews for the same number of days.
        ((2026, 1, 1), (2026, 1, 10), ((2026, 1, 11), (2026, 1, 20))),
        ((2026, 5, 5), (2026, 5, 5), ((2026, 5, 6), (2026, 5, 6))),
    ],
)
def test_the_next_period_has_the_same_length(start, end, expected) -> None:
    got = next_period(date(*start), date(*end))
    assert got == (date(*expected[0]), date(*expected[1]))


def test_the_decision_deadline_counts_back_from_the_end() -> None:
    assert decision_deadline(date(2027, 6, 30), 30) == date(2027, 5, 31)
    assert decision_deadline(None, 30) is None


def test_the_opt_out_window_is_fourteen_days_and_never_past_the_end() -> None:
    assert OPT_OUT_WINDOW_DAYS == 14
    assert opt_out_until(date(2027, 5, 31), date(2027, 6, 30)) == date(2027, 6, 14)
    # Scheduled late (the engine was away): the window closes on the end date itself.
    assert opt_out_until(date(2027, 6, 25), date(2027, 6, 30)) == date(2027, 6, 30)


@pytest.mark.parametrize(
    "days_left, lead_times, expected",
    [
        (100, DEFAULT_NOTICE_DAYS, None),
        (90, DEFAULT_NOTICE_DAYS, 90),
        (8, DEFAULT_NOTICE_DAYS, 30),
        (7, DEFAULT_NOTICE_DAYS, 7),
        (0, DEFAULT_NOTICE_DAYS, 7),
        (-1, DEFAULT_NOTICE_DAYS, None),
        (10, (45, 10), 10),
        (11, (45, 10), 45),
    ],
)
def test_the_notice_due_is_the_nearest_lead_time_reached(days_left, lead_times, expected) -> None:
    assert notice_due(days_left, lead_times) == expected


def test_the_settings_default_to_manual_with_the_standard_lead_times() -> None:
    body = RenewalConfigBody(mode="manual")
    assert body.notice_days == [90, 60, 30, 7]
    assert body.decision_days == DEFAULT_DECISION_DAYS == 30


def test_lead_times_are_kept_longest_first() -> None:
    assert RenewalConfigBody(mode="manual", notice_days=[7, 120, 30]).notice_days == [120, 30, 7]


@pytest.mark.parametrize(
    "payload",
    [
        {"mode": "manual", "notice_days": []},
        {"mode": "manual", "notice_days": [0]},
        {"mode": "manual", "notice_days": [366]},
        {"mode": "manual", "notice_days": [30, 30]},
        {"mode": "manual", "notice_days": [1, 2, 3, 4, 5, 6, 7]},
        {"mode": "manual", "decision_days": 0},
        {"mode": "manual", "decision_days": 400},
        {"mode": "weekly"},
        {"mode": "manual", "surprise": True},
        # Auto needs room for the 14-day opt-out window before the end.
        {"mode": "auto", "decision_days": 13},
    ],
)
def test_the_settings_refuse_what_cannot_work(payload) -> None:
    with pytest.raises(ValidationError):
        RenewalConfigBody.model_validate(payload)


def test_auto_takes_a_deadline_of_fourteen_days_or_more() -> None:
    assert RenewalConfigBody(mode="auto", decision_days=14).decision_days == 14
    assert RenewalConfigBody(mode="manual", decision_days=3).decision_days == 3


def test_an_opt_out_names_a_party_and_trims_its_text() -> None:
    body = RenewalOptOutBody(party="  Globex ", reason="   ")
    assert body.party == "Globex" and body.reason is None
    with pytest.raises(ValidationError):
        RenewalOptOutBody(party="   ")


def test_a_renewal_request_may_say_why() -> None:
    assert RenewalRequestBody().reason is None
    assert RenewalRequestBody(reason=" New year ").reason == "New year"
