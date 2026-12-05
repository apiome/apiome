"""Data usage monitoring of an agreement — CAG-2.4 (#6984).

An agreement's data sharing (CAG-2.1) says which schema classes the receiving party may use and how
(``access_level``, ``handling_requirements``), and since this ticket how much a day
(``usage_limits``). Usage monitoring compares what the party actually did against it:

* **The access log.** A gateway or the provider's service reports each access to shared data
  (``POST …/agreements/{id}/usage/events``): the class, the **access type** (``read``, ``write``,
  ``export``), the accessing party, how many records or calls it counts for (``quantity``) and when.
* **What a class permits** (:func:`permitted_types`): a ``read`` or ``aggregate_only`` class takes
  reads, a ``write`` class reads and writes; every class takes exports unless its handling says
  ``no_export``. Any use of a type the class does not permit is a deviation (its limit reads ``0``).
* **Levels** (:func:`usage_level`), per class, access type and UTC day: **green** below 80 % of the
  daily limit, **yellow** from 80 % (:data:`WARNING_PERCENT`), **red** from 100 %
  (:data:`EXCEEDED_PERCENT`). A type without a limit is always green.
* **Alerts.** The first time a day's use reaches yellow or red, the participants are emailed once
  (an ``agreement_usage_alert`` claim per day, class, type and level); reaching red also opens a
  breach of the data-sharing clause (``term_id`` :func:`breach_term_id`), which moves an active
  agreement to ``violated`` (CAG-1.6).
* **Retention.** The log is kept while the agreement exists and for ``archive_days`` (default
  :data:`DEFAULT_ARCHIVE_DAYS`) after it ends; the lifecycle engine purges it after that.

This module is the vocabulary, the request bodies and the pure rules; the rows are
:mod:`app.agreement_usage_store`.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Literal, Mapping, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, field_validator

__all__ = [
    "ACCESS_TYPES",
    "ALERT_LEVELS",
    "DEFAULT_ARCHIVE_DAYS",
    "DEFAULT_RANGE_DAYS",
    "EXCEEDED_PERCENT",
    "LEVELS",
    "LIMIT_KEY",
    "MAX_ARCHIVE_DAYS",
    "MAX_EVENTS_PER_REPORT",
    "MAX_RANGE_DAYS",
    "USAGE_OPEN_STATUSES",
    "WARNING_PERCENT",
    "AccessType",
    "AgreementUsageEventIn",
    "AgreementUsageEventsBody",
    "UsageLevel",
    "AgreementUsageSettingsBody",
    "breach_term_id",
    "daily_series",
    "effective_limit",
    "is_usage_term",
    "permitted_types",
    "resolve_range",
    "retained_until",
    "usage_level",
    "usage_percent",
    "worst_level",
]

#: The kinds of access the log counts.
ACCESS_TYPES = ("read", "write", "export")
AccessType = Literal["read", "write", "export"]

#: The compliance levels, mildest first.
LEVELS = ("green", "yellow", "red")
UsageLevel = Literal["green", "yellow", "red"]

#: The alert claimed when a day's use reaches a level (green raises none).
ALERT_LEVELS = {"yellow": "warning", "red": "exceeded"}

#: The share of a limit at which use turns yellow, and red.
WARNING_PERCENT = 80
EXCEEDED_PERCENT = 100

#: The ``usage_limits`` key that limits each access type.
LIMIT_KEY = {"read": "reads_per_day", "write": "writes_per_day", "export": "exports_per_day"}

#: The statuses whose agreement takes usage reports: the data sharing is in force.
USAGE_OPEN_STATUSES = ("active", "violated", "partially_active")

#: How many events one report carries at most.
MAX_EVENTS_PER_REPORT = 500

#: Days the access log is kept after the agreement ends, unless its settings say otherwise.
DEFAULT_ARCHIVE_DAYS = 365
MAX_ARCHIVE_DAYS = 3650

#: The default and the longest range of days the usage reads cover.
DEFAULT_RANGE_DAYS = 30
MAX_RANGE_DAYS = 366

#: How the breach of a shared class's usage names its clause.
_BREACH_TERM_PREFIX = "data-sharing/"


class _Strict(BaseModel):
    """Refuse fields the API does not know (a typo is an error, not a silent no-op)."""

    model_config = ConfigDict(extra="forbid")


def _trimmed(value: Optional[str]) -> Optional[str]:
    """A trimmed string, ``None`` for a blank one."""
    return (value or "").strip() or None


class AgreementUsageEventIn(_Strict):
    """One access to shared data, as a gateway or the provider's service reports it."""

    class_schema_id: str = Field(
        min_length=1,
        max_length=64,
        description="The shared class accessed: a `class_schema_id` of the agreement's data sharing.",
    )
    access_type: AccessType = Field(description="`read`, `write` or `export`.")
    party: str = Field(
        min_length=1,
        max_length=200,
        description="Who accessed the data, as you name the party (usually one of the agreement's parties).",
        examples=["Globex"],
    )
    quantity: int = Field(
        default=1, ge=1, le=1_000_000_000, description="How many records or calls the event counts for."
    )
    occurred_at: Optional[datetime] = Field(
        default=None, description="When the access happened; now when left out. Never in the future."
    )
    detail: Optional[str] = Field(
        default=None,
        max_length=300,
        description="What was called: an operation, a query name or an export job.",
        examples=["GET /customers"],
    )
    external_id: Optional[str] = Field(
        default=None,
        max_length=200,
        description="Your id for the event; an event reported again with the same id counts once.",
    )

    @field_validator("party")
    @classmethod
    def _party(cls, value: str) -> str:
        """Refuse a blank party."""
        value = value.strip()
        if not value:
            raise ValueError("party must not be blank")
        return value

    @field_validator("detail", "external_id")
    @classmethod
    def _optional_text(cls, value: Optional[str]) -> Optional[str]:
        """A blank optional text is none."""
        return _trimmed(value)


