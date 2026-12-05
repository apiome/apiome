"""Data usage alerts by email — CAG-2.4 (#6984).

When a usage report (:func:`app.agreement_usage_store.report_usage`) takes one day's use of a shared
class to a new level, the workspace members who took part in the agreement
(:func:`app.agreement_negotiation_store.participant_user_ids`) are told once per day, class, access
type and level:

* **warning** — the day's use reached 80 % of the class's daily limit;
* **exceeded** — it reached 100 %, or the access type is not permitted at all; a breach of the
  data-sharing clause was opened (unless one was already open for the class).

The accessing party is a name, not a mailbox, so nobody else is written to. Email only and
best-effort, as for renewal and consent notices: with no mailer nothing is sent, and a failure is
logged and never fails the report.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any, Callable, Mapping, Optional

from . import mailer
from .agreement_negotiation_store import participant_user_ids
from .catalog_drift_email import EmailMessage, _e, absolute_link, user_emails

_logger = logging.getLogger(__name__)

__all__ = ["email_usage_alert", "usage_alert_message", "usage_link"]

_KIND = {"read": "Reads", "write": "Writes", "export": "Exports"}


def usage_link(agreement_id: str) -> str:
    """The app path a usage alert opens: the agreement's **Usage** tab."""
    return f"/ade/dashboard/agreements/{agreement_id}/usage"


def _day(value: Any) -> str:
    """A day as ``2026-12-31``, or the text as given."""
    return value.isoformat() if isinstance(value, date) else str(value or "")


def usage_alert_message(alert: Mapping[str, Any], *, base_url: Optional[str] = None) -> EmailMessage:
    """The email for one usage alert.

    Args:
        alert: ``{agreement_id, title, class_name, access_type, day, used, limit, percent,
            alert_level, breach_id}`` as :func:`app.agreement_usage_store.report_usage` answers it.
        base_url: The public apiome-ui address; defaults to the setting.

    Returns:
        The subject, a text body and an HTML body, ending with a link to the agreement's Usage tab.
    """
    title = str(alert.get("title") or "An agreement")
    kind = _KIND.get(str(alert.get("access_type")), "Use")
    shared = str(alert.get("class_name") or "a shared class")
    day = _day(alert.get("day"))
    used = int(alert.get("used") or 0)
    limit = alert.get("limit")
    link = absolute_link(usage_link(str(alert.get("agreement_id") or "")), base_url)
    if alert.get("alert_level") == "exceeded":
        if not limit:
            subject = f"[Apiome] Usage not permitted: {kind.lower()} of {shared} on {title}"
            lead = (
                f"{kind} of {shared} are not permitted by the data sharing of {title}, "
                f"but {used:,} were reported on {day}."
            )
        else:
            subject = f"[Apiome] Usage limit exceeded: {kind.lower()} of {shared} on {title}"
            lead = f"{kind} of {shared} under {title} reached {used:,} of the {int(limit):,} a day allowed on {day}."
        advice = (
            "A breach of the data-sharing clause was opened."
            if alert.get("breach_id")
            else "A breach of the data-sharing clause is already open."
        )
    else:
        subject = f"[Apiome] Usage at {alert.get('percent')}%: {kind.lower()} of {shared} on {title}"
        lead = (
            f"{kind} of {shared} under {title} reached {used:,} of the {int(limit or 0):,} a day allowed on {day} "
            f"({alert.get('percent')}%)."
        )
        advice = "The limit is close: check with the accessing party before it is exceeded."
    action = "Open the agreement's usage"
    text = "\n".join([lead, "", advice, "", f"{action}: {link}"])
    html = f'<p>{_e(lead)}</p><p>{_e(advice)}</p><p><a href="{_e(link)}">{_e(action)}</a></p>'
    return EmailMessage(subject=subject, text=text, html=html)


def email_usage_alert(db: Any, alert: Mapping[str, Any], *, send: Optional[Callable[..., bool]] = None) -> int:
    """Email one usage alert to the agreement's participants. Never raises.

    Args:
        db: Database handle.
        alert: The alert (see :func:`usage_alert_message`), with ``tenant_id``.
        send: The sender (tests); defaults to :func:`app.mailer.send_email`.

    Returns:
        How many emails were accepted; ``0`` when email is not configured.
    """
    if send is None:
        if not mailer.is_configured():
            return 0
        send = mailer.send_email
    try:
        message = usage_alert_message(alert)
        user_ids = participant_user_ids(
            db.execute_query, str(alert.get("tenant_id") or ""), str(alert.get("agreement_id") or "")
        )
        return sum(
            1 for address in user_emails(db, user_ids) if send(address, message.subject, message.text, message.html)
        )
    except Exception:  # noqa: BLE001 - email never fails a usage report
        _logger.warning("agreements: could not email the usage alert of %s", alert.get("agreement_id"), exc_info=True)
        return 0
