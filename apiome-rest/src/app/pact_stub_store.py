"""Pact stubs in the database — PFX-9.7 (#7325).

A stub (``apiome.pact_stub``, V464) names a provider, the pacts it serves (:mod:`app.pact_stub`
sources) and what answers a request no interaction matches. This module reads and writes stubs and
builds the **report** the routes answer with: which pacts the sources choose now, every interaction
served and everything not served with the reason. The mock compiles the same way from the same SQL
(``apiome_mock.pact_stub_runtime``), so the report says exactly what the stub answers.

Every query is scoped by the caller's tenant; a stub of another workspace is never found.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .config import settings
from .consumer_contract_store import ConsumerActor
from .pact_candidate_sql import CANDIDATE_SELECT, PACT_CONTENT_SELECT, candidates_from_rows
from .pact_cleanup_store import audit_tx
from .pact_recording_store import MockVersion
from .pact_stub import (
    FALLBACK_SPEC,
    SelectedPact,
    StubPact,
    StubSource,
    compile_stub,
    parse_source,
    select_stub_pacts,
    source_label,
    source_token,
    stub_path,
)
from .pacticipant import PacticipantRecord

__all__ = [
    "StubNotFoundError",
    "delete_stub",
    "fallback_needs_mock",
    "load_stub_pacts",
    "list_stubs",
    "read_stub",
    "save_stub",
    "stub_report",
]

_STUB_SELECT = """
    SELECT s.id::text AS id, s.name, s.sources, s.fallback, s.created_at, s.updated_at, s.updated_by_label,
           p.id::text AS provider_id, p.slug AS provider_slug, p.name AS provider_name, t.slug AS tenant_slug,
           fp.slug AS fallback_project, fv.version_id AS fallback_version
    FROM apiome.pact_stub s
    INNER JOIN apiome.pacticipant p ON p.id = s.provider_id AND p.tenant_id = s.tenant_id
    INNER JOIN apiome.tenants t ON t.id = s.tenant_id
    LEFT JOIN apiome.versions fv ON fv.id = s.fallback_version_id AND fv.deleted_at IS NULL
    LEFT JOIN apiome.projects fp ON fp.id = fv.project_id AND fp.deleted_at IS NULL AND fp.tenant_id = s.tenant_id
    WHERE s.tenant_id = %s::uuid
"""


class StubNotFoundError(LookupError):
    """``pact-stub-not-found``: no such stub in the caller's workspace."""

    code = "pact-stub-not-found"


def _user_id(actor: ConsumerActor) -> Optional[str]:
    return actor.user_id if actor.kind == "user" else None


def _stub(row: Dict[str, Any]) -> Dict[str, Any]:
    """A stored row as the routes answer it."""
    raw = row["sources"]
    sources = [parse_source(item) for item in (json.loads(raw) if isinstance(raw, str) else raw)]
    path = stub_path(row["tenant_slug"], row["provider_slug"], row["name"])
    mock = (
        {"project": row["fallback_project"], "version": row["fallback_version"]}
        if row.get("fallback_project") and row.get("fallback_version")
        else None
    )
    return {
        "id": row["id"],
        "provider": row["provider_name"],
        "provider_slug": row["provider_slug"],
        "name": row["name"],
        "sources": [source.as_json() for source in sources],
        "source_tokens": [source_token(source) for source in sources],
        "source_labels": [source_label(source) for source in sources],
        "fallback": row["fallback"],
        "fallback_mock": mock,
        "path": path,
        "url": f"{settings.mock_public_base_url.rstrip('/')}{path}",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "updated_by_label": row.get("updated_by_label"),
    }


