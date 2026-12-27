"""Messages for a name a soft-deleted entry still holds — RDB-15 (#7784)."""

from __future__ import annotations

from typing import Any, Dict, List, Sequence, Tuple

import pytest

from app import conversion_job
from app.database import db
from app.reserved_names import (
    CONNECTOR_NAME,
    TEAM_SLUG,
    TENANT_SLUG,
    held_by_deleted,
    reserved_message,
    taken_message,
)

_TENANT = "11111111-1111-4111-8111-111111111111"


class _Query:
    """Records the lookup and answers it."""

    def __init__(self, held: bool) -> None:
        self.held = held
        self.calls: List[Tuple[str, Sequence[Any]]] = []

    def __call__(self, sql: str, params: Sequence[Any]) -> List[Dict[str, Any]]:
        self.calls.append((sql, params))
        return [{"held_by_deleted": True}] if self.held else []


def test_the_lookup_is_scoped_to_the_parent_and_reads_deleted_rows_only() -> None:
    query = _Query(held=True)
    assert held_by_deleted(query, TEAM_SLUG, _TENANT, "payments") is True
    [(sql, params)] = query.calls
    assert "FROM apiome.teams WHERE slug = %s AND tenant_id = %s::uuid AND deleted_at IS NOT NULL" in sql
    assert params == ("payments", _TENANT)


def test_a_workspace_slug_has_no_parent() -> None:
    query = _Query(held=False)
    assert held_by_deleted(query, TENANT_SLUG, None, "acme") is False
    [(sql, params)] = query.calls
    assert "tenant_id" not in sql and params == ("acme",)


def test_a_name_unique_whatever_its_case_is_looked_up_that_way() -> None:
    query = _Query(held=False)
    held_by_deleted(query, CONNECTOR_NAME, _TENANT, "Kong")
    assert "lower(name) = lower(%s)" in query.calls[0][0]


@pytest.mark.parametrize("held", [True, False])
def test_the_message_names_the_holder(held: bool) -> None:
    message = taken_message(_Query(held), TEAM_SLUG, _TENANT, "payments", "taken by a live team")
    assert message == (reserved_message(TEAM_SLUG, "payments") if held else "taken by a live team")


def test_a_write_that_names_nothing_is_not_looked_up() -> None:
    query = _Query(held=True)
    assert taken_message(query, TEAM_SLUG, _TENANT, None, "live") == "live"
    assert query.calls == []


@pytest.mark.parametrize("live, deleted, taken", [(True, False, True), (False, True, True), (False, False, False)])
async def test_a_conversion_counts_deleted_projects_as_slug_holders(
    monkeypatch: pytest.MonkeyPatch, live: bool, deleted: bool, taken: bool
) -> None:
    monkeypatch.setattr(db, "get_project_by_slug", lambda slug, tenant_id: {"id": "p"} if live else None)
    monkeypatch.setattr(db, "execute_query", _Query(deleted))
    committer = conversion_job.SpecImportCommitter()
    assert await committer._slug_taken(_TENANT, "bk-openapi") is taken
