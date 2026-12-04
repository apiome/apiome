"""Agreement renewal notices by email — CAG-1.6 (#6980).

90, 60 and 30 days before an agreement in effect ends, the lifecycle engine
(:mod:`app.agreement_lifecycle`) sends one notice to the workspace members who took part in it
(:func:`app.agreement_negotiation_store.participant_user_ids`: whoever created, edited, moved,
approved, signed or commented on it and is still an active member). The agreement's parties are
organization names, not mailboxes, so nobody else is written to.

Email only: no in-app notification is written. Sending is best-effort — when the installation has
no mailer (:mod:`app.mailer`) nothing is sent, and a failure is logged and never stops the engine.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any, Callable, Mapping, Optional

from . import mailer
from .agreement_negotiation_store import participant_user_ids
from .catalog_drift_email import EmailMessage, _e, absolute_link, user_emails

_logger = logging.getLogger(__name__)

__all__ = ["agreement_link", "email_renewal", "renewal_message"]


def agreement_link(agreement_id: str) -> str:
    """The app path a renewal notice opens: the agreement's **Terms** tab."""
    return f"/ade/dashboard/agreements/{agreement_id}/terms"


def _days(count: int) -> str:
    """A number of days in words: ``today``, ``1 day`` or ``<n> days``."""
    if count <= 0:
        return "today"
    return "in 1 day" if count == 1 else f"in {count} days"


def renewal_message(notice: Mapping[str, Any], *, base_url: Optional[str] = None) -> EmailMessage:
    """The email for one renewal notice.

    Args:
        notice: ``{id, title, effective_end, days_before, days_left}`` as
            :func:`app.agreement_lifecycle_store.claim_renewal_notices` answers it.
        base_url: The public apiome-ui address; defaults to the setting.

    Returns:
        The subject, a text body and an HTML body, ending with a link to the agreement.
    """
    title = str(notice.get("title") or "An agreement")
    end = notice.get("effective_end")
    ends_on = end.isoformat() if isinstance(end, date) else str(end or "")
    when = _days(int(notice.get("days_left") or 0))
    link = absolute_link(agreement_link(str(notice.get("id") or "")), base_url)
    subject = f"[Apiome] {title} ends {when}"
    lead = f"{title} ends {when}, on {ends_on}. This is its {int(notice.get('days_before') or 0)}-day renewal notice."
    advice = "Agree a renewal with the other parties before then, or the agreement expires the day after."
    action = "Open the agreement"
    text = "\n".join([lead, "", advice, "", f"{action}: {link}"])
    html = f'<p>{_e(lead)}</p><p>{_e(advice)}</p><p><a href="{_e(link)}">{_e(action)}</a></p>'
    return EmailMessage(subject=subject, text=text, html=html)


def email_renewal(db: Any, notice: Mapping[str, Any], *, send: Optional[Callable[..., bool]] = None) -> int:
    """Email one renewal notice to the agreement's participants. Never raises.

    Args:
        db: Database handle.
        notice: ``{id, tenant_id, title, effective_end, days_before, days_left}``.
        send: The sender (tests); defaults to :func:`app.mailer.send_email`.

    Returns:
        How many emails were accepted; ``0`` when email is not configured.
    """
    if send is None:
        if not mailer.is_configured():
            return 0
        send = mailer.send_email
    agreement_id = str(notice.get("id") or "")
    try:
        message = renewal_message(notice)
        user_ids = participant_user_ids(db.execute_query, str(notice.get("tenant_id") or ""), agreement_id)
        return sum(
            1 for address in user_emails(db, user_ids) if send(address, message.subject, message.text, message.html)
        )
    except Exception:  # noqa: BLE001 - email never stops the lifecycle engine
        _logger.warning("agreements: could not email the renewal notice of agreement %s", agreement_id, exc_info=True)
        return 0
