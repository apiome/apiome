"""
Push webhook subscription CRUD for downstream integrations (CI, catalogs) — #2587.

Secrets are stored hashed; API responses expose signingSecretRef only.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse, urlunparse

import psycopg2.errors
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import HttpUrl, TypeAdapter

from .auth import validate_authentication
from .database import db
from .keyset_pagination import (
    MAX_PAGE_LIMIT,
    MAX_REVISION_PAGE_LIMIT,
    cursor_query,
    limit_query,
    set_page_headers,
)
from .models import (
    PushWebhookDeadLetterItem,
    PushWebhookDeliveryAttemptItem,
    PushWebhookDeliveryEventDetailResponse,
    PushWebhookSubscriptionCreateRequest,
    PushWebhookSubscriptionResponse,
    PushWebhookSubscriptionUpdateRequest,
)
from .permissions import Action, Resource, enforce_permission
from .ssrf_guard import SSRFError, validate_url
from .tenant_list_orders import PUSH_WEBHOOK_DEAD_LETTER_ORDER, PUSH_WEBHOOK_SUBSCRIPTIONS_ORDER

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/push-webhook-subscriptions", tags=["webhooks"])

_https_url_adapter = TypeAdapter(HttpUrl)


def normalize_push_webhook_url(raw: str) -> str:
    """Vet a subscription URL and return its canonical form for duplicate detection.

    The canonical form is https, lower-case host, no trailing slash on the path and no fragment.
    The URL must not embed credentials, and its host must resolve only to public addresses
    (:func:`app.ssrf_guard.validate_url`), so an internal destination is refused with a 400 when the
    subscription is created or its URL changed, not only when a delivery is attempted (#7530).

    Args:
        raw: The URL as the caller sent it.

    Returns:
        The canonical URL.

    Raises:
        ValueError: The URL is not https, has no host, embeds credentials, cannot be resolved or
            resolves to a non-public address (:class:`app.ssrf_guard.SSRFError` is a ``ValueError``).
    """
    raw = raw.strip()
    try:
        _https_url_adapter.validate_python(raw)
    except Exception:
        raise ValueError("Invalid HTTPS URL") from None

    p = urlparse(raw)
    if p.scheme.lower() != "https":
        raise ValueError("Webhook URL must use https")
    if not p.hostname:
        raise ValueError("Webhook URL must include a host")
    if p.username is not None or p.password is not None:
        raise ValueError("Webhook URL must not embed credentials")
    try:
        validate_url(raw)
    except SSRFError as e:
        raise ValueError(f"Webhook URL is not allowed: {e}") from None

    netloc = p.netloc.lower()
    path = p.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")

    return urlunparse(("https", netloc, path, "", p.query, ""))


def _row_to_response(row: Dict[str, Any]) -> PushWebhookSubscriptionResponse:
    return PushWebhookSubscriptionResponse(
        id=str(row["id"]),
        url=row["url"],
        active=bool(row["active"]),
        signing_secret_ref=str(row["signing_secret_ref"]),
        min_severity=row.get("min_severity"),
        created_at=row.get("created_at"),
        updated_at=row.get("updated_at"),
    )


def _duplicate_http() -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "code": "WEBHOOK_URL_DUPLICATE",
            "message": "A push webhook subscription with this normalized URL already exists for this tenant.",
        },
    )


@router.get("/{tenant_slug}/deliveries/dead-letter", response_model=List[PushWebhookDeadLetterItem])
def list_push_webhook_dead_letter_deliveries(
    tenant_slug: str,
    response: Response,
    limit: int = limit_query(MAX_PAGE_LIMIT),
    cursor: Optional[str] = cursor_query(),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> List[PushWebhookDeadLetterItem]:
    """List terminal dead-letter webhook deliveries for the tenant (#2588).

    The body is a JSON array of at most ``limit`` deliveries (200 at most), most recently failed
    first. ``X-Has-More`` says whether more exist and ``X-Next-Cursor`` carries the ``cursor``
    of the next page (#7196).
    """
    _ = tenant_slug
    tenant_id = auth_data["tenant_id"]
    page = PUSH_WEBHOOK_DEAD_LETTER_ORDER.page(
        db.list_push_webhook_dead_letter_events(
            tenant_id, limit + 1, cursor=PUSH_WEBHOOK_DEAD_LETTER_ORDER.parse(cursor)
        ),
        limit,
    )
    set_page_headers(response, page)
    rows = page.items
    return [
        PushWebhookDeadLetterItem(
            id=str(r["id"]),
            subscription_id=str(r["subscription_id"]),
            event_type=r["event_type"],
            payload=dict(r["payload"]) if r.get("payload") is not None else {},
            attempt_count=int(r["attempt_count"]),
            last_error=r.get("last_error"),
            created_at=r.get("created_at"),
            updated_at=r.get("updated_at"),
        )
        for r in rows
    ]


@router.get("/{tenant_slug}/deliveries/{event_id}", response_model=PushWebhookDeliveryEventDetailResponse)
def get_push_webhook_delivery_detail(
    tenant_slug: str,
    event_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> PushWebhookDeliveryEventDetailResponse:
    """Delivery event with full attempt history (#2588)."""
    _ = tenant_slug
    tenant_id = auth_data["tenant_id"]
    ev = db.get_push_webhook_delivery_event(tenant_id, event_id)
    if not ev:
        raise HTTPException(status_code=404, detail="Webhook delivery event not found")
    attempts_raw = db.list_push_webhook_delivery_attempts(event_id)
    attempts = [
        PushWebhookDeliveryAttemptItem(
            attempt_number=int(a["attempt_number"]),
            http_status=a.get("http_status"),
            response_body_preview=a.get("response_body_preview"),
            error_message=a.get("error_message"),
            latency_ms=a.get("latency_ms"),
            attempted_at=a.get("attempted_at"),
        )
        for a in attempts_raw
    ]
    return PushWebhookDeliveryEventDetailResponse(
        id=str(ev["id"]),
        subscription_id=str(ev["subscription_id"]),
        event_type=ev["event_type"],
        status=str(ev["status"]),
        payload=dict(ev["payload"]) if ev.get("payload") is not None else {},
        attempt_count=int(ev["attempt_count"]),
        next_retry_at=ev.get("next_retry_at"),
        last_error=ev.get("last_error"),
        created_at=ev.get("created_at"),
        updated_at=ev.get("updated_at"),
        attempts=attempts,
    )


@router.get("/{tenant_slug}", response_model=List[PushWebhookSubscriptionResponse])
def list_push_webhook_subscriptions(
    tenant_slug: str,
    response: Response,
    limit: int = limit_query(MAX_REVISION_PAGE_LIMIT, maximum=MAX_REVISION_PAGE_LIMIT),
    cursor: Optional[str] = cursor_query(),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> List[PushWebhookSubscriptionResponse]:
    """List the tenant's push-webhook subscriptions, newest first.

    The body is a JSON array of at most ``limit`` subscriptions (1,000 at most). ``X-Has-More``
    says whether more exist and ``X-Next-Cursor`` carries the ``cursor`` of the next page (#7196).
    """
    _ = tenant_slug
    tenant_id = auth_data["tenant_id"]
    page = PUSH_WEBHOOK_SUBSCRIPTIONS_ORDER.page(
        db.list_push_webhook_subscriptions(
            tenant_id, limit=limit + 1, cursor=PUSH_WEBHOOK_SUBSCRIPTIONS_ORDER.parse(cursor)
        ),
        limit,
    )
    set_page_headers(response, page)
    return [_row_to_response(r) for r in page.items]


@router.post("/{tenant_slug}", response_model=PushWebhookSubscriptionResponse)
def create_push_webhook_subscription(
    tenant_slug: str,
    body: PushWebhookSubscriptionCreateRequest,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> PushWebhookSubscriptionResponse:
    """Subscribe an HTTPS URL to the workspace's events.

    Every active subscription receives every event; ``X-Apiome-Event`` names it and
    ``X-Apiome-Signature`` signs the body. Contracts send ``contract.run.completed`` for each run
    that finishes with a verdict, and ``contract.verdict.changed`` when it differs from the previous
    run's for the same policy target (#7414). Their ``eventId`` is the same on a repeat.
    """
    enforce_permission(db, auth_data, Resource.API_KEYS, Action.CREATE)
    _ = tenant_slug
    tenant_id = auth_data["tenant_id"]
    try:
        norm = normalize_push_webhook_url(body.url)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    try:
        row = db.create_push_webhook_subscription(
            tenant_id,
            body.url,
            norm,
            body.signing_secret,
            active=body.active,
            min_severity=body.min_severity,
        )
    except psycopg2.errors.UniqueViolation:
        raise _duplicate_http() from None
    except Exception:
        logger.exception("create_push_webhook_subscription")
        raise HTTPException(status_code=500, detail="Failed to create push webhook subscription") from None

    return _row_to_response(row)


@router.get("/{tenant_slug}/{subscription_id}", response_model=PushWebhookSubscriptionResponse)
def get_push_webhook_subscription(
    tenant_slug: str,
    subscription_id: str,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> PushWebhookSubscriptionResponse:
    _ = tenant_slug
    tenant_id = auth_data["tenant_id"]
    row = db.get_push_webhook_subscription(tenant_id, subscription_id)
    if not row:
        raise HTTPException(status_code=404, detail="Push webhook subscription not found")
    return _row_to_response(row)


@router.patch("/{tenant_slug}/{subscription_id}", response_model=PushWebhookSubscriptionResponse)
def update_push_webhook_subscription(
    tenant_slug: str,
    subscription_id: str,
    body: PushWebhookSubscriptionUpdateRequest,
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> PushWebhookSubscriptionResponse:
    enforce_permission(db, auth_data, Resource.API_KEYS, Action.EDIT)
    _ = tenant_slug
    tenant_id = auth_data["tenant_id"]

    # min_severity is tri-state on PATCH: an explicit null clears the filter,
    # while an omitted field leaves it unchanged — hence the model_fields_set check.
    min_severity_provided = "min_severity" in body.model_fields_set

    if (
        body.url is None
        and body.active is None
        and body.signing_secret is None
        and not min_severity_provided
    ):
        raise HTTPException(
            status_code=400,
            detail="Provide at least one of: url, active, signingSecret, minSeverity",
        )

    url_val: str | None = None
    norm_val: str | None = None
    if body.url is not None:
        try:
            norm_val = normalize_push_webhook_url(body.url)
            url_val = body.url
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e

    try:
        row = db.update_push_webhook_subscription(
            tenant_id,
            subscription_id,
            url=url_val,
            url_normalized=norm_val,
            active=body.active,
            signing_secret_plain=body.signing_secret,
            min_severity=body.min_severity,
            update_min_severity=min_severity_provided,
        )
    except ValueError as e:
        if str(e) == "no_updates":
            raise HTTPException(
                status_code=400,
                detail="Provide at least one of: url, active, signingSecret, minSeverity",
            ) from e
        raise HTTPException(status_code=500, detail="Invalid update request") from e
    except psycopg2.errors.UniqueViolation:
        raise _duplicate_http() from None
    except Exception:
        logger.exception("update_push_webhook_subscription")
        raise HTTPException(status_code=500, detail="Failed to update push webhook subscription") from None

    if not row:
        raise HTTPException(status_code=404, detail="Push webhook subscription not found")
    return _row_to_response(row)
