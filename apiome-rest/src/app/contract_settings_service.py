"""A workspace's Contracts settings — SCT-6.8 (#7410).

``apiome.contract_settings`` (apiome-db V469, V472, V474; no row = the defaults here) holds what a
workspace repeats on every contract:

* the **defaults** a new contract and the Check page start with: strictness profile and reading mode;
* the **run retention**: keep each contract's newest N runs and runs younger than D days;
* **ignore rules** every contract run and check skips (a reason is required; an expiry is optional);
* the **agents** switch (SCT-5.6): whether an MCP agent may start a run;
* the **publish-gate policy** (SCT-7.1): ``off`` / ``warn`` / ``block``.

:func:`read_settings` never fails for a workspace without a row; :func:`save_settings` replaces every
setting at once and writes the ``contracts.settings.update`` audit row. :func:`workspace_ignore_rules`
is what the run and check paths read.
"""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from datetime import datetime
from typing import Any, Dict, List, Literal, Mapping, Optional, Sequence, Tuple

from pydantic import BaseModel, ConfigDict, Field

from .consumer_contract_store import ConsumerActor
from .contract_check_findings import DEFAULT_PROFILE
from .contract_check_policy import CheckPolicy, PolicyError, parse_ignore_rules
from .contract_check_response import PROVIDER
from .contract_run_store import DEFAULT_KEEP_COUNT, DEFAULT_KEEP_DAYS
from .revision_deprecation import is_uuid_string

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_GATE_POLICY",
    "GATE_POLICIES",
    "MAX_IGNORE_RULES",
    "WorkspaceContractSettings",
    "ContractSettingsBody",
    "SettingsInvalidError",
    "read_settings",
    "save_settings",
    "with_workspace_ignore",
    "workspace_defaults",
    "workspace_ignore_rules",
]

#: What the Publish dialog does with failing bound contracts (SCT-7.1).
GATE_POLICIES = ("off", "warn", "block")
DEFAULT_GATE_POLICY = "warn"
#: The most workspace-wide ignore rules (each skips findings everywhere, so the list stays short).
MAX_IGNORE_RULES = 100

_COLUMNS = (
    "run_keep_count, run_keep_days, default_profile, default_mode, ignore_rules, agent_run_start, "
    "gate_policy, updated_at"
)

Profile = Literal["strict", "balanced", "lenient"]
Mode = Literal["provider", "consumer"]
GatePolicy = Literal["off", "warn", "block"]


class SettingsInvalidError(ValueError):
    """The settings cannot be saved; ``location`` names the field to fix."""

    def __init__(self, message: str, location: str) -> None:
        """Keep the message and the field.

        Args:
            message: What is wrong, as the user should read it.
            location: The field (``ignore``, ``run_keep_count``…).
        """
        super().__init__(message)
        self.location = location


class ContractSettingsBody(BaseModel):
    """The body of ``PUT …/contracts/settings``: every setting (the call replaces them all)."""

    model_config = ConfigDict(extra="forbid")

    default_profile: Profile = Field(description="Strictness a new contract and the Check page start with.")
    default_mode: Mode = Field(description="How responses are read (`provider` or `consumer`) by default.")
    run_keep_count: int = Field(ge=1, le=10000, description="Keep each contract's newest N runs.")
    run_keep_days: int = Field(ge=1, le=3650, description="Also keep every run younger than D days.")
    ignore: List[Dict[str, Any]] = Field(
        max_length=MAX_IGNORE_RULES,
        description=(
            "Workspace-wide ignore rules, as a check takes them: `code`, `pointer`, `operation` (at least one), "
            "a required `reason` and an optional `expires` (YYYY-MM-DD)."
        ),
    )
    agent_run_start: bool = Field(description="Whether an MCP-connected agent may start a contract run.")
    gate_policy: GatePolicy = Field(
        description=(
            "The Publish dialog's Contracts card: `off`, `warn` (default) or `block` (publishing needs a reason)."
        )
    )


class WorkspaceContractSettings(ContractSettingsBody):
    """The workspace's settings, as ``GET`` and ``PUT`` answer."""

    configured: bool = Field(description="`false` while the workspace has never saved settings (these are defaults).")
    can_edit: bool = Field(description="Whether the caller may change them (`contracts:delete`).")
    updated_at: Optional[datetime] = Field(default=None, description="When they were last saved.")


def _defaults(*, can_edit: bool) -> WorkspaceContractSettings:
    """The settings of a workspace with no row."""
    return WorkspaceContractSettings(
        default_profile=DEFAULT_PROFILE,  # type: ignore[arg-type]
        default_mode=PROVIDER,  # type: ignore[arg-type]
        run_keep_count=DEFAULT_KEEP_COUNT,
        run_keep_days=DEFAULT_KEEP_DAYS,
        ignore=[],
        agent_run_start=False,
        gate_policy=DEFAULT_GATE_POLICY,  # type: ignore[arg-type]
        configured=False,
        can_edit=can_edit,
        updated_at=None,
    )


def _from_row(row: Optional[Mapping[str, Any]], *, can_edit: bool) -> WorkspaceContractSettings:
    """A settings row as the model (defaults for no row)."""
    if row is None:
        return _defaults(can_edit=can_edit)
    ignore = row.get("ignore_rules")
    return WorkspaceContractSettings(
        default_profile=row["default_profile"],
        default_mode=row["default_mode"],
        run_keep_count=int(row["run_keep_count"]),
        run_keep_days=int(row["run_keep_days"]),
        ignore=list(ignore) if isinstance(ignore, list) else [],
        agent_run_start=bool(row["agent_run_start"]),
        gate_policy=row["gate_policy"],
        configured=True,
        can_edit=can_edit,
        updated_at=row.get("updated_at"),
    )


