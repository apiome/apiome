"""The agreement lifecycle engine — CAG-1.6 (#6980).

One pass (:func:`process_agreement_lifecycle`) checks every workspace's agreements in effect, in
this order:

1. **Expiration** — an agreement whose ``effective_end`` has passed becomes ``expired``.
2. **Compliance** — an ``active`` agreement with an open breach becomes ``violated``; a ``violated``
   one with none left becomes ``active`` again.
3. **Renewal** — an agreement that has reached 90, 60 or 30 days before its end gets that notice,
   once, by email to its participants (:mod:`app.agreement_renewal_email`).

Expiration runs first so an agreement that has ended is neither flagged nor notified. Every status
move is logged as an ``agreement_event`` (``expire`` / ``violate`` / ``restore``) by "Lifecycle
engine". ``app.main`` runs a pass every ``APIOME_AGREEMENT_LIFECYCLE_INTERVAL_SECONDS`` (default one
hour) on every instance; the steps claim their rows (:mod:`app.agreement_lifecycle_store`), so
replicas running at once neither repeat a move nor send a notice twice. A step that fails is logged
and the others still run; the next pass picks up what was left.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any, Callable, Dict, List, Optional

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
) -> Dict[str, int]:
    """Run one pass of the lifecycle engine over every workspace.

    Args:
        database: Database handle (``_guarded_tx`` for the steps, ``execute_query`` for the emails).
        today: The day the pass counts from; the current UTC day when left out.
        limit: The most agreements each step handles.
        notify: Sends one claimed renewal notice (tests); defaults to
            :func:`app.agreement_renewal_email.email_renewal`.

    Returns:
        ``{expired, violated, restored, renewal_notices, emails}``: how many agreements each step
        moved, how many notices were claimed and how many emails were accepted.
    """
    today = today or utc_today()
    notify = notify or email_renewal
    expired = _step("expiration", lambda: expire_due(database, today=today, limit=limit))
    moved = _step("compliance", lambda: reconcile_due(database, limit=limit))
    notices = _step("renewal", lambda: claim_renewal_notices(database, today=today, limit=limit))
    emails = 0
    for notice in notices:
        try:
            emails += int(notify(database, notice) or 0)
        except Exception:  # noqa: BLE001 - one notice never stops the rest
            logger.warning("agreement lifecycle: renewal notice for %s failed", notice.get("id"), exc_info=True)
    result = {
        "expired": len(expired),
        "violated": sum(1 for row in moved if row["moved"] == "violate"),
        "restored": sum(1 for row in moved if row["moved"] == "restore"),
        "renewal_notices": len(notices),
        "emails": emails,
    }
    if any(result.values()):
        logger.info("agreement lifecycle: %s", result)
    return result
