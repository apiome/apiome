"""Contract badges — SCT-7.3 (#7414): who may read one, what it draws, and how it is cached."""

from __future__ import annotations

from typing import Any, Dict, List, Optional
from unittest.mock import patch
from xml.etree import ElementTree

import pytest
from fastapi.testclient import TestClient

from app import contract_badge, contract_badge_routes
from app.auth import validate_authentication
from app.contract_badge import badge_shields, badge_svg, badge_token, read_badge_status
from app.contract_store import ContractNotFoundError
from app.main import app

client = TestClient(app)

TENANT, CONTRACT = "00000000-0000-4000-8000-0000000000f1", "00000000-0000-4000-8000-0000000000c1"
BASE = "/v1/browse/tenants/acme/projects/payments/contract-badges/secret-deal"


class _Db:
    """The two reads behind a badge."""

    def __init__(self, *, public: bool, verdict: Optional[str] = "passed", exists: bool = True) -> None:
        self.public, self.verdict, self.exists = public, verdict, exists
        self.trusted: List[bool] = []

    def execute_query(self, sql: str, params: Any) -> List[Dict[str, Any]]:
        if "AS public" in sql:
            return [{"id": CONTRACT, "tenant_id": TENANT, "public": self.public}] if self.exists else []
        self.trusted.append(params[0])
        return [{"verdict": self.verdict}] if self.verdict else []


def test_the_token_is_one_contracts_own() -> None:
    token = badge_token(TENANT, CONTRACT, key=b"k")
    assert len(token) == 32 and token == badge_token(TENANT, CONTRACT.upper(), key=b"k")
    assert token != badge_token(TENANT, TENANT, key=b"k") != badge_token(TENANT, TENANT, key=b"other")


def test_a_public_contract_answers_anyone_against_the_latest_public_version() -> None:
    db = _Db(public=True)
    assert read_badge_status(db, "acme", "payments", "x") == "passed"
    assert db.trusted == [False]


def test_a_private_contract_needs_its_token() -> None:
    db = _Db(public=False, verdict="failed")
    for token in (None, "", "wrong", "é", badge_token(TENANT, TENANT)):
        assert read_badge_status(db, "acme", "payments", "x", token) is None
    assert db.trusted == [], "nothing more is read for a refused reader"
    assert read_badge_status(db, "acme", "payments", "x", badge_token(TENANT, CONTRACT)) == "failed"
    assert db.trusted == [True]


def test_no_run_against_the_latest_version_is_unknown() -> None:
    assert read_badge_status(_Db(public=True, verdict=None), "acme", "payments", "x") == "unknown"
    assert read_badge_status(_Db(public=True, exists=False), "acme", "payments", "x") is None


@pytest.mark.parametrize(
    ("status", "colour"),
    [("passed", "#2ea44f"), ("failed", "#d1242f"), ("unchecked", "#8b949e"), ("unknown", "#8b949e")],
)
def test_the_svg_says_contract_and_the_word(status: str, colour: str) -> None:
    svg = badge_svg('a"<b>', status)
    root = ElementTree.fromstring(svg)
    assert root.attrib["aria-label"] == f'contract: a"<b>: {status}' and colour in svg
    assert badge_shields("pets", status)["message"] == status


def test_a_private_badge_without_a_token_names_nothing() -> None:
    """The acceptance criterion: private, unknown and wrong-token answers are the same 404."""
    answers = set()
    for db in (_Db(public=False), _Db(public=False, exists=False)):
        with patch.object(contract_badge_routes, "db", db):
            for file in ("badge.svg", "shields.json"):
                for query in ("", "?token=wrong"):
                    response = client.get(f"{BASE}/{file}{query}")
                    assert "secret-deal" not in response.text
                    answers.add((response.status_code, response.json()["detail"], response.headers["Cache-Control"]))
    assert answers == {(404, "No contract badge found.", "no-store")}


def test_badges_are_cached_and_revalidated() -> None:
    with patch.object(contract_badge_routes, "db", _Db(public=True)):
        response = client.get(f"{BASE}/badge.svg")
        assert response.status_code == 200 and response.headers["content-type"].startswith("image/svg+xml")
        assert response.headers["Cache-Control"] == "public, max-age=300"
        again = client.get(f"{BASE}/badge.svg", headers={"If-None-Match": f'"x", W/{response.headers["ETag"]}'})
        assert again.status_code == 304 and again.content == b""
        shields = client.get(f"{BASE}/shields.json")
        assert shields.json()["color"] == "brightgreen" and shields.headers["ETag"] != response.headers["ETag"]
    with patch.object(contract_badge_routes, "db", _Db(public=False)):
        private = client.get(f"{BASE}/badge.svg", params={"token": badge_token(TENANT, CONTRACT)})
        assert private.status_code == 200 and private.headers["Cache-Control"] == "private, max-age=300"


# ---------------------------------------------------------------------------------- the member's read


@pytest.fixture
def member(monkeypatch: pytest.MonkeyPatch) -> Any:
    """A signed-in member; ``state`` is the contract the store finds."""
    state: Dict[str, Any] = {
        "contract": {"id": CONTRACT, "slug": "pets", "project": {"id": "p", "slug": "payments", "deleted": False}}
    }

    def read(*_: Any, **__: Any) -> Dict[str, Any]:
        if state["contract"] is None:
            raise ContractNotFoundError("no")
        return state["contract"]

    app.dependency_overrides[validate_authentication] = lambda: {"tenant_id": TENANT}
    monkeypatch.setattr(contract_badge_routes, "enforce_permission", lambda *a, **k: "user")
    monkeypatch.setattr(contract_badge_routes, "read_contract", read)
    yield state
    app.dependency_overrides.pop(validate_authentication, None)


def test_a_member_reads_the_badges_addresses(member: Dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    path = "/v1/tenants/acme/contracts/pets/badge"
    with patch.object(contract_badge_routes, "db", _Db(public=False, verdict="failed")):
        private = client.get(path).json()
    token = badge_token(TENANT, CONTRACT)
    assert private["public"] is False and private["status"] == "failed"
    assert private["svg_url"].endswith(f"/projects/payments/contract-badges/pets/badge.svg?token={token}")
    assert private["markdown"] == f"![contract]({private['svg_url']})"
    with patch.object(contract_badge_routes, "db", _Db(public=True)):
        public = client.get(path).json()
    assert public["public"] is True and "token" not in public["svg_url"] + public["shields_url"]


def test_a_missing_contract_or_project_has_no_badge(member: Dict[str, Any]) -> None:
    path = "/v1/tenants/acme/contracts/pets/badge"
    member["contract"] = {**member["contract"], "project": {"id": "p", "slug": "payments", "deleted": True}}
    assert client.get(path).status_code == 404
    member["contract"] = None
    assert client.get(path).status_code == 404


def test_the_signing_key_is_not_the_jwt_secret() -> None:
    from app.config import settings

    assert settings.effective_contract_badge_key != settings.effective_jwt_secret.encode()
    assert contract_badge.badge_token(TENANT, CONTRACT) == badge_token(
        TENANT, CONTRACT, key=settings.effective_contract_badge_key
    )
