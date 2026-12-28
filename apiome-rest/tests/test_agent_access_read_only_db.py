"""V520 against a live Postgres: no database update exposes a write operation to an agent (REL-26, #8129).

* the migration switches off the write operations that were on, and touches no read, key or allowlist;
* afterwards no ``INSERT`` or ``UPDATE`` can switch one on, and the REST accessor refuses it too;
* the confirmation columns are gone.

Everything runs in one transaction that is rolled back. Skipped without a database or V520.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Dict, Iterator, List

import psycopg2
import pytest
from psycopg2.extras import RealDictCursor

from app.config import settings
from app.database import Database

pytestmark = pytest.mark.requires_db

MIGRATION = Path(__file__).resolve().parents[2] / "apiome-db" / "scripts" / "V520__agent_access_read_only_8129.sql"

#: The table as it was before V520: the confirmation columns and V270's CHECK.
_BEFORE_V520 = """
    ALTER TABLE apiome.agent_toolset_tools DROP CONSTRAINT agent_toolset_tools_read_only_ck;
    ALTER TABLE apiome.agent_toolset_tools
        ADD COLUMN write_confirmed_by UUID REFERENCES apiome.users(id) ON DELETE SET NULL,
        ADD COLUMN write_confirmed_at TIMESTAMPTZ;
    ALTER TABLE apiome.agent_toolset_tools ADD CONSTRAINT agent_toolset_tools_write_confirmed_ck CHECK (
        (write_op AND enabled AND write_confirmed_at IS NOT NULL)
        OR (NOT (write_op AND enabled) AND write_confirmed_at IS NULL)
    );
