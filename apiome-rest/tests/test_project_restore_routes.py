"""``POST …/restore``, ``include_deleted`` and the public domain list on the projects routes (#7889)."""

from __future__ import annotations

from typing import Any, Dict, Iterator
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.auth import validate_authentication
from app.main import app

client = TestClient(app)

_AUTH = {"tenant_id": "tenant-1", "user_id": "user-1", "auth_method": "jwt"}

_ACTIVE: Dict[str, Any] = {
    "id": "proj-1",
    "tenant_id": "tenant-1",
    "creator_id": "user-1",
    "name": "Active Project",
    "description": None,
    "slug": "active-project",
    "enabled": True,
    "metadata": {},
    "change_report_template_version_id": None,
    "created_at": "2026-01-01T00:00:00",
    "updated_at": "2026-01-01T00:00:00",
    "deleted_at": None,
}
_DELETED = {**_ACTIVE, "enabled": False, "deleted_at": "2026-02-01T00:00:00"}


@pytest.fixture
def db() -> Iterator[MagicMock]:
    """A signed-in caller with every permission, and the routes' database mocked.

    Yields:
        The database mock.
    """
    app.dependency_overrides[validate_authentication] = lambda: _AUTH
    try:
        with patch("app.projects_routes.db") as mocked, patch("app.projects_routes.enforce_permission"):
            yield mocked
    finally:
        app.dependency_overrides.pop(validate_authentication, None)


def _restore():
    return client.post("/v1/projects/acme/proj-1/restore")


def test_restore_returns_the_restored_project(db: MagicMock) -> None:
    db.get_project_core.return_value = _DELETED
    db.restore_project.return_value = True
    db.get_project_by_id.return_value = _ACTIVE
    response = _restore()
    assert response.status_code == 200, response.text
    assert response.json()["deleted_at"] is None
    # The person restoring it goes along: their plan has to have room for it (#8118).
    db.restore_project.assert_called_once_with("proj-1", "tenant-1", "user-1")


def test_restore_of_an_unknown_project_is_a_404(db: MagicMock) -> None:
    db.get_project_core.return_value = None
    assert _restore().status_code == 404
    db.restore_project.assert_not_called()


def test_restore_of_a_live_project_is_a_400(db: MagicMock) -> None:
    db.get_project_core.return_value = _ACTIVE
    response = _restore()
    assert response.status_code == 400
    assert "not deleted" in response.json()["detail"]
    db.restore_project.assert_not_called()


def test_a_restore_that_loses_the_race_is_a_409(db: MagicMock) -> None:
    db.get_project_core.return_value = _DELETED
    db.restore_project.return_value = False
    assert _restore().status_code == 409


@pytest.mark.parametrize("query, include_deleted", [("", False), ("?include_deleted=true", True)])
def test_the_list_forwards_include_deleted(db: MagicMock, query: str, include_deleted: bool) -> None:
    db.get_projects_for_tenant.return_value = []
    response = client.get(f"/v1/projects/acme{query}")
    assert response.status_code == 200, response.text
    assert db.get_projects_for_tenant.call_args.kwargs["include_deleted"] is include_deleted


@pytest.mark.parametrize("path", ["/v1/projects/domains", "/v1/projects/acme/domains"])
def test_the_domain_list_needs_no_credentials(path: str) -> None:
    """The CLI reads the allowlist before it signs in; ``domains`` is not a project id."""
    response = client.get(path)
    assert response.status_code == 200, response.text
    assert response.json()["domains"]
