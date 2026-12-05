"""The rules of consent for an agreement's data sharing — CAG-2.2 (#6982).

A data-sharing agreement (CAG-2.1, :mod:`app.agreement_data_sharing_model`) names the schema
classes it shares. Consent is recorded **per shared class**: who granted it (a data subject or an
organization, by name), how it was collected, when, until when, and links to the evidence.

* **The log is append-only.** A grant is recorded once (status ``active``) and ends with at most one
  more entry: ``revoked`` when somebody revokes it, ``expired`` when the lifecycle engine finds its
  ``expires_at`` has passed. Nothing is ever edited (apiome-db V487).
* **Which agreements take consent.** One under negotiation or in effect —
  :data:`CONSENT_OPEN_STATUSES` (``in_review``, ``active``, ``violated``) — and only for a class its
  data-sharing definition shares. A revocation is always allowed while the grant is active.
* **A grant's status** (:func:`grant_status`) is its ending entry's, or ``active`` — but an active
  grant whose expiry has passed already reads ``expired`` before the engine writes the entry.
* **The agreement's consent status** (:func:`aggregate_status`): ``all_consented`` when every shared
  class has an active grant, ``partial`` when some do, ``missing`` when none do, and
  ``no_data_sharing`` when the agreement shares no class.
* **Expiry notices.** :data:`EXPIRY_NOTICE_DAYS` days before a grant expires, and again when it has
  expired, the agreement's participants are emailed (:mod:`app.agreement_consent_email`).

This module holds the request bodies and the pure rules; :mod:`app.agreement_consent_store` keeps
the rows.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Literal, Mapping, Optional
from urllib.parse import urlparse

from pydantic import Field, field_validator

from .agreement_model import _Strict

__all__ = [
    "AGGREGATE_STATUSES",
    "COLLECTION_METHODS",
    "CONSENT_OPEN_STATUSES",
    "CONSENT_STATUSES",
    "EXPORT_COLUMNS",
    "EXPORT_FORMAT",
    "EXPIRY_NOTICE_DAYS",
    "GRANTING_PARTY_KINDS",
    "MAX_EVIDENCE_URLS",
    "CollectionMethod",
    "ConsentGrantBody",
    "ConsentRevokeBody",
    "ConsentStatus",
    "GrantingPartyKind",
    "aggregate_status",
    "expiring_soon",
    "export_csv",
    "grant_status",
]

#: The statuses an entry of the log has: the grant's, and the two that end it.
CONSENT_STATUSES = ("active", "revoked", "expired")
ConsentStatus = Literal["active", "revoked", "expired"]

#: Who can grant consent.
GRANTING_PARTY_KINDS = ("organization", "data_subject")
GrantingPartyKind = Literal["organization", "data_subject"]

#: How consent was collected.
COLLECTION_METHODS = ("explicit_opt_in", "implied", "contractual_obligation")
CollectionMethod = Literal["explicit_opt_in", "implied", "contractual_obligation"]

#: The agreement statuses that take new consent: under negotiation or in effect.
CONSENT_OPEN_STATUSES = ("in_review", "active", "violated", "partially_active")

#: The agreement-wide consent statuses :func:`aggregate_status` answers.
AGGREGATE_STATUSES = ("all_consented", "partial", "missing", "no_data_sharing")

#: How many days before a grant expires its participants are sent the expiry notice.
EXPIRY_NOTICE_DAYS = 30

#: The most evidence links one grant carries (apiome-db V487 checks the same number).
MAX_EVIDENCE_URLS = 10

#: The ``format`` of the JSON audit-trail export.
EXPORT_FORMAT = "apiome.agreement-consent-log/v1"

#: The columns of the CSV audit-trail export, in order: one row per log entry.
EXPORT_COLUMNS = (
    "entry_id",
    "grant_id",
    "status",
    "recorded_at",
    "recorded_by",
    "project_slug",
    "version_label",
    "class_name",
    "class_schema_id",
    "granting_party",
    "granting_party_kind",
    "granting_party_reference",
    "collection_method",
    "granted_at",
    "expires_at",
    "evidence_urls",
    "note",
)


def _utc(value: datetime) -> datetime:
    """A datetime in UTC (a naive one is taken to be UTC already)."""
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _blank_to_none(value: Optional[str]) -> Optional[str]:
    """A trimmed string, or ``None`` when it is blank."""
    return (value or "").strip() or None


class ConsentGrantBody(_Strict):
    """The body of ``POST …/agreements/{id}/consent``: one consent grant for one shared class."""

    class_schema_id: str = Field(
        min_length=1,
        max_length=64,
        description="The shared class the consent covers: an element's `class_schema_id` from `GET …/data-sharing`.",
    )
    granting_party: str = Field(
        min_length=1,
        max_length=255,
        description="Who granted consent: the data subject's or the organization's name.",
        examples=["Northwind Traders"],
    )
    granting_party_kind: GrantingPartyKind = Field(
        description="`organization`, or `data_subject` for a person whose data is shared."
    )
    granting_party_reference: Optional[str] = Field(
        default=None,
        max_length=255,
        description="An outside reference for the party, such as a CRM or customer id.",
        examples=["CRM-20417"],
    )
    collection_method: CollectionMethod = Field(
        description="How consent was collected: `explicit_opt_in`, `implied` or `contractual_obligation`."
    )
    granted_at: Optional[datetime] = Field(
        default=None, description="When consent was given; now when left out. Not in the future."
    )
    expires_at: Optional[datetime] = Field(
        default=None, description="When consent ends; never when left out. After `granted_at`."
    )
    evidence_urls: List[str] = Field(
        default_factory=list,
        max_length=MAX_EVIDENCE_URLS,
        description="Links to the evidence — a signed form, a confirming email — `http` or `https`, up to 10.",
        examples=[["https://docs.example.com/consent/northwind-2026.pdf"]],
    )
    note: Optional[str] = Field(default=None, max_length=1000, description="A note on the grant.")

    @field_validator("class_schema_id", "granting_party")
    @classmethod
    def _trim_required(cls, value: str) -> str:
        """Refuse a blank value; trim the rest."""
        if not value.strip():
            raise ValueError("must not be blank")
        return value.strip()

    @field_validator("granting_party_reference", "note")
    @classmethod
    def _trim_optional(cls, value: Optional[str]) -> Optional[str]:
        """A blank optional value is no value."""
        return _blank_to_none(value)

    @field_validator("evidence_urls")
    @classmethod
    def _check_urls(cls, values: List[str]) -> List[str]:
        """Keep each link once, trimmed; refuse anything that is not an ``http(s)`` URL."""
        kept: List[str] = []
        for raw in values:
            value = (raw or "").strip()
            parsed = urlparse(value)
            if len(value) > 2048 or parsed.scheme not in ("http", "https") or not parsed.netloc:
                raise ValueError(f"{raw!r} is not an http or https URL")
            if value not in kept:
                kept.append(value)
        return kept

    def check_times(self, now: datetime) -> Optional[str]:
        """What is wrong with the grant's times, or ``None``.

        Args:
            now: The current time (UTC).

        Returns:
            ``"granted_in_future"`` when ``granted_at`` is more than five minutes ahead of ``now``,
            ``"expiry_before_grant"`` when ``expires_at`` is not after the grant time, else ``None``.
        """
        granted = _utc(self.granted_at) if self.granted_at else _utc(now)
        if granted > _utc(now) + timedelta(minutes=5):
            return "granted_in_future"
        if self.expires_at is not None and _utc(self.expires_at) <= granted:
            return "expiry_before_grant"
        return None


class ConsentRevokeBody(_Strict):
    """The body of ``POST …/consent/{grant_id}/revoke``."""

    reason: str = Field(
        min_length=1,
        max_length=1000,
        description="Why consent is revoked, in words. Kept in the audit trail.",
        examples=["The data subject withdrew consent by email on 4 December."],
    )
    recall_deadline_days: int = Field(
        default=30,
        ge=1,
        le=365,
        description=(
            "How many days the consumer parties have to delete or return the data shared under the grant and "
            "confirm it (CAG-2.5): the data recall notice's compliance deadline. 30 when left out."
        ),
        examples=[30],
    )

    @field_validator("reason")
    @classmethod
    def _trim_reason(cls, value: str) -> str:
        """Refuse a blank reason."""
        if not value.strip():
            raise ValueError("reason must not be blank")
        return value.strip()


def grant_status(ended_status: Optional[str], expires_at: Optional[datetime], now: datetime) -> str:
    """A grant's status as the API reads it.

    Args:
        ended_status: The status of the entry that ended the grant (``revoked`` / ``expired``), or
            ``None`` while nothing has ended it.
        expires_at: When the grant expires, if it does.
        now: The current time.

    Returns:
        ``revoked`` or ``expired`` from the ending entry; ``expired`` for an active grant whose expiry
        has passed (the engine writes that entry within the hour); otherwise ``active``.
    """
    if ended_status:
        return ended_status
    if expires_at is not None and _utc(expires_at) <= _utc(now):
        return "expired"
    return "active"


def expiring_soon(status: str, expires_at: Optional[datetime], now: datetime) -> bool:
    """Whether an active grant expires within :data:`EXPIRY_NOTICE_DAYS` days of ``now``."""
    if status != "active" or expires_at is None:
        return False
    return _utc(expires_at) <= _utc(now) + timedelta(days=EXPIRY_NOTICE_DAYS)


def aggregate_status(classes_total: int, classes_consented: int) -> str:
    """The agreement's consent status from how many shared classes have an active grant.

    Args:
        classes_total: How many classes the agreement's data sharing names.
        classes_consented: How many of them have at least one active grant.

    Returns:
        ``no_data_sharing`` (nothing shared), ``all_consented``, ``partial`` or ``missing``.
    """
    if classes_total <= 0:
        return "no_data_sharing"
    if classes_consented >= classes_total:
        return "all_consented"
    return "partial" if classes_consented > 0 else "missing"


def _cell(value: Any) -> str:
    """One CSV cell: ISO times, ``;``-joined lists, empty for ``None``; formula-like text is quoted.

    A cell starting with ``=``, ``+``, ``-`` or ``@`` gets a leading ``'`` so a spreadsheet does not
    run it (CSV injection).
    """
    if value is None:
        return ""
    if isinstance(value, datetime):
        return _utc(value).isoformat()
    if isinstance(value, (list, tuple)):
        text = ";".join(str(item) for item in value)
    else:
        text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def export_csv(entries: Iterable[Mapping[str, Any]]) -> str:
    """The consent audit trail as CSV: a header of :data:`EXPORT_COLUMNS`, then one row per entry.

    Args:
        entries: Log entries as :func:`app.agreement_consent_store.list_consent_log` answers them.

    Returns:
        The CSV text (``\\r\\n`` line ends, as the CSV standard has it).
    """
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(EXPORT_COLUMNS)
    for entry in entries:
        row: Dict[str, Any] = dict(entry)
        writer.writerow([_cell(row.get(column)) for column in EXPORT_COLUMNS])
    return out.getvalue()
