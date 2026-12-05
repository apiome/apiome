"""The rules of consent revocation and data recall — CAG-2.5 (#6985).

Revoking a consent grant (CAG-2.2, :mod:`app.agreement_consent_model`) sets off a cascade, in the
revocation's own transaction (:func:`app.agreement_recall_store.revoke_with_recall`):

1. **The consent log** gets the ``revoked`` entry: who revoked it, when, and the mandatory reason.
2. **The shared class is suspended** when no active grant is left for it
   (:data:`app.agreement_consent_store.STANDING_COLUMNS`). A suspended class reads ``suspended`` in
   the data-sharing definition and spec, so an enforcement tool stops sharing it. Recording new
   consent for the class lifts the suspension.
3. **A data recall notice** goes to the agreement's consumer parties: delete or return the data
   shared under the grant by the compliance deadline — :data:`DEFAULT_DEADLINE_DAYS` days after the
   revocation unless the revocation names another number (1–365).
4. **The agreement's status follows** (:func:`settled_status`): ``partially_active`` while a shared
   class is suspended and something valid remains, ``terminated`` when nothing does (every shared
   class suspended and no SLA clause), ``active`` again once every class has consent.

A consumer party then **acknowledges** the notice and **confirms the deletion** (anybody with
``agreements:edit``, naming which consumer party it is; confirming also acknowledges). A notice whose
deadline passes without a confirmation is **escalated** by the lifecycle engine: the workspace
administrators are emailed and a breach is opened (``term_id`` :func:`recall_term_id`), which makes
an agreement in effect ``violated``. A confirmation after the deadline is still recorded (``late``);
the breach stays open until somebody resolves it.

This module holds the request bodies and the pure rules; :mod:`app.agreement_recall_store` keeps the
rows (apiome-db V490).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Literal, Mapping, Optional
from urllib.parse import urlparse

from pydantic import Field, field_validator

from .agreement_lifecycle_model import IN_EFFECT_STATUSES
from .agreement_model import _Strict

__all__ = [
    "DEFAULT_DEADLINE_DAYS",
    "MAX_DEADLINE_DAYS",
    "RECALL_STATUSES",
    "RecallAcknowledgeBody",
    "RecallDeletionBody",
    "RecallStatus",
    "consumer_parties",
    "is_recall_term",
    "match_consumer_party",
    "move_action",
    "move_reason",
    "recall_status",
    "recall_term_id",
    "settled_status",
]

#: How many days after a revocation the consumer has to confirm the data is deleted, by default.
DEFAULT_DEADLINE_DAYS = 30

#: The longest compliance deadline a revocation can set, in days (apiome-db V490 checks the same).
MAX_DEADLINE_DAYS = 365

#: How a recall notice reads (:func:`recall_status`).
RECALL_STATUSES = ("pending", "acknowledged", "completed", "overdue")
RecallStatus = Literal["pending", "acknowledged", "completed", "overdue"]

#: The ``term_id`` prefix of the breach an escalated recall opens.
_RECALL_TERM_PREFIX = "consent-recall/"


def _utc(value: datetime) -> datetime:
    """A datetime in UTC (a naive one is taken to be UTC already)."""
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _trim_optional(value: Optional[str]) -> Optional[str]:
    """A trimmed string, or ``None`` when it is blank."""
    return (value or "").strip() or None


class _PartyStep(_Strict):
    """What acknowledging a recall and confirming the deletion have in common: the consumer party."""

    party: str = Field(
        min_length=1,
        max_length=200,
        description="The consumer party this is recorded for: the name of one of the agreement's `consumer` parties.",
        examples=["Northwind Traders"],
    )
    note: Optional[str] = Field(default=None, max_length=1000, description="A note, kept with the step.")

    @field_validator("party")
    @classmethod
    def _trim_party(cls, value: str) -> str:
        """Refuse a blank party name."""
        if not value.strip():
            raise ValueError("party must not be blank")
        return value.strip()

    @field_validator("note")
    @classmethod
    def _trim_note(cls, value: Optional[str]) -> Optional[str]:
        """A blank note is no note."""
        return _trim_optional(value)


class RecallAcknowledgeBody(_PartyStep):
    """The body of ``POST …/recall-notices/{notice_id}/acknowledge``."""


class RecallDeletionBody(_PartyStep):
    """The body of ``POST …/consent/{grant_id}/confirm-deletion``."""

    evidence_url: Optional[str] = Field(
        default=None,
        max_length=2048,
        description="A link to the evidence of the deletion (a deletion certificate, a ticket), `http` or `https`.",
        examples=["https://tickets.example.com/DPO-311"],
    )

    @field_validator("evidence_url")
    @classmethod
    def _check_url(cls, value: Optional[str]) -> Optional[str]:
        """Keep a trimmed ``http(s)`` link; refuse anything else."""
        value = _trim_optional(value)
        if value is None:
            return None
        parsed = urlparse(value)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"{value!r} is not an http or https URL")
        return value


def recall_status(
    acknowledged_at: Optional[datetime], deletion_confirmed_at: Optional[datetime], deadline_at: datetime, now: datetime
) -> str:
    """How a recall notice reads.

    Args:
        acknowledged_at: When a consumer party acknowledged it, if one has.
        deletion_confirmed_at: When a consumer party confirmed the deletion, if one has.
        deadline_at: The compliance deadline.
        now: The current time.

    Returns:
        ``completed`` once the deletion is confirmed (whenever that was); otherwise ``overdue`` from
        the deadline on (the engine escalates it within the hour), ``acknowledged`` or ``pending``.
    """
    if deletion_confirmed_at is not None:
        return "completed"
    if _utc(deadline_at) <= _utc(now):
        return "overdue"
    return "acknowledged" if acknowledged_at is not None else "pending"


def recall_term_id(notice_id: str) -> str:
    """The ``term_id`` the breach of an escalated recall notice is recorded under."""
    return f"{_RECALL_TERM_PREFIX}{notice_id}"


def is_recall_term(term_id: Optional[str]) -> bool:
    """Whether a breach's ``term_id`` names an escalated recall rather than a clause."""
    return bool(term_id) and str(term_id).startswith(_RECALL_TERM_PREFIX)


