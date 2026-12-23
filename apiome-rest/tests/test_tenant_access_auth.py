"""Tenant access checks: members, administrators, and JWT validation."""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from app.auth import (
    TWO_FACTOR_REQUIRED_CODE,
    normalize_user_id,
    resolve_jwt_tenant_access,
    validate_authentication,
    validate_user_tenant_access,
)
from app.authz_cache import AuthorizationContext
from app.database import Database
from app.two_factor_policy import DUE_AT_SQL

_TENANT_ID = "550e8400-e29b-41d4-a716-446655440000"
_USER_ID = "660e8400-e29b-41d4-a716-446655440001"
_TENANT_ROW = {
    "tenant_id": _TENANT_ID,
    "tenant_slug": "apis-guru",
    "tenant_name": "APIs Guru",
}


def test_normalize_user_id_accepts_uuid_string():
    assert normalize_user_id(_USER_ID) == _USER_ID


def test_normalize_user_id_rejects_garbage():
    assert normalize_user_id("not-a-uuid") is None


def _context(*, is_admin: bool = False, is_active_member: bool = False) -> AuthorizationContext:
    return AuthorizationContext(
        tenant_id=_TENANT_ID,
        tenant_slug="apis-guru",
        tenant_name="APIs Guru",
        tenant_active=True,
        user_id=_USER_ID,
        is_admin=is_admin,
        is_active_member=is_active_member,
    )


def test_validate_user_tenant_access_allows_admin_without_member_row():
    with patch("app.auth.db") as mdb:
        mdb.get_authorization_context.return_value = _context(is_admin=True)
        out = validate_user_tenant_access(_USER_ID, "apis-guru")
    assert out == _TENANT_ROW
    mdb.get_authorization_context.assert_called_once_with(_USER_ID, tenant_slug="apis-guru")


def test_validate_user_tenant_access_denies_when_no_membership():
    with patch("app.auth.db") as mdb:
        mdb.get_authorization_context.return_value = _context()
        assert validate_user_tenant_access(_USER_ID, "apis-guru") is None


def test_validate_authentication_returns_404_for_missing_tenant():
    from unittest.mock import MagicMock

    req = MagicMock()
    req.method = "GET"
    req.url.path = "/v1/projects/missing-tenant"
    with patch("app.auth.decode_jwt") as mjwt, patch("app.auth.db") as mdb:
        mjwt.return_value = {"user_id": _USER_ID, "sub": _USER_ID}
        mdb.get_authorization_context.return_value = None
        with pytest.raises(HTTPException) as exc:
            validate_authentication(
                req, "missing-tenant", authorization="Bearer token"
            )
    assert exc.value.status_code == 404


def test_validate_authentication_returns_403_when_not_member_or_admin():
    from unittest.mock import MagicMock

    req = MagicMock()
    req.method = "GET"
    req.url.path = "/v1/projects/apis-guru"
    with patch("app.auth.decode_jwt") as mjwt, patch("app.auth.db") as mdb:
        mjwt.return_value = {"user_id": _USER_ID, "sub": _USER_ID}
        mdb.get_authorization_context.return_value = _context()
        with pytest.raises(HTTPException) as exc:
            validate_authentication(
                req, "apis-guru", authorization="Bearer token"
            )
    assert exc.value.status_code == 403
    assert "apis-guru" in str(exc.value.detail)


def test_user_has_tenant_access_checks_admin_table():
    from app.database import db

    with patch.object(db, "execute_query", side_effect=[[], [{"?column?": 1}]]):
        assert db.user_has_tenant_access(_USER_ID, _TENANT_ID) is True


# ── RCU-21 (#7825): the workspace two-factor requirement is enforced in tenant authorization ──

def _context_due(due_at, *, is_admin: bool = False, is_active_member: bool = True) -> AuthorizationContext:
    """A context whose user owes two-factor by ``due_at`` (``None``: owes nothing)."""
    return AuthorizationContext(
        tenant_id=_TENANT_ID,
        tenant_slug="apis-guru",
        tenant_name="APIs Guru",
        tenant_active=True,
        user_id=_USER_ID,
        is_admin=is_admin,
        is_active_member=is_active_member,
        two_factor_due_at=due_at,
    )


def _past() -> datetime:
    return datetime.now(timezone.utc) - timedelta(days=1)


def _future() -> datetime:
    return datetime.now(timezone.utc) + timedelta(days=3)


@pytest.mark.parametrize(
    "is_admin,is_active_member",
    [(False, True), (True, False)],
    ids=["member", "administrator-without-member-row"],
)
def test_jwt_tenant_access_refuses_a_two_factor_overdue_user(is_admin, is_active_member):
    with patch("app.auth.db") as mdb:
        mdb.get_authorization_context.return_value = _context_due(
            _past(), is_admin=is_admin, is_active_member=is_active_member
        )
        with pytest.raises(HTTPException) as exc:
            resolve_jwt_tenant_access(_USER_ID, "apis-guru")
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == TWO_FACTOR_REQUIRED_CODE


