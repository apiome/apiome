"""``GET /v1/onboarding/slug-availability`` and ``POST /v1/onboarding/oauth-signup`` (RCU-24, #7828).

Route tests mock the db singleton. The ``requires_db`` tests run the real statements on one connection
that is rolled back, and prove the point of the ticket: a refused slug leaves no account behind.
"""

import uuid
from datetime import datetime, timezone
from unittest.mock import patch

import psycopg2
import pytest
from fastapi.testclient import TestClient
from psycopg2.extras import RealDictCursor

from app.auth import validate_session_credentials
from app.config import settings
from app.database import (
    Database,
    SignupAccountConflictError,
    SignupSessionExpiredError,
    TenantSlugConflictError,
)
from app.main import app

client = TestClient(app)

_USER_ID = "660e8400-e29b-41d4-a716-446655440001"
_PENDING_ID = "0c6f3a52-5d0e-4a4b-9a52-6c1f8e0a0020"
_TENANT_ROW = {
    "id": "550e8400-e29b-41d4-a716-446655440000",
    "name": "Acme Corp",
    "slug": "acme-corp",
    "created_at": datetime(2026, 12, 26, 12, 0, 0),
}
_BODY = {
    "pending_id": _PENDING_ID,
    "name": " Ada ",
    "organization_name": " Acme Corp ",
    "username": "ada",
    "email_verified": True,
}


@pytest.fixture(autouse=True)
def _jwt_session():
    app.dependency_overrides[validate_session_credentials] = lambda: {"auth_method": "jwt", "user_id": _USER_ID}
    yield
    app.dependency_overrides.pop(validate_session_credentials, None)


def _calls():
    """Both routes, as a caller reaches them."""
    return (
        client.get("/v1/onboarding/slug-availability", params={"slug": "acme"}),
        client.post("/v1/onboarding/oauth-signup", json=_BODY),
    )


# ---- who may call -----------------------------------------------------------


def test_signed_out_is_refused():
    app.dependency_overrides.pop(validate_session_credentials, None)
    with patch("app.onboarding_routes.db") as mdb:
        assert [r.status_code for r in _calls()] == [401, 401]
    mdb.tenant_slug_taken.assert_not_called()
    mdb.provision_oauth_signup.assert_not_called()


@pytest.mark.parametrize(
    "session, status",
    [
        ({"auth_method": "api_key", "user_id": _USER_ID, "tenant_id": _TENANT_ROW["id"]}, 403),
        ({"auth_method": "jwt", "user_id": "not-a-uuid"}, 401),
    ],
)
def test_api_keys_and_sessions_without_a_user_are_refused(session, status):
    app.dependency_overrides[validate_session_credentials] = lambda: session
    with patch("app.onboarding_routes.db") as mdb:
        assert [r.status_code for r in _calls()] == [status, status]
    mdb.tenant_slug_taken.assert_not_called()
    mdb.provision_oauth_signup.assert_not_called()


# ---- slug availability ------------------------------------------------------


@pytest.mark.parametrize("taken", [True, False])
def test_slug_availability_normalizes_and_answers_one_bit(taken):
    with patch("app.onboarding_routes.db") as mdb:
        mdb.tenant_slug_taken.return_value = taken
        r = client.get("/v1/onboarding/slug-availability", params={"slug": "  Acme-Corp "})
    assert r.status_code == 200
    assert r.json() == {"slug": "acme-corp", "available": not taken}
    mdb.tenant_slug_taken.assert_called_once_with("acme-corp")


@pytest.mark.parametrize("slug", ["not a slug!", "me", ""])
def test_slug_availability_refuses_an_invalid_slug(slug):
    with patch("app.onboarding_routes.db") as mdb:
        r = client.get("/v1/onboarding/slug-availability", params={"slug": slug})
    assert r.status_code == 400
    mdb.tenant_slug_taken.assert_not_called()


def test_slug_checks_do_not_spend_the_sign_up_budget():
    # The form checks as the person types; more checks than the auth budget allows must not block it.
    with patch("app.onboarding_routes.db") as mdb:
        mdb.tenant_slug_taken.return_value = False
        statuses = {
            client.get("/v1/onboarding/slug-availability", params={"slug": f"acme-{n}"}).status_code
            for n in range(settings.auth_rate_limit_ip_per_minute + 1)
        }
    assert statuses == {200}


# ---- provider sign-up: route ------------------------------------------------


