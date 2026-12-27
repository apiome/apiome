"""Saved contracts in the database — SCT-3.1 (#7385).

Reads and writes ``apiome.contract``, ``apiome.contract_case`` and ``apiome.contract_revision``
(apiome-db V468). :mod:`app.contract_model` validates what is stored; this module keeps the rules
that need the database:

* **Every query is scoped by the caller's tenant.** A contract of another workspace is never found,
  and the composite keys of V468 refuse a binding or a case that would cross one.
* **Cases change only through** :func:`save_cases`, which replaces the case list and appends a
  write-once revision in the same transaction. Older revisions stay readable
  (:func:`read_revision`); saving the same cases again appends nothing.
* **Every stored exchange is redacted first** (SCT-3.7): the case writers require a redactor.
* **A deleted project is kept as the binding**: the contract reads ``binding: project-deleted``.
  The database refuses a permanent project delete while a contract is bound to it.
* **Delete is soft** (PFX-1.11): cases and revisions stay, and :func:`restore_contract` brings the
  contract back with all of them, unless its handle has been taken by a live contract since.

The routes (SCT-3.2) audit each write with :func:`app.contracts_audit.record_contract_audit`.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import psycopg2

from .consumer_contract_store import ConsumerActor
from .contract_model import (
    KIND_EXCHANGE,
    ContractFields,
    ContractInvalidError,
    Redactor,
    StoredCase,
    cases_hash,
    check_slug,
    prepare_cases,
    validate_fields,
)
from .reserved_names import CONTRACT_SLUG, taken_message

__all__ = [
    "BINDING_OK",
    "BINDING_PROJECT_DELETED",
    "CODE_CONTRACT_CONFLICT",
    "CODE_CONTRACT_NOT_FOUND",
    "ContractConflictError",
    "ContractNotFoundError",
    "case_snapshots",
    "create_contract",
    "delete_contract",
    "find_deleted_contract",
    "import_contract",
    "list_cases",
    "list_contracts",
    "list_revisions",
    "read_contract",
    "read_revision",
    "restore_contract",
    "save_cases",
    "update_contract",
]

#: ``contracts-contract-not-found``: no such contract (or revision) in the caller's workspace.
CODE_CONTRACT_NOT_FOUND = "contracts-contract-not-found"
#: ``contracts-contract-conflict``: the handle is taken, or the cases changed since they were read.
CODE_CONTRACT_CONFLICT = "contracts-contract-conflict"

#: The contract's project is live.
BINDING_OK = "ok"
#: The contract's project was deleted; the contract is kept and still names it.
BINDING_PROJECT_DELETED = "project-deleted"

#: Fields :func:`update_contract` may change.
_UPDATABLE = frozenset(
    {
        "name",
        "description",
        "project_id",
        "version_policy",
        "profile",
        "mode",
        "ignore",
        "owner_team_id",
        "consumer_id",
        "labels",
    }
)

_CONTRACT_SELECT = """
    SELECT c.id::text AS id, c.slug, c.name, c.description,
           c.project_id::text AS project_id, p.slug AS project_slug, p.name AS project_name,
           p.deleted_at AS project_deleted_at,
           c.version_policy, c.profile, c.mode, c.ignore_rules, c.labels,
           c.owner_team_id::text AS owner_team_id, tm.slug AS owner_team_slug, tm.name AS owner_team_name,
           tm.deleted_at AS owner_team_deleted_at,
           c.consumer_id::text AS consumer_id, cn.slug AS consumer_slug, cn.name AS consumer_name,
           cn.deleted_at AS consumer_deleted_at,
           c.created_at, c.created_by_label, c.updated_at, c.updated_by_label,
           c.deleted_at, c.deleted_by_label, c.delete_reason,
           r.number AS revision_number, r.content_hash AS revision_hash, r.case_count AS revision_case_count,
           r.created_at AS revision_created_at,
           lr.number AS latest_run_number, lr.verdict AS latest_run_verdict,
           lr.finished_at AS latest_run_finished_at
    FROM apiome.contract c
    INNER JOIN apiome.projects p ON p.id = c.project_id AND p.tenant_id = c.tenant_id
    LEFT JOIN apiome.teams tm ON tm.id = c.owner_team_id AND tm.tenant_id = c.tenant_id
    LEFT JOIN apiome.consumer cn ON cn.id = c.consumer_id AND cn.tenant_id = c.tenant_id
    LEFT JOIN LATERAL (
        SELECT number, content_hash, case_count, created_at FROM apiome.contract_revision
        WHERE contract_id = c.id AND tenant_id = c.tenant_id
        ORDER BY number DESC LIMIT 1
    ) r ON true
    LEFT JOIN LATERAL (
        SELECT number, verdict, finished_at FROM apiome.contract_run
        WHERE contract_id = c.id AND tenant_id = c.tenant_id AND state = 'complete' AND live IS NULL
        ORDER BY number DESC LIMIT 1
    ) lr ON true
    WHERE c.tenant_id = %s::uuid
"""

_CASE_SELECT = """
    SELECT id::text AS id, position, kind, name, exchange, expect, operation_hint, tags, enabled, redactions,
           created_at, updated_at
    FROM apiome.contract_case
    WHERE tenant_id = %s::uuid AND contract_id = %s::uuid
    ORDER BY position
