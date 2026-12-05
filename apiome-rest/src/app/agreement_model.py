"""The shape of an agreement — CAG-1.1 (#6975).

An agreement is an SLA agreement between organizations (the Contracts roadmap calls it a *contract*;
the word is taken by saved payload contracts, SCT). This module holds what is checked before anything
is written:

* **Parties** — each ``{name, role, organization?, metadata?}`` with ``role`` one of ``provider``,
  ``consumer`` or ``observer``. An agreement has at least one provider and one consumer and may have
  any number of observers (multi-party agreements). Names are unique within an agreement.
* **Terms** — the SLA clauses, CAG-1.2 (#6976): a discriminated union on ``type``. Every term has
  the same shape — ``metric``, ``target``, ``window`` and ``breach_consequence`` — and the type says
  which metrics it takes and what range its target must be in:

  ==================  ===================================================  =========================
  ``type``            ``metric``                                           ``target``
  ==================  ===================================================  =========================
  ``uptime``          ``uptime_percent``                                   percent, (0, 100]
  ``latency``         ``p50`` / ``p90`` / ``p95`` / ``p99``                milliseconds, > 0
  ``error_rate``      ``error_percent`` / ``server_error_percent``         percent, [0, 100)
  ``rate_limit``      ``requests_per_second`` / ``_minute`` / ``_hour``…   requests, whole, > 0
  ``data_retention``  ``retention_days``                                   days, whole, ≥ 0
  ==================  ===================================================  =========================

  ``window`` is ``rolling_24h``, ``monthly``, ``quarterly`` or ``yearly``; ``breach_consequence`` is
  ``{type: notification}``, ``{type: credit, credit_percent}`` or ``{type: termination}``. Every term
  has an ``id`` (unique within the agreement; a term sent without one is given the next free
  ``term-<n>``, CAG-1.4 — it is what a negotiation comment names its clause by) and may carry a
  ``title``, a ``description``, the ``exclusions`` and the ``scope`` of its measurement in words.
  The order of ``terms`` is the order the clauses are shown in.
* **Dates** — ``effective_start``, ``effective_end`` (on or after the start) and ``renewal_date``.
* **Legal text** — CAG-1.3 (#6977): the agreement's clauses in words (paragraphs separated by a blank
  line), optional. A draft made from a template starts with the template's legal text.
* **Lifecycle** — :data:`TRANSITIONS` is the one table of allowed status moves. While an agreement
  is ``in_review`` it is negotiated (:mod:`app.agreement_negotiation_model`, CAG-1.4).

The database repeats the coarse shapes (JSON kinds, sizes, date order) in V480.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, model_validator

__all__ = [
    "MAX_LEGAL_TEXT",
    "ALSO_FROM",
    "STATUSES",
    "TRANSITIONS",
    "AgreementContent",
    "AgreementCreateBody",
    "AgreementPatchBody",
    "AgreementTransitionBody",
    "AgreementUpdateBody",
    "BreachConsequence",
    "CreditBreach",
    "DataRetentionTerm",
    "ErrorRateTerm",
    "LatencyTerm",
    "NotificationBreach",
    "Party",
    "RateLimitTerm",
    "TerminationBreach",
    "Term",
    "UptimeTerm",
    "Window",
    "assign_term_ids",
    "content_hash",
    "starts_from",
]

#: Every status an agreement can be in. ``expired`` and ``violated`` are set by later work
#: (renewal and SLA monitoring); no route of CAG-1.1 moves an agreement into them.
#: ``partially_active`` (CAG-2.5, #6985) is in effect with at least one shared class suspended by a
#: consent revocation (:mod:`app.agreement_recall_model`).
STATUSES = ("draft", "in_review", "active", "expired", "terminated", "violated", "partially_active")

#: The allowed status moves: action → (the status it starts from, the status it ends in).
TRANSITIONS: Dict[str, tuple] = {
    "submit": ("draft", "in_review"),
    "activate": ("in_review", "active"),
    "terminate": ("active", "terminated"),
}

#: More statuses an action also starts from (CAG-2.5, #6985): a partially active agreement can be
#: terminated like an active one. The event records the status it actually left.
ALSO_FROM: Dict[str, tuple] = {"terminate": ("partially_active",)}


def starts_from(action: str) -> tuple:
    """Every status ``action`` (a key of :data:`TRANSITIONS`) may start from."""
    return (TRANSITIONS[action][0],) + ALSO_FROM.get(action, ())

#: The most parties and terms one agreement holds (the database checks the same numbers).
MAX_PARTIES = 50
MAX_TERMS = 200
#: The longest legal text, in characters (V482 checks the same number).
MAX_LEGAL_TEXT = 100_000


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


#: The periods a term is measured over.
Window = Literal["rolling_24h", "monthly", "quarterly", "yearly"]


class NotificationBreach(_Strict):
    """A breach notifies the parties and nothing more."""

    type: Literal["notification"]


class CreditBreach(_Strict):
    """A breach gives the consumer a service credit."""

    type: Literal["credit"]
    credit_percent: float = Field(
        gt=0, le=100, description="The credit, as a percentage of the period's fees, e.g. `10`."
    )


class TerminationBreach(_Strict):
    """A breach lets the consumer terminate the agreement."""

    type: Literal["termination"]


#: What happens when a term is breached: the union is discriminated by ``type``.
BreachConsequence = Annotated[Union[NotificationBreach, CreditBreach, TerminationBreach], Field(discriminator="type")]


class _TermBase(_Strict):
    """Fields every term carries; each type narrows ``metric`` and ``target``."""

    id: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=100,
        description=(
            "A handle, unique within the agreement. A term sent without one is given the next free "
            "`term-<n>`; negotiation comments name their clause by it."
        ),
    )
    title: Optional[str] = Field(
        default=None, max_length=200, description="The clause's heading, e.g. `Uptime Guarantee`."
    )
    description: Optional[str] = Field(default=None, max_length=2000, description="The clause in words.")
    window: Window = Field(description="The period the target is measured over.")
    breach_consequence: BreachConsequence = Field(description="What happens when the target is missed.")
    exclusions: Optional[str] = Field(
        default=None,
        max_length=1000,
        description="What does not count against the target, e.g. `Scheduled maintenance (up to 4h/month)`.",
    )
    scope: Optional[str] = Field(
        default=None, max_length=1000, description="What is measured, e.g. `GET endpoints only`."
    )


class UptimeTerm(_TermBase):
    """The provider keeps the API available at least this share of the time."""

    type: Literal["uptime"]
    metric: Literal["uptime_percent"] = Field(description="The share of the window the API is available.")
    target: float = Field(gt=0, le=100, description="The availability target in percent, e.g. `99.9`.")


class LatencyTerm(_TermBase):
    """Responses come back within a time at a percentile."""

    type: Literal["latency"]
    metric: Literal["p50", "p90", "p95", "p99"] = Field(description="The percentile the target holds at.")
    target: int = Field(gt=0, description="The response-time ceiling in milliseconds.")


class ErrorRateTerm(_TermBase):
    """At most this share of requests fail."""

    type: Literal["error_rate"]
    metric: Literal["error_percent", "server_error_percent"] = Field(
        description="`error_percent` counts every 4xx and 5xx answer; `server_error_percent` only 5xx."
    )
    target: float = Field(ge=0, lt=100, description="The most requests that may fail, in percent, e.g. `0.1`.")


class RateLimitTerm(_TermBase):
    """The consumer may send at most this many requests per period."""

    type: Literal["rate_limit"]
    metric: Literal["requests_per_second", "requests_per_minute", "requests_per_hour", "requests_per_day"] = Field(
        description="The period the requests are counted over."
    )
    target: int = Field(gt=0, description="How many requests.")


class DataRetentionTerm(_TermBase):
    """How long data exchanged under the agreement may be kept."""

    type: Literal["data_retention"]
    metric: Literal["retention_days"] = Field(description="How long data is kept, in days.")
    target: int = Field(ge=0, description="The most days data may be kept; `0` means not stored.")
    delete_on_termination: bool = Field(default=True, description="Whether data is deleted when the agreement ends.")


#: One term: the union is discriminated by ``type``.
Term = Annotated[
    Union[UptimeTerm, LatencyTerm, ErrorRateTerm, RateLimitTerm, DataRetentionTerm], Field(discriminator="type")
]


_TERM_ID = re.compile(r"^term-([0-9]{1,9})$")


def assign_term_ids(terms: List[Any]) -> None:
    """Give every term without an ``id`` the next free ``term-<n>``, in place — CAG-1.4 (#6978).

    ``n`` counts up from the highest number a term of the list already uses as ``term-<n>``, so an id
    is never reused within the list and the ids of the other terms do not change (V483 does the same
    for the terms stored before CAG-1.4).

    Args:
        terms: The agreement's terms, in order (models with an ``id`` attribute).
    """
    taken = 0
    for term in terms:
        match = _TERM_ID.match(term.id or "")
        if match:
            taken = max(taken, int(match.group(1)))
    for term in terms:
        if not term.id:
            taken += 1
            term.id = f"term-{taken}"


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
    legal_text: Optional[str] = Field(
        default=None,
        max_length=MAX_LEGAL_TEXT,
        description="The agreement's legal text in words; paragraphs are separated by a blank line.",
    )

    @model_validator(mode="after")
    def _check(self) -> "AgreementContent":
        """Refuse a blank title, a missing provider or consumer, duplicates and reversed dates.

        Terms without an id are given one (:func:`assign_term_ids`).
        """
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
        assign_term_ids(self.terms)
        if self.effective_start and self.effective_end and self.effective_end < self.effective_start:
            raise ValueError("effective_end must be on or after effective_start")
        return self

    def snapshot(self) -> Dict[str, Any]:
        """The content as JSON-ready data: dates as ISO text, unset optional term fields left out.

        Returns:
            ``{title, description, parties, terms, effective_start, effective_end, renewal_date}``, plus
            ``legal_text`` when the agreement has one (left out otherwise, so the content hash of an
            agreement without legal text is what it was before CAG-1.3).
        """
        snap: Dict[str, Any] = {
            "title": self.title.strip(),
            "description": self.description,
            "parties": [party.model_dump(exclude_none=True) for party in self.parties],
            "terms": [term.model_dump(exclude_none=True) for term in self.terms],
            "effective_start": self.effective_start.isoformat() if self.effective_start else None,
            "effective_end": self.effective_end.isoformat() if self.effective_end else None,
            "renewal_date": self.renewal_date.isoformat() if self.renewal_date else None,
        }
        legal_text = (self.legal_text or "").strip()
        if legal_text:
            snap["legal_text"] = legal_text
        return snap


class AgreementCreateBody(AgreementContent):
    """The body of ``POST …/agreements``: a new draft."""


class AgreementUpdateBody(AgreementContent):
    """The body of ``PUT …/agreements/{id}``: the draft's whole new content (a full replacement)."""


class AgreementPatchBody(_Strict):
    """The body of ``PATCH …/agreements/{id}``: only the fields sent change — CAG-1.2 (#6976).

    The terms editor sends ``terms`` alone: the whole list, in the order the clauses are shown. The
    merged content is checked as a whole, as ``PUT`` checks it.
    """

    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=4000)
    parties: Optional[List[Party]] = Field(default=None, min_length=2, max_length=MAX_PARTIES)
    terms: Optional[List[Term]] = Field(default=None, max_length=MAX_TERMS, description="The whole new list.")
    effective_start: Optional[date] = None
    effective_end: Optional[date] = None
    renewal_date: Optional[date] = None
    legal_text: Optional[str] = Field(default=None, max_length=MAX_LEGAL_TEXT, description="The legal text.")

    @model_validator(mode="after")
    def _something(self) -> "AgreementPatchBody":
        """Refuse an empty patch, and a ``null`` for a field that cannot be empty."""
        if not self.model_fields_set:
            raise ValueError("send at least one field to change")
        for name in ("title", "parties", "terms"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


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