def test_oauth_signup_creates_everything_as_the_caller():
    with patch("app.onboarding_routes.db") as mdb:
        mdb.provision_oauth_signup.return_value = dict(_TENANT_ROW)
        mdb.provision_sample_project.side_effect = RuntimeError("seed failed")  # best-effort
        r = client.post("/v1/onboarding/oauth-signup", json=_BODY)
    assert r.status_code == 201
    assert r.json()["tenant"]["slug"] == "acme-corp"
    assert r.json()["sample_project_id"] is None
    mdb.provision_oauth_signup.assert_called_once_with(
        _USER_ID, _PENDING_ID, "Ada", "Acme Corp", "acme-corp",
        username="ada", email_verified=True, token_expires_at=None, profile_data=None,
    )


@pytest.mark.parametrize(
    "error, status, code",
    [
        (SignupSessionExpiredError("gone"), 404, "signup-session-expired"),
        (SignupAccountConflictError("exists"), 409, "signup-account-exists"),
        (TenantSlugConflictError("taken"), 409, "tenant-slug-taken"),
    ],
)
def test_oauth_signup_refusals_are_structured(error, status, code):
    with patch("app.onboarding_routes.db") as mdb:
        mdb.provision_oauth_signup.side_effect = error
        r = client.post("/v1/onboarding/oauth-signup", json=_BODY)
    assert (r.status_code, r.json()["detail"]["code"]) == (status, code)
    mdb.provision_sample_project.assert_not_called()


def test_a_pending_id_that_is_no_uuid_is_an_expired_sign_up_not_an_error():
    with patch("app.onboarding_routes.db") as mdb:
        r = client.post("/v1/onboarding/oauth-signup", json={**_BODY, "pending_id": "abc"})
    assert (r.status_code, r.json()["detail"]["code"]) == (404, "signup-session-expired")
    mdb.provision_oauth_signup.assert_not_called()


@pytest.mark.parametrize("change", [{"name": " "}, {"organization_name": " "}, {"slug": "not a slug!"}])
def test_oauth_signup_validates_before_touching_the_database(change):
    with patch("app.onboarding_routes.db") as mdb:
        r = client.post("/v1/onboarding/oauth-signup", json={**_BODY, **change})
    assert r.status_code == 400
    mdb.provision_oauth_signup.assert_not_called()


# ---- provider sign-up: the transaction, on a real database ------------------


class _Savepoint:
    """A connection whose commit and rollback stay inside the test's own transaction."""

    def __init__(self, conn):
        self._conn = conn
        self.autocommit = False
        self._mark()

    def _mark(self):
        with self._conn.cursor() as cursor:
            cursor.execute("SAVEPOINT signup")

    def cursor(self, *args, **kwargs):
        return self._conn.cursor(*args, **kwargs)

    def commit(self):
        self._mark()

    def rollback(self):
        with self._conn.cursor() as cursor:
            cursor.execute("ROLLBACK TO SAVEPOINT signup")


@pytest.fixture
def signup_db():
    """A database whose writes are undone, and a one-statement query helper."""
    try:
        conn = psycopg2.connect(settings.effective_database_url, cursor_factory=RealDictCursor, connect_timeout=3)
    except psycopg2.OperationalError:
        pytest.skip("no database reachable")

    def query(sql, params=()):
        with conn.cursor() as cursor:
            cursor.execute(sql, params)
            return [dict(row) for row in cursor.fetchall()]

    try:
        if query("SELECT to_regclass('apiome.oauth_signup_pending') AS t")[0]["t"] is None:
            pytest.skip("database not migrated")
        database = Database()
        wrapped = _Savepoint(conn)
        database.connect = lambda: wrapped  # type: ignore[method-assign]
        database._begin_tx = lambda _conn: False  # type: ignore[method-assign]
        database.execute_query = query  # type: ignore[method-assign]
        yield database, query, wrapped.commit
    finally:
        conn.rollback()
        conn.close()


def _pending(query, email, *, expires="1 hour"):
    """A pending GitHub sign-up; returns its id and the provider's account id."""
    account_id = f"gh-{uuid.uuid4().hex}"
    row = query(
        "INSERT INTO apiome.oauth_signup_pending (provider, provider_account_id, email, account_json, expires_at) "
        "VALUES ('github', %s, %s, %s, CURRENT_TIMESTAMP + %s::interval) RETURNING id::text AS id",
        (account_id, email, '{"access_token": "enc:v1:1:c2VhbGVk", "refresh_token": "plain"}', expires),
    )
    return row[0]["id"], account_id


def _accounts(query, email):
    return query("SELECT id::text AS id FROM apiome.users WHERE email = %s OR deleted_email = %s", (email, email))


