"""The rules of renewing an agreement — CAG-2.3 (#6983).

An agreement in effect ends on its ``effective_end``. Each agreement says how it renews
(``agreement_renewal_config``, apiome-db V488; the defaults below when it says nothing):

* **Mode** — ``manual`` (the default): somebody renews it explicitly with ``POST …/renew``, which
  copies it into a *successor draft* for the next period; that draft goes through review and signing
  like any agreement, and the renewal is complete when the successor is activated. ``auto``: the
  lifecycle engine renews the agreement itself, with identical terms, for the next period.
* **Notice lead times** — how many days before the end the participants are emailed a renewal notice
  (:data:`DEFAULT_NOTICE_DAYS`: 90, 60, 30 and 7). Only the nearest lead time reached is sent
  (:func:`notice_due`), once per end date.
* **Decision deadline** — how many days before the end the renewal decision is due
  (:data:`DEFAULT_DECISION_DAYS`). For an ``auto`` agreement this is the day the engine *schedules*
  the renewal and emails the participants: any provider or consumer can opt out for
  :data:`OPT_OUT_WINDOW_DAYS` days (:func:`opt_out_until`); the day after the window closes the renewal
  is applied — the next version, with the next period's dates (:func:`next_period`). An ``auto``
  agreement's deadline is therefore at least 14 days before its end.

This module holds the request bodies and the pure rules; :mod:`app.agreement_renewal_store` keeps the
rows.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Iterable, List, Literal, Optional, Tuple

from pydantic import Field, field_validator, model_validator

from .agreement_model import _Strict

__all__ = [
    "DEFAULT_DECISION_DAYS",
    "DEFAULT_NOTICE_DAYS",
    "MAX_LEAD_DAYS",
    "MAX_NOTICES",
    "OPT_OUT_WINDOW_DAYS",
    "RENEWABLE_STATUSES",
    "RenewalConfigBody",
    "RenewalMode",
    "RenewalOptOutBody",
    "RenewalRequestBody",
    "add_months",
    "decision_deadline",
    "next_period",
    "notice_due",
    "opt_out_until",
]

RenewalMode = Literal["manual", "auto"]

#: Days before the end the renewal notices go out, when an agreement does not say.
DEFAULT_NOTICE_DAYS: Tuple[int, ...] = (90, 60, 30, 7)
#: Days before the end the renewal decision is due, when an agreement does not say.
DEFAULT_DECISION_DAYS = 30
#: How long the parties have to opt out of a scheduled auto-renewal.
OPT_OUT_WINDOW_DAYS = 14
#: The most notice lead times one agreement has, and the longest lead time (V488 checks the same).
MAX_NOTICES = 6
MAX_LEAD_DAYS = 365

#: The statuses a manual renewal starts from: an agreement in effect, or one that has expired.
RENEWABLE_STATUSES = ("active", "violated", "partially_active", "expired")


class RenewalConfigBody(_Strict):
    """The body of ``PUT …/agreements/{id}/renewal-config``: how the agreement renews."""

    mode: RenewalMode = Field(
        description=(
            "`manual`: somebody renews the agreement with `POST …/renew` (a successor draft for the next period). "
            "`auto`: the lifecycle engine renews it with identical terms at the decision deadline, after a 14-day "
            "opt-out window."
        ),
        examples=["auto"],
    )
    notice_days: List[int] = Field(
        default_factory=lambda: list(DEFAULT_NOTICE_DAYS),
        min_length=1,
        max_length=MAX_NOTICES,
        description="Days before the end date the renewal notices are emailed: 1 to 6 distinct values of 1–365.",
        examples=[[90, 60, 30, 7]],
    )
    decision_days: int = Field(
        default=DEFAULT_DECISION_DAYS,
        ge=1,
        le=MAX_LEAD_DAYS,
        description=(
            "Days before the end date the renewal decision is due. For `auto`, the day the renewal is scheduled; "
            "at least 14, so the opt-out window closes before the end."
        ),
        examples=[30],
    )

    @field_validator("notice_days")
    @classmethod
    def _check_notice_days(cls, value: List[int]) -> List[int]:
        """Refuse out-of-range or repeated lead times; keep them longest first."""
        if any(day < 1 or day > MAX_LEAD_DAYS for day in value):
            raise ValueError(f"notice_days must be between 1 and {MAX_LEAD_DAYS}")
        if len(set(value)) != len(value):
            raise ValueError("notice_days must not repeat a value")
        return sorted(value, reverse=True)

    @model_validator(mode="after")
    def _check_window(self) -> "RenewalConfigBody":
        """An auto-renewal's opt-out window must fit before the end date."""
        if self.mode == "auto" and self.decision_days < OPT_OUT_WINDOW_DAYS:
            raise ValueError(
                f"decision_days must be at least {OPT_OUT_WINDOW_DAYS} for auto-renewal, "
                "so the opt-out window closes before the end date"
            )
        return self


