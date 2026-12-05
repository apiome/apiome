"""The agreement lifecycle engine — CAG-1.6 (#6980).

One pass (:func:`process_agreement_lifecycle`) checks every workspace's agreements in effect, in
this order:

0. **Auto-renewal** (CAG-2.3, #6983) — a scheduled auto-renewal whose 14-day opt-out window has
   closed is applied: the agreement's next version, identical terms, the next period's dates
   (:func:`app.agreement_renewal_store.apply_due_renewals`). It runs first, so an agreement renewed on
   its last day does not expire.
1. **Expiration** — an agreement whose ``effective_end`` has passed becomes ``expired``; its data
   sharing is disabled and its active consent grants end (CAG-2.3).
2. **Compliance** — an ``active`` agreement with an open breach becomes ``violated``; a ``violated``
   one with none left becomes ``active`` again.
3. **Renewal** — an ``auto`` agreement whose decision deadline has come gets its renewal scheduled
   and the participants are told the opt-out deadline (:func:`app.agreement_renewal_store.
   schedule_auto_renewals`); an agreement that has reached one of its notice lead times (default 90,
   60, 30 or 7 days before its end) gets that notice, once, by email to its participants
   (:mod:`app.agreement_renewal_email`).
4. **Consent expiry** (CAG-2.2, #6982) — a consent grant whose ``expires_at`` has passed gets its
   ``expired`` entry in the append-only consent log, and the participants are told; a grant that
   expires within 30 days gets that notice, once (:mod:`app.agreement_consent_email`). A grant the
   party has already renewed with a longer one is not noticed.
5. **Usage retention** (CAG-2.4, #6984) — the data access log and usage alerts of an agreement that
   expired or was terminated more than its ``archive_days`` ago (default 365) are deleted
   (:func:`app.agreement_usage_store.purge_expired_usage`).

Expiration runs before the other checks so an agreement that has ended is neither flagged nor
notified. Every status move is logged as an ``agreement_event`` (``renew`` / ``expire`` / ``violate``
/ ``restore``) by "Lifecycle engine". ``app.main`` runs a pass every
``APIOME_AGREEMENT_LIFECYCLE_INTERVAL_SECONDS`` (default one hour) on every instance; the steps claim their rows (:mod:`app.agreement_lifecycle_store`), so
replicas running at once neither repeat a move nor send a notice twice. A step that fails is logged
and the others still run; the next pass picks up what was left.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from .agreement_consent_email import email_consent_notice
from .agreement_consent_store import claim_consent_expiry_notices, expire_due_consent
from .agreement_lifecycle_model import utc_today
from .agreement_lifecycle_store import claim_renewal_notices, expire_due, reconcile_due
from .agreement_renewal_email import email_auto_renewal, email_renewal
from .agreement_renewal_store import apply_due_renewals, schedule_auto_renewals
from .agreement_usage_store import purge_expired_usage

logger = logging.getLogger(__name__)

__all__ = ["BATCH_LIMIT", "process_agreement_lifecycle"]

#: The most agreements one step handles in one pass; what is left is picked up by the next pass.
BATCH_LIMIT = 500


def _step(name: str, run: Callable[[], List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """Run one step; a failure is logged and answers nothing, so the other steps still run."""
    try:
        return run()
    except Exception:  # noqa: BLE001 - a failed step retries on the next pass
        logger.warning("agreement lifecycle: %s failed", name, exc_info=True)
        return []


def process_agreement_lifecycle(
    database: Any,
    *,
    today: Optional[date] = None,
    limit: int = BATCH_LIMIT,
    notify: Optional[Callable[[Any, Dict[str, Any]], int]] = None,
    now: Optional[datetime] = None,
    notify_consent: Optional[Callable[..., int]] = None,
    notify_renewal: Optional[Callable[..., int]] = None,
) -> Dict[str, int]:
    """Run one pass of the lifecycle engine over every workspace.

    Args:
        database: Database handle (``_guarded_tx`` for the steps, ``execute_query`` for the emails).
        today: The day the pass counts from; the current UTC day when left out.
        limit: The most agreements each step handles.
        notify: Sends one claimed renewal notice (tests); defaults to
            :func:`app.agreement_renewal_email.email_renewal`.
        now: The time the consent steps count from; the current time when left out.
        notify_consent: Sends one consent notice, ``(database, notice, expired=bool)`` (tests);
            defaults to :func:`app.agreement_consent_email.email_consent_notice`.
        notify_renewal: Sends one auto-renewal email, ``(database, event, info)`` (tests); defaults to
            :func:`app.agreement_renewal_email.email_auto_renewal`.

    Returns:
        ``{renewed, renewals_cancelled, expired, violated, restored, renewals_scheduled,
        renewal_notices, consent_expired, consent_notices, usage_purged, emails}``: how many
        auto-renewals were applied or cancelled, how many agreements each step moved, how many
        auto-renewals were scheduled, how many renewal notices were claimed, how many consent grants
        expired, how many consent notices were sent for, how many agreements' usage logs were purged
        and how many emails were accepted.
    """
    today = today or utc_today()
    now = now or datetime.now(timezone.utc)
    notify = notify or email_renewal
    notify_consent = notify_consent or email_consent_notice
    notify_renewal = notify_renewal or email_auto_renewal
    emails = 0

    def tell(event: str, rows: List[Dict[str, Any]]) -> int:
        """Email each auto-renewal event; one failure never stops the rest."""
        sent = 0
        for row in rows:
            try:
                sent += int(notify_renewal(database, event, row) or 0)
            except Exception:  # noqa: BLE001 - one email never stops the rest
                logger.warning("agreement lifecycle: %s email for %s failed", event, row.get("id"), exc_info=True)
        return sent

    applied = _step("auto-renewal", lambda: apply_due_renewals(database, today=today, limit=limit))
    emails += tell("renewed", [row for row in applied if row["outcome"] == "renewed"])
    expired = _step("expiration", lambda: expire_due(database, today=today, limit=limit))
    moved = _step("compliance", lambda: reconcile_due(database, limit=limit))
    scheduled = _step("renewal scheduling", lambda: schedule_auto_renewals(database, today=today, limit=limit))
    emails += tell("scheduled", scheduled)
    notices = _step("renewal", lambda: claim_renewal_notices(database, today=today, limit=limit))
    for notice in notices:
        try:
            emails += int(notify(database, notice) or 0)
        except Exception:  # noqa: BLE001 - one notice never stops the rest
            logger.warning("agreement lifecycle: renewal notice for %s failed", notice.get("id"), exc_info=True)
    consent_expired = _step("consent expiry", lambda: expire_due_consent(database, now=now, limit=limit))
    consent_notices = [(row, True) for row in consent_expired if row.get("notify")]
    consent_notices += [
        (row, False)
        for row in _step("consent notices", lambda: claim_consent_expiry_notices(database, now=now, limit=limit))
    ]
    for notice, lapsed in consent_notices:
        try:
            emails += int(notify_consent(database, notice, expired=lapsed) or 0)
        except Exception:  # noqa: BLE001 - one notice never stops the rest
            logger.warning("agreement lifecycle: consent notice for %s failed", notice.get("grant_id"), exc_info=True)
    usage_purged = _step("usage retention", lambda: purge_expired_usage(database, today=today, limit=limit))
    result = {
        "renewed": sum(1 for row in applied if row["outcome"] == "renewed"),
        "renewals_cancelled": sum(1 for row in applied if row["outcome"] == "cancelled"),
        "expired": len(expired),
        "violated": sum(1 for row in moved if row["moved"] == "violate"),
        "restored": sum(1 for row in moved if row["moved"] == "restore"),
        "renewals_scheduled": len(scheduled),
        "renewal_notices": len(notices),
        "consent_expired": len(consent_expired),
        "consent_notices": len(consent_notices),
        "usage_purged": len(usage_purged),
        "emails": emails,
    }
    if any(result.values()):
        logger.info("agreement lifecycle: %s", result)
    return result
