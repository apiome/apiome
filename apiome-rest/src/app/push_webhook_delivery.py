"""Outbound push webhook delivery with bounded backoff and persisted attempts (#2588).

Three kinds of delivery share this worker:

* **Subscription deliveries** (#2588) are signed with the subscription's secret.
* **Direct-URL deliveries** (CDG-2.3, #5962) carry a ``target_url`` instead of a subscription — a
  team's chat channel. They are sent unsigned (a chat incoming-webhook has no shared secret).
* **Contract-webhook firings** (PFX-1.9, #6922) name a ``pact_webhook_id``. They are handed to
  :func:`app.pact_webhook_delivery.deliver_pact_webhook_event`, which sends the webhook's own
  templated request and records the attempt here, so retries and dead-lettering are shared.

**Every destination is SSRF-guarded** (#7530): subscription and direct-URL deliveries both go through
:func:`app.ssrf_guard.build_guarded_client`, redirects not followed, because both URLs are
user-supplied and the answer is kept as the attempt's preview.

**Rate limits are honoured** (CDG-2.3): a ``429`` or ``503`` carrying ``Retry-After`` (seconds or an
HTTP date) schedules the next attempt no sooner than the receiver asked, capped at
:data:`RETRY_AFTER_MAX_SEC`, instead of the fixed backoff.

**Bounded attempts** (#7544): every request goes through :func:`app.webhook_http.send_bounded` — one
total deadline, at most 16 KiB of the answer read.

**Lost deliveries are taken back** (#7537): a delivery claimed as ``processing`` by a worker that then
stopped is queued again once its lease runs out (:func:`reclaim_lost_push_webhook_deliveries`).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Dict, FrozenSet, List, Optional

import httpx

from .config import WEBHOOK_MAX_DELIVERY_ATTEMPTS
from .database import Database
from .push_webhook_crypto import decrypt_signing_secret
from .ssrf_guard import build_guarded_client
from .webhook_http import delivery_join_timeout_seconds, delivery_lease_seconds, delivery_timeout, send_bounded

logger = logging.getLogger(__name__)

MAX_DELIVERY_ATTEMPTS = WEBHOOK_MAX_DELIVERY_ATTEMPTS
# After attempts 1–3 fail, wait before attempts 2–4 (bounded backoff).
BACKOFF_AFTER_FAILURE_SEC = (10, 60, 300)
_RESPONSE_PREVIEW_LEN = 1024
#: The longest ``Retry-After`` honoured; a receiver asking for more is retried after this.
RETRY_AFTER_MAX_SEC = 3600
#: Statuses whose ``Retry-After`` is honoured.
_RATE_LIMIT_STATUSES = (429, 503)


def retry_after_seconds(value: Any, *, now: Optional[datetime] = None) -> Optional[int]:
    """Parse a ``Retry-After`` header (delta-seconds or HTTP date) into seconds from now.

    Args:
        value: The header value; anything that is not a string is ignored.
        now: The current time (tests).

    Returns:
        Seconds to wait (0..:data:`RETRY_AFTER_MAX_SEC`), or ``None`` when absent or unparsable.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.isdigit():
        return min(int(text), RETRY_AFTER_MAX_SEC)
    try:
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    delta = (when - (now or datetime.now(timezone.utc))).total_seconds()
    return max(0, min(int(delta), RETRY_AFTER_MAX_SEC))


