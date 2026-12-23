"""A publish is one transaction — RCH-13 (#7536).

``publish_version`` used to read the version's classes through ``execute_query`` on the connection
its own ``UPDATE`` had just put inside a transaction. That read committed, so a failure later in the
publish (a class whose JSON Schema could not be generated, a statement timeout, a fan-out error)
left the version published with no frozen schemas and no inbox rows, and a retry was refused.

A scripted connection (:mod:`tests.scripted_connection`) counts commits and rollbacks, so these tests
pin, without a database:

* the classes are read on the publish's own cursor, and the publish commits exactly once;
* a schema-generation failure commits nothing and notifies nobody;
* a version already published (a retry, or a concurrent publish that committed first) raises
  :class:`app.database.VersionAlreadyPublishedError` and writes nothing, while a publish the
  permission guard turns away still returns ``None``;
* ``_run_statement``'s guard ignores connection doubles.

The same behaviour against PostgreSQL is in ``test_set_based_writes_db.py``.
"""

from __future__ import annotations

from typing import Any, Dict, List

import pytest

import app.database as database_module
from app.database import VersionAlreadyPublishedError
from app.notification_fanout import NotificationDraft
from app.notifications import TYPE_VERSION_PUBLISHED
from tests.scripted_connection import ScriptedConnection, database_with

TENANT = "7536aaaa-0000-4000-8000-00000000a001"
PROJECT = "7536aaaa-0000-4000-8000-00000000b001"
VERSION = "7536aaaa-0000-4000-8000-00000000c001"
CLASS_ID = "7536aaaa-0000-4000-8000-00000000d001"
ALICE = "7536aaaa-0000-4000-8000-00000000e001"
BOB = "7536aaaa-0000-4000-8000-00000000e002"

SLUG_ROW = {"version_id": "1.0.0", "project_slug": "orders", "tenant_slug": "acme"}
CLASS_ROW = {
    "id": CLASS_ID,
    "version_id": VERSION,
    "name": "Order",
    "description": "An order",
    "schema": {},
    "enabled": True,
    "canvas_metadata": None,
    "created_at": None,
    "updated_at": None,
}


def _notifier(seen: List[Dict[str, Any]]):
    """A notifier that records what the publish produced and drafts one inbox row for Bob."""

    def notify(produced: Dict[str, Any]) -> List[NotificationDraft]:
        seen.append(dict(produced))
        return [
            NotificationDraft(
                user_id=BOB,
                type=TYPE_VERSION_PUBLISHED,
                payload={"version_id": VERSION},
                actor_id=ALICE,
                project_id=PROJECT,
                version_id=VERSION,
            )
        ]

    return notify


def _publish_script() -> List[List[Dict[str, Any]]]:
    """The answers of a publish of one class: update, slugs, classes, properties, tags, upsert, inbox."""
    return [[{"id": VERSION, "published": True}], [SLUG_ROW], [CLASS_ROW], [], [], [], []]


def _statements(conn: ScriptedConnection, fragment: str) -> List[str]:
    """Every recorded statement containing ``fragment``."""
    return [sql for sql, _params in conn.statements if fragment in sql]


def test_a_publish_reads_its_classes_on_its_own_cursor_and_commits_once(monkeypatch):
    seen: List[Dict[str, Any]] = []
    conn = ScriptedConnection(_publish_script())
    database = database_with(monkeypatch, conn)

    result = database.publish_version(VERSION, TENANT, ALICE, "private", notify=_notifier(seen))

    assert result == {"id": VERSION, "published": True}
    # The class-property read names apiome.classes in a subquery (RCH-2, #7525): count the class read only.
    class_reads = [sql for sql in _statements(conn, "FROM apiome.classes") if "class_properties" not in sql]
    assert len(class_reads) == 1
    assert len(_statements(conn, "INSERT INTO apiome.class_schema")) == 1
    assert len(_statements(conn, "INSERT INTO apiome.notifications")) == 1
    assert seen == [{"version_id": VERSION}]
    assert (conn.commits, conn.rollbacks) == (1, 0)


def test_the_publish_update_only_changes_a_version_that_is_not_published(monkeypatch):
    conn = ScriptedConnection(_publish_script())
    database_with(monkeypatch, conn).publish_version(VERSION, TENANT, ALICE)

    update = _statements(conn, "UPDATE apiome.versions v SET published = true")
    assert len(update) == 1
    assert "AND v.published IS NOT TRUE" in update[0]


def test_a_publish_whose_schema_generation_fails_commits_nothing(monkeypatch):
    seen: List[Dict[str, Any]] = []
    conn = ScriptedConnection(_publish_script())
    database = database_with(monkeypatch, conn)

    def broken(*_args: Any, **_kwargs: Any) -> Dict[str, Any]:
        raise RuntimeError("schema generation failed")

    monkeypatch.setattr(database_module, "generate_class_jsonschema_spec", broken)

    with pytest.raises(RuntimeError, match="schema generation failed"):
        database.publish_version(VERSION, TENANT, ALICE, "private", notify=_notifier(seen))

    # Before #7536 the class read committed the publish here: commits was 1.
    assert (conn.commits, conn.rollbacks) == (0, 1)
    assert seen == []
    assert _statements(conn, "INSERT INTO apiome.notifications") == []


