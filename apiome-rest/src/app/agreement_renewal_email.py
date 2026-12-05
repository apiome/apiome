"""Agreement renewal emails — CAG-1.6 (#6980), CAG-2.3 (#6983).

The lifecycle engine (:mod:`app.agreement_lifecycle`) and the renewal routes write to the workspace
members who took part in an agreement (:func:`app.agreement_negotiation_store.participant_user_ids`:
whoever created, edited, moved, approved, signed, commented on or renewed it and is still an active
member). The agreement's parties are organization names, not mailboxes, so nobody else is written to.

* **Renewal notices** (:func:`email_renewal`) — at the agreement's notice lead times before its end
  (default 90, 60, 30 and 7 days); the text says whether it renews on its own.
* **Auto-renewal** (:func:`email_auto_renewal`) — when the engine schedules a renewal (with the
  14-day opt-out deadline), when it applies one, and when a party opts out.

Email only: no in-app notification is written. Sending is best-effort — when the installation has
no mailer (:mod:`app.mailer`) nothing is sent, and a failure is logged and never stops the caller.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any, Callable, Literal, Mapping, Optional

from . import mailer
from .agreement_negotiation_store import participant_user_ids
from .catalog_drift_email import EmailMessage, _e, absolute_link, user_emails

_logger = logging.getLogger(__name__)

__all__ = [
    "AutoRenewalEvent",
    "agreement_link",
    "auto_renewal_message",
    "email_auto_renewal",
    "email_renewal",
    "renewal_link",
    "renewal_message",
]

#: What happened to an auto-renewal: the engine scheduled it, applied it, or a party opted out.
AutoRenewalEvent = Literal["scheduled", "renewed", "opted_out"]


def agreement_link(agreement_id: str) -> str:
    """The app path of an agreement's **Terms** tab."""
    return f"/ade/dashboard/agreements/{agreement_id}/terms"


def renewal_link(agreement_id: str) -> str:
    """The app path a renewal email opens: the agreement's **Renewal** tab (CAG-2.3)."""
    return f"/ade/dashboard/agreements/{agreement_id}/renewal"


def _days(count: int) -> str:
    """A number of days in words: ``today``, ``in 1 day`` or ``in <n> days``."""
    if count <= 0:
        return "today"
    return "in 1 day" if count == 1 else f"in {count} days"


def _iso(value: Any) -> str:
    """A date as ISO text (anything else as it is)."""
    return value.isoformat() if isinstance(value, date) else str(value or "")


def _message(subject: str, paragraphs: list, link: str) -> EmailMessage:
    """An email of plain paragraphs ending with **Open the renewal settings**."""
    action = "Open the renewal settings"
    text = "\n".join([*(line for paragraph in paragraphs for line in (paragraph, "")), f"{action}: {link}"])
    html = "".join(f"<p>{_e(paragraph)}</p>" for paragraph in paragraphs)
    html += f'<p><a href="{_e(link)}">{_e(action)}</a></p>'
    return EmailMessage(subject=subject, text=text, html=html)


def renewal_message(notice: Mapping[str, Any], *, base_url: Optional[str] = None) -> EmailMessage:
    """The email for one renewal notice.

    Args:
        notice: ``{id, title, effective_end, days_before, days_left, mode?}`` as
            :func:`app.agreement_lifecycle_store.claim_renewal_notices` answers it.
        base_url: The public apiome-ui address; defaults to the setting.

    Returns:
        The subject, a text body and an HTML body, ending with a link to the agreement's Renewal tab.
    """
    title = str(notice.get("title") or "An agreement")
    when = _days(int(notice.get("days_left") or 0))
    link = absolute_link(renewal_link(str(notice.get("id") or "")), base_url)
    lead = (
        f"{title} ends {when}, on {_iso(notice.get('effective_end'))}. "
        f"This is its {int(notice.get('days_before') or 0)}-day renewal notice."
    )
    if notice.get("mode") == "auto":
        advice = (
            "It is set to renew automatically with the same terms. The renewal is scheduled at its decision "
            "deadline, and any provider or consumer can opt out for 14 days after that."
        )
    else:
        advice = (
            "Renew it from the Renewal tab and agree the next period with the other parties before then, "
            "or the agreement expires the day after."
        )
    return _message(f"[Apiome] {title} ends {when}", [lead, advice], link)