def _stable_body(payload: Dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _sign_payload(secret: str, body: bytes) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def _truncate(s: Optional[str], max_len: int) -> Optional[str]:
    if s is None:
        return None
    if len(s) <= max_len:
        return s
    return s[:max_len]


def _deliver_one_http(
    url: str,
    event_type: str,
    body: bytes,
    signature: Optional[str],
) -> tuple[Optional[int], Optional[str], Optional[str], int, Optional[int]]:
    """POST one delivery through the SSRF-guarded client, redirects not followed.

    Every destination here is user-supplied — a subscription's URL as much as a direct-URL row's — and
    the answer is kept as the attempt's preview, so an internal host must never be reached (#7530). A
    refused destination becomes a failed attempt whose error names the refusal, with no preview.

    Args:
        url: The destination.
        event_type: Sent as ``X-Apiome-Event``.
        body: The JSON body.
        signature: ``X-Apiome-Signature``, or ``None`` for an unsigned direct-URL delivery.

    Returns:
        ``(status, response preview, error, latency ms, retry-after seconds)``; the last is set only
        for a rate-limit status carrying a parsable ``Retry-After``.
    """
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "X-Apiome-Event": event_type,
        "User-Agent": "Apiome-Webhooks/1.0",
    }
    if signature:
        headers["X-Apiome-Signature"] = signature
    try:
        timeout = delivery_timeout()
        with build_guarded_client(timeout=timeout, follow_redirects=False) as client:
            # Streamed, at most 16 KiB kept, under one total deadline (#7544).
            r = send_bounded(client, "POST", url, content=body, headers=headers)
            preview = _truncate(r.text, _RESPONSE_PREVIEW_LEN)
            ok = 200 <= r.status_code < 300
            err = None if ok else f"HTTP {r.status_code}"
            retry_after = None
            if r.status_code in _RATE_LIMIT_STATUSES:
                retry_after = retry_after_seconds(r.headers.get("Retry-After"))
            return r.status_code, preview, err, r.latency_ms, retry_after
    except (httpx.HTTPError, ValueError) as e:
        # ValueError: the SSRF guard refused the destination.
        return None, None, str(e), 0, None


def _finalize_dead_letter(
    database: Database,
    event_id: str,
    attempt_number: int,
    *,
    http_status: Optional[int],
    response_body_preview: Optional[str],
    error_message: Optional[str],
    latency_ms: int,
    reason: str,
) -> None:
    database.finalize_push_webhook_delivery_attempt(
        event_id,
        attempt_number=attempt_number,
        http_status=http_status,
        response_body_preview=response_body_preview,
        error_message=error_message,
        latency_ms=latency_ms,
        new_status="dead_letter",
        new_attempt_count=attempt_number,
        next_retry_at=None,
        last_error=_truncate(reason, 2000),
    )


def deliver_one_due_event(database: Database, row: Dict[str, Any]) -> None:
    """Execute one HTTP attempt for a queued event and persist outcome."""
    if row.get("pact_webhook_id"):
        # A contract-webhook firing (PFX-1.9): the webhook's own request, not the envelope.
        from .pact_webhook_delivery import deliver_pact_webhook_event

        deliver_pact_webhook_event(database, row)
        return
    event_id = str(row["event_id"])
    prev_attempt_count = int(row["attempt_count"])
    attempt_number = prev_attempt_count + 1
    payload = row["payload"]
    event_type = row["event_type"]
    url = row["subscription_url"]

    if not row["subscription_active"]:
        _finalize_dead_letter(
            database,
            event_id,
            attempt_number,
            http_status=None,
            response_body_preview=None,
            error_message="subscription inactive",
            latency_ms=0,
            reason="subscription inactive",
        )
        return

    direct = not row.get("subscription_id") and bool(row.get("target_url"))
    secret = None if direct else decrypt_signing_secret(row["signing_secret_encrypted"])
    if not direct and not secret:
        msg = (
            "signing secret not available for delivery "
            "(configure APIOME_WEBHOOK_SIGNING_SECRET_ENCRYPTION_KEY or rotate signing secret)"
        )
        if attempt_number >= MAX_DELIVERY_ATTEMPTS:
            _finalize_dead_letter(
                database,
                event_id,
                attempt_number,
                http_status=None,
                response_body_preview=None,
                error_message=msg,
                latency_ms=0,
                reason=msg,
            )
        else:
            database.finalize_push_webhook_delivery_attempt(
                event_id,
                attempt_number=attempt_number,
                http_status=None,
                response_body_preview=None,
                error_message=msg,
                latency_ms=0,
                new_status="retrying",
                new_attempt_count=attempt_number,
                next_retry_at=_next_retry_utc(attempt_number),
                last_error="signing secret not available for delivery",
            )
        return

    body = _stable_body(payload)
    signature = _sign_payload(secret, body) if secret else None
    http_status, preview, err, latency_ms, retry_after = _deliver_one_http(url, event_type, body, signature)

    if http_status is not None and 200 <= http_status < 300:
        database.finalize_push_webhook_delivery_attempt(
            event_id,
            attempt_number=attempt_number,
            http_status=http_status,
            response_body_preview=preview,
            error_message=None,
            latency_ms=latency_ms,
            new_status="delivered",
            new_attempt_count=attempt_number,
            next_retry_at=None,
            last_error=None,
        )
        return

    err_msg = err or "delivery failed"
    if attempt_number >= MAX_DELIVERY_ATTEMPTS:
        _finalize_dead_letter(
            database,
            event_id,
            attempt_number,
            http_status=http_status,
            response_body_preview=preview,
            error_message=err_msg,
            latency_ms=latency_ms,
            reason=err_msg,
        )
        return

    next_at = _next_retry_utc(attempt_number, retry_after=retry_after)
    database.finalize_push_webhook_delivery_attempt(
        event_id,
        attempt_number=attempt_number,
        http_status=http_status,
        response_body_preview=preview,
        error_message=err_msg,
        latency_ms=latency_ms,
        new_status="retrying",
        new_attempt_count=attempt_number,
        next_retry_at=next_at,
        last_error=_truncate(err_msg, 2000),
    )


