"""``/v1/tenants/{tenant}/contracts/settings`` — the Contracts settings, SCT-6.8 (#7410).

* ``GET …/contracts/settings`` — the workspace's defaults (profile and reading mode), run retention,
  workspace-wide ignore rules, agents switch and publish-gate policy, and whether the caller may change
  them (``contracts:view``; API keys need ``contracts:read``);
* ``PUT …/contracts/settings`` — replace them all (``contracts:delete``, the Contracts admin permission;
  full-access keys only). Audited as ``contracts.settings.update``.

:data:`router` is mounted before the contract routes so ``settings`` is not read as a contract handle
(it is a reserved handle).
"""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, HTTPException

from .auth import validate_authentication
from .consumer_contract_store import actor_from_auth
from .contract_settings_service import (
    ContractSettingsBody,
    SettingsInvalidError,
    WorkspaceContractSettings,
    read_settings,
    save_settings,
)
from .contracts_audit import record_contract_audit
from .database import db
from .permissions import Action, Resource, enforce_permission, has_permission

__all__ = ["router"]

router = APIRouter(prefix="/v1/tenants", tags=["contracts"])

#: ``contracts-settings-invalid``: a setting cannot be saved; ``location`` names the field.
CODE_SETTINGS_INVALID = "contracts-settings-invalid"


def _tenant_id(auth_data: Dict[str, Any]) -> str:
    """The authenticated tenant id, or a 403."""
    tenant_id = auth_data.get("tenant_id")
    if not tenant_id:
        raise HTTPException(status_code=403, detail="No tenant context for this credential.")
    return str(tenant_id)


@router.get(
    "/{tenant_slug}/contracts/settings",
    response_model=WorkspaceContractSettings,
    summary="Read the Contracts settings",
    description=(
        "The workspace's Contracts settings: the strictness profile and reading mode a new contract and the "
        "Check page start with, the run retention (`run_keep_count` runs per contract and `run_keep_days` days; "
        "the newest finished run per version is always kept), the workspace-wide `ignore` rules every contract run "
        "and check applies after its own, `agent_run_start` (whether an MCP agent may start a run) and "
        "`gate_policy` (`off`, `warn` or `block`: what the Publish dialog does with failing bound contracts). "
        "`configured: false` shows the defaults of a workspace that never saved settings. `can_edit` says whether "
        "the caller may change them (`contracts:delete`).\n\nRequires `contracts:view`; API keys need `contracts:read`."
    ),
)
def read_contract_settings(
    tenant_slug: str, auth_data: Dict[str, Any] = Depends(validate_authentication)
) -> WorkspaceContractSettings:
    """Read the settings.

    Args:
        tenant_slug: The tenant in the URL (the authenticated tenant is used).
        auth_data: The authenticated principal.

    Returns:
        The settings and whether the caller may change them.

    Raises:
        HTTPException: 403 without ``contracts:view``.
    """
    del tenant_slug
    enforce_permission(db, auth_data, Resource.CONTRACTS, Action.VIEW)
    can_edit = bool(has_permission(db, auth_data, Resource.CONTRACTS, Action.DELETE))
    return read_settings(db.execute_query, _tenant_id(auth_data), can_edit=can_edit)


@router.put(
    "/{tenant_slug}/contracts/settings",
    response_model=WorkspaceContractSettings,
    summary="Save the Contracts settings",
    description=(
        "Replace every setting. Each ignore rule needs a `reason` and at least one of `code`, `pointer` or "
        "`operation`; an `expires` date is optional and an expired rule stops ignoring. A rule the check engine "
        "refuses is `422 contracts-settings-invalid` naming the rule. Retention takes effect at the next sweep; "
        "the defaults apply to contracts and checks created from now on. The change is audited as "
        "`contracts.settings.update` with the names of the settings that changed.\n\n"
        "Requires `contracts:delete` (the Contracts admin permission); API keys need full access."
    ),
)
def save_contract_settings(
    tenant_slug: str,
    body: ContractSettingsBody = Body(...),
    auth_data: Dict[str, Any] = Depends(validate_authentication),
) -> WorkspaceContractSettings:
    """Save the settings.

    Args:
        tenant_slug: The tenant in the URL (the authenticated tenant is used).
        body: Every setting.
        auth_data: The authenticated principal.

    Returns:
        The settings as stored.

    Raises:
        HTTPException: 403 without ``contracts:delete``; 422 for a setting that cannot be saved.
    """
    del tenant_slug
    user_id = enforce_permission(db, auth_data, Resource.CONTRACTS, Action.DELETE, target="contracts/settings")
    tenant_id = _tenant_id(auth_data)
    try:
        stored, changed = save_settings(db, tenant_id, body, actor=actor_from_auth(auth_data, user_id))
    except SettingsInvalidError as exc:
        raise HTTPException(
            status_code=422,
            detail={"code": CODE_SETTINGS_INVALID, "message": str(exc), "location": exc.location},
        ) from exc
    record_contract_audit(
        db, auth_data, "contracts.settings.update", detail={"fields": changed, "route": "PUT /contracts/settings"}
    )
    return stored
