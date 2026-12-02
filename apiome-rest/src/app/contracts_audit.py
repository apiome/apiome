"""The audit trail of Contracts writes — SCT-1.4 (#7377).

Every call that changes Contracts data appends one hash-chained ``apiome.access_audit`` row naming
the action, the actor (user id, label and whether a person or an API key acted), the contract and,
for a run, the run:

==============================  ===============================================================
Action                          When
==============================  ===============================================================
``contracts.contract.create``   A contract is saved (from the page, the API or a contract file).
``contracts.contract.update``   A contract or its cases change (also a contract file imported,
                                a contract restored).
``contracts.contract.delete``   A contract is deleted.
``contracts.run.create``        A run of a saved contract is started.
``contracts.settings.update``   The workspace's Contracts settings are saved.
``contracts.agent.refused``     An MCP tool was refused because the workspace's agent switch is off
                                (SCT-5.6, #7401). About the workspace, not a contract.
==============================  ===============================================================

The stateless checks (``…/contracts/check``, ``…/check-trace``) change nothing and write no row;
they are counted (:func:`app.contracts_limits.count_contract_check`).

**No payload, ever.** A contract's cases hold real requests and responses, so the row's detail is
built from a closed set of keys (:data:`DETAIL_KEYS`) whose values must be short scalars, lists of
short strings or maps of counts. Anything else is refused with ``ValueError`` before a row is
written — a programming error, raised so a body cannot reach the ledger by accident.

Auditing is best-effort, like every other ``write_access_audit`` caller: a failed insert is logged
and never fails the change it describes. ``docs/contracts-permission-matrix.json`` names the action
each write route records; ``tests/test_contracts_permission_matrix.py`` checks that a mounted route
calls :func:`record_contract_audit` with it.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Mapping, Optional

from .auth import get_authenticated_user_id
from .revision_deprecation import is_uuid_string

logger = logging.getLogger(__name__)

__all__ = [
    "AUDIT_ACTIONS",
    "DETAIL_KEYS",
    "MAX_DETAIL_TEXT",
    "build_contract_audit_detail",
    "contract_audit_target",
    "record_contract_audit",
]

#: The ``access_audit`` actions of the Contracts area.
AUDIT_ACTIONS = (
    "contracts.contract.create",
    "contracts.contract.update",
    "contracts.contract.delete",
    "contracts.run.create",
    "contracts.settings.update",
    "contracts.agent.refused",
)

#: The actions about one contract (they need its id); ``contracts.run.create`` also needs the run id.
_CONTRACT_ACTIONS = frozenset(
    action for action in AUDIT_ACTIONS if not action.startswith(("contracts.settings.", "contracts.agent."))
)
_RUN_ACTIONS = frozenset({"contracts.run.create"})

#: The only keys a row's detail may carry besides ``contract_id`` and ``run_id``.
#:
#: ``slug`` the contract's handle; ``revision_id`` the revision a change created or a run used;
#: ``change`` what kind of update (``cases``, ``restore``, ``file-import``…); ``fields`` the names of
#: the fields changed; ``case_count`` how many cases; ``version`` the version checked; ``trigger``
#: what started a run (``manual``, ``cli``…); ``verdict`` its verdict; ``counts`` its counts by
#: verdict; ``reason`` the reason given for a delete; ``route`` the route that wrote the row.
DETAIL_KEYS = frozenset(
    {
        "slug",
        "revision_id",
        "change",
        "fields",
        "case_count",
        "version",
        "trigger",
        "verdict",
        "counts",
        "reason",
        "route",
    }
)

#: The longest text value a detail may hold. A field name, slug or reason fits; a body does not.
MAX_DETAIL_TEXT = 500
#: The most items a list value (``fields``) or a map value (``counts``) may hold.
_MAX_DETAIL_ITEMS = 50


def _check_value(key: str, value: Any) -> Any:
    """Return ``value`` when it is a shape a detail may hold, else raise.

    Allowed: ``None``, ``bool``, ``int``, ``float``, a string of at most :data:`MAX_DETAIL_TEXT`
    characters, a list of such strings, or a map of short strings to ints (counts).

    Args:
        key: The detail key, for the message.
        value: The candidate value.

    Returns:
        The value (lists and maps copied).

    Raises:
        ValueError: For any other shape, or a value too long to be anything but content.
    """
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        if len(value) > MAX_DETAIL_TEXT:
            raise ValueError(f"contracts audit detail {key!r} is over {MAX_DETAIL_TEXT} characters")
        return value
    if isinstance(value, (list, tuple)):
        if len(value) > _MAX_DETAIL_ITEMS or not all(
            isinstance(item, str) and len(item) <= MAX_DETAIL_TEXT for item in value
        ):
            raise ValueError(f"contracts audit detail {key!r} must be a short list of short strings")
        return list(value)
    if isinstance(value, Mapping):
        if len(value) > _MAX_DETAIL_ITEMS or not all(
            isinstance(name, str)
            and len(name) <= MAX_DETAIL_TEXT
            and isinstance(count, int)
            and not isinstance(count, bool)
            for name, count in value.items()
        ):
            raise ValueError(f"contracts audit detail {key!r} must map short names to counts")
        return dict(value)
    raise ValueError(f"contracts audit detail {key!r} has an unsupported type {type(value).__name__}")


def build_contract_audit_detail(
    *,
    contract_id: Optional[str] = None,
    run_id: Optional[str] = None,
    detail: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Build a row's detail: the ids, then the allowed keys of ``detail``.

    Args:
        contract_id: The contract's id.
        run_id: The run's id.
        detail: Extra context, limited to :data:`DETAIL_KEYS` and the shapes of :func:`_check_value`.

    Returns:
        The detail to store.

    Raises:
        ValueError: For a key outside :data:`DETAIL_KEYS` (``contract_id`` / ``run_id`` go in their
            own arguments) or a value that could be content.
    """
    built: Dict[str, Any] = {}
    if contract_id:
        built["contract_id"] = str(contract_id)
    if run_id:
        built["run_id"] = str(run_id)
    for key, value in (detail or {}).items():
        if key not in DETAIL_KEYS:
            raise ValueError(f"contracts audit detail key {key!r} is not allowed")
        built[key] = _check_value(key, value)
    return built


