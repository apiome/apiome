"""
Onboarding endpoints: first-tenant provisioning and invited-member arrival.

``POST /v1/onboarding/first-tenant`` (OLO-4.3, #4207) creates the
authenticated user's tenant in one transaction: tenant row, active
``tenant_users`` membership, built-in **Owner** role assignment (V118 seed),
legacy ``tenant_administrators`` entry, and free-tier ``user_entitlements`` —
then best-effort seeds the curated sample project. The caller's
``user_entitlements.max_tenants`` cap is enforced inside the same transaction
(409 ``tenant-cap-reached`` when exceeded).

``POST /v1/onboarding/membership-activation`` (OLO-4.4, #4208) covers the
invited-user path: a user invited to an existing tenant arrives with a
``pending`` membership (V121) and must not create a tenant — on first arrival
the UI calls this endpoint to transition that pending membership to
``active``. Only the caller's own membership can be activated, and a
``suspended`` membership is never reactivated by logging in.

``POST /v1/onboarding/oauth-signup`` (RCU-24, #7828) completes a provider
sign-up: the account, its provider identity and its tenant are created in one
transaction, so a refused slug leaves nothing behind.

``GET /v1/onboarding/slug-availability`` (RCU-24, #7828) answers whether a tenant
slug is free, for the live check of the sign-up form and the onboarding wizard.

These endpoints are the single provisioning path: the onboarding wizard, the
OAuth-signup server action (``apiome-ui/lib/auth/oauth-signup-actions.ts``),
and the sign-in arrival hook all call them instead of issuing their own DB
writes.

The endpoints sit on the auth surface, so they carry dedicated per-IP and
per-account rate-limit budgets (OLO-7.1, #4223 — see :mod:`app.auth_rate_limit`)
on top of the global middleware; over-budget calls get a structured 429 with
``Retry-After``. The slug check is the exception: it runs as the person types, so it
only has the global limit and never spends the budget the sign-up itself needs.
"""

from __future__ import annotations

import logging
import uuid
from datetime import date, datetime
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from .auth import normalize_user_id, validate_session_credentials
from .auth_rate_limit import (
    enforce_auth_account_rate_limit,
    enforce_auth_ip_rate_limit,
)
from .database import (
    SignupAccountConflictError,
    SignupSessionExpiredError,
    TenantCapReachedError,
    TenantProvisioningError,
    TenantSlugConflictError,
    db,
)
from .models import (
    FirstTenantProvisionRequest,
    FirstTenantProvisionResponse,
    MembershipActivationRequest,
    MembershipActivationResponse,
    OAuthSignupRequest,
    SlugAvailabilityResponse,
    TenantProvisionedSchema,
    WizardStateResponse,
    WizardStateUpsertRequest,
)
from .tenant_slug import generate_tenant_slug, validate_tenant_slug

logger = logging.getLogger(__name__)

# The wizard's own step vocabulary (apiome-ui wizard-steps.ts). Persisting and
# reporting are gated to these so a malformed client cannot store an arbitrary
# resume target or pollute the funnel with junk step names.
_VALID_WIZARD_STEPS = frozenset({"welcome", "organization", "summary", "done"})

# Defensive length caps mirroring the column widths (VARCHAR(255)); the values
# are also validated properly at provisioning time, this only stops an oversized
# blob reaching the resume row.
_WIZARD_TEXT_MAX_LEN = 255

# The per-IP auth budget runs as a router dependency so it fires before the
# session dependency on every onboarding route (OLO-7.1, #4223); the tighter
# per-account budget is enforced inside each endpoint once the user id is known.
router = APIRouter(
    prefix="/v1/onboarding",
    tags=["onboarding"],
    dependencies=[Depends(enforce_auth_ip_rate_limit)],
)

#: The slug check's router: the same prefix and tag, without the auth-surface budgets.
slug_router = APIRouter(prefix="/v1/onboarding", tags=["onboarding"])


