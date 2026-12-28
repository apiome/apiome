"""V519 against a live Postgres: nothing of the two MCP tools that wrote is left (REL-25, #8127).

* the two switch columns are gone, and the other settings stay;
* running the migration over a workspace that had granted the tools takes their ids out of its policy and
  its keys, keeps every other tool, and works even where the ceiling no longer allows a key's other tools.

Everything runs in one transaction that is rolled back. Skipped without a database or V519.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Dict, Iterator, List

import psycopg2
import pytest
from psycopg2.extras import Json, RealDictCursor

from app.config import settings

pytestmark = pytest.mark.requires_db

MIGRATION = Path(__file__).resolve().parents[2] / "apiome-db" / "scripts" / "V519__mcp_read_only_8127.sql"


@pytest.fixture
def cursor() -> Iterator[Any]:
    """A cursor in a transaction that is always rolled back."""
    try:
        conn = psycopg2.connect(settings.effective_database_url, cursor_factory=RealDictCursor, connect_timeout=3)
    except psycopg2.OperationalError:
        pytest.skip("no database reachable")
    try:
        with conn.cursor() as cur:
            if "agent_read" not in _columns(cur, "pact_contract_settings"):
                pytest.skip("V457 not applied")
            if "agent_record" in _columns(cur, "pact_contract_settings"):
                pytest.skip("V519 not applied")
            yield cur
    finally:
        conn.rollback()
        conn.close()


def _columns(cur: Any, table: str) -> List[str]:
    """The column names of ``apiome.<table>``."""
    cur.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = 'apiome' AND table_name = %s",
        (table,),
    )
    return [row["column_name"] for row in cur.fetchall()]


def _key(cur: Any, tenant: str, mode: str, tools: List[str]) -> str:
    """Store an MCP API key with this grant."""
    cur.execute(
        """INSERT INTO apiome.mcp_api_keys (key_hash, prefix, label, tenant_id, capability_mode, enabled_tools)
           VALUES (md5(random()::text), 'mcp_test...', 'agent', %s::uuid, %s, %s) RETURNING id::text AS id""",
        (tenant, mode, Json(tools)),
    )
    return cur.fetchone()["id"]


def test_the_switch_columns_are_gone_and_the_others_stay(cursor: Any) -> None:
    contracts, pacts = _columns(cursor, "contract_settings"), _columns(cursor, "pact_contract_settings")
    assert "agent_run_start" not in contracts and "gate_policy" in contracts
    assert "agent_record" not in pacts and {"agent_read", "agent_draft", "agent_publish"} <= set(pacts)


def test_the_migration_takes_the_two_ids_out_of_policies_and_keys(cursor: Any) -> None:
    cursor.execute(
        "INSERT INTO apiome.tenants (name, slug, enabled) VALUES ('Read-only', %s, true) RETURNING id::text AS id",
        (f"read-only-{uuid.uuid4().hex[:10]}",),
    )
    tenant = cursor.fetchone()["id"]
    keys: Dict[str, str] = {
        "mixed": _key(cursor, tenant, "explicit", ["contract_check", "contract_run_start", "pact.record_deployment"]),
        "only": _key(cursor, tenant, "explicit", ["pact.record_deployment"]),
        "inherit": _key(cursor, tenant, "inherit", []),
    }
    cursor.execute(
        """INSERT INTO apiome.tenant_mcp_policies (tenant_id, default_mode) VALUES (%s::uuid, 'explicit')
           ON CONFLICT (tenant_id) DO UPDATE SET default_mode = 'explicit'""",
        (tenant,),
    )
    # contract_check left the ceiling after the key was saved: that must not stop the migration.
    cursor.execute(
        """INSERT INTO apiome.tenant_mcp_policy_tools (tenant_id, tool_id, in_ceiling, default_enabled)
           VALUES (%(t)s::uuid, 'contract_check', false, false), (%(t)s::uuid, 'contract_run_start', true, true),
                  (%(t)s::uuid, 'pact.record_deployment', true, false), (%(t)s::uuid, 'pact.list', true, true)""",
        {"t": tenant},
    )

    cursor.execute(MIGRATION.read_text("utf-8"))

    cursor.execute(
        "SELECT tool_id FROM apiome.tenant_mcp_policy_tools WHERE tenant_id = %s::uuid ORDER BY tool_id", (tenant,)
    )
    assert [row["tool_id"] for row in cursor.fetchall()] == ["contract_check", "pact.list"]
    cursor.execute(
        "SELECT id::text AS id, capability_mode, enabled_tools FROM apiome.mcp_api_keys WHERE tenant_id = %s::uuid",
        (tenant,),
    )
    stored = {row["id"]: (row["capability_mode"], row["enabled_tools"]) for row in cursor.fetchall()}
    assert stored[keys["mixed"]] == ("explicit", ["contract_check"])
    # A key that could only record deployments may now call nothing; it does not inherit the defaults.
    assert stored[keys["only"]] == ("explicit", [])
    assert stored[keys["inherit"]] == ("inherit", [])
    # The ceiling trigger is back on.
    cursor.execute("SELECT tgenabled FROM pg_trigger WHERE tgname = 'trg_mcp_api_keys_capability_ceiling'")
    assert cursor.fetchone()["tgenabled"] == "O"