"""


def _columns(cur: Any) -> List[str]:
    """The column names of ``apiome.agent_toolset_tools``."""
    cur.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = 'apiome' AND table_name = 'agent_toolset_tools'"
    )
    return [row["column_name"] for row in cur.fetchall()]


@pytest.fixture
def cursor() -> Iterator[Any]:
    """A cursor in a transaction that is always rolled back."""
    try:
        conn = psycopg2.connect(settings.effective_database_url, cursor_factory=RealDictCursor, connect_timeout=3)
    except psycopg2.OperationalError:
        pytest.skip("no database reachable")
    try:
        with conn.cursor() as cur:
            columns = _columns(cur)
            if not columns or "write_confirmed_at" in columns:
                pytest.skip("V520 not applied")
            yield cur
    finally:
        conn.rollback()
        conn.close()


@pytest.fixture
def toolset(cursor: Any) -> Dict[str, str]:
    """A tenant with an empty toolset for a version; returns their ids."""
    suffix = uuid.uuid4().hex[:10]
    cursor.execute(
        "INSERT INTO apiome.users (email, name, password) VALUES (%s, 'Ada', 'x') RETURNING id::text AS id",
        (f"read-only-{suffix}@example.com",),
    )
    user = cursor.fetchone()["id"]
    cursor.execute(
        "INSERT INTO apiome.tenants (name, slug, enabled) VALUES ('Read-only', %s, true) RETURNING id::text AS id",
        (f"read-only-{suffix}",),
    )
    tenant = cursor.fetchone()["id"]
    cursor.execute(
        """INSERT INTO apiome.projects (tenant_id, creator_id, name, slug)
           VALUES (%s, %s, 'Pets', 'pets') RETURNING id::text AS id""",
        (tenant, user),
    )
    project = cursor.fetchone()["id"]
    cursor.execute(
        """INSERT INTO apiome.versions (project_id, creator_id, version_id)
           VALUES (%s, %s, '1.0.0') RETURNING id::text AS id""",
        (project, user),
    )
    version = cursor.fetchone()["id"]
    cursor.execute(
        "INSERT INTO apiome.agent_toolsets (tenant_id, version_id) VALUES (%s, %s) RETURNING id::text AS id",
        (tenant, version),
    )
    return {"tenant": tenant, "user": user, "id": cursor.fetchone()["id"]}


def _tool(cur: Any, toolset_id: str, key: str, name: str, *, write_op: bool, enabled: bool, confirmed: bool = False) -> str:
    """Store one tool row and return its id."""
    extra = (", write_confirmed_at", ", CURRENT_TIMESTAMP") if confirmed else ("", "")
    cur.execute(
        f"""INSERT INTO apiome.agent_toolset_tools (toolset_id, operation_key, tool_name, write_op, enabled{extra[0]})
            VALUES (%s, %s, %s, %s, %s{extra[1]}) RETURNING id::text AS id""",
        (toolset_id, key, name, write_op, enabled),
    )
    return cur.fetchone()["id"]


def test_the_migration_switches_off_the_writes_that_were_on(cursor: Any, toolset: Dict[str, str]) -> None:
    """Acceptance: a toolset with a write switched on before the migration doesn't offer it after."""
    cursor.execute(_BEFORE_V520)
    _tool(cursor, toolset["id"], "DELETE /pets/{id}", "deletePet", write_op=True, enabled=True, confirmed=True)
    _tool(cursor, toolset["id"], "POST /pets", "createPet", write_op=True, enabled=False)
    _tool(cursor, toolset["id"], "GET /pets", "listPets", write_op=False, enabled=True)
    _tool(cursor, toolset["id"], "GET /legacy", "legacy", write_op=False, enabled=False)

    cursor.execute(MIGRATION.read_text("utf-8"))

    cursor.execute(
        "SELECT tool_name, enabled FROM apiome.agent_toolset_tools WHERE toolset_id = %s", (toolset["id"],)
    )
    assert {row["tool_name"]: row["enabled"] for row in cursor.fetchall()} == {
        "deletePet": False,
        "createPet": False,
        "listPets": True,
        "legacy": False,
    }
    assert not {"write_confirmed_at", "write_confirmed_by"} & set(_columns(cursor))


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE apiome.agent_toolset_tools SET enabled = true WHERE id = %s",
        "UPDATE apiome.agent_toolset_tools SET enabled = true, write_op = true WHERE id = %s",
    ],
)
def test_no_update_switches_a_write_on(cursor: Any, toolset: Dict[str, str], statement: str) -> None:
    tool = _tool(cursor, toolset["id"], "POST /pets", "createPet", write_op=True, enabled=False)
    with pytest.raises(psycopg2.errors.CheckViolation, match="agent_toolset_tools_read_only_ck"):
        cursor.execute(statement, (tool,))


def test_no_insert_stores_an_enabled_write(cursor: Any, toolset: Dict[str, str]) -> None:
    with pytest.raises(psycopg2.errors.CheckViolation, match="agent_toolset_tools_read_only_ck"):
        _tool(cursor, toolset["id"], "POST /pets", "createPet", write_op=True, enabled=True)


def test_the_accessor_toggles_reads_and_never_a_write(
    cursor: Any, toolset: Dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    read = _tool(cursor, toolset["id"], "GET /pets", "listPets", write_op=False, enabled=True)
    write = _tool(cursor, toolset["id"], "POST /pets", "createPet", write_op=True, enabled=False)
    database = Database()

    def on_this_transaction(query: str, params: Any = None) -> List[Dict[str, Any]]:
        cursor.execute(query, params)
        return [dict(row) for row in cursor.fetchall()]

    monkeypatch.setattr(database, "execute_query", on_this_transaction)

    def switch(tool: str, enabled: bool) -> Any:
        return database.set_agent_toolset_tool_enabled(
            toolset["tenant"], toolset["id"], tool, enabled=enabled, actor_id=toolset["user"]
        )

    off = switch(read, False)
    assert (off["enabled"], off["updated_by"]) == (False, toolset["user"])
    assert switch(read, True)["enabled"] is True
    assert switch(write, True) is None
    assert switch(write, False)["enabled"] is False
    row = database.get_agent_toolset(toolset["tenant"], toolset["id"])
    assert row is not None and (row["tool_count"], row["enabled_tool_count"]) == (2, 1)
