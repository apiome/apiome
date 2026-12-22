"""The sandbox and preview hops verify and compile a bundle once, not per request (#7747, RMK-23).

Before the fix every ``POST /__sandbox__`` and ``POST /__preview__`` re-verified the whole bundle
(canonicalise and hash every part), recompiled it, and — on ``/graphql`` — rebuilt the schema from
the SDL. These tests count those calls at their source, so they fail against the per-request code
and pass once :class:`~apiome_mock.verified_bundle_cache.VerifiedBundleCache` memoises the result.
"""

from __future__ import annotations

import copy
import importlib
from typing import Any, Iterator
from unittest.mock import patch
from uuid import uuid4

import pytest
from app.mock_bundle import BundleIdentity, build_bundle
from fastapi import FastAPI
from fastapi.testclient import TestClient

import apiome_mock.bundle as bundle_module
from apiome_mock.bundle import MockBundleError
from apiome_mock.preview_routes import PREVIEW_PATH, create_preview_router
from apiome_mock.sandbox_routes import INTERNAL_TOKEN_HEADER, SANDBOX_PATH, create_sandbox_router
from apiome_mock.verified_bundle_cache import PREVIEW_SCOPE, VerifiedBundleCache
from test_sandbox import TOKEN

# ``graphql.utilities`` re-exports the function under the submodule's name, so fetch the module.
build_ast_schema_module = importlib.import_module("graphql.utilities.build_ast_schema")


SPEC: dict[str, Any] = {
    "openapi": "3.1.0",
    "info": {"title": "Cached", "version": "1.0.0"},
    "paths": {
        "/pets": {
            "get": {
                "operationId": "listPets",
                "responses": {
                    "200": {
                        "description": "ok",
                        "content": {"application/json": {"example": [{"id": 1, "name": "Rex"}]}},
                    }
                },
            }
        }
    },
}

SDL = "type Query { greeting: String }"


def _bundle(settings: dict[str, Any] | None = None, *, version: str = "1.0.0") -> dict[str, Any]:
    """Build a portable bundle the way apiome-rest does before the internal hop."""
    return build_bundle(
        identity=BundleIdentity(
            tenant="demo",
            project="petstore",
            version=version,
            revision_id=str(uuid4()),
            published=True,
            protocol="openapi",
        ),
        spec=SPEC,
        mock_settings=settings or {},
    )


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[TestClient, VerifiedBundleCache, VerifiedBundleCache]]:
    """A client for an app carrying only the sandbox and preview routers, with their caches."""
    monkeypatch.setenv("APIOME_MOCK_DATABASE_URL", "postgresql://localhost/db")
    monkeypatch.setenv("APIOME_MOCK_INTERNAL_TOKEN", TOKEN)
    from apiome_mock.settings import get_settings

    get_settings.cache_clear()
    sandbox_cache = VerifiedBundleCache()
    preview_cache = VerifiedBundleCache()
    app = FastAPI()
    app.include_router(create_sandbox_router(bundles=sandbox_cache))
    app.include_router(create_preview_router(bundles=preview_cache))
    with TestClient(app) as test_client:
        yield test_client, sandbox_cache, preview_cache
    get_settings.cache_clear()


def _sandbox(test_client: TestClient, bundle: dict[str, Any], *, sandbox: str = "sandbox-1", **extra: Any) -> Any:
    """POST one request to the internal sandbox endpoint."""
    return test_client.post(
        SANDBOX_PATH,
        json={"sandbox": sandbox, "bundle": bundle, "request": {"path": "/pets"}, **extra},
        headers={INTERNAL_TOKEN_HEADER: TOKEN},
    )


def _counting_verify() -> Any:
    """Patch the bundle verifier with a call-counting wrapper."""
    return patch.object(bundle_module, "verify_bundle", wraps=bundle_module.verify_bundle)


# ==================================================================================================
# Regression: the routes verify a bundle once
# ==================================================================================================


def test_the_sandbox_route_verifies_a_bundle_once_across_requests(client: Any) -> None:
    test_client, cache, _ = client
    bundle = _bundle()
    with _counting_verify() as verify:
        first = _sandbox(test_client, bundle)
        second = _sandbox(test_client, bundle)
        third = _sandbox(test_client, bundle)
    assert first.status_code == second.status_code == third.status_code == 200
    assert first.json()["body"] == third.json()["body"] == [{"id": 1, "name": "Rex"}]
    assert verify.call_count == 1
    assert cache.bundle_count == 1


def test_the_preview_route_verifies_a_bundle_once_across_requests(client: Any) -> None:
    test_client, _, cache = client
    bundle = _bundle()
    with _counting_verify() as verify:
        for _ in range(3):
            response = test_client.post(
                PREVIEW_PATH,
                json={"bundle": bundle, "request": {"path": "/pets"}},
                headers={INTERNAL_TOKEN_HEADER: TOKEN},
            )
            assert response.status_code == 200, response.text
    assert verify.call_count == 1
    assert cache.bundle_count == 1