"""


class ContractNotFoundError(LookupError):
    """``contracts-contract-not-found``: unknown, deleted (unless asked for) or another workspace's."""

    code = CODE_CONTRACT_NOT_FOUND


class ContractConflictError(ValueError):
    """``contracts-contract-conflict``: another contract has the handle (deleted ones count), or the cases moved on.

    Attributes:
        current_hash: The content hash of the contract's latest revision, when the conflict is a
            stale ``expected_hash`` (for the caller to re-read against).
    """

    code = CODE_CONTRACT_CONFLICT

    def __init__(self, message: str, *, current_hash: Optional[str] = None) -> None:
        super().__init__(message)
        self.current_hash = current_hash


# ------------------------------------------------------------------------------------- reading


def _json(value: Any) -> Any:
    """A JSONB value as Python (psycopg2 gives a str when the column was cast to text)."""
    return json.loads(value) if isinstance(value, str) else value


def _ref(row: Mapping[str, Any], prefix: str) -> Optional[Dict[str, Any]]:
    """An optional binding (owner team, consumer) as ``{id, slug, name, deleted}``, or ``None``."""
    if not row.get(f"{prefix}_id"):
        return None
    return {
        "id": row[f"{prefix}_id"],
        "slug": row.get(f"{prefix}_slug"),
        "name": row.get(f"{prefix}_name"),
        "deleted": row.get(f"{prefix}_deleted_at") is not None,
    }


def _contract(row: Mapping[str, Any]) -> Dict[str, Any]:
    """A stored row as the store answers it.

    Returns:
        The contract: settings, ``project`` (with ``deleted``), ``binding`` (:data:`BINDING_OK` or
        :data:`BINDING_PROJECT_DELETED`), ``owner_team`` / ``consumer`` (or ``None``), the latest
        ``revision`` (``number``, ``content_hash``, ``case_count``, ``created_at``), the newest finished
        run (``latest_run``: ``number``, ``verdict``, ``finished_at``, or ``None``; SCT-3.3) and the
        stamps.
    """
    project_deleted = row.get("project_deleted_at") is not None
    return {
        "id": row["id"],
        "slug": row["slug"],
        "name": row["name"],
        "description": row.get("description"),
        "project": {
            "id": row["project_id"],
            "slug": row.get("project_slug"),
            "name": row.get("project_name"),
            "deleted": project_deleted,
        },
        "binding": BINDING_PROJECT_DELETED if project_deleted else BINDING_OK,
        "version_policy": row["version_policy"],
        "profile": row["profile"],
        "mode": row["mode"],
        "ignore": _json(row.get("ignore_rules")) or [],
        "labels": list(row.get("labels") or []),
        "owner_team": _ref(row, "owner_team"),
        "consumer": _ref(row, "consumer"),
        "revision": {
            "number": row.get("revision_number"),
            "content_hash": row.get("revision_hash"),
            "case_count": row.get("revision_case_count"),
            "created_at": row.get("revision_created_at"),
        },
        "latest_run": (
            {
                "number": row["latest_run_number"],
                "verdict": row.get("latest_run_verdict"),
                "finished_at": row.get("latest_run_finished_at"),
            }
            if row.get("latest_run_number") is not None
            else None
        ),
        "created_at": row.get("created_at"),
        "created_by_label": row.get("created_by_label"),
        "updated_at": row.get("updated_at"),
        "updated_by_label": row.get("updated_by_label"),
        "deleted_at": row.get("deleted_at"),
        "deleted_by_label": row.get("deleted_by_label"),
        "delete_reason": row.get("delete_reason"),
    }


def read_contract(
    execute_query: Any,
    tenant_id: str,
    *,
    slug: Optional[str] = None,
    contract_id: Optional[str] = None,
    include_deleted: bool = False,
) -> Dict[str, Any]:
    """One contract of the workspace, by handle (live contracts) or by id.

    Args:
        execute_query: ``db.execute_query`` (or a cursor-backed twin inside a transaction).
        tenant_id: The caller's tenant.
        slug: The handle; only a live contract is found by handle (a deleted one's handle may be
            taken again).
        contract_id: The id; finds a deleted contract too when ``include_deleted``.
        include_deleted: Whether a soft-deleted contract is found by id.

    Returns:
        The contract (see :func:`_contract`).

    Raises:
        ContractNotFoundError: Unknown, deleted, or another workspace's.
    """
    if (slug is None) == (contract_id is None):
        raise ValueError("name a contract by exactly one of slug and contract_id")
    if slug is not None:
        rows = execute_query(_CONTRACT_SELECT + " AND c.slug = %s AND c.deleted_at IS NULL", (tenant_id, slug))
    else:
        deleted = "" if include_deleted else " AND c.deleted_at IS NULL"
        rows = execute_query(_CONTRACT_SELECT + " AND c.id = %s::uuid" + deleted, (tenant_id, contract_id))
    if not rows:
        raise ContractNotFoundError(f"No contract '{slug or contract_id}' in this workspace.")
    return _contract(dict(rows[0]))