def contract_audit_target(action: str, contract_id: Optional[str] = None, run_id: Optional[str] = None) -> str:
    """The row's ``target``.

    One of ``contract/{id}``, ``contract/{id}/run/{run}``, ``contracts/settings`` or ``contracts/agent``.

    Args:
        action: One of :data:`AUDIT_ACTIONS`.
        contract_id: The contract's id.
        run_id: The run's id.

    Returns:
        The target string.
    """
    if action.startswith("contracts.agent."):
        return "contracts/agent"
    if action not in _CONTRACT_ACTIONS:
        return "contracts/settings"
    if run_id:
        return f"contract/{contract_id}/run/{run_id}"
    return f"contract/{contract_id}"


def _actor_id(auth_data: Mapping[str, Any]) -> Optional[str]:
    """The acting user's id when it is a storable UUID, else ``None``.

    Args:
        auth_data: The resolved auth context.

    Returns:
        The user id ``access_audit.actor_id`` can hold, or ``None`` (an unattributable key).
    """
    try:
        user_id = get_authenticated_user_id(dict(auth_data))
    except Exception:  # noqa: BLE001 - attributing the row never fails the audit
        user_id = None
    return str(user_id) if user_id and is_uuid_string(str(user_id)) else None


def record_contract_audit(
    db: Any,
    auth_data: Mapping[str, Any],
    action: str,
    *,
    contract_id: Optional[str] = None,
    run_id: Optional[str] = None,
    detail: Optional[Mapping[str, Any]] = None,
) -> bool:
    """Append one ``access_audit`` row for a Contracts write that has happened (best-effort).

    Args:
        db: The database handle (its ``write_access_audit`` appends the hash-chained row).
        auth_data: Who acted: the resolved auth context of the call.
        action: One of :data:`AUDIT_ACTIONS`.
        contract_id: The contract changed or run — required for every ``contracts.contract.*`` and
            ``contracts.run.*`` action, refused for the workspace actions (``contracts.settings.update``,
            ``contracts.agent.refused``).
        run_id: The run started — required for ``contracts.run.create`` only.
        detail: Extra context limited to :data:`DETAIL_KEYS`. Never a request or response body.

    Returns:
        ``True`` when the row was written; ``False`` when there was no tenant to audit under or the
        insert failed (logged as a warning — the change it describes has already happened).

    Raises:
        ValueError: For an unknown action, a missing or unexpected id, or a detail that could carry
            content — programming errors, raised so nothing unfilterable or sensitive is written.
    """
    if action not in AUDIT_ACTIONS:
        raise ValueError(f"unknown contracts audit action {action!r}")
    if action in _CONTRACT_ACTIONS and not contract_id:
        raise ValueError(f"{action} needs the contract id")
    if action not in _CONTRACT_ACTIONS and (contract_id or run_id):
        raise ValueError(f"{action} is about the workspace, not a contract or run")
    if action in _RUN_ACTIONS and not run_id:
        raise ValueError(f"{action} needs the run id")
    if run_id and action not in _RUN_ACTIONS:
        raise ValueError(f"{action} does not name a run")
    row_detail = build_contract_audit_detail(contract_id=contract_id, run_id=run_id, detail=detail)
    target = contract_audit_target(action, contract_id, run_id)

    tenant_id = auth_data.get("tenant_id")
    if not tenant_id:
        logger.warning("Contracts write %s on %s has no tenant to audit under", action, target)
        return False
    try:
        db.write_access_audit(
            tenant_id=str(tenant_id),
            action=action,
            actor_id=_actor_id(auth_data),
            actor_label=auth_data.get("user_email") or auth_data.get("user_name") or auth_data.get("email"),
            target=target,
            source="api_key" if auth_data.get("auth_method") == "api_key" else "web",
            detail=row_detail,
        )
    except Exception:  # noqa: BLE001 - auditing never fails the governed action
        logger.warning("Failed to audit %s on %s for tenant %s", action, target, tenant_id, exc_info=True)
        return False
    return True
