"""Merge advances the target branch tip with a compare-and-set (#7541).

Two merges into one branch can both read the same tip and pass the stale-head check before either
writes. The write itself must then refuse the second one, or the first merge's revision drops off the
branch although its caller was told it succeeded.

The database is faked: ``_FakeDb`` holds the target branch's tip and applies the route's ``UPDATE``
to it the way PostgreSQL would, honouring a ``tip_version_id`` condition only when the SQL has one.
The route keeps reading the tip it started from, which is what the losing request of a race sees.
"""

from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.auth import validate_authentication
from app.main import app

client = TestClient(app)

PID = "00000000-0000-0000-0000-0000000000a1"

SPEC = {"openapi": "3.0.0", "info": {"title": "t", "version": "1"}, "components": {"schemas": {}}}


class _FakeDb:
    """The target branch row, plus the revisions the merge route inserts inside its transaction."""

    def __init__(self) -> None:
        """Start with the target branch at ``vt`` and no merge revisions."""
        self.tip = "vt"
        self.committed: list[str] = []
        self.pending: list[str] = []
        self.pending_tip = None
        self.inserted = 0

    def connection(self) -> MagicMock:
        """
        Build a connection whose cursor, commit and rollback act on this fake.

        Returns:
            A mock standing in for the psycopg2 connection the route uses.
        """
        cursor = MagicMock()

        def execute(sql, params=None):
            if "INSERT INTO apiome.versions" in sql:
                self.inserted += 1
                new_id = f"merge-{self.inserted}"
                self.pending.append(new_id)
                cursor.fetchone.return_value = {"id": new_id}
            elif "UPDATE apiome.version_branches" in sql:
                compares = "AND tip_version_id = %s" in sql
                matched = not compares or params[2] == self.tip
                cursor.rowcount = 1 if matched else 0
                if matched:
                    self.pending_tip = params[0]

        def commit():
            self.committed += self.pending
            self.tip = self.pending_tip or self.tip
            rollback()

        def rollback():
            self.pending = []
            self.pending_tip = None

        cursor.execute.side_effect = execute
        conn = MagicMock()
        conn.cursor.return_value.__enter__.return_value = cursor
        conn.commit.side_effect = commit
        conn.rollback.side_effect = rollback
        return conn


@pytest.fixture
def merge_env():
    """
    Patch everything the merge route reads or writes, with both branch reads pinned to ``vt``.

    Yields:
        ``(fake, audit)``: the fake database and the mocked workflow-audit writer.
    """
    fake = _FakeDb()

    def branch(project_id, tenant_id, name):
        return {"id": "1", "tip_version_id": "vs"} if name == "src" else {"id": "2", "tip_version_id": "vt"}

    def version(revision_id, tenant_id):
        return {"id": revision_id, "project_id": PID, "version_id": "1.0.1", "published": False}

    app.dependency_overrides[validate_authentication] = lambda: {
        "tenant_id": "t1",
        "user_id": "u1",
        "auth_method": "jwt",
    }
    db_path = "app.version_merge_routes.db"
    with patch(f"{db_path}.get_project_by_id", return_value={"id": PID, "metadata": {}}), patch(
        f"{db_path}.get_version_branch_by_name", side_effect=branch
    ), patch(f"{db_path}.get_version_by_id", side_effect=version), patch(
        f"{db_path}.compute_merge_base_revision_id", return_value="vb"
    ), patch(f"{db_path}.get_latest_version_for_project", return_value="1.0.0"), patch(
        f"{db_path}.connect", side_effect=fake.connection
    ), patch(f"{db_path}._begin_tx", return_value=True), patch(
        f"{db_path}.copy_classes_from_version_for_merge"
    ), patch("app.version_merge_routes.copy_api_surface_between_versions"), patch(
        f"{db_path}.insert_workflow_audit"
    ) as audit, patch(
        "app.version_merge_routes.openapi_for_revision", return_value=SPEC
    ):
        yield fake, audit
    app.dependency_overrides.clear()


def _merge():
    """
    POST a merge of ``src`` into ``tgt`` based on the tip ``vt``.

    Returns:
        The HTTP response.
    """
    return client.post(
        f"/v1/versions/acme/{PID}/version-branches/merge",
        json={"sourceBranchName": "src", "targetBranchName": "tgt", "baseRevisionId": "vt"},
    )


def test_merge_moves_the_tip_it_read(merge_env):
    """An unraced merge commits its revision and makes it the branch tip."""
    fake, _audit = merge_env

    r = _merge()

    assert r.status_code == 200, r.text
    assert r.json()["version"]["id"] == "merge-1"
    assert fake.tip == "merge-1"
    assert fake.committed == ["merge-1"]


def test_merge_losing_the_race_is_stale_head_and_leaves_no_revision(merge_env):
    """The second of two merges from one tip gets 409 ``STALE_HEAD`` and its revision rolls back."""
    fake, audit = merge_env

    first = _merge()
    second = _merge()

    assert first.status_code == 200, first.text
    assert second.status_code == 409, second.text
    assert second.json()["detail"]["code"] == "STALE_HEAD"
    assert fake.tip == "merge-1"
    assert fake.committed == ["merge-1"]

    failure = audit.call_args_list[-1].args
    assert failure[3:5] == ("version.merge", "failure")
    assert failure[6]["httpStatus"] == 409
    assert failure[6]["attemptedNewRevisionId"] == "merge-2"
