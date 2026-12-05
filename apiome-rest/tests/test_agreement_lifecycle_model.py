"""The pure lifecycle rules — CAG-1.6 (#6980): the score, the health badge, the renewal thresholds."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.agreement_lifecycle_model import (
    EXPIRING_WINDOW_DAYS,
    RENEWAL_THRESHOLDS,
    AgreementBreachBody,
    AgreementBreachResolveBody,
    agreement_health,
    compliance_score,
    month_end,
    renewal_threshold,
    utc_today,
)

TODAY = date(2026, 12, 4)


@pytest.mark.parametrize(
    "status, terms, breached, expected",
    [
        ("active", 4, 0, 100),
        ("violated", 4, 1, 75),
        ("violated", 3, 1, 66),  # rounds down: one open breach never reads better than it is
        ("violated", 3, 2, 33),
        ("violated", 2, 2, 0),
        ("violated", 2, 5, 0),  # more breached ids than clauses cannot go below zero
        ("active", 0, 0, None),  # nothing to comply with
        ("draft", 4, 0, None),
        ("in_review", 4, 0, None),
        ("expired", 4, 1, None),
        ("terminated", 4, 0, None),
    ],
)
def test_the_score_is_the_share_of_clauses_without_an_open_breach(status, terms, breached, expected) -> None:
    assert compliance_score(status, terms, breached) == expected


def test_the_score_is_deterministic() -> None:
    assert {compliance_score("violated", 7, 2) for _ in range(5)} == {71}


@pytest.mark.parametrize(
    "status, days_to_end, open_breaches, expected",
    [
        ("active", None, 0, "compliant"),
        ("active", 400, 0, "compliant"),
        ("active", EXPIRING_WINDOW_DAYS + 1, 0, "compliant"),
        ("active", EXPIRING_WINDOW_DAYS, 0, "warning"),
        ("active", 0, 0, "warning"),
        ("active", -1, 0, "warning"),  # ended, and the engine has not expired it yet
        ("active", 400, 1, "violated"),  # reported, and the engine has not flagged it yet
        ("violated", 400, 0, "violated"),
        ("violated", 10, 2, "violated"),  # a violation outranks an approaching end
        ("draft", 10, 0, None),
        ("in_review", 10, 0, None),
        ("expired", -5, 0, None),
        ("terminated", 10, 1, None),
    ],
)
def test_health_is_violated_then_warning_then_compliant(status, days_to_end, open_breaches, expected) -> None:
    end = None if days_to_end is None else TODAY + timedelta(days=days_to_end)
    assert agreement_health(status, end, open_breaches, TODAY) == expected


@pytest.mark.parametrize(
    "days_left, expected",
    [
        (120, None),
        (91, None),
        (90, 90),
        (61, 90),
        (60, 60),
        (31, 60),
        (30, 30),
        (8, 30),
        (7, 7),
        (1, 7),
        (0, 7),
        (-1, None),
    ],
)
def test_the_renewal_notice_due_is_the_nearest_threshold_reached(days_left, expected) -> None:
    # CAG-2.3 (#6983) added the 7-day notice to the defaults.
    assert renewal_threshold(days_left) == expected
    assert RENEWAL_THRESHOLDS == (90, 60, 30, 7)


@pytest.mark.parametrize("days_left, expected", [(45, None), (14, 14), (3, 3), (2, 3)])
def test_an_agreement_s_own_lead_times_replace_the_defaults(days_left, expected) -> None:
    assert renewal_threshold(days_left, (14, 3)) == expected


@pytest.mark.parametrize(
    "today, expected",
    [
        (date(2026, 12, 4), date(2026, 12, 31)),
        (date(2026, 12, 31), date(2026, 12, 31)),
        (date(2027, 1, 1), date(2027, 1, 31)),
        (date(2028, 2, 10), date(2028, 2, 29)),
        (date(2027, 2, 10), date(2027, 2, 28)),
    ],
)
def test_month_end_is_the_last_day_of_the_calendar_month(today, expected) -> None:
    assert month_end(today) == expected


def test_today_is_the_utc_day() -> None:
    assert abs((utc_today() - datetime.now(timezone.utc).date()).days) <= 1


def test_a_breach_names_a_clause_and_trims_its_words() -> None:
    body = AgreementBreachBody.model_validate({"term_id": " term-2 ", "observed": 97.5, "note": "  Outage.  "})
    assert (body.term_id, body.observed, body.note, body.occurred_at) == ("term-2", 97.5, "Outage.", None)
    assert AgreementBreachBody.model_validate({"term_id": "term-1", "note": "   "}).note is None


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"term_id": ""},
        {"term_id": "   "},
        {"term_id": "t" * 101},
        {"term_id": "term-1", "note": "x" * 1001},
        {"term_id": "term-1", "observed": "fast"},
        {"term_id": "term-1", "observed": float("nan")},
        {"term_id": "term-1", "occurred_at": "yesterday"},
        {"term_id": "term-1", "severity": "high"},
    ],
)
def test_a_malformed_breach_is_refused(body) -> None:
    with pytest.raises(ValidationError):
        AgreementBreachBody.model_validate(body)


def test_a_resolution_note_is_optional_and_bounded() -> None:
    assert AgreementBreachResolveBody.model_validate({}).note is None
    assert AgreementBreachResolveBody.model_validate({"note": " Credit issued. "}).note == "Credit issued."
    with pytest.raises(ValidationError):
        AgreementBreachResolveBody.model_validate({"note": "x" * 1001})
    with pytest.raises(ValidationError):
        AgreementBreachResolveBody.model_validate({"resolved": True})