def list_stubs(execute_query: Any, tenant_id: str, provider_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """The workspace's stubs, newest change first, optionally of one provider."""
    query = (
        _STUB_SELECT
        + (" AND s.provider_id = %s::uuid" if provider_id else "")
        + " ORDER BY s.updated_at DESC LIMIT 200"
    )
    params: Tuple[Any, ...] = (tenant_id, provider_id) if provider_id else (tenant_id,)
    return [_stub(dict(row)) for row in execute_query(query, params) or []]


def read_stub(execute_query: Any, tenant_id: str, provider_id: str, name: str) -> Dict[str, Any]:
    """One stub of a provider by name.

    Raises:
        StubNotFoundError: Unknown, or another workspace's.
    """
    rows = execute_query(_STUB_SELECT + " AND s.provider_id = %s::uuid AND s.name = %s", (tenant_id, provider_id, name))
    if not rows:
        raise StubNotFoundError(f"No stub '{name}' serves this provider's pacts.")
    return _stub(dict(rows[0]))


def save_stub(
    db: Any,
    tenant_id: str,
    provider: PacticipantRecord,
    name: str,
    sources: Sequence[StubSource],
    fallback: str,
    mock: Optional[MockVersion],
    *,
    actor: ConsumerActor,
) -> Tuple[Dict[str, Any], bool]:
    """Create or replace a stub, audited as ``pacts.stub.save`` in the same transaction.

    The V464 trigger tells the mock, which compiles the stub again on its next request.

    Returns:
        ``(stub, created)``: the stub as :func:`read_stub` reads it, and whether it is new.
    """
    stored = json.dumps([source.as_json() for source in sources])

    def work(cursor: Any) -> Dict[str, bool]:
        cursor.execute(
            """
            INSERT INTO apiome.pact_stub
              (tenant_id, provider_id, name, sources, fallback, fallback_version_id, updated_by, updated_by_label)
            VALUES (%s::uuid, %s::uuid, %s, %s::jsonb, %s, %s::uuid, %s::uuid, %s)
            ON CONFLICT (provider_id, tenant_id, name) DO UPDATE SET
              sources = EXCLUDED.sources,
              fallback = EXCLUDED.fallback,
              fallback_version_id = EXCLUDED.fallback_version_id,
              updated_by = EXCLUDED.updated_by,
              updated_by_label = EXCLUDED.updated_by_label,
              updated_at = CURRENT_TIMESTAMP
            RETURNING (xmax = 0) AS created
            """,
            (
                tenant_id,
                provider.id,
                name,
                stored,
                fallback,
                mock.version_id if mock else None,
                _user_id(actor),
                actor.label or "unknown",
            ),
        )
        created = bool(dict(cursor.fetchone())["created"])
        audit_tx(
            db,
            cursor,
            tenant_id,
            "pacts.stub.save",
            actor,
            f"pact-stubs/{provider.slug}/{name}",
            {
                "created": created,
                "sources": [source_token(source) for source in sources],
                "fallback": fallback,
                "fallback_mock": f"{mock.project}/{mock.version}" if mock else None,
            },
        )
        return {"created": created}  # a None return would roll the transaction back

    outcome = db._guarded_tx(work)
    return read_stub(db.execute_query, tenant_id, provider.id, name), bool(outcome["created"])


def delete_stub(db: Any, tenant_id: str, provider: PacticipantRecord, name: str, *, actor: ConsumerActor) -> None:
    """Delete a stub, audited as ``pacts.stub.delete``; its URL stops answering.

    Raises:
        StubNotFoundError: Unknown, or another workspace's.
    """

    def work(cursor: Any) -> bool:
        cursor.execute(
            "DELETE FROM apiome.pact_stub "
            "WHERE tenant_id = %s::uuid AND provider_id = %s::uuid AND name = %s RETURNING id",
            (tenant_id, provider.id, name),
        )
        if cursor.fetchone() is None:
            raise StubNotFoundError(f"No stub '{name}' serves this provider's pacts.")
        audit_tx(db, cursor, tenant_id, "pacts.stub.delete", actor, f"pact-stubs/{provider.slug}/{name}", {})
        return True

    db._guarded_tx(work)


def load_stub_pacts(execute_query: Any, provider_id: str, selected: Sequence[SelectedPact]) -> List[StubPact]:
    """The content of the chosen pacts, in the chosen order."""
    if not selected:
        return []
    shas = sorted({pact.candidate.sha for pact in selected})
    rows = execute_query(PACT_CONTENT_SELECT, (provider_id, shas)) or []
    content = {(str(row["consumer_id"]), str(row["sha"]).strip()): row["content"] for row in rows}
    pacts: List[StubPact] = []
    for pact in selected:
        document = content.get((pact.candidate.consumer_id, pact.candidate.sha))
        if isinstance(document, str):
            document = json.loads(document)
        if isinstance(document, dict):
            pacts.append(
                StubPact(pact.candidate.consumer_name, pact.candidate.version_number, pact.candidate.sha, document)
            )
    return pacts


def stub_report(execute_query: Any, provider: PacticipantRecord, sources: Sequence[StubSource]) -> Dict[str, Any]:
    """What a stub with these sources serves right now, and what it does not.

    Returns:
        ``{pacts, interactions, skipped, notes, scenarios}``; ``pacts`` lists each chosen pact with
        the sources that chose it and how many of its interactions are served.
    """
    candidates = candidates_from_rows(execute_query(CANDIDATE_SELECT, (provider.id,)))
    selected, skipped = select_stub_pacts(sources, candidates)
    compiled = compile_stub(load_stub_pacts(execute_query, provider.id, selected))
    chosen_by = {(p.candidate.consumer_name, p.candidate.version_number): list(p.sources) for p in selected}
    return {
        "pacts": [
            {
                "consumer": consumer,
                "consumer_version": version,
                "sha": sha,
                "interactions": served,
                "sources": chosen_by.get((consumer, version), []),
            }
            for consumer, version, sha, served in compiled.pacts
        ],
        "interactions": [item.as_json() for item in compiled.interactions],
        "skipped": [item.as_json() for item in [*skipped, *compiled.skipped]],
        "notes": compiled.notes,
        "scenarios": compiled.scenarios,
    }


def fallback_needs_mock(fallback: str, mock: Optional[MockVersion]) -> bool:
    """Whether a stub answering from the spec was given no spec mock to answer from."""
    return fallback == FALLBACK_SPEC and mock is None
