"""Saved contracts against a live Postgres — SCT-3.1 (#7385).

What only the real schema (apiome-db V468) and the real SQL prove:

* a contract saves with revision 1, reads back with its binding, settings and redacted cases;
* **cross-tenant access is impossible by key**: another workspace's contract is never found, listed,
  changed or restored, the store refuses a binding to another workspace's project, and the database
  itself refuses a contract, case or revision that names a row of another tenant;
* **editing cases creates a new revision and keeps the old one readable**; saving the same cases
  again adds none; a stale ``expected_hash`` is a conflict; a kept case keeps its id;
* **deleting a project nulls nothing**: a soft delete leaves the binding and the contract reads
  ``project-deleted``; a permanent project delete is refused while a contract is bound;
* **soft-deleted contracts restore with their revisions**, and a handle taken in the meantime blocks
  the restore;
* revisions are write-once and the database caps a contract at 500 case positions.

Runs inside one always-rolled-back transaction. Skipped when no database is reachable or V468 is not
applied.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Tuple

import psycopg2
import pytest

from app.consumer_contract_store import ConsumerActor
from app.contract_model import ContractFields, ContractInvalidError, ContractTooLargeError
from app.contract_store import (
    BINDING_OK,
    BINDING_PROJECT_DELETED,
    ContractConflictError,
    ContractNotFoundError,
    create_contract,
    delete_contract,
    list_cases,
    list_revisions,
    read_contract,
    read_revision,
    restore_contract,
    save_cases,
    update_contract,
)
from app.database import ProjectDeleteBlocked
from tests import test_usage_index_db as index_db

tx = index_db.tx

pytestmark = pytest.mark.requires_db

ACTOR = ConsumerActor(user_id=None, label="ada@example.com")


def strip_auth(exchange: Dict[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """Stand-in for the SCT-3.7 redactor: replaces the Authorization header value."""
    request = exchange.get("request")
    if not request:
        return exchange, []
    pointers = []
    headers = []
    for index, header in enumerate(request.get("headers") or []):
        if header["name"].lower() == "authorization":
            header = {"name": header["name"], "value": "<redacted:credential>"}
            pointers.append(f"/request/headers/{index}/value")
        headers.append(header)
    return {**exchange, "request": {**request, "headers": headers}}, pointers


def _case(name: str, status: int = 200) -> Dict[str, Any]:
    return {
        "name": name,
        "request": {
            "method": "GET",
            "path": "/pets/1",
            "headers": [{"name": "Authorization", "value": "Bearer s3cret"}],
        },
        "response": {"status": status, "body": {"contentType": "application/json", "json": {"id": 1}}},
    }


@pytest.fixture
def env(tx: Tuple[Any, Any]) -> Iterator[Dict[str, Any]]:
    """Two tenants, each with one project, on one rolled-back transaction."""
    db, cursor = tx
    cursor.execute("SELECT to_regclass('apiome.contract_revision') AS t")
    if not cursor.fetchone()["t"]:
        pytest.skip("V468 not applied")
    yield {"db": db, "cursor": cursor, "a": index_db._tenant(cursor), "b": index_db._tenant(cursor)}


def _create(env: Dict[str, Any], which: str = "a", slug: str = "checkout", **fields: Any) -> Dict[str, Any]:
    tenant = env[which]
    return create_contract(
        env["db"],
        tenant["tenant"],
        slug,
        ContractFields(name="Checkout", project_id=tenant["project"], **fields),
        [_case("Get pet")],
        actor=ACTOR,
        redact=strip_auth,
        message="first",
    )


@contextmanager
def _refused(cursor: Any, error: type) -> Iterator[None]:
    """Expect a database error from the statements inside, keeping the test's transaction."""
    cursor.execute("SAVEPOINT refused")
    with pytest.raises(error):
        yield
    cursor.execute("ROLLBACK TO SAVEPOINT refused")


# ----------------------------------------------------------------------------------- save and read