def _stored_case(row: Mapping[str, Any]) -> StoredCase:
    """A stored case row as the :class:`StoredCase` it was saved from."""
    return StoredCase(
        kind=row.get("kind") or KIND_EXCHANGE,
        name=row["name"],
        exchange=_json(row["exchange"]) or {},
        expect=row["expect"],
        operation=_json(row.get("operation_hint")),
        tags=tuple(row.get("tags") or ()),
        enabled=bool(row["enabled"]),
        redactions=tuple(_json(row.get("redactions")) or ()),
        id=row["id"],
    )


def _case(row: Mapping[str, Any]) -> Dict[str, Any]:
    """A stored case row as the store answers it.

    An exchange case answers ``exchange`` (with its name, expect and operation put back); a trace
    case (SCT-4.3) answers ``trace``; a schema case (SCT-9.6) answers ``payload`` (the payload document
    with its name and expect put back). The other two are ``None``.
    """
    stored = _stored_case(row)
    return {
        "id": row["id"],
        "position": row["position"],
        "kind": stored.kind,
        "name": stored.name,
        "exchange": None if stored.is_trace or stored.is_schema else stored.as_exchange(),
        "trace": stored.exchange if stored.is_trace else None,
        "payload": stored.as_payload() if stored.is_schema else None,
        "expect": stored.expect,
        "operation": stored.operation,
        "tags": list(stored.tags),
        "enabled": stored.enabled,
        "redactions": list(stored.redactions),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def list_cases(execute_query: Any, tenant_id: str, contract_id: str) -> List[Dict[str, Any]]:
    """A contract's current cases, in order (at most 500 by construction).

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        contract_id: The contract (from :func:`read_contract`).

    Returns:
        The cases (see :func:`_case`); empty for another workspace's contract.
    """
    return [_case(dict(row)) for row in execute_query(_CASE_SELECT, (tenant_id, contract_id)) or []]


def case_snapshots(execute_query: Any, tenant_id: str, contract_id: str) -> Dict[str, Dict[str, Any]]:
    """A contract's current cases as a revision keeps them, by case id — SCT-6.3 (#7405).

    What an import's dry run compares a file's prepared cases with (:meth:`StoredCase.snapshot`),
    so a case reads as changed exactly when saving it would change the revision.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        contract_id: The contract (from :func:`read_contract`).

    Returns:
        ``{case id: snapshot}``; empty for another workspace's contract.
    """
    rows = [dict(row) for row in execute_query(_CASE_SELECT, (tenant_id, contract_id)) or []]
    return {str(row["id"]): _stored_case(row).snapshot() for row in rows}


def list_revisions(
    execute_query: Any, tenant_id: str, contract_id: str, *, limit: int = 100, before: Optional[int] = None
) -> List[Dict[str, Any]]:
    """A contract's revisions, newest first, without their cases.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        contract_id: The contract.
        limit: At most this many (1–500).
        before: Only revisions numbered below this one (the next page after a revision number).

    Returns:
        ``{number, content_hash, case_count, author_label, message, created_at}`` per revision.
    """
    cursor_sql = " AND number < %s" if before is not None else ""
    cursor_params: Tuple[Any, ...] = (int(before),) if before is not None else ()
    rows = execute_query(
        f"""
        SELECT number, content_hash, case_count, author_label, message, created_at
        FROM apiome.contract_revision
        WHERE tenant_id = %s::uuid AND contract_id = %s::uuid{cursor_sql}
        ORDER BY number DESC LIMIT %s
        """,
        (tenant_id, contract_id, *cursor_params, max(1, min(int(limit), 500))),
    )
    return [dict(row) for row in rows or []]


def _like(text: str) -> str:
    """``text`` as an ``ILIKE`` substring pattern, its wildcards escaped."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def list_contracts(
    execute_query: Any,
    tenant_id: str,
    *,
    search: Optional[str] = None,
    project_id: Optional[str] = None,
    owner_team_id: Optional[str] = None,
    label: Optional[str] = None,
    verdict: Optional[str] = None,
    deleted: bool = False,
    limit: int = 50,
    after: Optional[Tuple[str, str]] = None,
) -> List[Dict[str, Any]]:
    """One page of the workspace's contracts, ordered by handle (then id).

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        search: A case-insensitive substring of the handle, name or description.
        project_id: Only contracts bound to this project.
        owner_team_id: Only contracts owned by this team.
        label: Only contracts carrying this label (exact match).
        verdict: Only contracts whose newest finished run has this verdict; ``never-run`` for those
            with none.
        deleted: List soft-deleted contracts instead of live ones (to find one to restore).
        limit: At most this many (1–500); ask for one more than a page to know if another follows.
        after: The ``(slug, id)`` of the last contract of the previous page.

    Returns:
        The contracts (see :func:`_contract`).
    """
    clauses = [" AND c.deleted_at IS NOT NULL" if deleted else " AND c.deleted_at IS NULL"]
    params: List[Any] = [tenant_id]
    if search:
        clauses.append(" AND (c.slug ILIKE %s OR c.name ILIKE %s OR COALESCE(c.description, '') ILIKE %s)")
        params.extend([_like(search)] * 3)
    if project_id:
        clauses.append(" AND c.project_id = %s::uuid")
        params.append(project_id)
    if owner_team_id:
        clauses.append(" AND c.owner_team_id = %s::uuid")
        params.append(owner_team_id)
    if label:
        clauses.append(" AND %s = ANY(c.labels)")
        params.append(label)
    if verdict == "never-run":
        clauses.append(" AND lr.number IS NULL")
    elif verdict:
        clauses.append(" AND lr.verdict = %s")
        params.append(verdict)
    if after is not None:
        clauses.append(" AND (c.slug, c.id) > (%s, %s::uuid)")
        params.extend(after)
    params.append(max(1, min(int(limit), 500)))
    rows = execute_query(_CONTRACT_SELECT + "".join(clauses) + " ORDER BY c.slug, c.id LIMIT %s", tuple(params))
    return [_contract(dict(row)) for row in rows or []]


def find_deleted_contract(execute_query: Any, tenant_id: str, slug: str) -> Optional[str]:
    """The id of the most recently deleted contract that had a handle.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        slug: The handle it had.

    Returns:
        The contract id, or ``None`` when no deleted contract of this workspace had the handle.
    """
    rows = execute_query(
        "SELECT id::text AS id FROM apiome.contract WHERE tenant_id = %s::uuid AND slug = %s "
        "AND deleted_at IS NOT NULL ORDER BY deleted_at DESC LIMIT 1",
        (tenant_id, slug),
    )
    return str(dict(rows[0])["id"]) if rows else None


def read_revision(execute_query: Any, tenant_id: str, contract_id: str, number: int) -> Dict[str, Any]:
    """One revision with its cases exactly as they were saved.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        contract_id: The contract.
        number: The revision number (1-based).

    Returns:
        ``{id, number, content_hash, case_count, author_label, message, created_at, cases}``.

    Raises:
        ContractNotFoundError: No such revision of this workspace's contract.
    """
    rows = execute_query(
        """
        SELECT id::text AS id, number, content_hash, case_count, author_label, message, created_at, cases
        FROM apiome.contract_revision
        WHERE tenant_id = %s::uuid AND contract_id = %s::uuid AND number = %s
        """,
        (tenant_id, contract_id, int(number)),
    )
    if not rows:
        raise ContractNotFoundError(f"No revision {number} of this contract.")
    revision = dict(rows[0])
    revision["cases"] = _json(revision["cases"]) or []
    return revision


# ------------------------------------------------------------------------------------- writing


def _user_id(actor: ConsumerActor) -> Optional[str]:
    return actor.user_id if actor.kind == "user" else None


def _check_bindings(
    cursor: Any,
    tenant_id: str,
    *,
    project_id: Optional[str] = None,
    owner_team_id: Optional[str] = None,
    consumer_id: Optional[str] = None,
) -> None:
    """Refuse a binding to a project, team or consumer that is not live in this workspace.

    The composite keys of V468 would refuse another workspace's row too; checking first gives a
    message that names the field. A contract already bound to a project that was deleted later keeps
    it (rule 3 of V468) — only a *new* binding must be live, so callers pass only what changes.

    Args:
        cursor: The open transaction's cursor.
        tenant_id: The caller's tenant.
        project_id: A project to bind, or ``None`` to skip.
        owner_team_id: An owner team to bind, or ``None`` to skip.
        consumer_id: A consumer to bind, or ``None`` to skip.

    Raises:
        ContractInvalidError: Naming the binding.
    """
    checks = (
        ("project", "projects", project_id),
        ("owner_team", "teams", owner_team_id),
        ("consumer", "consumer", consumer_id),
    )
    for location, table, value in checks:
        if value is None:
            continue
        try:
            cursor.execute("SAVEPOINT contract_binding")
            cursor.execute(
                f"SELECT 1 FROM apiome.{table} WHERE id = %s::uuid AND tenant_id = %s::uuid AND deleted_at IS NULL",
                (value, tenant_id),
            )
            found = cursor.fetchone() is not None
            cursor.execute("RELEASE SAVEPOINT contract_binding")
        except psycopg2.errors.InvalidTextRepresentation:  # not a uuid
            cursor.execute("ROLLBACK TO SAVEPOINT contract_binding")
            found = False
        if not found:
            raise ContractInvalidError(f"no such {location.replace('_', ' ')} in this workspace", location=location)


def _insert_cases(cursor: Any, tenant_id: str, contract_id: str, cases: Sequence[StoredCase]) -> None:
    """Write the case rows at positions 0…n-1 (an existing case keeps its id)."""
    for position, case in enumerate(cases):
        cursor.execute(
            """
            INSERT INTO apiome.contract_case
              (id, tenant_id, contract_id, position, kind, name, exchange, expect, operation_hint, tags, enabled,
               redactions)
            VALUES (COALESCE(%s::uuid, gen_random_uuid()), %s::uuid, %s::uuid, %s, %s, %s, %s::jsonb, %s, %s::jsonb,
                    %s::text[], %s, %s::jsonb)
            """,
            (
                case.id,
                tenant_id,
                contract_id,
                position,
                case.kind,
                case.name,
                json.dumps(case.exchange),
                case.expect,
                json.dumps(case.operation) if case.operation is not None else None,
                list(case.tags),
                case.enabled,
                json.dumps(list(case.redactions)),
            ),
        )


def _insert_revision(
    cursor: Any,
    tenant_id: str,
    contract_id: str,
    number: int,
    cases: Sequence[StoredCase],
    content_hash: str,
    actor: ConsumerActor,
    message: Optional[str],
) -> None:
    """Append the write-once revision ``number`` holding ``cases``."""
    cursor.execute(
        """
        INSERT INTO apiome.contract_revision
          (tenant_id, contract_id, number, cases, case_count, content_hash, author_id, author_label, message)
        VALUES (%s::uuid, %s::uuid, %s, %s::jsonb, %s, %s, %s::uuid, %s, %s)
        """,
        (
            tenant_id,
            contract_id,
            number,
            json.dumps([case.snapshot() for case in cases]),
            len(cases),
            content_hash,
            _user_id(actor),
            actor.label or "unknown",
            _message(message),
        ),
    )


def _message(message: Optional[str]) -> Optional[str]:
    """A revision message: trimmed, at most 1,000 characters, ``None`` when blank."""
    if message is None:
        return None
    text = str(message).strip()
    if len(text) > 1000:
        raise ContractInvalidError("a revision message is at most 1,000 characters", location="message")
    return text or None


def _cursor_query(cursor: Any) -> Any:
    """An ``execute_query`` twin running on the transaction's cursor, so a read sees its writes."""

    def run(query: str, params: Tuple[Any, ...]) -> List[Dict[str, Any]]:
        cursor.execute(query, params)
        return [dict(row) for row in cursor.fetchall()]

    return run


def create_contract(
    db: Any,
    tenant_id: str,
    slug: str,
    fields: ContractFields,
    cases: Sequence[Any] = (),
    *,
    actor: ConsumerActor,
    redact: Redactor,
    message: Optional[str] = None,
) -> Dict[str, Any]:
    """Save a new contract with its first revision (revision 1, possibly with no cases).

    Args:
        db: The database (``_guarded_tx``).
        tenant_id: The caller's tenant.
        slug: The handle (see :func:`app.contract_model.check_slug`).
        fields: The settings; the project, team and consumer must be live in this workspace.
        cases: The first cases (see :func:`app.contract_model.prepare_case`).
        actor: Who saves it.
        redact: The SCT-3.7 redactor every exchange goes through before it is written.
        message: The first revision's message.

    Returns:
        The contract as :func:`read_contract` reads it.

    Raises:
        ContractInvalidError: A field, a binding or a case that cannot be stored.
        ContractTooLargeError: Over 500 cases or a body over 2 MiB.
        ContractConflictError: A contract of this workspace already has the handle, or a deleted one
            still holds it (#7784).
    """
    check_slug(slug)
    clean = validate_fields(fields)
    stored = prepare_cases(list(cases), redact=redact)
    if any(case.id for case in stored):
        raise ContractInvalidError("a new contract's cases have no ids yet", location="cases")

    def work(cursor: Any) -> Dict[str, Any]:
        _check_bindings(
            cursor,
            tenant_id,
            project_id=clean.project_id,
            owner_team_id=clean.owner_team_id,
            consumer_id=clean.consumer_id,
        )
        try:
            cursor.execute("SAVEPOINT contract_create")
            cursor.execute(
                """
                INSERT INTO apiome.contract
                  (tenant_id, slug, name, description, project_id, version_policy, profile, mode, ignore_rules,
                   owner_team_id, consumer_id, labels, created_by, updated_by, created_by_label, updated_by_label)
                VALUES (%s::uuid, %s, %s, %s, %s::uuid, %s, %s, %s, %s::jsonb, %s::uuid, %s::uuid, %s::text[],
                        %s::uuid, %s::uuid, %s, %s)
                RETURNING id::text AS id
                """,
                (
                    tenant_id,
                    slug,
                    clean.name,
                    clean.description,
                    clean.project_id,
                    clean.version_policy,
                    clean.profile,
                    clean.mode,
                    json.dumps(list(clean.ignore)),
                    clean.owner_team_id,
                    clean.consumer_id,
                    list(clean.labels),
                    _user_id(actor),
                    _user_id(actor),
                    actor.label or "unknown",
                    actor.label or "unknown",
                ),
            )
            contract_id = dict(cursor.fetchone())["id"]
            cursor.execute("RELEASE SAVEPOINT contract_create")
        except psycopg2.errors.UniqueViolation as exc:
            cursor.execute("ROLLBACK TO SAVEPOINT contract_create")
            live = f"A contract with the handle '{slug}' already exists."
            raise ContractConflictError(
                taken_message(_cursor_query(cursor), CONTRACT_SLUG, tenant_id, slug, live)
            ) from exc
        _insert_cases(cursor, tenant_id, contract_id, stored)
        _insert_revision(cursor, tenant_id, contract_id, 1, stored, cases_hash(stored), actor, message)
        return read_contract(_cursor_query(cursor), tenant_id, contract_id=contract_id)

    return db._guarded_tx(work)


#: The columns of a locked contract that a change reads: its id and the settings
#: :func:`_row_fields` turns into :class:`ContractFields` (DBP-1.13: no ``SELECT *``).
_LOCKED_COLUMNS = (
    "id, name, description, project_id, version_policy, profile, mode, ignore_rules, "
    "owner_team_id, consumer_id, labels"
)


def _lock_live(cursor: Any, tenant_id: str, slug: str) -> Dict[str, Any]:
    """Lock a live contract's row for a change, and return the columns a change reads.

    Raises:
        ContractNotFoundError: Unknown, deleted or another workspace's.
    """
    cursor.execute(
        f"SELECT {_LOCKED_COLUMNS} FROM apiome.contract"
        " WHERE tenant_id = %s::uuid AND slug = %s AND deleted_at IS NULL FOR UPDATE",
        (tenant_id, slug),
    )
    row = cursor.fetchone()
    if row is None:
        raise ContractNotFoundError(f"No contract '{slug}' in this workspace.")
    return dict(row)


def _row_fields(row: Mapping[str, Any]) -> ContractFields:
    """A locked ``apiome.contract`` row's settings."""
    return ContractFields(
        name=row["name"],
        project_id=str(row["project_id"]),
        version_policy=row["version_policy"],
        profile=row["profile"],
        mode=row["mode"],
        ignore=tuple(_json(row["ignore_rules"]) or ()),
        description=row["description"],
        owner_team_id=str(row["owner_team_id"]) if row["owner_team_id"] else None,
        consumer_id=str(row["consumer_id"]) if row["consumer_id"] else None,
        labels=tuple(row["labels"] or ()),
    )


def _apply_settings(
    db: Any,
    cursor: Any,
    tenant_id: str,
    row: Mapping[str, Any],
    changes: Mapping[str, Any],
    actor: ConsumerActor,
    *,
    only_if_changed: bool = False,
) -> bool:
    """Write a locked contract's changed settings (inside the caller's transaction).

    Args:
        db: The database.
        cursor: The transaction's cursor.
        tenant_id: The caller's tenant.
        row: The contract row, locked by :func:`_lock_live`.
        changes: Store fields to change (see :func:`update_contract`).
        actor: Who changes them.
        only_if_changed: Write nothing when the settings equal the stored ones (a file import);
            otherwise the row is always written (``PATCH`` keeps bumping ``updated_at``).

    Returns:
        Whether anything was written.

    Raises:
        ContractInvalidError: A value or a new binding that cannot be stored.
    """
    current = _row_fields(row)
    clean = validate_fields(replace(current, **dict(changes)))
    if only_if_changed:
        try:
            same = clean == validate_fields(current)
        except ContractInvalidError:
            same = False
        if same:
            return False
    # Only a binding that changes must be live: one kept from before may point at a deleted row.
    _check_bindings(
        cursor,
        tenant_id,
        project_id=clean.project_id if clean.project_id != current.project_id else None,
        owner_team_id=clean.owner_team_id if clean.owner_team_id != current.owner_team_id else None,
        consumer_id=clean.consumer_id if clean.consumer_id != current.consumer_id else None,
    )
    cursor.execute(
        """
        UPDATE apiome.contract SET
          name = %s, description = %s, project_id = %s::uuid, version_policy = %s, profile = %s, mode = %s,
          ignore_rules = %s::jsonb, owner_team_id = %s::uuid, consumer_id = %s::uuid, labels = %s::text[],
          updated_by = %s::uuid, updated_by_label = %s, updated_at = CURRENT_TIMESTAMP
        WHERE id = %s::uuid AND tenant_id = %s::uuid
        """,
        (
            clean.name,
            clean.description,
            clean.project_id,
            clean.version_policy,
            clean.profile,
            clean.mode,
            json.dumps(list(clean.ignore)),
            clean.owner_team_id,
            clean.consumer_id,
            list(clean.labels),
            _user_id(actor),
            actor.label or "unknown",
            str(row["id"]),
            tenant_id,
        ),
    )
    if (clean.consumer_id, clean.project_id) != (current.consumer_id, current.project_id):
        # SCT-7.4: the surface it declared belongs to the consumer it no longer names.
        db.sync_saved_contract_surface(cursor, tenant_id, str(row["id"]))
    return True


def update_contract(
    db: Any,
    tenant_id: str,
    slug: str,
    changes: Mapping[str, Any],
    *,
    actor: ConsumerActor,
) -> Dict[str, Any]:
    """Change a contract's settings; its cases and revisions are untouched.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        slug: The live contract's handle.
        changes: Any of ``name``, ``description``, ``project_id``, ``version_policy``, ``profile``,
            ``mode``, ``ignore``, ``owner_team_id``, ``consumer_id``, ``labels``. The handle is never
            renamed.
        actor: Who changes it.

    Returns:
        The contract as :func:`read_contract` reads it.

    Raises:
        ContractNotFoundError: No such live contract.
        ContractInvalidError: An unknown field, a value or a new binding that cannot be stored.
    """
    _check_updatable(changes)

    def work(cursor: Any) -> Dict[str, Any]:
        row = _lock_live(cursor, tenant_id, slug)
        _apply_settings(db, cursor, tenant_id, row, changes, actor)
        return read_contract(_cursor_query(cursor), tenant_id, contract_id=str(row["id"]))

    return db._guarded_tx(work)


def _check_updatable(changes: Mapping[str, Any]) -> None:
    """Refuse a settings change naming a field that cannot be changed."""
    unknown = sorted(set(changes) - _UPDATABLE)
    if unknown:
        raise ContractInvalidError(f"`{unknown[0]}` cannot be changed", location=unknown[0])


def _replace_cases(
    cursor: Any,
    tenant_id: str,
    contract_id: str,
    stored: Sequence[StoredCase],
    *,
    actor: ConsumerActor,
    note: Optional[str],
    expected_hash: Optional[str],
) -> bool:
    """Replace a locked contract's cases and append a revision (inside the caller's transaction).

    Args:
        cursor: The transaction's cursor.
        tenant_id: The caller's tenant.
        contract_id: The contract, locked by :func:`_lock_live`.
        stored: The prepared (validated, redacted) cases, in order.
        actor: Who saves them.
        note: The revision's message (already checked by :func:`_message`).
        expected_hash: The content hash the caller edited, or ``None``.

    Returns:
        Whether a revision was added (``False`` when the cases equal the latest revision's).

    Raises:
        ContractConflictError: ``expected_hash`` is not the latest revision's.
        ContractInvalidError: An id that is not one of the contract's cases.
    """
    content_hash = cases_hash(stored)
    cursor.execute(
        "SELECT number, content_hash FROM apiome.contract_revision "
        "WHERE tenant_id = %s::uuid AND contract_id = %s::uuid ORDER BY number DESC LIMIT 1",
        (tenant_id, contract_id),
    )
    head = dict(cursor.fetchone() or {"number": 0, "content_hash": None})
    head_hash = (head["content_hash"] or "").strip() or None
    if expected_hash is not None and expected_hash != head_hash:
        raise ContractConflictError("The contract's cases changed since they were read.", current_hash=head_hash)
    if content_hash == head_hash:
        return False
    cursor.execute(
        "SELECT id::text AS id FROM apiome.contract_case WHERE tenant_id = %s::uuid AND contract_id = %s::uuid",
        (tenant_id, contract_id),
    )
    known = {dict(row)["id"] for row in cursor.fetchall()}
    for index, case in enumerate(stored):
        if case.id and case.id not in known:
            raise ContractInvalidError("not a case of this contract", location=f"cases[{index}].id")
    cursor.execute(
        "DELETE FROM apiome.contract_case WHERE tenant_id = %s::uuid AND contract_id = %s::uuid",
        (tenant_id, contract_id),
    )
    _insert_cases(cursor, tenant_id, contract_id, stored)
    _insert_revision(cursor, tenant_id, contract_id, int(head["number"]) + 1, stored, content_hash, actor, note)
    cursor.execute(
        "UPDATE apiome.contract SET updated_by = %s::uuid, updated_by_label = %s, updated_at = CURRENT_TIMESTAMP "
        "WHERE id = %s::uuid AND tenant_id = %s::uuid",
        (_user_id(actor), actor.label or "unknown", contract_id, tenant_id),
    )
    return True


def save_cases(
    db: Any,
    tenant_id: str,
    slug: str,
    cases: Sequence[Any],
    *,
    actor: ConsumerActor,
    redact: Redactor,
    message: Optional[str] = None,
    expected_hash: Optional[str] = None,
) -> Tuple[Dict[str, Any], bool]:
    """Replace a contract's cases and append a revision holding them.

    Adding, editing, reordering, enabling, disabling and removing cases are all this call with the
    new list: a case that keeps its ``id`` keeps its row id; a case without one is new. Every earlier
    revision stays as it was. When the new cases are exactly the latest revision's (same content
    hash), nothing is written and no revision is added.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        slug: The live contract's handle.
        cases: The whole new case list, in order (see :func:`app.contract_model.prepare_case`).
        actor: Who saves them.
        redact: The SCT-3.7 redactor every exchange goes through before it is written.
        message: The revision's message.
        expected_hash: When given, the content hash of the revision the caller edited; a different
            latest revision is a conflict (optimistic concurrency for SCT-3.2's ``If-Match``).

    Returns:
        ``(contract, created)``: the contract as :func:`read_contract` reads it, and whether a new
        revision was added.

    Raises:
        ContractNotFoundError: No such live contract.
        ContractInvalidError: A case that cannot be stored, or an id that is not one of its cases.
        ContractTooLargeError: Over 500 cases or a body over 2 MiB.
        ContractConflictError: ``expected_hash`` is not the latest revision's.
    """
    stored = prepare_cases(list(cases), redact=redact)
    note = _message(message)

    def work(cursor: Any) -> Tuple[Dict[str, Any], bool]:
        contract_id = str(_lock_live(cursor, tenant_id, slug)["id"])
        created = _replace_cases(
            cursor, tenant_id, contract_id, stored, actor=actor, note=note, expected_hash=expected_hash
        )
        return read_contract(_cursor_query(cursor), tenant_id, contract_id=contract_id), created

    return db._guarded_tx(work)


def import_contract(
    db: Any,
    tenant_id: str,
    slug: str,
    changes: Mapping[str, Any],
    cases: Sequence[Any],
    *,
    actor: ConsumerActor,
    redact: Redactor,
    message: Optional[str] = None,
    expected_hash: Optional[str] = None,
) -> Tuple[Dict[str, Any], bool, bool]:
    """Make a contract what a contract file says: its settings and its cases, in one transaction.

    SCT-3.5 (#7389). Settings equal to the stored ones write nothing; cases equal to the latest
    revision's add no revision. Either both parts are saved or neither is.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        slug: The live contract's handle.
        changes: Every setting the file states (see :func:`update_contract`).
        cases: The whole case list, in order (see :func:`save_cases`).
        actor: Who imports it.
        redact: The SCT-3.7 redactor.
        message: The revision's message.
        expected_hash: When given, the content hash of the revision the caller edited.

    Returns:
        ``(contract, settings_changed, revision_created)``.

    Raises:
        ContractNotFoundError: No such live contract.
        ContractInvalidError: A setting or a case that cannot be stored.
        ContractTooLargeError: Over 500 cases or a body over 2 MiB.
        ContractConflictError: ``expected_hash`` is not the latest revision's.
    """
    _check_updatable(changes)
    stored = prepare_cases(list(cases), redact=redact)
    note = _message(message)

    def work(cursor: Any) -> Tuple[Dict[str, Any], bool, bool]:
        row = _lock_live(cursor, tenant_id, slug)
        contract_id = str(row["id"])
        created = _replace_cases(
            cursor, tenant_id, contract_id, stored, actor=actor, note=note, expected_hash=expected_hash
        )
        changed = _apply_settings(db, cursor, tenant_id, row, changes, actor, only_if_changed=True)
        return read_contract(_cursor_query(cursor), tenant_id, contract_id=contract_id), changed, created

    return db._guarded_tx(work)


def delete_contract(
    db: Any, tenant_id: str, slug: str, *, actor: ConsumerActor, reason: Optional[str] = None
) -> Dict[str, Any]:
    """Soft-delete a live contract: hidden from reads by handle, kept with its cases and revisions.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        slug: The live contract's handle.
        actor: Who deletes it.
        reason: Why (at most 500 characters).

    Returns:
        The deleted contract (its ``id`` is what :func:`restore_contract` takes).

    Raises:
        ContractNotFoundError: No such live contract.
        ContractInvalidError: A reason over 500 characters.
    """
    why = (reason or "").strip() or None
    if why is not None and len(why) > 500:
        raise ContractInvalidError("a delete reason is at most 500 characters", location="reason")

    def work(cursor: Any) -> Dict[str, Any]:
        contract_id = str(_lock_live(cursor, tenant_id, slug)["id"])
        cursor.execute(
            """
            UPDATE apiome.contract SET deleted_at = CURRENT_TIMESTAMP, deleted_by = %s::uuid,
                   deleted_by_label = %s, delete_reason = %s
            WHERE id = %s::uuid AND tenant_id = %s::uuid
            """,
            (_user_id(actor), actor.label or "unknown", why, contract_id, tenant_id),
        )
        db.sync_saved_contract_surface(cursor, tenant_id, contract_id)
        return read_contract(_cursor_query(cursor), tenant_id, contract_id=contract_id, include_deleted=True)

    return db._guarded_tx(work)


def restore_contract(db: Any, tenant_id: str, contract_id: str, *, actor: ConsumerActor) -> Dict[str, Any]:
    """Bring a soft-deleted contract back, with its cases and every revision.

    Args:
        db: The database.
        tenant_id: The caller's tenant.
        contract_id: The deleted contract's id.
        actor: Who restores it.

    Returns:
        The restored contract.

    Raises:
        ContractNotFoundError: No such deleted contract in this workspace.
        ContractConflictError: A live contract has taken its handle since.
    """

    def work(cursor: Any) -> Dict[str, Any]:
        try:
            cursor.execute("SAVEPOINT contract_restore")
            cursor.execute(
                """
                UPDATE apiome.contract SET deleted_at = NULL, deleted_by = NULL, deleted_by_label = NULL,
                       delete_reason = NULL, updated_by = %s::uuid, updated_by_label = %s,
                       updated_at = CURRENT_TIMESTAMP
                WHERE id = %s::uuid AND tenant_id = %s::uuid AND deleted_at IS NOT NULL
                RETURNING slug
                """,
                (_user_id(actor), actor.label or "unknown", contract_id, tenant_id),
            )
            row = cursor.fetchone()
            cursor.execute("RELEASE SAVEPOINT contract_restore")
        except psycopg2.errors.UniqueViolation as exc:
            cursor.execute("ROLLBACK TO SAVEPOINT contract_restore")
            raise ContractConflictError(
                "A live contract has taken this contract's handle; delete that one first."
            ) from exc
        except psycopg2.errors.InvalidTextRepresentation as exc:  # not a uuid
            cursor.execute("ROLLBACK TO SAVEPOINT contract_restore")
            raise ContractNotFoundError(f"No deleted contract '{contract_id}' in this workspace.") from exc
        if row is None:
            raise ContractNotFoundError(f"No deleted contract '{contract_id}' in this workspace.")
        db.sync_saved_contract_surface(cursor, tenant_id, contract_id)
        return read_contract(_cursor_query(cursor), tenant_id, contract_id=contract_id)

    return db._guarded_tx(work)
