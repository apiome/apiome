"""The pure rules of data usage monitoring — CAG-2.4 (#6984)."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from pydantic import ValidationError

from app.agreement_data_sharing_model import (
    DataSharingElementIn,
    DataSharingUsageLimits,
    build_spec,
    element_snapshot,
    usage_limits_of,
)
from app.agreement_usage_model import (
    DEFAULT_RANGE_DAYS,
    MAX_EVENTS_PER_REPORT,
    MAX_RANGE_DAYS,
    AgreementUsageEventIn,
    AgreementUsageEventsBody,
    AgreementUsageSettingsBody,
    breach_term_id,
    daily_series,
    effective_limit,
    is_usage_term,
    permitted_types,
    resolve_range,
    retained_until,
    usage_level,
    usage_percent,
    worst_level,
)

CS = "c5000000-0000-4000-8000-000000000001"


@pytest.mark.parametrize(
    "level,handling,expected",
    [
        ("read", {}, ("read", "export")),
        ("aggregate_only", {}, ("read", "export")),
        ("write", {}, ("read", "write", "export")),
        ("write", {"no_export": True}, ("read", "write")),
        ("read", None, ("read", "export")),
    ],
)
def test_permitted_types_follow_the_access_level_and_handling(level, handling, expected) -> None:
    assert permitted_types(level, handling) == expected


def test_effective_limit_is_zero_for_a_type_not_permitted_and_none_without_a_limit() -> None:
    limits = {"reads_per_day": 4000, "writes_per_day": None, "exports_per_day": 10}
    assert effective_limit("read", "read", {}, limits) == 4000
    assert effective_limit("write", "read", {}, limits) == 0
    assert effective_limit("write", "write", {}, limits) is None
    assert effective_limit("export", "read", {"no_export": True}, limits) == 0
    assert effective_limit("export", "read", {}, limits) == 10


@pytest.mark.parametrize(
    "used,limit,level",
    [
        (0, None, "green"),
        (10**9, None, "green"),
        (0, 0, "green"),
        (1, 0, "red"),
        (3199, 4000, "green"),
        (3200, 4000, "yellow"),
        (3999, 4000, "yellow"),
        (4000, 4000, "red"),
        (4120, 4000, "red"),
        (4, 5, "yellow"),
        (3, 5, "green"),
    ],
)
def test_levels_start_at_80_and_100_percent(used: int, limit, level: str) -> None:
    assert usage_level(used, limit) == level


def test_percent_rounds_down_and_needs_a_positive_limit() -> None:
    assert usage_percent(3999, 4000) == 99
    assert usage_percent(4120, 4000) == 103
    assert usage_percent(5, 0) is None
    assert usage_percent(5, None) is None


def test_worst_level() -> None:
    assert worst_level([]) == "green"
    assert worst_level(["green", "yellow"]) == "yellow"
    assert worst_level(["yellow", "red", "green"]) == "red"


def test_breach_term_ids_name_the_class() -> None:
    term = breach_term_id(CS)
    assert term == f"data-sharing/{CS}" and len(term) <= 100
    assert is_usage_term(term)
    assert not is_usage_term("term-1") and not is_usage_term(None)


def test_range_defaults_to_the_last_30_days_and_is_bounded() -> None:
    today = date(2026, 12, 4)
    since, until = resolve_range(None, None, today=today)
    assert until == today and (until - since).days + 1 == DEFAULT_RANGE_DAYS
    assert resolve_range(date(2026, 1, 1), date(2026, 1, 1), today=today) == (date(2026, 1, 1), date(2026, 1, 1))
    with pytest.raises(ValueError):
        resolve_range(date(2026, 2, 1), date(2026, 1, 1), today=today)
    with pytest.raises(ValueError):
        resolve_range(date(2025, 1, 1), date(2026, 1, 3), today=today)
    assert MAX_RANGE_DAYS == 366


def test_retention_ends_archive_days_after_the_agreement() -> None:
    assert retained_until(None, 365) is None
    assert retained_until(date(2026, 1, 31), 0) == date(2026, 1, 31)
    assert retained_until(date(2026, 1, 31), 30) == date(2026, 3, 2)


def test_daily_series_fills_every_day() -> None:
    rows = [
        {"day": date(2026, 3, 2), "access_type": "read", "used": 7},
        {"day": datetime(2026, 3, 2, tzinfo=timezone.utc), "access_type": "read", "used": 3},
        {"day": date(2026, 3, 3), "access_type": "export", "used": 1},
    ]
    series = daily_series(rows, date(2026, 3, 1), date(2026, 3, 3))
    assert series == [
        {"day": date(2026, 3, 1), "read": 0, "write": 0, "export": 0},
        {"day": date(2026, 3, 2), "read": 10, "write": 0, "export": 0},
        {"day": date(2026, 3, 3), "read": 0, "write": 0, "export": 1},
    ]


def test_an_event_needs_a_party_and_a_known_type() -> None:
    event = AgreementUsageEventIn(
        class_schema_id=CS, access_type="read", party="  Globex ", detail="  ", external_id=" e-1 "
    )
    assert event.party == "Globex" and event.detail is None and event.external_id == "e-1" and event.quantity == 1
    with pytest.raises(ValidationError):
        AgreementUsageEventIn(class_schema_id=CS, access_type="delete", party="Globex")
    with pytest.raises(ValidationError):
        AgreementUsageEventIn(class_schema_id=CS, access_type="read", party="   ")
    with pytest.raises(ValidationError):
        AgreementUsageEventIn(class_schema_id=CS, access_type="read", party="Globex", quantity=0)
    with pytest.raises(ValidationError):
        AgreementUsageEventIn(class_schema_id=CS, access_type="read", party="Globex", surprise=True)


def test_a_report_carries_1_to_500_events() -> None:
    one = {"class_schema_id": CS, "access_type": "read", "party": "Globex"}
    assert len(AgreementUsageEventsBody(events=[one]).events) == 1
    with pytest.raises(ValidationError):
        AgreementUsageEventsBody(events=[])
    with pytest.raises(ValidationError):
        AgreementUsageEventsBody(events=[one] * (MAX_EVENTS_PER_REPORT + 1))


def test_settings_bound_the_archive_period() -> None:
    assert AgreementUsageSettingsBody(archive_days=0).archive_days == 0
    with pytest.raises(ValidationError):
        AgreementUsageSettingsBody(archive_days=-1)
    with pytest.raises(ValidationError):
        AgreementUsageSettingsBody(archive_days=3651)


# ------------------------------------------------------------------ data sharing (usage limits)


def test_an_element_takes_optional_daily_limits() -> None:
    element = DataSharingElementIn(
        class_schema_id=CS,
        included_properties=["id"],
        access_level="read",
        usage_limits={"reads_per_day": 4000},
    )
    assert element.usage_limits.model_dump() == {"reads_per_day": 4000, "writes_per_day": None, "exports_per_day": None}
    assert DataSharingElementIn(class_schema_id=CS, included_properties=["id"], access_level="read").usage_limits == (
        DataSharingUsageLimits()
    )
    with pytest.raises(ValidationError):
        DataSharingUsageLimits(reads_per_day=0)
    with pytest.raises(ValidationError):
        DataSharingUsageLimits(hourly=3)


def test_usage_limits_of_reads_any_stored_shape() -> None:
    assert usage_limits_of(None) == {"reads_per_day": None, "writes_per_day": None, "exports_per_day": None}
    assert usage_limits_of('{"reads_per_day": 5}')["reads_per_day"] == 5
    assert usage_limits_of({"reads_per_day": True, "exports_per_day": 2.0}) == {
        "reads_per_day": None,
        "writes_per_day": None,
        "exports_per_day": 2,
    }


def _row(**extra):
    return {
        "class_schema_id": CS,
        "project_slug": "crm",
        "version_label": "1.0.0",
        "class_name": "Customer",
        "included_properties": ["id"],
        "access_level": "read",
        "handling_requirements": {},
        **extra,
    }


def test_snapshots_carry_limits_only_when_set_so_old_hashes_hold() -> None:
    assert "usage_limits" not in element_snapshot(_row())
    assert "usage_limits" not in element_snapshot(_row(usage_limits={}))
    assert element_snapshot(_row(usage_limits={"reads_per_day": 4000}))["usage_limits"]["reads_per_day"] == 4000


def test_the_spec_names_the_limits() -> None:
    agreement = {"id": "a", "title": "T", "status": "active", "version": 2, "parties": []}
    element = {**_row(usage_limits={"exports_per_day": 3}), "properties": [], "available": True}
    spec = build_spec(agreement, [element], content_hash=None)
    assert spec["shares"][0]["usage_limits"] == {"reads_per_day": None, "writes_per_day": None, "exports_per_day": 3}
