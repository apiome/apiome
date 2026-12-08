"""The CI database is real: reachable, ``pgvector``, and migrated to apiome-db's head (RCM-31, #7662).

Before #7662 the workflow started a bare ``postgres:16`` that only ``SELECT 1`` used, and the
real-database tests skipped on every run. The workflow now migrates a ``pgvector`` database with
the apiome-db CLI and sets ``APIOME_MCP_TEST_DATABASE_URL`` and ``APIOME_MCP_DB_TESTS_REQUIRED=1``.
These tests are ``requires_database``: without a URL they skip locally and fail in CI.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import psycopg
import pytest

DATABASE_URL = os.environ.get("APIOME_MCP_TEST_DATABASE_URL")

#: apiome-db's migrations (``V<n>__<name>.sql``); the highest ``n`` is the head.
MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "apiome-db" / "scripts"

pytestmark = [
    pytest.mark.requires_database,
    pytest.mark.skipif(not DATABASE_URL, reason="set APIOME_MCP_TEST_DATABASE_URL to a migrated database"),
]


def head_migration_version(directory: Path = MIGRATIONS_DIR) -> int:
    """The highest ``V<n>`` among apiome-db's versioned migrations.

    Args:
        directory: apiome-db's ``scripts`` directory.

    Returns:
        The head version number.
    """
    versions = [int(m.group(1)) for p in directory.glob("V*__*.sql") if (m := re.match(r"V(\d+)__", p.name))]
    assert versions, f"no migrations under {directory}"
    return max(versions)


def test_ci_database_accepts_connections() -> None:
    assert DATABASE_URL
    with psycopg.connect(DATABASE_URL) as conn:
        assert conn.execute("SELECT 1").fetchone() == (1,)


def test_ci_database_has_pgvector() -> None:
    """``spec.search_semantic`` and its tests need the ``vector`` extension (not in ``postgres:16``)."""
    assert DATABASE_URL
    with psycopg.connect(DATABASE_URL) as conn:
        row = conn.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'").fetchone()
    assert row is not None, "the test database has no `vector` extension: use pgvector/pgvector:pg16"


def test_ci_database_is_migrated_to_head() -> None:
    assert DATABASE_URL
    with psycopg.connect(DATABASE_URL) as conn:
        row = conn.execute(
            "SELECT max(version::int) FROM flyway_schema_history WHERE success AND version ~ '^[0-9]+$'"
        ).fetchone()
    applied = row[0] if row else None
    assert applied == head_migration_version(), (
        f"the test database is at V{applied}, apiome-db's head is V{head_migration_version()}: "
        "run `node apiome-db/dist/cli.js migrate --database-url …`"
    )