def test_a_contract_saves_with_revision_one_and_its_cases_redacted(env: Dict[str, Any]) -> None:
    contract = _create(env, version_policy="pinned:1.0.0", profile="strict", labels=("web",))
    assert contract["slug"] == "checkout"
    assert contract["binding"] == BINDING_OK
    assert contract["project"]["id"] == env["a"]["project"]
    assert contract["version_policy"] == "pinned:1.0.0"
    assert contract["profile"] == "strict" and contract["mode"] == "provider"
    assert contract["labels"] == ["web"]
    assert contract["revision"]["number"] == 1 and contract["revision"]["case_count"] == 1
    assert contract["created_by_label"] == "ada@example.com"

    cases = list_cases(env["db"].execute_query, env["a"]["tenant"], contract["id"])
    assert [case["name"] for case in cases] == ["Get pet"]
    assert cases[0]["exchange"]["request"]["headers"] == [{"name": "Authorization", "value": "<redacted:credential>"}]
    assert cases[0]["redactions"] == ["/request/headers/0/value"]
    revision = read_revision(env["db"].execute_query, env["a"]["tenant"], contract["id"], 1)
    assert revision["message"] == "first"
    assert "s3cret" not in str(revision["cases"]) and "s3cret" not in str(cases)
    assert read_contract(env["db"].execute_query, env["a"]["tenant"], slug="checkout")["id"] == contract["id"]


def test_a_live_handle_is_taken_once_per_workspace(env: Dict[str, Any]) -> None:
    _create(env)
    with pytest.raises(ContractConflictError):
        _create(env)
    _create(env, "b")  # the same handle in another workspace


def test_the_database_refuses_a_reserved_handle(env: Dict[str, Any]) -> None:
    cursor = env["cursor"]
    with _refused(cursor, psycopg2.errors.CheckViolation):
        cursor.execute(
            "INSERT INTO apiome.contract (tenant_id, slug, name, project_id) VALUES (%s, 'settings', 'x', %s)",
            (env["a"]["tenant"], env["a"]["project"]),
        )


# ----------------------------------------------------------------------------------- cross-tenant


def test_another_workspaces_contract_is_never_found_listed_or_changed(env: Dict[str, Any]) -> None:
    contract = _create(env)
    db, other = env["db"], env["b"]["tenant"]
    with pytest.raises(ContractNotFoundError):
        read_contract(db.execute_query, other, slug="checkout")
    with pytest.raises(ContractNotFoundError):
        read_contract(db.execute_query, other, contract_id=contract["id"], include_deleted=True)
    assert list_cases(db.execute_query, other, contract["id"]) == []
    assert list_revisions(db.execute_query, other, contract["id"]) == []
    with pytest.raises(ContractNotFoundError):
        read_revision(db.execute_query, other, contract["id"], 1)
    with pytest.raises(ContractNotFoundError):
        save_cases(db, other, "checkout", [], actor=ACTOR, redact=strip_auth)
    with pytest.raises(ContractNotFoundError):
        update_contract(db, other, "checkout", {"name": "Mine"}, actor=ACTOR)
    with pytest.raises(ContractNotFoundError):
        delete_contract(db, other, "checkout", actor=ACTOR)
    delete_contract(db, env["a"]["tenant"], "checkout", actor=ACTOR)
    with pytest.raises(ContractNotFoundError):
        restore_contract(db, other, contract["id"], actor=ACTOR)


def test_the_store_refuses_a_binding_to_another_workspaces_rows(env: Dict[str, Any]) -> None:
    with pytest.raises(ContractInvalidError) as caught:
        create_contract(
            env["db"],
            env["a"]["tenant"],
            "checkout",
            ContractFields(name="Checkout", project_id=env["b"]["project"]),
            actor=ACTOR,
            redact=strip_auth,
        )
    assert caught.value.location == "project"
    _create(env)
    with pytest.raises(ContractInvalidError) as caught:
        update_contract(env["db"], env["a"]["tenant"], "checkout", {"project_id": env["b"]["project"]}, actor=ACTOR)
    assert caught.value.location == "project"
    with pytest.raises(ContractInvalidError) as caught:
        update_contract(env["db"], env["a"]["tenant"], "checkout", {"owner_team_id": "not-a-uuid"}, actor=ACTOR)
    assert caught.value.location == "owner_team"


