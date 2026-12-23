"""The admin session revocation lookup against a real database (RCU-8, #7812).

``app.admin_session.is_admin_session_revoked`` reads ``apiome.admin_session_revocations`` (V494),
which the admin console writes when an operator signs out. These tests run the real query: a
signed-out ``jti`` is reported revoked, any other is not, and a verified token whose ``jti`` has a row
is refused by :func:`verify_admin_session_token` — the copied ``X-Admin-Session`` case.

Needs a database migrated to V494 (``requires_db``); rows are removed after each test.
"""

from __future__ import annotations

import base64
import hmac
import json
import uuid
from hashlib import sha256
from typing import Iterator, List

import psycopg2
import pytest

from app.admin_session import is_admin_session_revoked, verify_admin_session_token
from app.config import settings
from app.database import db

pytestmark = pytest.mark.requires_db

_SECRET = "revocation-db-test-secret"
_NOW = 1_700_000_000_000
_MAX_AGE_MS = 8 * 60 * 60 * 1000


def _b64url(raw: bytes) -> str:
    """Unpadded base64url, as the UI's ``Buffer.toString('base64url')`` emits."""
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _mint(jti: str) -> str:
    """Mint a version 2 admin session token for ``jti`` under the test secret."""
    payload = {"v": 2, "sub": "admin", "jti": jti, "iat": _NOW, "exp": _NOW + _MAX_AGE_MS}
    encoded = _b64url(json.dumps(payload).encode())
    sig = _b64url(hmac.new(_SECRET.encode(), encoded.encode(), sha256).digest())
    return f"{encoded}.{sig}"


def _skip_without_revocations_table() -> None:
    """Skip the calling test when no database is reachable, or it is not migrated to V494.

    The REST suite runs without PostgreSQL (``DATABASE_URL`` empty in CI), so a ``requires_db``
    test must skip there rather than fail on the connection (REL-2, #8082).
    """
    try:
        conn = psycopg2.connect(settings.effective_database_url, connect_timeout=3)
    except psycopg2.OperationalError:
        pytest.skip("no database reachable")
    try:
        with conn.cursor() as probe:
            probe.execute("SELECT to_regclass('apiome.admin_session_revocations')")
            migrated = probe.fetchone()[0] is not None
    finally:
        conn.close()
    if not migrated:
        pytest.skip("V494 not applied")


@pytest.fixture
def signed_out(monkeypatch) -> Iterator[List[str]]:
    """Configure the signing secret; yield a list of jtis to write as signed out, deleted afterwards."""
    _skip_without_revocations_table()
    monkeypatch.setattr(settings, "admin_session_secret", _SECRET)
    monkeypatch.setattr(settings, "admin_password", None)
    jtis: List[str] = []
    yield jtis
    for jti in jtis:
        db.execute_query(
            "DELETE FROM apiome.admin_session_revocations WHERE jti = %s RETURNING jti", (jti,)
        )


def _sign_out(jtis: List[str], jti: str) -> None:
    """Write ``jti`` the way the console's sign-out does."""
    jtis.append(jti)
    db.execute_query(
        """INSERT INTO apiome.admin_session_revocations (jti, expires_at)
           VALUES (%s, now() + interval '8 hours') ON CONFLICT (jti) DO NOTHING RETURNING jti""",
        (jti,),
    )


def test_signed_out_jti_is_revoked_and_others_are_not(signed_out):
    """The lookup finds the signed-out session and only that one."""
    gone = str(uuid.uuid4())
    live = str(uuid.uuid4())
    _sign_out(signed_out, gone)
    assert is_admin_session_revoked(gone) is True
    assert is_admin_session_revoked(live) is False


def test_copied_token_refused_after_sign_out(signed_out):
    """A token that verified before sign-out is refused after it (signed-out guard)."""
    jti = str(uuid.uuid4())
    token = _mint(jti)
    assert verify_admin_session_token(token, now_ms=_NOW) is True
    _sign_out(signed_out, jti)
    assert verify_admin_session_token(token, now_ms=_NOW) is False