class RenewalRequestBody(_Strict):
    """The optional body of ``POST …/agreements/{id}/renew``: a manual renewal."""

    reason: Optional[str] = Field(
        default=None,
        max_length=1000,
        description="Why the agreement is renewed, or what the renegotiation is about.",
        examples=["Renew for 2028 with a lower latency target."],
    )

    @field_validator("reason")
    @classmethod
    def _trim(cls, value: Optional[str]) -> Optional[str]:
        """A blank reason is no reason."""
        return (value or "").strip() or None


class RenewalOptOutBody(_Strict):
    """The body of ``POST …/agreements/{id}/opt-out-renewal``."""

    party: str = Field(
        min_length=1,
        max_length=200,
        description="The provider or consumer the opt-out is recorded for (a party of the agreement).",
        examples=["Globex"],
    )
    reason: Optional[str] = Field(
        default=None,
        max_length=1000,
        description="Why the party does not want the agreement renewed.",
        examples=["Moving to the new Orders v2 API next year."],
    )

    @field_validator("party")
    @classmethod
    def _trim_party(cls, value: str) -> str:
        """Refuse a blank party name."""
        if not value.strip():
            raise ValueError("party must not be blank")
        return value.strip()

    @field_validator("reason")
    @classmethod
    def _trim_reason(cls, value: Optional[str]) -> Optional[str]:
        """A blank reason is no reason."""
        return (value or "").strip() or None


# ------------------------------------------------------------------------------------------- rules


def add_months(day: date, months: int) -> date:
    """``day`` moved by ``months`` calendar months, clamped to the last day of a shorter month.

    Args:
        day: The day to move.
        months: How many months (may be negative).

    Returns:
        The same day of the month ``months`` later; 31 January + 1 month is 28 (or 29) February.
    """
    index = day.year * 12 + day.month - 1 + months
    year, month = divmod(index, 12)
    month += 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _whole_months(start: date, end: date) -> Optional[int]:
    """How many calendar months ``start`` … ``end`` spans when it is a whole number of months, else ``None``.

    A period is whole months when the day after its end is ``start`` plus that many months
    (1 January – 31 December is 12; 15 March – 14 June is 3).
    """
    after = end + timedelta(days=1)
    months = (after.year - start.year) * 12 + after.month - start.month
    if months >= 1 and add_months(start, months) == after:
        return months
    return None


def next_period(start: date, end: date) -> Tuple[date, date]:
    """The period that follows ``start`` … ``end``, of the same length.

    The next period starts the day after ``end``. A period of whole calendar months renews for the
    same number of months (so a calendar year renews for the next calendar year, leap years included);
    any other period renews for the same number of days.

    Args:
        start: The current period's first day.
        end: Its last day (on or after ``start``).

    Returns:
        ``(next_start, next_end)``.
    """
    next_start = end + timedelta(days=1)
    months = _whole_months(start, end)
    if months is not None:
        return next_start, add_months(start, 2 * months) - timedelta(days=1)
    return next_start, next_start + (end - start)


def decision_deadline(effective_end: Optional[date], decision_days: int) -> Optional[date]:
    """The day the renewal decision is due: ``decision_days`` before the end; ``None`` without an end."""
    if effective_end is None:
        return None
    return effective_end - timedelta(days=decision_days)


def opt_out_until(scheduled_on: date, effective_end: date) -> date:
    """The last day to opt out of an auto-renewal scheduled on ``scheduled_on``.

    Normally :data:`OPT_OUT_WINDOW_DAYS` days later; never past the end date, so a renewal scheduled
    late (the engine was down) is still applied before the agreement would expire.
    """
    return min(scheduled_on + timedelta(days=OPT_OUT_WINDOW_DAYS), effective_end)


def notice_due(days_left: int, notice_days: Iterable[int]) -> Optional[int]:
    """The renewal notice an agreement is due, from the days it has left and its lead times.

    Args:
        days_left: ``effective_end - today`` in days.
        notice_days: The agreement's lead times.

    Returns:
        The nearest lead time it has reached (the smallest that is ``>= days_left``), or ``None`` when
        it has more days left than its longest lead time, or has already ended. With 90, 60, 30 and 7:
        ``7`` with 7 days or fewer left, ``30`` with 8 to 30, ``60`` with 31 to 60, ``90`` with 61 to 90.
    """
    if days_left < 0:
        return None
    reached = [day for day in notice_days if day >= days_left]
    return min(reached) if reached else None