def test_the_database_refuses_every_cross_tenant_key(env: Dict[str, Any]) -> None:
    cursor = env["cursor"]
    a, b = env["a"], env["b"]
    contract = _create(env)
    # A contract of tenant A bound to tenant B's project.
    with _refused(cursor, psycopg2.errors.ForeignKeyViolation):
        cursor.execute(
            "INSERT INTO apiome.contract (tenant_id, slug, name, project_id) VALUES (%s, 'x', 'x', %s)",
            (a["tenant"], b["project"]),
        )
    # A case and a revision of tenant B filed under tenant A's contract.
    with _refused(cursor, psycopg2.errors.ForeignKeyViolation):
        cursor.execute(
            "INSERT INTO apiome.contract_case (tenant_id, contract_id, position, name, exchange) "
            "VALUES (%s, %s, 1, 'x', '{}')",
            (b["tenant"], contract["id"]),
        )
    with _refused(cursor, psycopg2.errors.ForeignKeyViolation):
        cursor.execute(
            "INSERT INTO apiome.contract_revision (tenant_id, contract_id, number, cases, case_count, content_hash) "
            "VALUES (%s, %s, 9, '[]', 0, repeat('a', 64))",
            (b["tenant"], contract["id"]),
        )
    # Tenant B's team as tenant A's owner.
    cursor.execute(
        "INSERT INTO apiome.teams (tenant_id, slug, name) VALUES (%s, 'web', 'Web') RETURNING id::text AS id",
        (b["tenant"],),
    )
    team = cursor.fetchone()["id"]
    with _refused(cursor, psycopg2.errors.ForeignKeyViolation):
        cursor.execute("UPDATE apiome.contract SET owner_team_id = %s WHERE id = %s", (team, contract["id"]))


# ------------------------------------------------------------------------------------- revisions


def test_editing_cases_adds_a_revision_and_keeps_the_old_one_readable(env: Dict[str, Any]) -> None:
    db, tenant = env["db"], env["a"]["tenant"]
    contract = _create(env)
    first_hash = contract["revision"]["content_hash"]
    kept = list_cases(db.execute_query, tenant, contract["id"])[0]

    edited = {**_case("Get pet"), "id": kept["id"], "enabled": False}
    updated, created = save_cases(
        db,
        tenant,
        "checkout",
        [edited, _case("Missing pet", 404)],
        actor=ACTOR,
        redact=strip_auth,
        message="add 404",
        expected_hash=first_hash,
    )
    assert created is True
    assert updated["revision"]["number"] == 2 and updated["revision"]["case_count"] == 2
    assert updated["revision"]["content_hash"] != first_hash

    cases = list_cases(db.execute_query, tenant, contract["id"])
    assert [(c["name"], c["enabled"]) for c in cases] == [("Get pet", False), ("Missing pet", True)]
    assert cases[0]["id"] == kept["id"]

    old = read_revision(db.execute_query, tenant, contract["id"], 1)
    assert old["content_hash"].strip() == first_hash
    assert [(c["name"], c["enabled"]) for c in old["cases"]] == [("Get pet", True)]
    assert [r["number"] for r in list_revisions(db.execute_query, tenant, contract["id"])] == [2, 1]

    # The same cases again: nothing is written.
    again, created = save_cases(
        db, tenant, "checkout", [edited, _case("Missing pet", 404)], actor=ACTOR, redact=strip_auth
    )
    assert created is False and again["revision"]["number"] == 2

    # An edit made against revision 1 is stale now.
    with pytest.raises(ContractConflictError) as caught:
        save_cases(db, tenant, "checkout", [], actor=ACTOR, redact=strip_auth, expected_hash=first_hash)
    assert caught.value.current_hash == updated["revision"]["content_hash"]


def test_a_case_id_of_another_contract_is_refused(env: Dict[str, Any]) -> None:
    db, tenant = env["db"], env["a"]["tenant"]
    _create(env)
    other = _create(env, slug="orders")
    foreign = list_cases(db.execute_query, tenant, other["id"])[0]["id"]
    with pytest.raises(ContractInvalidError) as caught:
        save_cases(db, tenant, "checkout", [{**_case("x"), "id": foreign}], actor=ACTOR, redact=strip_auth)
    assert caught.value.location == "cases[0].id"


def test_settings_change_without_a_new_revision(env: Dict[str, Any]) -> None:
    db, tenant = env["db"], env["a"]["tenant"]
    _create(env)
    updated = update_contract(
        db, tenant, "checkout", {"version_policy": "every-version", "mode": "consumer", "labels": ["a"]}, actor=ACTOR
    )
    assert updated["version_policy"] == "every-version" and updated["mode"] == "consumer"
    assert updated["labels"] == ["a"] and updated["name"] == "Checkout"
    assert updated["revision"]["number"] == 1
    with pytest.raises(ContractInvalidError):
        update_contract(db, tenant, "checkout", {"slug": "renamed"}, actor=ACTOR)


def test_a_revision_is_write_once(env: Dict[str, Any]) -> None:
    contract = _create(env)
    cursor = env["cursor"]
    with _refused(cursor, psycopg2.errors.RestrictViolation):
        cursor.execute(
            "UPDATE apiome.contract_revision SET message = 'rewritten' WHERE contract_id = %s", (contract["id"],)
        )