class AgreementUsageEventsBody(_Strict):
    """The body of ``POST …/agreements/{id}/usage/events``: one batch of access events."""

    events: List[AgreementUsageEventIn] = Field(
        min_length=1,
        max_length=MAX_EVENTS_PER_REPORT,
        description=f"The access events, 1 to {MAX_EVENTS_PER_REPORT}.",
    )


class AgreementUsageSettingsBody(_Strict):
    """The body of ``PUT …/agreements/{id}/usage/settings``."""

    archive_days: int = Field(
        ge=0,
        le=MAX_ARCHIVE_DAYS,
        description=(
            "Days the access log is kept after the agreement expires or is terminated "
            f"(0 to {MAX_ARCHIVE_DAYS}; default {DEFAULT_ARCHIVE_DAYS})."
        ),
    )


# ----------------------------------------------------------------------------------------- rules


def permitted_types(access_level: str, handling: Optional[Mapping[str, Any]]) -> Tuple[str, ...]:
    """The access types a shared class permits.

    Args:
        access_level: The element's ``read``, ``write`` or ``aggregate_only``.
        handling: Its ``handling_requirements`` (``no_export`` forbids exports).

    Returns:
        The permitted types in :data:`ACCESS_TYPES` order: reads always; writes for ``write``; exports
        unless ``no_export``.
    """
    allowed = ["read"]
    if access_level == "write":
        allowed.append("write")
    if not (handling or {}).get("no_export"):
        allowed.append("export")
    return tuple(allowed)


def effective_limit(
    access_type: str, access_level: str, handling: Optional[Mapping[str, Any]], limits: Mapping[str, Any]
) -> Optional[int]:
    """The daily limit one access type of a shared class is held to.

    Args:
        access_type: ``read``, ``write`` or ``export``.
        access_level: The element's access level.
        handling: Its handling requirements.
        limits: Its ``usage_limits`` (:func:`app.agreement_data_sharing_model.usage_limits_of`).

    Returns:
        ``0`` when the class does not permit the type (any use is red), the limit when one is set,
        ``None`` when the type is permitted without a limit.
    """
    if access_type not in permitted_types(access_level, handling):
        return 0
    limit = limits.get(LIMIT_KEY[access_type])
    return int(limit) if limit is not None else None


