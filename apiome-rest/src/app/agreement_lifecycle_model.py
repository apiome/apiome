"""The rules of an agreement's life after activation — CAG-1.6 (#6980).

Once an agreement is active three things happen to it without anybody editing it, and the lifecycle
engine (:mod:`app.agreement_lifecycle`) checks all three every hour:

* **It expires.** ``effective_end`` is the last day an agreement is in effect; from the day after,
  an agreement that is still ``active`` or ``violated`` becomes ``expired``.
* **A clause is breached.** Nothing in apiome measures an SLA yet, so a breach is *reported* (by a
  person or a monitoring tool) against one clause, and stays **open** until it is resolved. An
  agreement with an open breach is ``violated``; when its last open breach is resolved it is
  ``active`` again.
* **Its end comes near.** 90, 60, 30 and 7 days before ``effective_end`` (or at the lead times the
  agreement's renewal settings name, CAG-2.3) the people who took part in the agreement are sent a
  renewal notice (:func:`renewal_threshold`).

The dashboard reads the same rules:

* **Compliance score** (:func:`compliance_score`) — the share of an agreement's clauses that have no
  open breach, as a whole percentage. Only an agreement in effect with at least one clause has one.
* **Health** (:func:`agreement_health`) — what the status badge shows for an agreement in effect:
  ``violated`` (red), ``warning`` (yellow: it ends within :data:`EXPIRING_WINDOW_DAYS` days) or
  ``compliant`` (green).

This module holds the request bodies and the pure rules; :mod:`app.agreement_lifecycle_store` keeps
the rows (apiome-db V485).
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Optional, Tuple

from pydantic import Field, field_validator

from .agreement_model import _Strict
from .agreement_renewal_model import DEFAULT_NOTICE_DAYS, notice_due

__all__ = [
    "EXPIRING_WINDOW_DAYS",
    "IN_EFFECT_STATUSES",
    "RENEWAL_THRESHOLDS",
    "VIEWS",
    "AgreementBreachBody",
    "AgreementBreachResolveBody",
    "agreement_health",
    "compliance_score",
    "month_end",
    "renewal_threshold",
    "utc_today",
]

#: The statuses of an agreement that is in effect: the ones that can expire, be breached and renew.
#: ``partially_active`` (CAG-2.5, #6985) is in effect with a shared class suspended.
IN_EFFECT_STATUSES = ("active", "violated", "partially_active")

#: An agreement in effect that ends within this many days is *expiring soon*.
EXPIRING_WINDOW_DAYS = 90

#: How many days before its end date an agreement's renewal notices are sent, earliest first, when its
#: renewal settings do not say otherwise (CAG-2.3 added 7 and made them configurable).
RENEWAL_THRESHOLDS = DEFAULT_NOTICE_DAYS

#: The dashboard's views of the agreements list.
VIEWS = ("all", "expiring", "violations")


class AgreementBreachBody(_Strict):
    """The body of ``POST …/agreements/{id}/breaches``: a breach of one clause."""

    term_id: str = Field(
        min_length=1,
        max_length=100,
        description="The `id` of the breached clause in the agreement's `terms`.",
        examples=["term-1"],
    )
    observed: Optional[float] = Field(
        default=None,
        allow_inf_nan=False,
        description="What was measured, in the unit of the clause's target (percent, milliseconds, requests, days).",
        examples=[99.2],
    )
    note: Optional[str] = Field(
        default=None,
        max_length=1000,
        description="What happened, in words.",
        examples=["Checkout API was unavailable for 5h 40m on 3 December."],
    )
    occurred_at: Optional[datetime] = Field(
        default=None, description="When the breach happened; now when left out. Not in the future."
    )

    @field_validator("term_id")
    @classmethod
    def _trim_term(cls, value: str) -> str:
        """Refuse a blank clause id."""
        if not value.strip():
            raise ValueError("term_id must not be blank")
        return value.strip()

    @field_validator("note")
    @classmethod
    def _trim_note(cls, value: Optional[str]) -> Optional[str]:
        """A blank note is no note."""
        return (value or "").strip() or None


class AgreementBreachResolveBody(_Strict):
    """The optional body of ``POST …/breaches/{breach_id}/resolve``."""

    note: Optional[str] = Field(
        default=None,
        max_length=1000,
        description="What resolved the breach, in words.",
        examples=["Service credit of 10% issued for December."],
    )

    @field_validator("note")
    @classmethod
    def _trim_note(cls, value: Optional[str]) -> Optional[str]:
        """A blank note is no note."""
        return (value or "").strip() or None


def compliance_score(status: str, term_count: int, breached_terms: int) -> Optional[int]:
    """An agreement's compliance score: the share of its clauses without an open breach.

    Args:
        status: The agreement's status.
        term_count: How many clauses the agreement has.
        breached_terms: How many of them have at least one open breach.

    Returns:
        A whole percentage from 0 to 100 (halves round down, so one open breach never reads 100), or
        ``None`` when the agreement is not in effect or has no clause to comply with.
    """
    if status not in IN_EFFECT_STATUSES or term_count <= 0:
        return None
    breached = min(max(int(breached_terms), 0), term_count)
    return (100 * (term_count - breached)) // term_count


def agreement_health(status: str, effective_end: Optional[date], open_breaches: int, today: date) -> Optional[str]:
    """What the dashboard's status badge says about an agreement in effect.

    Args:
        status: The agreement's status.
        effective_end: The last day it is in effect, if it has one.
        open_breaches: How many of its breaches are open.
        today: The current day (UTC).

    Returns:
        ``"violated"`` when it is violated or has an open breach the engine has not acted on yet;
        ``"warning"`` when it ends within :data:`EXPIRING_WINDOW_DAYS` days (or its end has passed and
        the engine has not expired it yet); ``"compliant"`` otherwise. ``None`` for an agreement that
        is not in effect — its status says everything.
    """
    if status not in IN_EFFECT_STATUSES:
        return None
    if status == "violated" or open_breaches > 0:
        return "violated"
    if effective_end is not None and (effective_end - today).days <= EXPIRING_WINDOW_DAYS:
        return "warning"
    return "compliant"


def renewal_threshold(days_left: int, thresholds: Optional[Tuple[int, ...]] = None) -> Optional[int]:
    """The renewal notice an agreement is due, from the days it has left.

    Args:
        days_left: ``effective_end - today`` in days.
        thresholds: The agreement's notice lead times; :data:`RENEWAL_THRESHOLDS` when left out.

    Returns:
        The nearest threshold the agreement has reached — with the defaults ``7`` with 7 days or fewer
        left, ``30`` with 8 to 30, ``60`` with 31 to 60, ``90`` with 61 to 90 — or ``None`` when it has
        more days left than the longest or has already ended. One notice per threshold: an agreement
        activated with 20 days left gets the 30-day notice, then the 7-day one.
        (:func:`app.agreement_renewal_model.notice_due`.)
    """
    return notice_due(days_left, RENEWAL_THRESHOLDS if thresholds is None else thresholds)


def month_end(today: date) -> date:
    """The last day of ``today``'s calendar month — the edge of *expiring this month*."""
    first_of_next = date(today.year + (today.month == 12), today.month % 12 + 1, 1)
    return date.fromordinal(first_of_next.toordinal() - 1)


def utc_today() -> date:
    """The current day in UTC — the day every lifecycle rule counts from."""
    return datetime.now(timezone.utc).date()