def consumer_parties(parties: Iterable[Mapping[str, Any]]) -> List[str]:
    """The names of an agreement's ``consumer`` parties, in their order."""
    return [str(party.get("name")) for party in parties or [] if party.get("role") == "consumer" and party.get("name")]


def match_consumer_party(parties: Iterable[Mapping[str, Any]], name: str) -> Optional[str]:
    """The consumer party ``name`` names, as the agreement spells it, ignoring case and outer spaces.

    Returns:
        The party's name, or ``None`` when the agreement has no consumer party of that name.
    """
    wanted = name.strip().casefold()
    return next((party for party in consumer_parties(parties) if party.strip().casefold() == wanted), None)


def settled_status(status: str, *, open_breaches: int, suspended: int, shared: int, terms: int) -> str:
    """The status an agreement in effect should be in.

    Mirrors :data:`app.agreement_consent_store.STATUS_UNSETTLED`, the engine's SQL of the same rule.

    Args:
        status: Its status now.
        open_breaches: How many of its breaches are open.
        suspended: How many of its shared classes are suspended by a revocation.
        shared: How many classes its data sharing names.
        terms: How many SLA clauses it has.

    Returns:
        ``status`` unchanged when the agreement is not in effect; otherwise ``terminated`` when nothing
        valid is left (it shares classes, every one is suspended, and it has no clause), ``violated``
        with an open breach, ``partially_active`` with a suspended class, else ``active``.
    """
    if status not in IN_EFFECT_STATUSES:
        return status
    if shared > 0 and suspended >= shared and terms <= 0:
        return "terminated"
    if open_breaches > 0:
        return "violated"
    if suspended > 0:
        return "partially_active"
    return "active"


#: The event action of each automatic move, by (from, to); ``restore`` is any move out of ``violated``.
_MOVE_ACTIONS: Dict[tuple, str] = {
    ("active", "partially_active"): "suspend",
    ("partially_active", "active"): "reinstate",
}


def move_action(from_status: str, to_status: str) -> str:
    """The ``agreement_event`` action of an automatic move between two statuses.

    Returns:
        ``terminate`` into ``terminated``, ``violate`` into ``violated``, ``restore`` out of
        ``violated``, ``suspend`` (active → partially active) or ``reinstate`` (back).
    """
    if to_status == "terminated":
        return "terminate"
    if to_status == "violated":
        return "violate"
    if from_status == "violated":
        return "restore"
    return _MOVE_ACTIONS[(from_status, to_status)]


def move_reason(action: str, standing: Mapping[str, int]) -> str:
    """The default sentence an automatic move is recorded with.

    Args:
        action: The move (:func:`move_action`).
        standing: ``{open_breaches, suspended, shared, terms}`` of the agreement.

    Returns:
        A sentence for the event's ``reason``.
    """
    open_breaches = int(standing.get("open_breaches") or 0)
    suspended = int(standing.get("suspended") or 0)
    if action == "terminate":
        return "Consent was revoked for every shared class and no clause remains."
    if action == "violate":
        return f"{open_breaches} open breach{'es' if open_breaches != 1 else ''}."
    classes = f"{suspended} shared class{'es' if suspended != 1 else ''}"
    if action == "suspend":
        return f"Consent was revoked; {classes} suspended."
    if action == "restore" and suspended:
        return f"Every breach is resolved; {classes} still suspended."
    if action == "reinstate":
        return "Every shared class has consent again."
    return "Every breach is resolved."