def auto_renewal_message(
    event: AutoRenewalEvent, info: Mapping[str, Any], *, base_url: Optional[str] = None
) -> EmailMessage:
    """The email for an auto-renewal being scheduled, applied or opted out of.

    Args:
        event: ``scheduled``, ``renewed`` or ``opted_out``.
        info: ``{id, title, effective_end, new_effective_start, new_effective_end, opt_out_until?,
            party?, reason?}`` — the agreement and the renewal.
        base_url: The public apiome-ui address; defaults to the setting.

    Returns:
        The subject, a text body and an HTML body, ending with a link to the agreement's Renewal tab.
    """
    title = str(info.get("title") or "An agreement")
    link = absolute_link(renewal_link(str(info.get("id") or "")), base_url)
    period = f"{_iso(info.get('new_effective_start'))} to {_iso(info.get('new_effective_end'))}"
    if event == "scheduled":
        return _message(
            f"[Apiome] {title} renews automatically — opt out by {_iso(info.get('opt_out_until'))}",
            [
                f"{title} is set to renew automatically with the same terms for {period}.",
                f"Any provider or consumer can opt out until {_iso(info.get('opt_out_until'))}. "
                f"Without an opt-out, the renewal takes effect the day after; with one, the agreement ends on "
                f"{_iso(info.get('effective_end'))}.",
            ],
            link,
        )
    if event == "renewed":
        return _message(
            f"[Apiome] {title} renewed for {period}",
            [
                f"{title} was renewed automatically with the same terms for {period}.",
                "Nobody opted out within the 14-day window. The renewal is a new version of the agreement.",
            ],
            link,
        )
    party = str(info.get("party") or "A party")
    paragraphs = [
        f"{party} opted out of the automatic renewal of {title}.",
        f"The agreement is not renewed: it ends on {_iso(info.get('effective_end'))}. "
        "Renew it manually to negotiate a new period.",
    ]
    if info.get("reason"):
        paragraphs.insert(1, f"Reason: {info['reason']}")
    return _message(f"[Apiome] {party} opted out of renewing {title}", paragraphs, link)


def _send_to_participants(
    db: Any, tenant_id: str, agreement_id: str, message: EmailMessage, send: Optional[Callable[..., bool]]
) -> int:
    """Email one message to an agreement's participants; how many emails were accepted. Never raises."""
    if send is None:
        if not mailer.is_configured():
            return 0
        send = mailer.send_email
    try:
        user_ids = participant_user_ids(db.execute_query, tenant_id, agreement_id)
        return sum(
            1 for address in user_emails(db, user_ids) if send(address, message.subject, message.text, message.html)
        )
    except Exception:  # noqa: BLE001 - email never stops the lifecycle engine or a request
        _logger.warning("agreements: could not email the renewal message of agreement %s", agreement_id, exc_info=True)
        return 0


def email_renewal(db: Any, notice: Mapping[str, Any], *, send: Optional[Callable[..., bool]] = None) -> int:
    """Email one renewal notice to the agreement's participants. Never raises.

    Args:
        db: Database handle.
        notice: ``{id, tenant_id, title, effective_end, days_before, days_left, mode?}``.
        send: The sender (tests); defaults to :func:`app.mailer.send_email`.

    Returns:
        How many emails were accepted; ``0`` when email is not configured.
    """
    if send is None and not mailer.is_configured():
        return 0
    try:
        message = renewal_message(notice)
    except Exception:  # noqa: BLE001 - email never stops the lifecycle engine
        _logger.warning("agreements: could not write the renewal notice of %s", notice.get("id"), exc_info=True)
        return 0
    return _send_to_participants(db, str(notice.get("tenant_id") or ""), str(notice.get("id") or ""), message, send)


def email_auto_renewal(
    db: Any,
    event: AutoRenewalEvent,
    info: Mapping[str, Any],
    *,
    send: Optional[Callable[..., bool]] = None,
) -> int:
    """Email an auto-renewal event to the agreement's participants. Never raises.

    Args:
        db: Database handle.
        event: ``scheduled``, ``renewed`` or ``opted_out``.
        info: ``{id, tenant_id, title, …}`` (see :func:`auto_renewal_message`).
        send: The sender (tests); defaults to :func:`app.mailer.send_email`.

    Returns:
        How many emails were accepted; ``0`` when email is not configured.
    """
    if send is None and not mailer.is_configured():
        return 0
    try:
        message = auto_renewal_message(event, info)
    except Exception:  # noqa: BLE001 - email never stops the caller
        _logger.warning("agreements: could not write the %s email of %s", event, info.get("id"), exc_info=True)
        return 0
    return _send_to_participants(db, str(info.get("tenant_id") or ""), str(info.get("id") or ""), message, send)
