"""A soft-deleted entry keeps its name, against Postgres — RDB-15 (#7784).

For each kind of entry whose name a person picks: create it, delete it, and create it again with the same
name. The second create must be refused with the usual code and a message that says a deleted entry holds the
name — never an unhandled unique violation. Workspaces go through ``provision_first_tenant``, the call a
sign-up makes.

Runs on one connection whose commits and rollbacks are savepoints inside a transaction that is rolled back at
the end. Skips when no database with V513 is reachable.
"""

from __future__ import annotations

import uuid
from contextlib import ExitStack
from typing import Any, Dict, Iterator, Optional
from unittest.mock import patch

import psycopg2
import pytest
from psycopg2.extras import RealDictCursor

from app import (
    api_plan_store,
    api_product_store,
    catalog_agent_store,
    catalog_connector_store,
    contract_schedule,
    contract_store,
    reserved_names,
    team_store,
    verification_target_store,
    workspace_custom_action_store,
)
from app.api_plans import ApiPlanInput
from app.api_products import ApiProductInput
from app.catalog_agents import AgentInput, ModelInput
from app.config import settings
from app.consumer_contract_store import ConsumerActor
from app.contract_model import ContractFields
from app.database import ComponentLibraryConflictError, Database, TenantSlugConflictError
from app.reserved_names import ReservedName, held_by_deleted
from app.teams import TeamInput
from app.verification_target import VerificationTargetInput

pytestmark = pytest.mark.requires_db

_ACTOR = ConsumerActor(label="Ada")

#: Stores that read and write through a module-level ``db``.
_STORES = (api_plan_store, api_product_store, catalog_agent_store, team_store, verification_target_store)