def test_the_database_caps_a_contract_at_500_case_positions(env: Dict[str, Any]) -> None:
    contract = _create(env)
    cursor = env["cursor"]
    with _refused(cursor, psycopg2.errors.CheckViolation):
        cursor.execute(
            "INSERT INTO apiome.contract_case (tenant_id, contract_id, position, name, exchange) "
            "VALUES (%s, %s, 500, 'x', '{}')",
            (env["a"]["tenant"], contract["id"]),
        )
    with pytest.raises(ContractTooLargeError):
        save_cases(env["db"], env["a"]["tenant"], "checkout", [_case("x")] * 501, actor=ACTOR, redact=strip_auth)


# -------------------------------------------------------------------------------- project delete


def test_a_deleted_project_is_kept_as_the_binding(env: Dict[str, Any]) -> None:
    db, cursor, tenant = env["db"], env["cursor"], env["a"]
    contract = _create(env)
    cursor.execute("UPDATE apiome.projects SET deleted_at = now() WHERE id = %s", (tenant["project"],))
    after = read_contract(db.execute_query, tenant["tenant"], slug="checkout")
    assert after["binding"] == BINDING_PROJECT_DELETED
    assert after["project"] == {**contract["project"], "deleted": True}
    # Cases can still be edited; only a *new* binding must be live.
    save_cases(db, tenant["tenant"], "checkout", [_case("Other")], actor=ACTOR, redact=strip_auth)
    update_contract(db, tenant["tenant"], "checkout", {"name": "Renamed"}, actor=ACTOR)
    with pytest.raises(ContractInvalidError):
        create_contract(
            db,
            tenant["tenant"],
            "new",
            ContractFields(name="New", project_id=tenant["project"]),
            actor=ACTOR,
            redact=strip_auth,
        )


def test_a_permanent_project_delete_is_refused_while_a_contract_is_bound(env: Dict[str, Any]) -> None:
    db, cursor, tenant = env["db"], env["cursor"], env["a"]
    _create(env)
    cursor.execute("SAVEPOINT purge")
    with pytest.raises(ProjectDeleteBlocked) as caught:
        db.permanently_delete_project(tenant["project"], tenant["tenant"])
    cursor.execute("ROLLBACK TO SAVEPOINT purge")
    assert caught.value.table == "contract"
    assert read_contract(db.execute_query, tenant["tenant"], slug="checkout")["project"]["id"] == tenant["project"]


# ----------------------------------------------------------------------------- delete and restore


def test_a_soft_deleted_contract_restores_with_its_revisions(env: Dict[str, Any]) -> None:
    db, tenant = env["db"], env["a"]["tenant"]
    contract = _create(env)
    save_cases(db, tenant, "checkout", [_case("Second")], actor=ACTOR, redact=strip_auth)

    deleted = delete_contract(db, tenant, "checkout", actor=ACTOR, reason="replaced")
    assert deleted["deleted_at"] is not None and deleted["delete_reason"] == "replaced"
    with pytest.raises(ContractNotFoundError):
        read_contract(db.execute_query, tenant, slug="checkout")
    with pytest.raises(ContractNotFoundError):
        read_contract(db.execute_query, tenant, contract_id=contract["id"])

    restored = restore_contract(db, tenant, contract["id"], actor=ACTOR)
    assert restored["deleted_at"] is None and restored["revision"]["number"] == 2
    assert [r["number"] for r in list_revisions(db.execute_query, tenant, contract["id"])] == [2, 1]
    assert [c["name"] for c in list_cases(db.execute_query, tenant, contract["id"])] == ["Second"]
    with pytest.raises(ContractNotFoundError):
        restore_contract(db, tenant, contract["id"], actor=ACTOR)  # not deleted any more


def test_a_handle_taken_since_blocks_the_restore(env: Dict[str, Any]) -> None:
    db, tenant = env["db"], env["a"]["tenant"]
    old = _create(env)
    delete_contract(db, tenant, "checkout", actor=ACTOR)
    _create(env)  # the handle is free again
    with pytest.raises(ContractConflictError):
        restore_contract(db, tenant, old["id"], actor=ACTOR)
    delete_contract(db, tenant, "checkout", actor=ACTOR)
    assert restore_contract(db, tenant, old["id"], actor=ACTOR)["id"] == old["id"]
    with pytest.raises(ContractNotFoundError):
        restore_contract(db, tenant, "not-a-uuid", actor=ACTOR)
