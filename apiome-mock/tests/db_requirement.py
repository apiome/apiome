"""RMK-42 (#7766): the real-database tests must not pass by being skipped.

The tests that need a migrated database (``tests/test_postgres_session_store_db.py``,
``tests/test_consumer_capture_db.py``, the Postgres cases of ``tests/test_session_store_contract.py``
and the CI database guard) carry the ``requires_database`` marker and skip when
``APIOME_MOCK_TEST_DATABASE_URL`` is unset, so a developer without a database still gets a green run.
Before #7766 CI never set the URL either, and all of them were skipped on every run.

CI sets ``APIOME_MOCK_DB_TESTS_REQUIRED=1``. With it, this plugin turns the skip of any
``requires_database`` test into a failure that names the test and the skip reason.

``tests/conftest.py`` re-exports the hook; a separate pytest run loads it with
``-p db_requirement``.
"""

from __future__ import annotations

import os
from collections.abc import Generator, Mapping
from typing import Any

import pytest

#: Set to ``1`` (CI does) to fail, not skip, every ``requires_database`` test.
DB_TESTS_REQUIRED_ENV = "APIOME_MOCK_DB_TESTS_REQUIRED"

#: The marker of a test that needs ``APIOME_MOCK_TEST_DATABASE_URL``.
REQUIRES_DATABASE_MARKER = "requires_database"


def db_tests_required(environ: Mapping[str, str]) -> bool:
    """Whether skipped database tests must fail.

    Args:
        environ: The environment (``os.environ`` in a run).

    Returns:
        ``True`` when :data:`DB_TESTS_REQUIRED_ENV` is ``1``.
    """
    return environ.get(DB_TESTS_REQUIRED_ENV, "").strip() == "1"


def skip_must_fail(item: Any, environ: Mapping[str, str]) -> bool:
    """Whether a skip of ``item`` must be reported as a failure.

    Args:
        item: The pytest item (anything with ``get_closest_marker``).
        environ: The environment.

    Returns:
        ``True`` when database tests are required and ``item`` is marked ``requires_database``.
    """
    return db_tests_required(environ) and item.get_closest_marker(REQUIRES_DATABASE_MARKER) is not None


def _skip_reason(longrepr: Any) -> str:
    """The reason of a skip report (``(path, line, reason)``), or its text."""
    reason = str(longrepr[2]) if isinstance(longrepr, tuple) and len(longrepr) == 3 else str(longrepr)
    return reason.removeprefix("Skipped: ")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> Generator[None, Any, None]:
    """Report the skip of a required database test as a failure (see the module docstring)."""
    outcome = yield
    report = outcome.get_result()
    if report.skipped and not hasattr(report, "wasxfail") and skip_must_fail(item, os.environ):
        reason = _skip_reason(report.longrepr)
        report.outcome = "failed"
        report.longrepr = (
            f"{item.nodeid} needs a database but was skipped ({reason}); "
            f"{DB_TESTS_REQUIRED_ENV}=1 requires APIOME_MOCK_TEST_DATABASE_URL to name a migrated database."
        )