class _SavepointConnection:
    """A psycopg2 connection whose ``commit`` and ``rollback`` stay inside one outer transaction."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn
        self.autocommit = False
        self._mark()

    def _mark(self) -> None:
        with self._conn.cursor() as cursor:
            cursor.execute("SAVEPOINT committed")

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    def commit(self) -> None:
        self._mark()

    def rollback(self) -> None:
        with self._conn.cursor() as cursor:
            cursor.execute("ROLLBACK TO SAVEPOINT committed")


@pytest.fixture
def env() -> Iterator[Dict[str, Any]]:
    """A :class:`Database` on a rolled-back connection, with a user, a workspace and a project."""
    try:
        conn = psycopg2.connect(settings.effective_database_url, cursor_factory=RealDictCursor, connect_timeout=3)
    except psycopg2.OperationalError:
        pytest.skip("no database reachable")
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT to_regclass('apiome.teams_tenant_slug_key') AS key")
            if cursor.fetchone()["key"] is None:
                pytest.skip("V513 not applied")
        database = Database()
        wrapped = _SavepointConnection(conn)
        database.connect = lambda: wrapped  # type: ignore[method-assign]
        suffix = uuid.uuid4().hex[:10]
        user = _one(
            database,
            "INSERT INTO apiome.users (email, name, password) VALUES (%s, 'Ada', '!') RETURNING id::text AS id",
            (f"rdb15-{suffix}@example.com",),
        )["id"]
        tenant = _one(
            database, "INSERT INTO apiome.tenants (name, slug) VALUES ('RDB-15', %s) RETURNING id::text AS id",
            (f"rdb15-{suffix}",),
        )["id"]
        project = str(database.create_project(tenant, user, "Orders", "orders")["id"])
        with ExitStack() as stack:
            for store in _STORES:
                stack.enter_context(patch.object(store, "db", database))
            yield {"db": database, "tenant": tenant, "user": user, "project": project, "suffix": suffix}
    finally:
        conn.rollback()
        conn.close()


def _one(database: Database, sql: str, params: tuple = ()) -> Dict[str, Any]:
    return dict(database.execute_query(sql, params)[0])


def _delete(env: Dict[str, Any], table: str, column: str, name: str) -> None:
    """Soft-delete the one entry with a name, as every delete does."""
    rows = env["db"].execute_query(
        f"UPDATE apiome.{table} SET deleted_at = CURRENT_TIMESTAMP WHERE {column} = %s AND deleted_at IS NULL "
        "RETURNING id",
        (name,),
    )
    assert len(rows) == 1


def _create_target(env: Dict[str, Any]) -> None:
    definition = VerificationTargetInput(
        slug="payments", name="Payments", environment="staging", base_url="https://staging.example.com"
    )
    with patch.object(verification_target_store, "validate_base_url", return_value="https://staging.example.com"):
        verification_target_store.create_target(
            env["tenant"], definition, actor=verification_target_store.TargetActor(label="Ada")
        )


def _create_plan(env: Dict[str, Any]) -> None:
    if not env["db"].execute_query("SELECT 1 FROM apiome.api_products WHERE slug = 'bundle'"):
        api_product_store.create_product(env["tenant"], ApiProductInput(name="Bundle"), actor=_ACTOR)
    api_plan_store.create_plan(env["tenant"], "bundle", ApiPlanInput(name="Payments"), actor=_ACTOR)


def _create_connector(env: Dict[str, Any]) -> None:
    catalog_connector_store.create_connector(
        env["db"], env["tenant"], kind="kong-konnect", name="payments", base_url="https://kong.example.com", scope={},
        refresh_interval_seconds=None, conflict_policy="overwrite", status="active", created_by=None,
    )


def _create_component(env: Dict[str, Any]) -> None:
    env["db"].create_operational_component(
        env["tenant"], name="payments", kind="parameter", description=None, owner_id=None, revision="1.0.0",
        payload={"name": "page", "in": "query"}, payload_digest="sha256:" + "0" * 64, schema_primitive_id=None,
        actor_id=env["user"],
    )


def _create_contract(env: Dict[str, Any]) -> Dict[str, Any]:
    return contract_store.create_contract(
        env["db"], env["tenant"], "payments", ContractFields(name="Payments", project_id=env["project"]),
        actor=_ACTOR, redact=lambda exchange: (exchange, []),
    )


def _create_action(env: Dict[str, Any]) -> None:
    workspace_custom_action_store.create_action(
        env["db"], tenant_id=env["tenant"], created_by=env["user"], name="payments", subject="class",
        name_contains=None, effects=[{"type": "hydrate-set"}],
    )


_ENTRIES: Dict[str, tuple] = {
    "team": ("teams", "slug", lambda env: team_store.create_team(
        env["tenant"], TeamInput(name="Payments"), actor=_ACTOR)),
    "product": ("api_products", "slug", lambda env: api_product_store.create_product(
        env["tenant"], ApiProductInput(name="Payments"), actor=_ACTOR)),
    "plan": ("api_plans", "slug", _create_plan),
    "model": ("catalog_models", "slug", lambda env: catalog_agent_store.create_model(
        env["tenant"], ModelInput(name="Payments", provider="Anthropic", model_name="m"), actor=_ACTOR)),
    "agent": ("catalog_agents", "slug", lambda env: catalog_agent_store.create_agent(
        env["tenant"], AgentInput(name="Payments"), actor=_ACTOR)),
    "verification target": ("verification_target", "slug", _create_target),
    "API source": ("catalog_connectors", "name", _create_connector),
    "contract": ("contract", "slug", _create_contract),
    "custom action": ("workspace_custom_actions", "name", _create_action),
}


@pytest.mark.parametrize("noun", sorted(_ENTRIES))
def test_a_deleted_entry_keeps_its_name_and_the_refusal_says_so(env: Dict[str, Any], noun: str) -> None:
    table, column, create = _ENTRIES[noun]
    create(env)
    with pytest.raises(Exception) as live:
        create(env)
    assert "deleted" not in str(live.value) and not isinstance(live.value, psycopg2.Error)

    _delete(env, table, column, "payments")
    with pytest.raises(Exception) as refused:
        create(env)
    assert type(refused.value) is type(live.value)
    assert getattr(refused.value, "code", None) == getattr(live.value, "code", None)
    assert f"A deleted {noun} still holds the" in str(refused.value)


def test_a_deleted_component_keeps_its_name(env: Dict[str, Any]) -> None:
    _create_component(env)
    _delete(env, "operational_components", "name", "payments")
    with pytest.raises(ComponentLibraryConflictError) as refused:
        _create_component(env)
    assert refused.value.code == "duplicate_component"
    assert "A deleted component still holds the name 'payments'" in refused.value.payload["message"]


@pytest.mark.parametrize("deleted", [False, True])
def test_a_sign_up_with_a_taken_workspace_slug_is_a_conflict(env: Dict[str, Any], deleted: bool) -> None:
    slug = f"rdb15-{env['suffix']}"
    if deleted:
        _delete(env, "tenants", "slug", slug)
    with pytest.raises(TenantSlugConflictError) as refused:
        env["db"].provision_first_tenant(env["user"], "Again", slug)
    assert ("A deleted workspace still holds the slug" in refused.value.message) is deleted


def test_a_contract_schedule_can_be_created_again_after_a_delete(env: Dict[str, Any]) -> None:
    contract = _create_contract(env)
    for _ in range(2):
        contract_schedule.put_schedule(env["db"], env["tenant"], contract, cadence="daily")
        assert contract_schedule.delete_schedule(env["db"], env["tenant"], str(contract["id"])) is True


@pytest.mark.parametrize(
    "key",
    [value for value in vars(reserved_names).values() if isinstance(value, ReservedName)],
    ids=lambda key: key.table,
)
def test_the_lookup_matches_the_table_and_a_unique_index_that_counts_deleted_rows(
    env: Dict[str, Any], key: ReservedName
) -> None:
    parent: Optional[str] = env["tenant"] if key.parent else None
    assert held_by_deleted(env["db"].execute_query, key, parent, "no-such-name") is False
    column = f"lower\\(\\(?{key.column}" if key.ignore_case else key.column
    lead = f"{key.parent}, (kind, )?" if key.parent else ""
    assert env["db"].execute_query(
        "SELECT 1 FROM pg_indexes WHERE schemaname = 'apiome' AND tablename = %s AND indexdef LIKE 'CREATE UNIQUE%%' "
        "AND indexdef ~ %s AND indexdef !~ 'deleted_at'",
        (key.table, f"\\({lead}{column}"),
    )
