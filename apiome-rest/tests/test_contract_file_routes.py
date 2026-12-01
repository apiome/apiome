"""Contract file routes without a database — SCT-3.5 (#7389).

Permissions, the upload limit and a file that cannot be read are decided before the store is
reached, so these tests replace the store with one that fails when called. The flows against the
real store are in ``tests/test_contract_file_routes_db.py``.
"""

from __future__ import annotations

from typing import Any, Dict, Iterator, Set, Tuple

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import contract_file_routes, contract_routes
from app.auth import validate_authentication
from app.contract_file_schema import file_schema
from app.main import app

client = TestClient(app)

BASE = "/v1/tenants/acme/contracts"
AUTH = {"tenant_id": "00000000-0000-4000-8000-0000000000aa", "auth_method": "session", "user_email": "ada@example.com"}
FILE = b"format: apiome.contract/v1\nname: Checkout\nproject: pets\ncases:\n  - request: {method: GET, path: /pets/1}\n"

_STORE = (
    "read_contract",
    "list_cases",
    "import_contract",
    "load_bound_version",
    "record_contract_audit",
    "settings_changes",
)


@pytest.fixture
def granted(monkeypatch: pytest.MonkeyPatch) -> Iterator[Set[Tuple[str, str]]]:
    """The caller's grants (empty by default); the store fails when reached."""
    grants: Set[Tuple[str, str]] = set()

    def enforce(db: Any, auth_data: Dict[str, Any], resource: str, action: str, **_: Any) -> str:
        if (resource, action) not in grants:
            raise HTTPException(status_code=403, detail=f"Permission denied: {resource}:{action}")
        return "00000000-0000-4000-8000-0000000000bb"

    def unreachable(*_: Any, **__: Any) -> Any:
        raise AssertionError("the store was reached")

    monkeypatch.setattr(contract_file_routes, "enforce_permission", enforce)
    for name in _STORE:
        monkeypatch.setattr(contract_file_routes, name, unreachable)
    monkeypatch.setattr(contract_routes, "read_contract", unreachable)
    monkeypatch.setattr(contract_file_routes, "db", None)
    app.dependency_overrides[validate_authentication] = lambda: AUTH
    yield grants
    app.dependency_overrides.pop(validate_authentication, None)


def test_export_needs_view(granted: Set[Tuple[str, str]]) -> None:
    assert client.get(f"{BASE}/checkout/file").status_code == 403


def test_import_needs_edit(granted: Set[Tuple[str, str]]) -> None:
    granted.add(("contracts", "view"))
    assert client.put(f"{BASE}/checkout/file", content=FILE).status_code == 403


def test_export_refuses_an_unknown_format(granted: Set[Tuple[str, str]]) -> None:
    granted.add(("contracts", "view"))
    assert client.get(f"{BASE}/checkout/file", params={"format": "xml"}).status_code == 422


def test_an_unknown_key_is_422_with_its_pointer_before_the_store(granted: Set[Tuple[str, str]]) -> None:
    granted.add(("contracts", "edit"))
    response = client.put(f"{BASE}/checkout/file", content=FILE + b"    tgas: [x]\n")
    assert response.status_code == 422
    assert response.json()["detail"] == {
        "code": "contracts-file-invalid",
        "message": response.json()["detail"]["message"],
        "pointer": "/cases/0/tgas",
    }


def test_a_file_case_without_its_file_is_422(granted: Set[Tuple[str, str]]) -> None:
    granted.add(("contracts", "edit"))
    body = b"format: apiome.contract/v1\nname: C\nproject: p\ncases:\n  - $file: ../../etc/passwd.json\n"
    response = client.put(f"{BASE}/checkout/file", content=body)
    assert response.status_code == 422 and response.json()["detail"]["pointer"] == "/cases/0/$file"


def test_a_bad_commit_is_422(granted: Set[Tuple[str, str]]) -> None:
    granted.add(("contracts", "edit"))
    response = client.put(f"{BASE}/checkout/file", params={"commit": "not-a-sha"}, content=FILE)
    assert response.status_code == 422 and response.json()["detail"]["location"] == "commit"


def test_an_empty_upload_is_422(granted: Set[Tuple[str, str]]) -> None:
    granted.add(("contracts", "edit"))
    assert client.put(f"{BASE}/checkout/file", content=b"").status_code == 422


def test_an_upload_over_the_limit_is_413(granted: Set[Tuple[str, str]], monkeypatch: pytest.MonkeyPatch) -> None:
    granted.add(("contracts", "edit"))
    monkeypatch.setattr(contract_file_routes, "MAX_UPLOAD_BYTES", 16)
    response = client.put(f"{BASE}/checkout/file", content=FILE)
    assert response.status_code == 413 and response.json()["detail"]["code"] == "contracts-file-too-large"


def test_the_schema_is_public_and_cacheable() -> None:
    app.dependency_overrides.pop(validate_authentication, None)
    response = client.get("/v1/contracts/file-schema")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/schema+json")
    assert response.headers["cache-control"] == "public, max-age=3600"
    assert response.json() == file_schema()
    assert response.json()["$id"] == "https://api.apiome.dev/v1/contracts/file-schema"
