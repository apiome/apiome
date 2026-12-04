"""Agreement negotiation email — CAG-1.4 (#6978).

When the installation has a mailer (:mod:`app.mailer`), the people negotiating an agreement are
emailed when something needs them:

==================  ===========================================================================
Kind                When
==================  ===========================================================================
``approval``        The agreement was submitted for review: its parties are asked to approve it.
``comment``         Somebody commented on the agreement or one of its clauses.
``proposal``        Somebody proposed changes: a new version, and every approval is asked again.
==================  ===========================================================================

**Recipients** are the workspace members who took part in the agreement
(:func:`app.agreement_negotiation_store.participant_user_ids`: whoever created, edited, moved,
approved or commented on it) minus whoever just acted. The agreement's parties are organization
names with no addresses of their own, so nobody outside the workspace is emailed. A member with no
address, or a disabled or deleted account, is skipped.

:func:`email_negotiation` never raises and is run after the response (a FastAPI background task):
email must not fail or slow the change it reports. With no mailer configured it does nothing.

The builder (:func:`negotiation_message`) is pure, so the wording is unit-testable without a database
or a mailer.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Mapping, Optional

from . import mailer
from .agreement_negotiation_store import participant_user_ids
from .agreement_store import read_agreement
from .catalog_drift_email import EmailMessage, _e, absolute_link, user_emails

_logger = logging.getLogger(__name__)

__all__ = ["KINDS", "email_negotiation", "negotiation_link", "negotiation_message"]

#: The negotiation events that are emailed.
KINDS = ("approval", "comment", "proposal")

#: The most characters of a comment or a summary an email quotes.
_QUOTE_LIMIT = 500


def negotiation_link(agreement_id: str) -> str:
    """The app path of an agreement's **Negotiate** tab."""
    return f"/ade/dashboard/agreements/{agreement_id}/negotiate"


def _quote(text: Any) -> str:
    """A comment or summary as an email quotes it: trimmed and cut to :data:`_QUOTE_LIMIT`."""
    clean = str(text or "").strip()
    return clean if len(clean) <= _QUOTE_LIMIT else clean[: _QUOTE_LIMIT - 1].rstrip() + "…"


def negotiation_message(
    kind: str,
    agreement: Mapping[str, Any],
    *,
    actor: Optional[str] = None,
    text: Optional[str] = None,
    clause: Optional[str] = None,
    base_url: Optional[str] = None,
) -> EmailMessage:
    """The email for one negotiation event.

    Args:
        kind: One of :data:`KINDS`.
        agreement: The agreement after the event (``id``, ``title``, ``version``).
        actor: Who acted, as text (an email address or a key's label).
        text: The comment's body, or the proposal's summary.
        clause: For a comment on a clause, the clause's heading.
        base_url: The public apiome-ui address; defaults to the setting.

    Returns:
        The subject, a text body and an HTML body, ending with a link to the Negotiate tab.

    Raises:
        ValueError: An unknown kind (a programming error).
    """
    if kind not in KINDS:
        raise ValueError(f"unknown negotiation email kind {kind!r}")
    title = str(agreement.get("title") or "An agreement")
    version = agreement.get("version")
    who = actor or "Someone"
    link = absolute_link(negotiation_link(str(agreement.get("id") or "")), base_url)
    quote = _quote(text)
    if kind == "approval":
        subject = f"[Apiome] Approval requested: {title}"
        lead = f"{who} submitted {title} for review. Version {version} is waiting for each party's approval."
        action = "Review and approve"
    elif kind == "comment":
        subject = f"[Apiome] New comment on {title}"
        where = f"the clause {clause}" if clause else "the agreement"
        lead = f"{who} commented on {where} in {title} (version {version})."
        action = "Read the discussion"
    else:
        subject = f"[Apiome] Changes proposed to {title}"
        lead = (
            f"{who} proposed changes to {title}. It is now at version {version}, "
            "and every party is asked to approve again."
        )
        action = "See what changed"
    text_lines = [lead]
    if quote:
        text_lines += ["", quote]
    text_lines += ["", f"{action}: {link}"]
    html = (
        f"<p>{_e(lead)}</p>"
        + (f"<blockquote>{_e(quote)}</blockquote>" if quote else "")
        + f'<p><a href="{_e(link)}">{_e(action)}</a></p>'
    )
    return EmailMessage(subject=subject, text="\n".join(text_lines), html=html)


def _clause_heading(agreement: Mapping[str, Any], term_id: Optional[str]) -> Optional[str]:
    """The heading of the clause a comment is on: the term's title, else its type in words."""
    if not term_id:
        return None
    for term in agreement.get("terms") or []:
        if term.get("id") == term_id:
            return str(term.get("title") or "").strip() or str(term.get("type") or term_id).replace("_", " ")
    return term_id


def email_negotiation(
    db: Any,
    kind: str,
    *,
    tenant_id: str,
    agreement_id: str,
    actor_id: Optional[str] = None,
    actor: Optional[str] = None,
    text: Optional[str] = None,
    term_id: Optional[str] = None,
    send: Optional[Callable[..., bool]] = None,
) -> int:
    """Email one negotiation event to the agreement's participants. Never raises.

    Args:
        db: Database handle.
        kind: One of :data:`KINDS`.
        tenant_id: The agreement's tenant.
        agreement_id: The agreement the event happened to (read here, after the event).
        actor_id: The acting user's id; not emailed.
        actor: Who acted, as text.
        text: The comment's body, or the proposal's summary.
        term_id: For a comment on a clause, the clause's id.
        send: The sender (tests); defaults to :func:`app.mailer.send_email`.

    Returns:
        How many emails were accepted; ``0`` when email is not configured.
    """
    if send is None:
        if not mailer.is_configured():
            return 0
        send = mailer.send_email
    try:
        agreement = read_agreement(db.execute_query, tenant_id, agreement_id)
        message = negotiation_message(
            kind, agreement, actor=actor, text=text, clause=_clause_heading(agreement, term_id)
        )
        skip = str(actor_id) if actor_id else None
        user_ids = [
            user_id for user_id in participant_user_ids(db.execute_query, tenant_id, agreement_id) if user_id != skip
        ]
        return sum(
            1 for address in user_emails(db, user_ids) if send(address, message.subject, message.text, message.html)
        )
    except Exception:  # noqa: BLE001 - email never fails the negotiation
        _logger.warning("agreements: could not email %s for agreement %s", kind, agreement_id, exc_info=True)
        return 0
