"""The test database is reachable and migrated (RMK-42, #7766).

CI migrates a pgvector database with the apiome-db CLI. A bare ``SELECT 1`` — what this test was
before #7766 — passes just as well against an empty database.
"""

from __future__ import annotations

import os
from pathlib import Path

import psycopg
import pytest

DB_URL = os.environ.get("APIOME_MOCK_TEST_DATABASE_URL")
MIGRATIONS = Path(__file__).resolve().parents[2] / "apiome-db" / "scripts"

pytestmark = [
    pytest.mark.requires_database,
    pytest.mark.skipif(not DB_URL, reason="APIOME_MOCK_TEST_DATABASE_URL not set"),
]


def _head_version() -> int:
    """The highest ``V<n>`` among apiome-db's versioned migrations."""
    return max(int(path.name[1:].split("__", 1)[0]) for path in MIGRATIONS.glob("V*__*.sql"))


def test_the_database_is_migrated_to_head() -> None:
    assert DB_URL
    with psycopg.connect(DB_URL) as conn:
        row = conn.execute(
            "SELECT max(version::int) FROM flyway_schema_history WHERE success AND version ~ '^[0-9]+$'"
        ).fetchone()
    assert row and row[0] == _head_version(), f"the database is not migrated to V{_head_version()}: {row}"