def _next_retry_utc(failed_attempt_number: int, *, retry_after: Optional[int] = None) -> datetime:
    """When to make the next attempt.

    Args:
        failed_attempt_number: 1..3 when scheduling attempts 2..4.
        retry_after: Seconds the receiver asked to wait (``Retry-After``); when set, the next attempt
            is no sooner than that.

    Returns:
        The UTC instant of the next attempt.
    """
    delay = BACKOFF_AFTER_FAILURE_SEC[failed_attempt_number - 1]
    if retry_after is not None:
        delay = max(delay, retry_after)
    return datetime.now(timezone.utc) + timedelta(seconds=delay)


def _record_internal_error(database: Database, row: Dict[str, Any], exc: BaseException) -> None:
    """Persist a failed attempt for an event whose delivery raised, so it is not stuck in ``processing``.

    Backoff and dead-letter logic still apply to it.

    Args:
        database: The delivery's database handle.
        row: The claimed event.
        exc: What the delivery raised.
    """
    logger.error("push webhook delivery failed for event %s", row.get("event_id"), exc_info=exc)
    try:
        prev_attempt_count = int(row.get("attempt_count", 0))
        attempt_number = prev_attempt_count + 1
        err_msg = f"internal delivery error: {type(exc).__name__}: {exc}"
        if attempt_number >= MAX_DELIVERY_ATTEMPTS:
            _finalize_dead_letter(
                database,
                str(row.get("event_id", "")),
                attempt_number,
                http_status=None,
                response_body_preview=None,
                error_message=err_msg,
                latency_ms=0,
                reason=err_msg,
            )
        else:
            database.finalize_push_webhook_delivery_attempt(
                str(row.get("event_id", "")),
                attempt_number=attempt_number,
                http_status=None,
                response_body_preview=None,
                error_message=err_msg,
                latency_ms=0,
                new_status="retrying",
                new_attempt_count=attempt_number,
                next_retry_at=_next_retry_utc(attempt_number),
                last_error=_truncate(err_msg, 2000),
            )
    except Exception:
        logger.exception("failed to persist internal-error attempt for event %s", row.get("event_id"))


