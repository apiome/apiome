"""Tenant administrator grant / revoke and offboarding, against Postgres — #7807.

What only the real schema can prove:

* offboarding a member drops their membership, role assignment and administrator row together,
  so someone removed and added back does not regain their old role or administrator flag;
* the tenant's only administrator can be neither offboarded nor have the flag revoked;
* granting the flag never creates a membership (that is the seat-gated invite's job), and
  granting it twice leaves one row.

Runs inside one always-rolled-back transaction. Skipped when no database is reachable.
"""

from __future__ import annotations

import uuid
from typing import Any, Dict

import pytest

from app.database import LastTenantAdministratorError
from tests.test_authz_context_db import _member, _role_id, _user, tx  # noqa: F401  (tx is a fixture)

pytestmark = pytest.mark.requires_db


@pytest.fixture
def tenant(tx) -> Dict[str, Any]:  # noqa: F811  (the imported fixture)
    """A tenant with one administrator (also a member) and one plain member holding Viewer."""
    db, cursor = tx
    suffix = uuid.uuid4().hex[:10]
    cursor.execute(
        "INSERT INTO apiome.tenants (name, slug) VALUES (%s, %s) RETURNING id::text AS id",
        (f"admins {suffix}", f"admins-{suffix}"),
    )
    tid = cursor.fetchone()["id"]
    cursor.execute("SELECT apiome.seed_builtin_roles(%s::uuid)", (tid,))
    admin, member = _user(cursor), _user(cursor)
    _member(cursor, tid, admin)
    _member(cursor, tid, member, role_id=_role_id(cursor, tid, "viewer"))
    cursor.execute(
        "INSERT INTO apiome.tenant_administrators (tenant_id, user_id) VALUES (%s::uuid, %s::uuid)",
        (tid, admin),
    )
    return {"db": db, "cursor": cursor, "tid": tid, "admin": admin, "member": member}


def _count(cursor: Any, table: str, tid: str, uid: str) -> int:
    cursor.execute(
        f"SELECT count(*) AS n FROM apiome.{table} WHERE tenant_id = %s::uuid AND user_id = %s::uuid",
        (tid, uid),
    )
    return int(cursor.fetchone()["n"])


def test_offboarding_drops_membership_role_and_administrator_row(tenant) -> None:
    db, cursor, tid, member = tenant["db"], tenant["cursor"], tenant["tid"], tenant["member"]
    assert db.grant_tenant_administrator(tid, member) is True

    assert db.remove_member(tid, member) == 2

    for table in ("tenant_users", "tenant_user_roles", "tenant_administrators"):
        assert _count(cursor, table, tid, member) == 0, table


def test_the_only_administrator_cannot_be_offboarded(tenant) -> None:
    db, cursor, tid, admin = tenant["db"], tenant["cursor"], tenant["tid"], tenant["admin"]
    with pytest.raises(LastTenantAdministratorError):
        db.remove_member(tid, admin)
    assert _count(cursor, "tenant_users", tid, admin) == 1
    assert _count(cursor, "tenant_administrators", tid, admin) == 1


def test_an_administrator_can_be_offboarded_while_another_remains(tenant) -> None:
    db, cursor, tid, admin, member = (
        tenant["db"], tenant["cursor"], tenant["tid"], tenant["admin"], tenant["member"],
    )
    db.grant_tenant_administrator(tid, member)
    assert db.remove_member(tid, admin) == 2  # the membership and the administrator row
    assert _count(cursor, "tenant_administrators", tid, admin) == 0


def test_a_legacy_administrator_without_a_membership_row_counts_as_removed(tenant) -> None:
    db, cursor, tid = tenant["db"], tenant["cursor"], tenant["tid"]
    legacy = _user(cursor)
    cursor.execute(
        "INSERT INTO apiome.tenant_administrators (tenant_id, user_id) VALUES (%s::uuid, %s::uuid)",
        (tid, legacy),
    )
    assert db.remove_member(tid, legacy) == 1
    assert _count(cursor, "tenant_administrators", tid, legacy) == 0


def test_the_only_administrator_cannot_lose_the_flag(tenant) -> None:
    db, cursor, tid, admin = tenant["db"], tenant["cursor"], tenant["tid"], tenant["admin"]
    with pytest.raises(LastTenantAdministratorError):
        db.revoke_tenant_administrator(tid, admin)
    assert _count(cursor, "tenant_administrators", tid, admin) == 1


def test_revoking_keeps_the_membership(tenant) -> None:
    db, cursor, tid, member = tenant["db"], tenant["cursor"], tenant["tid"], tenant["member"]
    db.grant_tenant_administrator(tid, member)
    assert db.revoke_tenant_administrator(tid, member) is True
    assert _count(cursor, "tenant_administrators", tid, member) == 0
    assert _count(cursor, "tenant_users", tid, member) == 1


def test_revoking_a_non_administrator_changes_nothing(tenant) -> None:
    db, tid, member = tenant["db"], tenant["tid"], tenant["member"]
    assert db.revoke_tenant_administrator(tid, member) is False


def test_granting_is_idempotent(tenant) -> None:
    db, cursor, tid, member = tenant["db"], tenant["cursor"], tenant["tid"], tenant["member"]
    assert db.grant_tenant_administrator(tid, member) is True
    assert db.grant_tenant_administrator(tid, member) is False
    assert _count(cursor, "tenant_administrators", tid, member) == 1


def test_granting_never_creates_a_membership(tenant) -> None:
    db, cursor, tid = tenant["db"], tenant["cursor"], tenant["tid"]
    stranger = _user(cursor)
    assert db.grant_tenant_administrator(tid, stranger) is None
    assert _count(cursor, "tenant_users", tid, stranger) == 0
    assert _count(cursor, "tenant_administrators", tid, stranger) == 0
