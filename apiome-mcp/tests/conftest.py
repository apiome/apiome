from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from psycopg_pool import AsyncConnectionPool

# RCM-31 (#7662): with APIOME_MCP_DB_TESTS_REQUIRED=1 (CI), a skipped `requires_database` test fails.
from db_requirement import pytest_runtest_makereport  # noqa: F401


def pytest_addoption(parser: pytest.Parser) -> None:
    """Register ``--update-golden``, which regenerates the AGX-1.4 golden toolsets.

    With the flag, ``tests/test_toolset_goldens.py`` rewrites each golden from a fresh
    compile and deletes orphans instead of comparing (see ``docs/TOOLSET_GOLDENS.md``).
    """
    parser.addoption(
        "--update-golden",
        action="store_true",
        default=False,
        help="Regenerate tests/golden/toolsets/ from the compiler instead of comparing against it.",
    )


@pytest.fixture(autouse=True)
def reset_mcp_logging_state() -> None:
    from apiome_mcp.logging_config import reset_logging_state_for_tests

    reset_logging_state_for_tests()
    yield
    reset_logging_state_for_tests()


@pytest.fixture(autouse=True)
def reset_dbp_process_caches() -> None:
    """The DBP-1.21 / DBP-1.22 caches are process-wide; start and end every test with them empty."""
    from apiome_mcp.agent_access import reset_agent_key_caches
    from apiome_mcp.agent_toolset_source import MANIFEST_CACHE
    from apiome_mcp.agent_upstream_auth import BINDINGS_CACHE
    from apiome_mcp.mcp_auth import reset_mcp_key_caches
    from apiome_mcp.spec_document_cache import DOCUMENT_CACHE
    from apiome_mcp.spec_list_tags_tool import TAG_HISTOGRAM_CACHE
    from apiome_mcp.spec_semantic_search_tool import reset_semantic_search_state

    def reset() -> None:
        reset_mcp_key_caches()
        reset_agent_key_caches()
        MANIFEST_CACHE.clear()
        BINDINGS_CACHE.clear()
        # DBP-1.22: built documents, the tag histogram and the pgvector capability probe.
        DOCUMENT_CACHE.clear()
        TAG_HISTOGRAM_CACHE.clear()
        reset_semantic_search_state()

    reset()
    yield
    reset()


@pytest.fixture
def mock_pool() -> MagicMock:
    """Shared mock AsyncConnectionPool for ping / lifespan tests."""
    exec_mock = AsyncMock()
    conn = MagicMock()
    conn.execute = exec_mock
    cm = AsyncMock()
    cm.__aenter__.return_value = conn
    cm.__aexit__.return_value = None
    pool = MagicMock(spec=AsyncConnectionPool)
    pool.connection = MagicMock(return_value=cm)
    pool.open = AsyncMock()
    pool.close = AsyncMock()
    return pool


@pytest.fixture(autouse=True)
def default_ref_expansion_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give the ``$ref`` expansion budget its default limit without requiring a full ``Settings`` env."""
    monkeypatch.setattr(
        "apiome_mcp.spec_describe_operation_tool.get_settings",
        lambda: MagicMock(openapi_max_json_bytes=2_097_152),
    )