def test_the_sandbox_graphql_route_builds_a_schema_once_across_requests(client: Any) -> None:
    test_client, cache, _ = client
    bundle = _bundle()
    request = {"method": "POST", "path": "/graphql", "body": {"query": "{ greeting }"}}
    with patch.object(
        build_ast_schema_module,
        "build_ast_schema",
        wraps=build_ast_schema_module.build_ast_schema,
    ) as build:
        for _ in range(3):
            response = test_client.post(
                SANDBOX_PATH,
                json={"sandbox": "sandbox-1", "bundle": bundle, "graphqlSdl": SDL, "request": request},
                headers={INTERNAL_TOKEN_HEADER: TOKEN},
            )
            assert response.status_code == 200, response.text
            assert isinstance(response.json()["body"]["data"]["greeting"], str)
    assert build.call_count == 1
    assert cache.schema_count == 1


# ==================================================================================================
# Keys: scope and verified digest
# ==================================================================================================


def test_a_changed_bundle_is_verified_again(client: Any) -> None:
    test_client, cache, _ = client
    with _counting_verify() as verify:
        _sandbox(test_client, _bundle())
        _sandbox(test_client, _bundle(version="2.0.0"))
    assert verify.call_count == 2
    assert cache.bundle_count == 2


def test_two_sandboxes_do_not_share_an_entry(client: Any) -> None:
    test_client, cache, _ = client
    bundle = _bundle()
    with _counting_verify() as verify:
        _sandbox(test_client, bundle, sandbox="sandbox-a")
        _sandbox(test_client, bundle, sandbox="sandbox-b")
    assert verify.call_count == 2
    assert cache.bundle_count == 2


def test_a_bundle_that_fails_verification_is_never_cached(client: Any) -> None:
    test_client, cache, _ = client
    tampered = copy.deepcopy(_bundle())
    tampered["spec"]["info"]["title"] = "tampered"
    for _ in range(2):
        response = _sandbox(test_client, tampered)
        assert response.status_code == 422
        assert response.json()["detail"]["problems"]
    assert cache.bundle_count == 0


def test_a_tampered_document_cannot_replace_a_verified_entry() -> None:
    cache = VerifiedBundleCache()
    genuine = _bundle()
    first = cache.load("s", genuine)

    # Same published digest, different content: answered with the verified content, not the edit.
    tampered = copy.deepcopy(genuine)
    tampered["spec"]["info"]["title"] = "tampered"
    assert cache.load("s", tampered) is first
    assert first.bundle.spec["info"]["title"] == "Cached"

    # The same tampered document for a scope that never verified it is refused.
    with pytest.raises(MockBundleError):
        cache.load("other", tampered)
    assert cache.bundle_count == 1


def test_a_document_publishing_a_forged_digest_is_verified_and_refused() -> None:
    cache = VerifiedBundleCache()
    forged = _bundle()
    forged["manifestDigest"] = "sha256:" + "0" * 64
    with pytest.raises(MockBundleError):
        cache.load("s", forged)
    assert cache.bundle_count == 0


def test_a_document_without_a_published_digest_is_verified_and_refused() -> None:
    cache = VerifiedBundleCache()
    missing = _bundle()
    del missing["manifestDigest"]
    with pytest.raises(MockBundleError):
        cache.load("s", missing)
    with pytest.raises(MockBundleError):
        cache.load("s", "not a bundle")
    assert cache.bundle_count == 0


def test_the_compiled_spec_is_built_once_per_entry() -> None:
    cache = VerifiedBundleCache()
    bundle = _bundle()
    assert cache.load(PREVIEW_SCOPE, bundle).compiled is cache.load(PREVIEW_SCOPE, bundle).compiled


# ==================================================================================================
# Bounds and GraphQL schemas
# ==================================================================================================


def test_the_bundle_cache_evicts_the_least_recently_used_entry() -> None:
    cache = VerifiedBundleCache(max_bundles=2)
    one, two, three = _bundle(version="1"), _bundle(version="2"), _bundle(version="3")
    cache.load("s", one)
    cache.load("s", two)
    cache.load("s", one)  # one is now the most recently used
    cache.load("s", three)  # evicts two
    assert cache.bundle_count == 2
    with _counting_verify() as verify:
        cache.load("s", one)
        cache.load("s", three)
        cache.load("s", two)
    assert verify.call_count == 1


def test_the_schema_cache_evicts_and_keys_by_sdl() -> None:
    cache = VerifiedBundleCache(max_schemas=1)
    bundle = cache.load("s", _bundle()).bundle
    first = cache.graphql_schema("s", bundle, SDL)
    assert cache.graphql_schema("s", bundle, SDL) is first
    other = cache.graphql_schema("s", bundle, "type Query { other: Int }")
    assert other is not first
    assert cache.schema_count == 1
    assert cache.graphql_schema("s", bundle, SDL) is not first


def test_an_sdl_that_does_not_build_is_never_cached(client: Any) -> None:
    test_client, cache, _ = client
    response = test_client.post(
        SANDBOX_PATH,
        json={
            "sandbox": "sandbox-1",
            "bundle": _bundle(),
            "graphqlSdl": "type Query {",
            "request": {"method": "POST", "path": "/graphql", "body": {"query": "{ greeting }"}},
        },
        headers={INTERNAL_TOKEN_HEADER: TOKEN},
    )
    assert response.status_code == 200
    assert "could not be built" in response.json()["body"]["errors"][0]["message"]
    assert cache.schema_count == 0