def process_due_push_webhook_deliveries(
    database: Database,
    max_events: Optional[int] = None,
    *,
    workers: Optional[int] = None,
    per_tenant: Optional[int] = None,
    batch_size: Optional[int] = None,
    deadline_seconds: Optional[float] = None,
) -> int:
    """Deliver due events on a bounded worker pool until the queue is empty (DBP-1.18, #7201).

    Events are claimed in batches and POSTed by up to ``workers`` threads at once, at most
    ``per_tenant`` of them for one tenant, so a slow receiver never holds up the other tenants
    (:func:`app.sweep_worker_pool.drain_keyed`). The tick keeps claiming as workers free up until
    nothing is due or ``deadline_seconds`` pass; attempts in flight then finish, or are abandoned
    after ``APIOME_WEBHOOK_DELIVERY_JOIN_TIMEOUT_SECONDS`` (#7544). Claimed events that never
    started by then are handed straight back, uncharged
    (:meth:`app.database.Database.release_unstarted_push_webhook_deliveries`).

    Before claiming, the tick takes back the deliveries whose lease ran out
    (:func:`reclaim_lost_push_webhook_deliveries`, #7537).

    Args:
        database: The sweep's database handle; each worker thread borrows its own connection
            from it and hands it back after every event.
        max_events: The most events this call claims; ``None`` for no cap (drain).
        workers: Events in flight at once; default ``settings.webhook_delivery_workers``.
        per_tenant: Events of one tenant in flight at once; default
            ``settings.webhook_delivery_per_tenant``.
        batch_size: Events claimed per statement; default ``settings.webhook_delivery_batch_size``.
        deadline_seconds: How long to keep claiming; default
            ``settings.webhook_delivery_tick_seconds``.

    Returns:
        How many events were attempted.
    """
    from .config import settings
    from .sweep_worker_pool import drain_keyed, thread_connection_release

    budget: List[Optional[int]] = [max_events]
    reclaim_lost_push_webhook_deliveries(database)

    def _claim(limit: int, saturated: FrozenSet[str]) -> List[Dict[str, Any]]:
        if budget[0] is not None:
            limit = min(limit, budget[0])
            if limit <= 0:
                return []
        rows = database.claim_due_push_webhook_deliveries(limit=limit, exclude_tenant_ids=sorted(saturated))
        if budget[0] is not None:
            budget[0] -= len(rows)
        return rows

    result = drain_keyed(
        _claim,
        lambda row: deliver_one_due_event(database, row),
        lambda row: str(row.get("tenant_id") or ""),
        workers=workers if workers is not None else settings.webhook_delivery_workers,
        per_key=per_tenant if per_tenant is not None else settings.webhook_delivery_per_tenant,
        batch_size=batch_size if batch_size is not None else settings.webhook_delivery_batch_size,
        deadline_seconds=float(
            deadline_seconds if deadline_seconds is not None else settings.webhook_delivery_tick_seconds
        ),
        on_error=lambda row, exc: _record_internal_error(database, row, exc),
        after_each=thread_connection_release(database),
        thread_name_prefix="push-webhook",
        join_timeout_seconds=delivery_join_timeout_seconds(),
        on_abandon=lambda rows: database.release_unstarted_push_webhook_deliveries(
            [str(row.get("event_id") or "") for row in rows]
        ),
    )
    return result.processed


#: Most lost deliveries one tick takes back; the rest wait for the next tick.
RECLAIM_BATCH = 500
#: ``last_error`` and the attempt's error for a delivery whose lease ran out.
LEASE_EXPIRED_ERROR = "lease expired: the worker making this attempt stopped (restart, crash or a stuck receiver)"


def reclaim_lost_push_webhook_deliveries(database: Database, *, lease_seconds: Optional[int] = None) -> int:
    """Take back deliveries left ``processing`` by a worker that stopped (#7537).

    The job contract's stuck-job rule (JOB-1.1) applied to ``push_webhook_delivery_events``: a row
    claimed longer than the lease ago counts the lost attempt — an attempt row says so — and goes
    back to ``retrying``, due at once, or to ``dead_letter`` once it has used its attempts. The
    event id stays the same, so a receiver that got the lost attempt sees the same delivery again.

    A fault here is logged and never stops the tick.

    Args:
        database: The database.
        lease_seconds: The lease; default :func:`app.webhook_http.delivery_lease_seconds`.

    Returns:
        How many deliveries were taken back.
    """
    lease = int(lease_seconds if lease_seconds is not None else delivery_lease_seconds())
    try:
        reclaimed = database.reclaim_stale_push_webhook_deliveries(
            lease_seconds=lease,
            max_attempts=MAX_DELIVERY_ATTEMPTS,
            limit=RECLAIM_BATCH,
            error=LEASE_EXPIRED_ERROR,
        )
    except Exception:  # noqa: BLE001 - the claim still runs; the next tick tries again
        logger.exception("push webhook delivery: could not take back lost deliveries")
        return 0
    count = int(reclaimed or 0)
    if count:
        logger.warning("push webhook delivery: took back %d deliveries whose lease (%d s) ran out", count, lease)
    return count