def test_a_publish_whose_fan_out_fails_commits_nothing(monkeypatch):
    conn = ScriptedConnection(_publish_script(), fail_on=7)
    database = database_with(monkeypatch, conn)

    with pytest.raises(Exception, match="boom"):
        database.publish_version(VERSION, TENANT, ALICE, "private", notify=_notifier([]))

    assert (conn.commits, conn.rollbacks) == (0, 1)


def test_publishing_a_published_version_raises_and_writes_nothing(monkeypatch):
    seen: List[Dict[str, Any]] = []
    # The guarded update changes no row; the version is there, and published.
    conn = ScriptedConnection([[], [{"published": True}]])
    database = database_with(monkeypatch, conn)

    with pytest.raises(VersionAlreadyPublishedError) as raised:
        database.publish_version(VERSION, TENANT, ALICE, "private", notify=_notifier(seen))

    assert raised.value.version_record_id == VERSION
    assert seen == []
    assert _statements(conn, "INSERT INTO apiome.class_schema") == []
    assert (conn.commits, conn.rollbacks) == (0, 1)


def test_a_publish_the_permission_guard_turns_away_returns_none(monkeypatch):
    seen: List[Dict[str, Any]] = []
    # The guarded update changes no row, and the version is still a draft: the caller may not publish.
    conn = ScriptedConnection([[], [{"published": False}]])
    database = database_with(monkeypatch, conn)

    assert database.publish_version(VERSION, TENANT, BOB, "private", notify=_notifier(seen)) is None
    assert seen == []
    assert _statements(conn, "INSERT INTO apiome.class_schema") == []


def test_a_publish_of_a_version_not_in_the_tenant_returns_none(monkeypatch):
    conn = ScriptedConnection([[], []])
    assert database_with(monkeypatch, conn).publish_version(VERSION, TENANT, ALICE) is None


def test_the_foreign_transaction_guard_ignores_connection_doubles(monkeypatch, caplog):
    conn = ScriptedConnection([])
    database = database_with(monkeypatch, conn)

    assert database._warn_if_committing_foreign_tx(conn, "SELECT 1") is False
    assert "did not open" not in caplog.text


def test_the_classes_reader_runs_its_three_reads_through_fetch():
    calls: List[str] = []
    answers = iter([[CLASS_ROW], [{"class_id": CLASS_ID, "name": "id"}], [{"class_id": CLASS_ID, "tag_name": "t"}]])

    def fetch(query: str, params: Any) -> List[Dict[str, Any]]:
        calls.append(" ".join(query.split()))
        return next(answers)

    classes = database_module.Database._load_classes_with_parts(fetch, VERSION)

    assert len(calls) == 3
    assert classes == [
        {
            **CLASS_ROW,
            "properties": [{"class_id": CLASS_ID, "name": "id"}],
            "tags": [{"class_id": CLASS_ID, "tag_name": "t"}],
        }
    ]


def test_the_classes_reader_stops_after_one_read_when_there_are_no_classes():
    calls: List[str] = []

    def fetch(query: str, params: Any) -> List[Dict[str, Any]]:
        calls.append(query)
        return []

    assert database_module.Database._load_classes_with_parts(fetch, VERSION) == []
    assert len(calls) == 1


def test_the_publish_route_answers_409_when_a_concurrent_publish_won(monkeypatch):
    """The version was a draft at the route's check, but another publish committed first."""
    from unittest.mock import MagicMock, patch

    from fastapi.testclient import TestClient

    from app.auth import validate_authentication
    from app.main import app

    shared = MagicMock()
    shared.get_version_by_id.return_value = {
        "id": "vid-1",
        "project_id": "pid-1",
        "creator_id": "user-a",
        "published": False,
        "version_id": "2.0.0",
        "description": None,
        "change_log": None,
    }
    shared.get_project_by_id.return_value = {"id": "pid-1", "slug": "p", "metadata": {}, "publishable": True}
    shared.get_classes_for_version.return_value = [{"name": "Pet", "description": "Animal"}]
    shared.publish_version.side_effect = VersionAlreadyPublishedError("vid-1")

    app.dependency_overrides[validate_authentication] = lambda: {
        "tenant_id": "t1",
        "user_id": "user-a",
        "auth_method": "jwt",
    }
    try:
        with patch("app.versions_routes.db", shared), patch("app.version_publish_prechecks.db", shared), patch(
            "app.version_publish_prechecks.openapi_for_revision",
            return_value={"openapi": "3.1.0", "info": {"title": "API", "version": "1"}, "paths": {}},
        ), patch(
            "app.version_publish_prechecks.resolve_baseline_revision_id_for_change_report", return_value=None
        ), patch("app.publication_change_report.generate_change_report_on_publish", MagicMock()):
            res = TestClient(app).post("/v1/versions/acme/pid-1/vid-1/publish", json={"shortMessage": "Note"})
    finally:
        app.dependency_overrides.pop(validate_authentication, None)

    assert res.status_code == 409
    assert res.json()["detail"] == "Version is already published"
    # The losing publish writes no audit row: the winner wrote its own.
    shared.insert_workflow_audit.assert_not_called()