def _format_created(value: Any) -> Optional[str]:
    """Render a created_at column value as an ISO date string, or None."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str):
        return value[:10]
    return None


def _require_provisioning_user(session: Dict[str, Any]) -> str:
    """The user a tenant may be provisioned for, or raise.

    Args:
        session: The validated session credentials.

    Returns:
        The caller's canonical UUID string.

    Raises:
        HTTPException: 403 for API-key sessions, 401 for a missing user id.
    """
    if session.get("auth_method") != "jwt":
        # API keys are tenant-scoped credentials; only a user session may
        # bootstrap new tenants.
        raise HTTPException(
            status_code=403,
            detail="Tenant provisioning requires a user session, not an API key",
        )
    user_id = normalize_user_id(session.get("user_id"))
    if not user_id:
        raise HTTPException(status_code=401, detail="Missing user identifier")
    return user_id


def _resolve_slug(raw: Optional[str], name: str) -> str:
    """The tenant slug to provision: the one given, else one derived from the name.

    Args:
        raw: The slug from the request, if any.
        name: The organization name to derive a slug from.

    Returns:
        The normalized, valid slug.

    Raises:
        HTTPException: 400 when the slug is not valid.
    """
    slug = (raw or "").strip().lower() or generate_tenant_slug(name)
    slug_error = validate_tenant_slug(slug)
    if slug_error:
        raise HTTPException(status_code=400, detail=slug_error)
    return slug


@slug_router.get(
    "/slug-availability",
    response_model=SlugAvailabilityResponse,
    responses={
        400: {"description": "``slug`` is not a valid tenant slug."},
        401: {"description": "Missing or invalid session credentials."},
        403: {"description": "API-key sessions cannot provision tenants."},
    },
)
def get_slug_availability(
    slug: str = Query(..., description="Candidate tenant slug; trimmed and lowercased."),
    session: Dict[str, Any] = Depends(validate_session_credentials),
) -> SlugAvailabilityResponse:
    """Whether a new tenant can take a slug.

    A deleted tenant keeps its slug reserved, so it counts as taken. The answer never says who holds the
    slug, and it is advisory: provisioning checks again.
    """
    _require_provisioning_user(session)
    candidate = _resolve_slug(slug, "")
    return SlugAvailabilityResponse(slug=candidate, available=not db.tenant_slug_taken(candidate))


@router.post(
    "/first-tenant",
    response_model=FirstTenantProvisionResponse,
    status_code=201,
    responses={
        400: {"description": "Invalid organization name or slug."},
        401: {"description": "Missing or invalid session credentials."},
        403: {
            "description": (
                "API-key sessions cannot provision tenants, or (structured, "
                "OLO-5.3) ``tenant-cap-reached`` when the caller is at their "
                "max-tenants entitlement."
            )
        },
        409: {
            "description": (
                "Structured conflict: ``tenant-slug-taken`` when the slug is "
                "already in use."
            )
        },
        429: {
            "description": (
                "Structured throttle (OLO-7.1): ``auth-rate-limited`` when the "
                "caller's per-IP or per-account auth budget is spent; carries "
                "``Retry-After``."
            )
        },
    },
)
def provision_first_tenant(
    payload: FirstTenantProvisionRequest,
    session: Dict[str, Any] = Depends(validate_session_credentials),
) -> FirstTenantProvisionResponse:
    """
    Atomically provision the caller's first tenant (or next, when their
    entitlement allows more than one).

    All-or-nothing: any failure rolls back every write. A second call for a
    user already at their ``max_tenants`` cap returns 403 ``tenant-cap-reached``
    (the license enforcement guard, OLO-5.3 #4213).
    """
    user_id = _require_provisioning_user(session)

    # Per-account budget (OLO-7.1): the per-IP budget already ran as a router
    # dependency; this stops one account spraying provisioning from many IPs.
    enforce_auth_account_rate_limit(user_id)

    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Organization name is required")

    slug = _resolve_slug(payload.slug, name)

    try:
        tenant = db.provision_first_tenant(user_id, name, slug)
    except TenantCapReachedError as e:
        # License enforcement guard (OLO-5.3, #4213): the caller's tenant count is
        # at ``user_entitlements.max_tenants`` (Free default when no row) — a 403
        # with the stable ``tenant-cap-reached`` code, not a 409, so the wizard and
        # UI can render upgrade guidance alongside the seat-exhausted guard.
        raise HTTPException(status_code=403, detail={"code": e.code, "message": e.message})
    except TenantSlugConflictError as e:
        raise HTTPException(status_code=409, detail={"code": e.code, "message": e.message})
    except TenantProvisioningError as e:
        logger.error("first-tenant provisioning failed for user %s: %s", user_id, e.message)
        raise HTTPException(status_code=500, detail={"code": e.code, "message": e.message})

    return _provisioned_response(tenant, user_id, payload.provision_sample_project)


def _provisioned_response(
    tenant: Dict[str, Any], user_id: str, with_sample_project: bool
) -> FirstTenantProvisionResponse:
    """Seed the sample project into a tenant just created, and build the response.

    Args:
        tenant: The created tenant row.
        user_id: The tenant's owner.
        with_sample_project: Whether to seed the sample project.

    Returns:
        The response body.
    """
    sample_project_id: Optional[str] = None
    if with_sample_project:
        # Best-effort: a fresh tenant may simply start empty; never fail the
        # committed provisioning over the sample seed.
        try:
            sample_project_id = db.provision_sample_project(tenant["id"], user_id)
        except Exception as e:
            logger.warning(
                "sample-project seed failed for tenant %s: %s", tenant["id"], e
            )

    return FirstTenantProvisionResponse(
        tenant=TenantProvisionedSchema(
            id=str(tenant["id"]),
            name=str(tenant["name"]),
            slug=str(tenant["slug"]),
            created_at=_format_created(tenant.get("created_at")),
        ),
        sample_project_id=sample_project_id,
    )


def _normalize_uuid(value: Any) -> Optional[str]:
    """Return the canonical UUID string for an id, or None when invalid.

    Guarding here keeps malformed ids out of the ``::uuid`` casts in the
    database layer (which would raise on a non-UUID string).
    """
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return str(uuid.UUID(text))
    except ValueError:
        return None


@router.post(
    "/oauth-signup",
    response_model=FirstTenantProvisionResponse,
    status_code=201,
    responses={
        400: {"description": "Invalid name, organization name or slug."},
        401: {"description": "Missing or invalid session credentials."},
        403: {"description": "API-key sessions cannot provision tenants."},
        404: {
            "description": (
                "Structured: ``signup-session-expired`` when the pending sign-up is "
                "unknown, already used or expired."
            )
        },
        409: {
            "description": (
                "Structured conflict: ``tenant-slug-taken`` when a tenant, a deleted "
                "one included, holds the slug; ``signup-account-exists`` when the "
                "caller, the address or the provider identity already has an account."
            )
        },
        429: {"description": "Structured throttle (OLO-7.1): ``auth-rate-limited``."},
    },
)
def complete_oauth_signup(
    payload: OAuthSignupRequest,
    session: Dict[str, Any] = Depends(validate_session_credentials),
) -> FirstTenantProvisionResponse:
    """
    Complete a provider sign-up: create the account, bind the provider identity and provision the tenant.

    Called by apiome-ui, which signs a session for the id the new account will get. A caller who already
    has an account is refused, so no signed-in user can complete somebody else's sign-up.

    All-or-nothing: when the slug is taken no account is left behind, and the pending sign-up can be
    submitted again.
    """
    user_id = _require_provisioning_user(session)
    enforce_auth_account_rate_limit(user_id)

    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name is required")
    organization = payload.organization_name.strip()
    if not organization:
        raise HTTPException(status_code=400, detail="Organization name is required")
    slug = _resolve_slug(payload.slug, organization)

    try:
        # A pending id that is no UUID cannot name a sign-up: the same answer as an expired one.
        pending_id = _normalize_uuid(payload.pending_id)
        if not pending_id:
            raise SignupSessionExpiredError("The sign-up session expired or was already used")
        tenant = db.provision_oauth_signup(
            user_id,
            pending_id,
            name,
            organization,
            slug,
            username=payload.username,
            email_verified=payload.email_verified,
            token_expires_at=payload.token_expires_at,
            profile_data=payload.profile_data,
        )
    except SignupSessionExpiredError as e:
        raise HTTPException(status_code=404, detail={"code": e.code, "message": e.message})
    except (SignupAccountConflictError, TenantSlugConflictError) as e:
        raise HTTPException(status_code=409, detail={"code": e.code, "message": e.message})
    except TenantProvisioningError as e:
        logger.error("provider sign-up failed: %s", e.message)
        raise HTTPException(status_code=500, detail={"code": e.code, "message": e.message})

    return _provisioned_response(tenant, user_id, True)


@router.post(
    "/membership-activation",
    response_model=MembershipActivationResponse,
    responses={
        400: {"description": "``tenant_id`` is missing or not a UUID."},
        401: {"description": "Missing or invalid session credentials."},
        403: {
            "description": (
                "API-key sessions cannot activate memberships, or the "
                "membership is ``suspended`` (structured code "
                "``membership-suspended``) — logging in never unsuspends."
            )
        },
        404: {
            "description": (
                "The caller has no membership in this tenant (structured "
                "code ``membership-not-found``)."
            )
        },
        429: {
            "description": (
                "Structured throttle (OLO-7.1): ``auth-rate-limited`` when the "
                "caller's per-IP or per-account auth budget is spent; carries "
                "``Retry-After``."
            )
        },
    },
)
def activate_membership(
    payload: MembershipActivationRequest,
    session: Dict[str, Any] = Depends(validate_session_credentials),
) -> MembershipActivationResponse:
    """
    Activate the caller's *pending* membership in a tenant (invited-user
    first arrival, OLO-4.4).

    Idempotent: an already-active membership returns 200
    ``already-active``. Only ``pending`` rows are touched — a ``suspended``
    membership returns 403 ``membership-suspended`` and stays suspended.
    """
    if session.get("auth_method") != "jwt":
        # API keys are tenant-scoped credentials; membership lifecycle belongs
        # to the user's own session.
        raise HTTPException(
            status_code=403,
            detail="Membership activation requires a user session, not an API key",
        )

    user_id = normalize_user_id(session.get("user_id"))
    if not user_id:
        raise HTTPException(status_code=401, detail="Missing user identifier")

    # Per-account budget (OLO-7.1); the per-IP budget ran as a router dependency.
    enforce_auth_account_rate_limit(user_id)

    tenant_id = _normalize_uuid(payload.tenant_id)
    if not tenant_id:
        raise HTTPException(status_code=400, detail="tenant_id must be a UUID")

    try:
        outcome = db.activate_pending_membership(tenant_id, user_id)
    except Exception as e:
        logger.error(
            "membership activation failed for user %s in tenant %s: %s",
            user_id,
            tenant_id,
            e,
        )
        raise HTTPException(
            status_code=500,
            detail={
                "code": "membership-activation-failed",
                "message": "Could not activate the membership",
            },
        )

    if outcome == "none":
        raise HTTPException(
            status_code=404,
            detail={
                "code": "membership-not-found",
                "message": "You are not a member of this tenant",
            },
        )
    if outcome not in ("activated", "already-active"):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "membership-suspended",
                "message": "This membership is suspended and cannot be activated by signing in",
            },
        )

    if outcome == "activated":
        logger.info(
            "activated pending membership for user %s in tenant %s", user_id, tenant_id
        )
    return MembershipActivationResponse(status=outcome, tenant_id=tenant_id)


def _require_wizard_user(session: Dict[str, Any]) -> str:
    """Resolve the caller's user id for a wizard-state route, or raise.

    The onboarding wizard is a user-session surface: an API key is a
    tenant-scoped credential with no wizard to resume, so it is rejected the
    same way the provisioning routes reject it.

    Args:
        session: The validated session credentials.

    Returns:
        The caller's canonical UUID string.

    Raises:
        HTTPException: 403 for API-key sessions, 401 for a missing user id.
    """
    if session.get("auth_method") != "jwt":
        raise HTTPException(
            status_code=403,
            detail="Onboarding wizard state requires a user session, not an API key",
        )
    user_id = normalize_user_id(session.get("user_id"))
    if not user_id:
        raise HTTPException(status_code=401, detail="Missing user identifier")
    return user_id


def _clean_wizard_text(value: Optional[str]) -> Optional[str]:
    """Trim wizard free-text and cap it to the column width, or None when blank."""
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    return text[:_WIZARD_TEXT_MAX_LEN]


@router.get(
    "/wizard-state",
    response_model=WizardStateResponse,
    responses={
        200: {"description": "The caller's saved onboarding-wizard resume state."},
        204: {"description": "No saved state (nothing to resume)."},
        401: {"description": "Missing or invalid session credentials."},
        403: {"description": "API-key sessions have no wizard to resume."},
        429: {"description": "Structured throttle (OLO-7.1): ``auth-rate-limited``."},
    },
)
def get_wizard_state(
    session: Dict[str, Any] = Depends(validate_session_credentials),
):
    """Return the caller's saved onboarding-wizard state, or 204 when none.

    Called when the wizard mounts so an abandoned-then-resumed session reopens
    on the step the user left off, with any entered organization name/slug
    pre-filled (OLO-4.5, #4209). An expired row reads as absent.
    """
    user_id = _require_wizard_user(session)
    enforce_auth_account_rate_limit(user_id)

    state = db.get_onboarding_wizard_state(user_id)
    if not state or state.get("step") not in _VALID_WIZARD_STEPS:
        # No row, or a step this build no longer understands — nothing safe to
        # resume onto, so report "start fresh".
        return Response(status_code=204)

    return WizardStateResponse(
        step=state["step"],
        org_name=state.get("org_name"),
        slug=state.get("slug"),
        updated_at=state.get("updated_at"),
    )


@router.put(
    "/wizard-state",
    status_code=204,
    responses={
        204: {"description": "Resume state saved (and funnel event recorded when supplied)."},
        400: {"description": "``step`` is not a recognized wizard step."},
        401: {"description": "Missing or invalid session credentials."},
        403: {"description": "API-key sessions cannot drive the onboarding wizard."},
        429: {"description": "Structured throttle (OLO-7.1): ``auth-rate-limited``."},
    },
)
def put_wizard_state(
    payload: WizardStateUpsertRequest,
    session: Dict[str, Any] = Depends(validate_session_credentials),
) -> Response:
    """Persist the caller's wizard resume position and record a funnel event.

    Called on every wizard step change: the resume row is upserted so a
    logout/login reopens here, and — when ``event`` is supplied (``reached`` on
    forward navigation, ``completed`` at the end) — a funnel telemetry event is
    appended for onboarding metrics. Back navigation persists without an event
    so a step is not double-counted (OLO-4.5, #4209).
    """
    user_id = _require_wizard_user(session)
    enforce_auth_account_rate_limit(user_id)

    step = (payload.step or "").strip()
    if step not in _VALID_WIZARD_STEPS:
        raise HTTPException(status_code=400, detail="Unknown wizard step")

    org_name = _clean_wizard_text(payload.org_name)
    slug = _clean_wizard_text(payload.slug)

    db.upsert_onboarding_wizard_state(user_id, step, org_name, slug)

    if payload.event is not None:
        # Best-effort at the DB layer: telemetry never fails the step it records.
        db.record_onboarding_funnel_event(user_id, step, payload.event)

    return Response(status_code=204)


@router.delete(
    "/wizard-state",
    status_code=204,
    responses={
        204: {"description": "Resume state cleared (or already absent)."},
        401: {"description": "Missing or invalid session credentials."},
        403: {"description": "API-key sessions cannot drive the onboarding wizard."},
        429: {"description": "Structured throttle (OLO-7.1): ``auth-rate-limited``."},
    },
)
def delete_wizard_state(
    session: Dict[str, Any] = Depends(validate_session_credentials),
) -> Response:
    """Clear the caller's saved wizard state (called once the wizard completes).

    A provisioned tenant means the wizard no longer shows, so its resume row is
    removed rather than left to expire. Idempotent: clearing an already-absent
    state is a no-op 204 (OLO-4.5, #4209).
    """
    user_id = _require_wizard_user(session)
    enforce_auth_account_rate_limit(user_id)

    db.delete_onboarding_wizard_state(user_id)
    return Response(status_code=204)