@pytest.mark.requires_db
def test_sign_up_creates_account_identity_and_workspace(signup_db):
    database, query, keep = signup_db
    tag = uuid.uuid4().hex[:10]
    email, user_id = f"rcu24-{tag}@example.com", str(uuid.uuid4())
    pending_id, account_id = _pending(query, f" RCU24-{tag}@Example.com ")
    keep()

    tenant = database.provision_oauth_signup(
        user_id, pending_id, "Ada", "RCU 24", f"rcu24-{tag}", username="ada", email_verified=True,
        token_expires_at=datetime(2027, 1, 1, tzinfo=timezone.utc), profile_data={"name": "Ada"},
    )

    assert query("SELECT email, password, verified, enabled FROM apiome.users WHERE id = %s", (user_id,)) == [
        {"email": email, "password": "", "verified": True, "enabled": True}
    ]
    identity = query("SELECT * FROM apiome.external_auth_providers WHERE user_id = %s", (user_id,))[0]
    assert (identity["provider"], identity["provider_user_id"], identity["email_verified"]) == (
        "github", account_id, True,
    )
    # A sealed token is copied as it is; anything else is never stored.
    assert (identity["access_token"], identity["refresh_token"]) == ("enc:v1:1:c2VhbGVk", None)
    assert query('SELECT "providerId", "accountId" FROM apiome.account WHERE "userId" = %s', (user_id,)) == [
        {"providerId": "github", "accountId": account_id}
    ]
    assert query(
        "SELECT r.slug FROM apiome.tenant_user_roles m JOIN apiome.roles r ON r.id = m.role_id "
        "WHERE m.tenant_id = %s AND m.user_id = %s",
        (tenant["id"], user_id),
    ) == [{"slug": "owner"}]

    # The sign-up is used up.
    with pytest.raises(SignupSessionExpiredError):
        database.provision_oauth_signup(str(uuid.uuid4()), pending_id, "Ada", "Again", f"rcu24-b-{tag}")


@pytest.mark.requires_db
@pytest.mark.parametrize("deleted", [False, True])
def test_a_taken_slug_leaves_no_account_and_keeps_the_sign_up(signup_db, deleted):
    database, query, keep = signup_db
    tag = uuid.uuid4().hex[:10]
    slug, email = f"rcu24-{tag}", f"rcu24-{tag}@example.com"
    query(
        "INSERT INTO apiome.tenants (name, slug, deleted_at) "
        "VALUES ('Held', %s, CASE WHEN %s THEN CURRENT_TIMESTAMP END) RETURNING id",
        (slug, deleted),
    )
    pending_id, _ = _pending(query, email)
    keep()

    # The check and the sign-up agree, for a deleted workspace too.
    assert database.tenant_slug_taken(slug) is True
    with pytest.raises(TenantSlugConflictError):
        database.provision_oauth_signup(str(uuid.uuid4()), pending_id, "Ada", "RCU 24", slug)
    assert _accounts(query, email) == []

    # The same sign-up works once the slug is changed.
    assert database.tenant_slug_taken(f"{slug}-2") is False
    database.provision_oauth_signup(str(uuid.uuid4()), pending_id, "Ada", "RCU 24", f"{slug}-2")
    assert len(_accounts(query, email)) == 1


@pytest.mark.requires_db
def test_an_existing_account_and_an_expired_sign_up_are_refused(signup_db):
    database, query, keep = signup_db
    tag = uuid.uuid4().hex[:10]
    email = f"rcu24-{tag}@example.com"
    holder = query(
        "INSERT INTO apiome.users (name, email, password) VALUES ('Ada', %s, '!') RETURNING id::text AS id", (email,)
    )[0]["id"]
    same_email, _ = _pending(query, email)
    other_email, _ = _pending(query, f"other-{email}")
    expired, _ = _pending(query, f"late-{email}", expires="-1 minute")
    keep()

    with pytest.raises(SignupAccountConflictError):
        database.provision_oauth_signup(str(uuid.uuid4()), same_email, "Ada", "RCU 24", f"rcu24-{tag}")
    # A signed-in user cannot finish somebody else's sign-up with their own session.
    with pytest.raises(SignupAccountConflictError):
        database.provision_oauth_signup(holder, other_email, "Ada", "RCU 24", f"rcu24-{tag}")
    with pytest.raises(SignupSessionExpiredError):
        database.provision_oauth_signup(str(uuid.uuid4()), expired, "Ada", "RCU 24", f"rcu24-{tag}")
    assert database.tenant_slug_taken(f"rcu24-{tag}") is False
