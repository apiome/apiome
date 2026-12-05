"""The agreement lifecycle engine — CAG-1.6 (#6980).

One pass (:func:`process_agreement_lifecycle`) checks every workspace's agreements in effect, in
this order:

1. **Expiration** — an agreement whose ``effective_end`` has passed becomes ``expired``.
2. **Compliance** — an ``active`` agreement with an open breach becomes ``violated``; a ``violated``
   one with none left becomes ``active`` again.
3. **Renewal** — an agreement that has reached 90, 60 or 30 days before its end gets that notice,
   once, by email to its participants (:mod:`app.agreement_renewal_email`).
4. **Consent expiry** (CAG-2.2, #6982) — a consent grant whose ``expires_at`` has passed gets its
   ``expired`` entry in the append-only consent log, and the participants are told; a grant that
   expires within 30 days gets that notice, once (:mod:`app.agreement_consent_email`). A grant the
   party has already renewed with a longer one is not noticed.

Expiration runs first so an agreement that has ended is neither flagged nor notified. Every status
move is logged as an ``agreement_event`` (``expire`` / ``violate`` / ``restore``) by "Lifecycle
engine". ``app.main`` runs a pass every ``APIOME_AGREEMENT_LIFECYCLE_INTERVAL_SECONDS`` (default one
hour) on every instance; the steps claim their rows (:mod:`app.agreement_lifecycle_store`), so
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
from .agreement_renewal_email import email_renewal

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

    Returns:
        ``{expired, violated, restored, renewal_notices, consent_expired, consent_notices, emails}``:
        how many agreements each step moved, how many renewal notices were claimed, how many consent
        grants expired, how many consent notices were sent for and how many emails were accepted.
    """
    today = today or utc_today()
    now = now or datetime.now(timezone.utc)
    notify = notify or email_renewal
    notify_consent = notify_consent or email_consent_notice
    expired = _step("expiration", lambda: expire_due(database, today=today, limit=limit))
    moved = _step("compliance", lambda: reconcile_due(database, limit=limit))
    notices = _step("renewal", lambda: claim_renewal_notices(database, today=today, limit=limit))
    emails = 0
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
    result = {
        "expired": len(expired),
        "violated": sum(1 for row in moved if row["moved"] == "violate"),
        "restored": sum(1 for row in moved if row["moved"] == "restore"),
        "renewal_notices": len(notices),
        "consent_expired": len(consent_expired),
        "consent_notices": len(consent_notices),
        "emails": emails,
    }
    if any(result.values()):
        logger.info("agreement lifecycle: %s", result)
    return result
