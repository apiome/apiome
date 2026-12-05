"""Consent expiry notices by email — CAG-2.2 (#6982).

The lifecycle engine (:mod:`app.agreement_lifecycle`) sends two notices about a consent grant:

* **expiring** — :data:`~app.agreement_consent_model.EXPIRY_NOTICE_DAYS` days before it expires, so
  it can be renewed in time;
* **expired** — when it has lapsed and the engine has appended its ``expired`` entry.

Either goes to the workspace members who took part in the agreement
(:func:`app.agreement_negotiation_store.participant_user_ids`, which counts whoever recorded consent
on it). The granting party is a name, not a mailbox, so nobody else is written to. A grant the party
has already renewed with a longer one is not noticed (:mod:`app.agreement_consent_store`).

Email only, best-effort, as for renewal notices (:mod:`app.agreement_renewal_email`): with no mailer
nothing is sent, and a failure is logged and never stops the engine.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable, Mapping, Optional

from . import mailer
from .agreement_negotiation_store import participant_user_ids
from .catalog_drift_email import EmailMessage, _e, absolute_link, user_emails

_logger = logging.getLogger(__name__)

__all__ = ["consent_link", "consent_message", "email_consent_notice"]


def consent_link(agreement_id: str) -> str:
    """The app path a consent notice opens: the agreement's **Consent** tab."""
    return f"/ade/dashboard/agreements/{agreement_id}/consent"


def _day(value: Any) -> str:
    """A time as its UTC day (``2026-12-31``), or the text as given."""
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).date().isoformat()
    return str(value or "")


def consent_message(notice: Mapping[str, Any], *, expired: bool, base_url: Optional[str] = None) -> EmailMessage:
    """The email for one consent notice.

    Args:
        notice: ``{agreement_id, title, class_name, project_slug, version_label, granting_party,
            expires_at}`` as :func:`app.agreement_consent_store.claim_consent_expiry_notices` or
            :func:`~app.agreement_consent_store.expire_due_consent` answers it.
        expired: ``True`` for the notice that the grant has lapsed, ``False`` for the 30-day one.
        base_url: The public apiome-ui address; defaults to the setting.

    Returns:
        The subject, a text body and an HTML body, ending with a link to the agreement's Consent tab.
    """
    title = str(notice.get("title") or "An agreement")
    party = str(notice.get("granting_party") or "A party")
    shared = f"{notice.get('class_name')} ({notice.get('project_slug')} {notice.get('version_label')})"
    day = _day(notice.get("expires_at"))
    link = absolute_link(consent_link(str(notice.get("agreement_id") or "")), base_url)
    if expired:
        subject = f"[Apiome] Consent expired: {party} on {title}"
        lead = f"{party}'s consent to share {shared} under {title} expired on {day}."
        advice = "Record renewed consent before the data is shared again."
    else:
        subject = f"[Apiome] Consent expires {day}: {party} on {title}"
        lead = f"{party}'s consent to share {shared} under {title} expires on {day}."
        advice = "Ask the party to renew it and record the new consent before then."
    action = "Open the agreement's consent"
    text = "\n".join([lead, "", advice, "", f"{action}: {link}"])
    html = f'<p>{_e(lead)}</p><p>{_e(advice)}</p><p><a href="{_e(link)}">{_e(action)}</a></p>'
    return EmailMessage(subject=subject, text=text, html=html)


def email_consent_notice(
    db: Any, notice: Mapping[str, Any], *, expired: bool, send: Optional[Callable[..., bool]] = None
) -> int:
    """Email one consent notice to the agreement's participants. Never raises.

    Args:
        db: Database handle.
        notice: The notice (see :func:`consent_message`), with ``tenant_id``.
        expired: Which notice it is.
        send: The sender (tests); defaults to :func:`app.mailer.send_email`.

    Returns:
        How many emails were accepted; ``0`` when email is not configured.
    """
    if send is None:
        if not mailer.is_configured():
            return 0
        send = mailer.send_email
    grant_id = str(notice.get("grant_id") or "")
    try:
        message = consent_message(notice, expired=expired)
        user_ids = participant_user_ids(
            db.execute_query, str(notice.get("tenant_id") or ""), str(notice.get("agreement_id") or "")
        )
        return sum(
            1 for address in user_emails(db, user_ids) if send(address, message.subject, message.text, message.html)
        )
    except Exception:  # noqa: BLE001 - email never stops the lifecycle engine
        _logger.warning("agreements: could not email the consent notice of grant %s", grant_id, exc_info=True)
        return 0
