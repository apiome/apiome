"""Data recall notices and escalations by email — CAG-2.5 (#6985).

Two emails come out of a consent revocation (:mod:`app.agreement_recall_model`):

* **The recall notice** — when consent is revoked, the workspace members who took part in the
  agreement (:func:`app.agreement_negotiation_store.participant_user_ids`) are told which data the
  consumer parties must delete or return, and by when. The consumer parties are names on the
  agreement, not mailboxes; the people who work the agreement pass the notice on and record the
  consumer's acknowledgement and deletion confirmation.
* **The escalation** — when a notice's deadline passes without a deletion confirmation, the
  lifecycle engine tells the workspace's owners and administrators
  (:func:`app.tenant_admins.tenant_admin_ids`) that it is a compliance violation and a breach was
  opened.

Email only and best-effort, as for consent and renewal notices: with no mailer nothing is sent, and a
failure is logged and never fails the revocation or stops the engine.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable, List, Mapping, Optional

from . import mailer
from .agreement_negotiation_store import participant_user_ids
from .catalog_drift_email import EmailMessage, _e, absolute_link, user_emails
from .tenant_admins import tenant_admin_ids

_logger = logging.getLogger(__name__)

__all__ = [
    "email_recall_escalation",
    "email_recall_notice",
    "recall_escalation_message",
    "recall_link",
    "recall_notice_message",
]


def recall_link(agreement_id: str) -> str:
    """The app path a recall email opens: the agreement's **Consent** tab, where the notices are."""
    return f"/ade/dashboard/agreements/{agreement_id}/consent"


def _day(value: Any) -> str:
    """A time as its UTC day (``2026-12-31``), or the text as given.

    The time may be ISO text: a notice reaches the worker's e-mail job as JSON (JOB-1.20, #8003).
    """
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return value
        value = parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).date().isoformat()
    return str(value or "")


def _parties(notice: Mapping[str, Any]) -> str:
    """The consumer parties in words: ``A``, ``A and B``, ``A, B and C`` — or ``the consumer``."""
    names: List[str] = [str(name) for name in notice.get("consumer_parties") or []]
    if not names:
        return "the consumer"
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _message(subject: str, paragraphs: List[str], action: str, link: str) -> EmailMessage:
    """An email of plain paragraphs ending with one link."""
    text = "\n\n".join(paragraphs + [f"{action}: {link}"])
    html = "".join(f"<p>{_e(paragraph)}</p>" for paragraph in paragraphs)
    html += f'<p><a href="{_e(link)}">{_e(action)}</a></p>'
    return EmailMessage(subject=subject, text=text, html=html)


def recall_notice_message(notice: Mapping[str, Any], *, base_url: Optional[str] = None) -> EmailMessage:
    """The email for one data recall notice.

    Args:
        notice: The notice as :func:`app.agreement_recall_store.read_recall_notice` answers it, with
            ``agreement_id`` and ``title``.
        base_url: The public apiome-ui address; defaults to the setting.

    Returns:
        The subject, a text body and an HTML body, ending with a link to the agreement's Consent tab.
    """
    title = str(notice.get("title") or "An agreement")
    shared = f"{notice.get('class_name')} ({notice.get('project_slug')} {notice.get('version_label')})"
    party = str(notice.get("granting_party") or "A party")
    deadline = _day(notice.get("deadline_at"))
    consumers = _parties(notice)
    link = absolute_link(recall_link(str(notice.get("agreement_id") or "")), base_url)
    return _message(
        f"[Apiome] Data recall: delete {notice.get('class_name')} data by {deadline} ({title})",
        [
            f"{party} revoked consent to share {shared} under {title}. Reason: {notice.get('reason')}",
            f"{consumers} must delete or return the data shared under that consent and confirm the deletion "
            f"by {deadline}. Sharing of the class is suspended while no consent is active.",
            "Record the acknowledgement and the deletion confirmation in the agreement. A recall not confirmed "
            "by the deadline is escalated to the workspace administrators as a compliance violation.",
        ],
        "Open the agreement's recall notices",
        link,
    )


def recall_escalation_message(escalation: Mapping[str, Any], *, base_url: Optional[str] = None) -> EmailMessage:
    """The email for one escalated recall notice.

    Args:
        escalation: As :func:`app.agreement_recall_store.escalate_overdue_recalls` answers it.
        base_url: The public apiome-ui address; defaults to the setting.

    Returns:
        The subject, a text body and an HTML body, ending with a link to the agreement's Consent tab.
    """
    title = str(escalation.get("title") or "An agreement")
    shared = f"{escalation.get('class_name')} ({escalation.get('project_slug')} {escalation.get('version_label')})"
    deadline = _day(escalation.get("deadline_at"))
    consumers = _parties(escalation)
    step = "acknowledged the recall but has not" if escalation.get("acknowledged") else "has not acknowledged or"
    link = absolute_link(recall_link(str(escalation.get("agreement_id") or "")), base_url)
    return _message(
        f"[Apiome] Compliance violation: data recall overdue on {title}",
        [
            f"The data recall for {shared} under {title} passed its deadline on {deadline}: {consumers} "
            f"{step} confirmed that the data is deleted.",
            "A breach was opened against the agreement. Follow up with the consumer, record the deletion "
            "confirmation, then resolve the breach.",
        ],
        "Open the agreement's recall notices",
        link,
    )


def _send_all(db: Any, user_ids: List[str], message: EmailMessage, send: Optional[Callable[..., bool]]) -> int:
    """Send one message to each user's address; how many were accepted."""
    if send is None:
        send = mailer.send_email
    return sum(1 for address in user_emails(db, user_ids) if send(address, message.subject, message.text, message.html))


def email_recall_notice(db: Any, notice: Mapping[str, Any], *, send: Optional[Callable[..., bool]] = None) -> int:
    """Email a data recall notice to the agreement's participants. Never raises.

    Args:
        db: Database handle.
        notice: The notice (see :func:`recall_notice_message`) with ``tenant_id``.
        send: The sender (tests); defaults to :func:`app.mailer.send_email`.

    Returns:
        How many emails were accepted; ``0`` when email is not configured.
    """
    if send is None and not mailer.is_configured():
        return 0
    try:
        user_ids = participant_user_ids(
            db.execute_query, str(notice.get("tenant_id") or ""), str(notice.get("agreement_id") or "")
        )
        return _send_all(db, user_ids, recall_notice_message(notice), send)
    except Exception:  # noqa: BLE001 - email never fails the revocation
        _logger.warning("agreements: could not email the recall notice %s", notice.get("id"), exc_info=True)
        return 0


def email_recall_escalation(
    db: Any, escalation: Mapping[str, Any], *, send: Optional[Callable[..., bool]] = None
) -> int:
    """Email an escalated recall to the workspace's owners and administrators. Never raises.

    Args:
        db: Database handle (``_guarded_tx`` to read the administrators).
        escalation: The escalation (see :func:`recall_escalation_message`) with ``tenant_id``.
        send: The sender (tests); defaults to :func:`app.mailer.send_email`.

    Returns:
        How many emails were accepted; ``0`` when email is not configured.
    """
    if send is None and not mailer.is_configured():
        return 0
    try:
        tenant_id = str(escalation.get("tenant_id") or "")
        user_ids = db._guarded_tx(lambda cursor: tenant_admin_ids(cursor, tenant_id))
        return _send_all(db, user_ids, recall_escalation_message(escalation), send)
    except Exception:  # noqa: BLE001 - email never stops the lifecycle engine
        _logger.warning(
            "agreements: could not email the escalation of recall notice %s", escalation.get("notice_id"), exc_info=True
        )
        return 0