def _fetch_row(execute_query: Any, tenant_id: str) -> Optional[Mapping[str, Any]]:
    """The tenant's settings row, or ``None`` (also for a malformed tenant id)."""
    if not is_uuid_string(str(tenant_id or "")):
        return None
    rows = execute_query(f"SELECT {_COLUMNS} FROM apiome.contract_settings WHERE tenant_id = %s::uuid", (tenant_id,))
    return dict(rows[0]) if rows else None


def read_settings(execute_query: Any, tenant_id: str, *, can_edit: bool = False) -> WorkspaceContractSettings:
    """Read a workspace's settings.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The workspace.
        can_edit: Whether the caller may change them (shown on the page).

    Returns:
        The settings; the defaults (``configured: false``) for a workspace that never saved any.
    """
    return _from_row(_fetch_row(execute_query, tenant_id), can_edit=can_edit)


def workspace_defaults(execute_query: Any, tenant_id: str) -> Dict[str, str]:
    """The profile and mode a new contract starts with.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The workspace.

    Returns:
        ``{"profile": …, "mode": …}``.
    """
    settings = read_settings(execute_query, tenant_id)
    return {"profile": settings.default_profile, "mode": settings.default_mode}


def workspace_ignore_rules(execute_query: Any, tenant_id: str) -> List[Dict[str, Any]]:
    """The workspace-wide ignore rules every run and check applies after the contract's own.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The workspace.

    Returns:
        The rules, as stored (validated when they were saved).
    """
    return list(read_settings(execute_query, tenant_id).ignore)


def with_workspace_ignore(policy: CheckPolicy, execute_query: Any, tenant_id: str) -> CheckPolicy:
    """A policy with the workspace-wide ignore rules added after its own (for the stateless checks).

    Args:
        policy: The request's policy.
        execute_query: ``db.execute_query``.
        tenant_id: The workspace.

    Returns:
        The policy; the workspace rules continue its rule numbering. Unchanged when the workspace has none.

    Raises:
        PolicyError: When a stored rule is no longer one the engine reads (a retired rule code).
    """
    rules = workspace_ignore_rules(execute_query, tenant_id)
    if not rules:
        return policy
    extra = parse_ignore_rules(rules)
    start = len(policy.ignore)
    shifted = tuple(replace(rule, index=start + position) for position, rule in enumerate(extra))
    return CheckPolicy(profile=policy.profile, ignore=policy.ignore + shifted)


def validate_ignore(rules: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    """Check workspace ignore rules the way the engine reads them and drop empty keys.

    Args:
        rules: The submitted rules.

    Returns:
        The rules to store.

    Raises:
        SettingsInvalidError: Naming the rule to fix (no reason, no selector, an unknown code, a bad date).
    """
    cleaned = [{key: value for key, value in rule.items() if value is not None} for rule in rules]
    try:
        parse_ignore_rules(cleaned)
    except PolicyError as exc:
        raise SettingsInvalidError(str(exc), "ignore") from exc
    return cleaned


def save_settings(
    db: Any, tenant_id: str, body: ContractSettingsBody, *, actor: ConsumerActor
) -> Tuple[WorkspaceContractSettings, List[str]]:
    """Replace the workspace's settings and audit the change.

    Args:
        db: The database.
        tenant_id: The workspace.
        body: Every setting.
        actor: Who is saving them.

    Returns:
        ``(settings, changed)``: the settings as stored and the names of the ones that changed (for the
        audit row the route writes).

    Raises:
        SettingsInvalidError: For an ignore rule the engine refuses.
    """
    rules = validate_ignore(body.ignore)
    before = _fetch_row(db.execute_query, tenant_id)
    user_id = actor.user_id if actor.user_id and is_uuid_string(str(actor.user_id)) else None
    query = f"""
        INSERT INTO apiome.contract_settings
            (tenant_id, run_keep_count, run_keep_days, default_profile, default_mode, ignore_rules,
             agent_run_start, gate_policy, updated_by, updated_at)
        VALUES (%s::uuid, %s, %s, %s, %s, %s::jsonb, %s, %s, %s::uuid, CURRENT_TIMESTAMP)
        ON CONFLICT (tenant_id) DO UPDATE SET
            run_keep_count = EXCLUDED.run_keep_count, run_keep_days = EXCLUDED.run_keep_days,
            default_profile = EXCLUDED.default_profile, default_mode = EXCLUDED.default_mode,
            ignore_rules = EXCLUDED.ignore_rules, agent_run_start = EXCLUDED.agent_run_start,
            gate_policy = EXCLUDED.gate_policy, updated_by = EXCLUDED.updated_by, updated_at = CURRENT_TIMESTAMP
        RETURNING {_COLUMNS}
    """
    params = (
        tenant_id,
        body.run_keep_count,
        body.run_keep_days,
        body.default_profile,
        body.default_mode,
        json.dumps(rules),
        body.agent_run_start,
        body.gate_policy,
        user_id,
    )

    def work(cursor: Any) -> Dict[str, Any]:
        cursor.execute(query, params)
        return dict(cursor.fetchone())

    row = db._guarded_tx(work)
    stored = _from_row(row, can_edit=True)
    previous = _from_row(before, can_edit=True)
    changed = sorted(
        name
        for name in (
            "default_profile",
            "default_mode",
            "run_keep_count",
            "run_keep_days",
            "ignore",
            "agent_run_start",
            "gate_policy",
        )
        if getattr(stored, name) != getattr(previous, name)
    )
    return stored, changed