@pytest.mark.parametrize("due_at", [None, "grace"], ids=["nothing-owed", "inside-grace"])
def test_jwt_tenant_access_allows_a_user_who_is_not_overdue(due_at):
    with patch("app.auth.db") as mdb:
        mdb.get_authorization_context.return_value = _context_due(_future() if due_at else None)
        assert resolve_jwt_tenant_access(_USER_ID, "apis-guru") == _TENANT_ROW


def test_jwt_tenant_access_wrong_tenant_is_still_access_denied_not_two_factor():
    with patch("app.auth.db") as mdb:
        mdb.get_authorization_context.return_value = _context_due(_past(), is_active_member=False)
        with pytest.raises(HTTPException) as exc:
            resolve_jwt_tenant_access(_USER_ID, "apis-guru")
    assert exc.value.status_code == 403
    assert "does not have access" in str(exc.value.detail)


def test_validate_authentication_refuses_an_overdue_session_bearer():
    req = MagicMock()
    req.method = "GET"
    req.url.path = "/v1/projects/apis-guru"
    with patch("app.auth.decode_jwt") as mjwt, patch("app.auth.db") as mdb:
        mjwt.return_value = {"user_id": _USER_ID, "sub": _USER_ID}
        mdb.get_authorization_context.return_value = _context_due(_past())
        with pytest.raises(HTTPException) as exc:
            validate_authentication(req, "apis-guru", authorization="Bearer token")
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == TWO_FACTOR_REQUIRED_CODE


def test_validate_authentication_api_keys_are_unaffected_by_the_requirement():
    req = MagicMock()
    req.method = "GET"
    req.url.path = "/v1/projects/apis-guru"
    with patch("app.auth.db") as mdb:
        mdb.validate_api_key.return_value = {
            **_TENANT_ROW,
            "created_by_user_id": _USER_ID,
            "scopes": ["*"],
        }
        out = validate_authentication(req, "apis-guru", authorization=None, x_api_key="ak_test")
    assert out["auth_method"] == "api_key"
    mdb.get_authorization_context.assert_not_called()


def test_signed_out_is_still_401():
    req = MagicMock()
    req.method = "GET"
    req.url.path = "/v1/projects/apis-guru"
    with pytest.raises(HTTPException) as exc:
        validate_authentication(req, "apis-guru", authorization=None, x_api_key=None)
    assert exc.value.status_code == 401


def test_two_factor_overdue_compares_the_deadline_with_now():
    now = datetime(2026, 10, 23, 12, tzinfo=timezone.utc)
    assert not _context_due(None).two_factor_overdue(now)
    assert not _context_due(now + timedelta(seconds=1)).two_factor_overdue(now)
    assert _context_due(now).two_factor_overdue(now)
    # A naive timestamp is UTC; an ISO string (a test double's row) is parsed.
    assert _context_due(datetime(2026, 10, 22)).two_factor_overdue(now)
    assert _context_due("2026-10-22T12:00:00Z").two_factor_overdue(now)


def test_authorization_context_sql_reads_the_requirement_for_members_and_administrators():
    sql = " ".join(Database._AUTHORIZATION_CONTEXT_SQL.split())
    assert "AS two_factor_due_at" in sql
    assert "apiome.tenant_users mu" in sql and "mu.status = 'active'" in sql
    assert "apiome.tenant_administrators ma" in sql
    assert 'NOT COALESCE(u."twoFactorEnabled", FALSE)' in sql
    assert "tn.deleted_at IS NULL AND tn.enabled" in sql
    # The deadline is the policy's own (DUE_AT_SQL's THEN branch).
    expression = DUE_AT_SQL.split(" THEN ", 1)[1].rsplit(" END", 1)[0]
    assert expression in sql


def test_get_authorization_context_carries_the_deadline():
    db = Database.__new__(Database)
    due = datetime(2026, 10, 20, 12, tzinfo=timezone.utc)
    db.execute_query = MagicMock(
        return_value=[
            {
                "tenant_id": _TENANT_ID,
                "tenant_slug": "apis-guru",
                "tenant_name": "APIs Guru",
                "tenant_active": True,
                "is_admin": False,
                "is_active_member": True,
                "permissions": [],
                "two_factor_due_at": due,
            }
        ]
    )
    with patch("app.database.authz_cache.resolve", side_effect=lambda _key, load: load()):
        ctx = db.get_authorization_context(_USER_ID, tenant_slug="apis-guru")
    assert ctx.two_factor_due_at == due
