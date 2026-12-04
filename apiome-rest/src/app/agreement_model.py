"""The shape of an agreement — CAG-1.1 (#6975).

An agreement is an SLA agreement between organizations (the Contracts roadmap calls it a *contract*;
the word is taken by saved payload contracts, SCT). This module holds what is checked before anything
is written:

* **Parties** — each ``{name, role, organization?, metadata?}`` with ``role`` one of ``provider``,
  ``consumer`` or ``observer``. An agreement has at least one provider and one consumer and may have
  any number of observers (multi-party agreements). Names are unique within an agreement.
* **Terms** — a discriminated union on ``type``:

  ==================  =========================================================================
  ``type``            Fields
  ==================  =========================================================================
  ``uptime``          ``target_percent`` (0–100], ``window`` (monthly / quarterly / yearly)
  ``latency``         ``percentile`` (p50 / p90 / p95 / p99), ``threshold_ms`` (> 0)
  ``rate_limit``      ``requests`` (> 0) per ``per`` (second / minute / hour / day)
  ``data_retention``  ``max_days`` (≥ 0), ``delete_on_termination`` (default ``true``)
  ==================  =========================================================================

  Every term may carry an ``id`` (unique within the agreement) and a ``description``.
* **Dates** — ``effective_start``, ``effective_end`` (on or after the start) and ``renewal_date``.
* **Lifecycle** — :data:`TRANSITIONS` is the one table of allowed status moves.

The database repeats the coarse shapes (JSON kinds, sizes, date order) in V480.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

__all__ = [
    "STATUSES",
    "TRANSITIONS",
    "AgreementContent",
    "AgreementCreateBody",
    "AgreementTransitionBody",
    "AgreementUpdateBody",
    "DataRetentionTerm",
    "LatencyTerm",
    "Party",
    "RateLimitTerm",
    "Term",
    "UptimeTerm",
    "content_hash",
]

#: Every status an agreement can be in. ``expired`` and ``violated`` are set by later work
#: (renewal and SLA monitoring); no route of CAG-1.1 moves an agreement into them.
STATUSES = ("draft", "in_review", "active", "expired", "terminated", "violated")

#: The allowed status moves: action → (the status it starts from, the status it ends in).
TRANSITIONS: Dict[str, tuple] = {
    "submit": ("draft", "in_review"),
    "activate": ("in_review", "active"),
    "terminate": ("active", "terminated"),
}

#: The most parties and terms one agreement holds (the database checks the same numbers).
MAX_PARTIES = 50
MAX_TERMS = 200


class _Strict(BaseModel):
    """A model that refuses unknown fields."""

    model_config = ConfigDict(extra="forbid")


class Party(_Strict):
    """One organization taking part in an agreement."""

    name: str = Field(min_length=1, max_length=200, description="The organization's name, unique within the agreement.")
    role: Literal["provider", "consumer", "observer"] = Field(
        description=(
            "`provider` offers the API, `consumer` uses it, `observer` follows the agreement without obligations."
        )
    )
    organization: Optional[str] = Field(
        default=None, max_length=200, description="An identifier of the organization (a domain, a registry id…)."
    )
    metadata: Optional[Dict[str, Any]] = Field(
        default=None, description="Free-form details about the party (contacts, legal entity…)."
    )


class _TermBase(_Strict):
    """Fields every term carries."""

    id: Optional[str] = Field(
        default=None, min_length=1, max_length=100, description="A handle, unique within the agreement."
    )
    description: Optional[str] = Field(default=None, max_length=2000, description="The clause in words.")


class UptimeTerm(_TermBase):
    """The provider keeps the API available at least this share of the time."""

    type: Literal["uptime"]
    target_percent: float = Field(gt=0, le=100, description="The availability target, e.g. `99.9`.")
    window: Literal["monthly", "quarterly", "yearly"] = Field(
        default="monthly", description="The period the target is measured over."
    )


class LatencyTerm(_TermBase):
    """Responses come back within a time at a percentile."""

    type: Literal["latency"]
    percentile: Literal["p50", "p90", "p95", "p99"] = Field(description="The percentile the threshold holds at.")
    threshold_ms: int = Field(gt=0, description="The response-time ceiling in milliseconds.")


class RateLimitTerm(_TermBase):
    """The consumer may send at most this many requests per period."""

    type: Literal["rate_limit"]
    requests: int = Field(gt=0, description="How many requests.")
    per: Literal["second", "minute", "hour", "day"] = Field(description="The period.")


class DataRetentionTerm(_TermBase):
    """How long data exchanged under the agreement may be kept."""

    type: Literal["data_retention"]
    max_days: int = Field(ge=0, description="The most days data may be kept; `0` means not stored.")
    delete_on_termination: bool = Field(default=True, description="Whether data is deleted when the agreement ends.")


#: One term: the union is discriminated by ``type``.
Term = Annotated[Union[UptimeTerm, LatencyTerm, RateLimitTerm, DataRetentionTerm], Field(discriminator="type")]


class AgreementContent(_Strict):
    """The editable content of an agreement — what a version snapshots."""

    title: str = Field(min_length=1, max_length=200, description="The agreement's title.")
    description: Optional[str] = Field(default=None, max_length=4000, description="What the agreement is for.")
    parties: List[Party] = Field(
        min_length=2,
        max_length=MAX_PARTIES,
        description="The organizations taking part: at least one provider and one consumer.",
    )
    terms: List[Term] = Field(default_factory=list, max_length=MAX_TERMS, description="The SLA clauses.")
    effective_start: Optional[date] = Field(default=None, description="The first day the agreement is in effect.")
    effective_end: Optional[date] = Field(default=None, description="The last day; on or after the start.")
    renewal_date: Optional[date] = Field(default=None, description="When the agreement is up for renewal.")

    @model_validator(mode="after")
    def _check(self) -> "AgreementContent":
        """Refuse a blank title, a missing provider or consumer, duplicates and reversed dates."""
        if not self.title.strip():
            raise ValueError("title must not be blank")
        roles = {party.role for party in self.parties}
        if "provider" not in roles or "consumer" not in roles:
            raise ValueError("parties must include at least one provider and one consumer")
        names = [party.name.strip().casefold() for party in self.parties]
        if len(set(names)) != len(names):
            raise ValueError("party names must be unique within an agreement")
        ids = [term.id for term in self.terms if term.id]
        if len(set(ids)) != len(ids):
            raise ValueError("term ids must be unique within an agreement")
        if self.effective_start and self.effective_end and self.effective_end < self.effective_start:
            raise ValueError("effective_end must be on or after effective_start")
        return self

    def snapshot(self) -> Dict[str, Any]:
        """The content as JSON-ready data: dates as ISO text, unset optional term fields left out.

        Returns:
            ``{title, description, parties, terms, effective_start, effective_end, renewal_date}``.
        """
        return {
            "title": self.title.strip(),
            "description": self.description,
            "parties": [party.model_dump(exclude_none=True) for party in self.parties],
            "terms": [term.model_dump(exclude_none=True) for term in self.terms],
            "effective_start": self.effective_start.isoformat() if self.effective_start else None,
            "effective_end": self.effective_end.isoformat() if self.effective_end else None,
            "renewal_date": self.renewal_date.isoformat() if self.renewal_date else None,
        }


class AgreementCreateBody(AgreementContent):
    """The body of ``POST …/agreements``: a new draft."""


class AgreementUpdateBody(AgreementContent):
    """The body of ``PUT …/agreements/{id}``: the draft's whole new content (a full replacement)."""


class AgreementTransitionBody(_Strict):
    """The optional body of ``POST …/{id}/submit|activate|terminate``."""

    reason: Optional[str] = Field(default=None, max_length=1000, description="Why, kept on the event.")


def content_hash(snapshot: Dict[str, Any]) -> str:
    """SHA-256 of the canonical JSON of a version's content (keys sorted, no whitespace, UTF-8).

    Args:
        snapshot: :meth:`AgreementContent.snapshot` output.

    Returns:
        64 lowercase hex characters.
    """
    canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
