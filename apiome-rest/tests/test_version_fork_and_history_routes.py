"""Fork request validation, history filters and the sunset timeline's project filter (#7889)."""

from __future__ import annotations

from typing import Iterator
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.auth import validate_authentication
from app.main import app

client = TestClient(app)

_AUTH = {"tenant_id": "tenant-1", "user_id": "user-1", "auth_method": "jwt"}


@pytest.fixture
def db() -> Iterator[MagicMock]:
    """A signed-in caller with every permission, and the routes' database mocked.

    Yields:
        The database mock, holding one project.
    """
    app.dependency_overrides[validate_authentication] = lambda: _AUTH
    try:
        with patch("app.versions_routes.db") as mocked, patch(
            "app.versions_routes.enforce_permission"
        ), patch("app.versions_routes.get_authenticated_user_id", return_value="user-1"):
            mocked.get_project_by_id.return_value = {"id": "proj-a", "metadata": {}}
            yield mocked
    finally:
        app.dependency_overrides.pop(validate_authentication, None)


def _fork(**body: str):
    return client.post("/v1/versions/acme/proj-a/fork", json={"shortMessage": "fork", **body})


@pytest.mark.parametrize(
    "body, expected",
    [
        ({"sourceRevisionId": ""}, "sourceRevisionId"),
        ({"sourceRevisionId": "src-rev", "versionId": "not-a-semver"}, "semantic versioning"),
    ],
    ids=["missing-source", "bad-version"],
)
def test_a_bad_fork_request_is_a_400_and_writes_nothing(
    db: MagicMock, body: dict, expected: str
) -> None:
    response = _fork(**body)
    assert response.status_code == 400, response.text
    assert expected in response.json()["detail"]
    db.create_forked_version.assert_not_called()


def test_a_fork_with_a_bump_strategy_takes_the_next_version(db: MagicMock) -> None:
    db.get_latest_version_for_project.return_value = "1.2.3"
    db.create_forked_version.return_value = {"success": False, "error": "stop here"}
    _fork(sourceRevisionId="src-rev", bumpStrategy="minor")
    assert db.create_forked_version.call_args.kwargs["version_id"] == "1.3.0"


def test_the_version_list_forwards_the_history_filters(db: MagicMock) -> None:
    db.get_versions_for_project.return_value = []
    response = client.get(
        "/v1/versions/acme/proj-a",
        params={
            "q": "fix typo",
            "creatorId": "user-xyz",
            "createdAfter": "2024-06-01T00:00:00Z",
            "createdBefore": "2024-06-30T23:59:59Z",
        },
    )
    assert response.status_code == 200, response.text
    filters = db.get_versions_for_project.call_args.kwargs
    assert filters["message_q"] == "fix typo"
    assert filters["creator_id"] == "user-xyz"
    assert filters["created_after"] is not None
    assert filters["created_before"] is not None


def test_the_sunset_timeline_of_an_unknown_project_is_a_404(db: MagicMock) -> None:
    db.get_project_core.return_value = None
    response = client.get("/v1/versions/acme/sunset-timeline", params={"projectId": "missing"})
    assert response.status_code == 404, response.text
    db.list_sunset_timeline_entries.assert_not_called()