def usage_percent(used: int, limit: Optional[int]) -> Optional[int]:
    """How much of a limit is used, in whole percent (rounded down); ``None`` without a positive limit."""
    if limit is None or limit <= 0:
        return None
    return (100 * max(int(used), 0)) // int(limit)


def usage_level(used: int, limit: Optional[int]) -> str:
    """The level one day's use of one access type reaches.

    Args:
        used: The day's total ``quantity``.
        limit: :func:`effective_limit` — ``None`` for no limit, ``0`` for a type not permitted.

    Returns:
        ``green`` below :data:`WARNING_PERCENT` % of the limit (and always without a limit), ``yellow``
        from it, ``red`` from :data:`EXCEEDED_PERCENT` % — and ``red`` for any use of a type not
        permitted.
    """
    used = max(int(used), 0)
    if limit is None or used == 0:
        return "green"
    if limit <= 0 or used * 100 >= EXCEEDED_PERCENT * limit:
        return "red"
    if used * 100 >= WARNING_PERCENT * limit:
        return "yellow"
    return "green"


def worst_level(levels: Iterable[str]) -> str:
    """The most severe of some levels; ``green`` when there are none."""
    worst = 0
    for level in levels:
        worst = max(worst, LEVELS.index(level) if level in LEVELS else 0)
    return LEVELS[worst]


def breach_term_id(class_schema_id: str) -> str:
    """The ``term_id`` a usage breach of one shared class is recorded under (``data-sharing/<id>``)."""
    return f"{_BREACH_TERM_PREFIX}{class_schema_id}"


def is_usage_term(term_id: Optional[str]) -> bool:
    """Whether a breach's ``term_id`` names a shared class's usage rather than a term."""
    return bool(term_id) and str(term_id).startswith(_BREACH_TERM_PREFIX)


def resolve_range(since: Optional[date], until: Optional[date], *, today: date) -> Tuple[date, date]:
    """The days a usage read covers.

    Args:
        since: The first day (inclusive); :data:`DEFAULT_RANGE_DAYS` days before ``until`` when left out.
        until: The last day (inclusive); ``today`` when left out.
        today: The current UTC day.

    Returns:
        ``(since, until)``.

    Raises:
        ValueError: ``since`` is after ``until``, or the range is longer than :data:`MAX_RANGE_DAYS`.
    """
    until = until or today
    since = since or (until - timedelta(days=DEFAULT_RANGE_DAYS - 1))
    if since > until:
        raise ValueError("from must not be after to.")
    if (until - since).days + 1 > MAX_RANGE_DAYS:
        raise ValueError(f"A range covers at most {MAX_RANGE_DAYS} days.")
    return since, until


def retained_until(ended_on: Optional[date], archive_days: int) -> Optional[date]:
    """The last day an agreement's access log is kept.

    Args:
        ended_on: The day the agreement ended (expired or was terminated); ``None`` while it has not.
        archive_days: Its archive period.

    Returns:
        ``ended_on + archive_days``, or ``None`` while the agreement has not ended (the log is kept).
    """
    if ended_on is None:
        return None
    return ended_on + timedelta(days=int(archive_days))


def daily_series(rows: Iterable[Mapping[str, Any]], since: date, until: date) -> List[Dict[str, Any]]:
    """Daily totals per access type for every day of a range (days without use read 0).

    Args:
        rows: ``{day, access_type, used}`` totals.
        since: The first day.
        until: The last day.

    Returns:
        ``{day, read, write, export}`` per day, oldest first.
    """
    totals: Dict[date, Dict[str, int]] = {}
    for row in rows:
        day = row["day"]
        if isinstance(day, datetime):
            day = day.date()
        totals.setdefault(day, {}).setdefault(str(row["access_type"]), 0)
        totals[day][str(row["access_type"])] += int(row["used"] or 0)
    series = []
    day = since
    while day <= until:
        counts = totals.get(day, {})
        series.append({"day": day, **{kind: int(counts.get(kind, 0)) for kind in ACCESS_TYPES}})
        day += timedelta(days=1)
    return series
