"""Mock responses never run as a page on the origin that serves them (#7735, RMK-11).

A spec chooses the media type and body of its responses, so a publisher can declare ``text/html`` or
``image/svg+xml`` with script in the example. Every response therefore carries ``nosniff`` and a
sandboxing policy. The hosted runtime's spec-served responses are covered by the conformance corpus
(``test_conformance_parity.py``).
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from apiome_mock.bundle import load_bundle_document
from apiome_mock.portable import create_portable_app, version_prefix
from apiome_mock.portable_config import PortableSettings

SCRIPT = "<script>alert(document.domain)</script>"
SVG = f'<svg xmlns="http://www.w3.org/2000/svg">{SCRIPT}</svg>'

EXPECTED = {
    "x-content-type-options": "nosniff",
    "content-security-policy": "sandbox; default-src 'none'",
}


def _response(media_type: str, example: str) -> dict[str, Any]:
    """An operation whose only response is ``example`` as ``media_type``."""
    return {"responses": {"200": {"description": "ok", "content": {media_type: {"example": example}}}}}


@pytest.fixture
def portable_client() -> Any:
    """A portable mock of a spec that declares active content and tries to relax the policy."""
    from app.mock_bundle import BundleIdentity, build_bundle

    spec = {
        "openapi": "3.1.0",
        "info": {"title": "Hostile", "version": "1.0.0"},
        "paths": {
            "/page": {"get": _response("text/html", SCRIPT)},
            "/image": {"get": _response("image/svg+xml", SVG)},
        },
    }
    canned = {
        "status": 200,
        "mediaType": "text/html",
        "headers": {"content-security-policy": "default-src *", "X-Content-Type-Options": "off", "X-Kept": "yes"},
        "body": SCRIPT,
    }
    document = build_bundle(
        identity=BundleIdentity(
            tenant="acme",
            project="hostile",
            version="1.0.0",
            revision_id="8f14e45f-ceea-467a-9d0e-6a7b6c1f4a22",
            published=True,
            protocol="openapi",
        ),
        spec=spec,
        mock_settings={"scenarios": {"relaxed": {"operations": {"GET /page": {"responses": [canned]}}}}},
        secret=None,
    )
    bundle = load_bundle_document(document)
    app = create_portable_app(bundle, PortableSettings(bundle="x"))
    with TestClient(app, base_url=f"http://mock.test{version_prefix(bundle)}") as client:
        yield client


def _assert_guarded(response: Any) -> None:
    """Each header is present exactly once, with the enforced value."""
    for name, value in EXPECTED.items():
        assert response.headers.get_list(name) == [value]


@pytest.mark.parametrize(
    ("path", "media_type", "body"),
    [("/page", "text/html", SCRIPT), ("/image", "image/svg+xml", SVG)],
    ids=["html", "svg"],
)
def test_active_content_is_served_verbatim_but_sandboxed(
    portable_client: TestClient, path: str, media_type: str, body: str
) -> None:
    response = portable_client.get(path)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith(media_type)
    assert response.text == body
    _assert_guarded(response)


def test_a_scenario_cannot_replace_the_policy(portable_client: TestClient) -> None:
    response = portable_client.get("/page", headers={"X-Mock-Scenario": "relaxed"})

    assert response.text == SCRIPT
    assert response.headers["x-kept"] == "yes"
    _assert_guarded(response)


def test_problem_responses_are_guarded(portable_client: TestClient) -> None:
    response = portable_client.get("/nope")

    assert response.status_code == 404
    _assert_guarded(response)


def test_the_hosted_runtime_guards_responses_sent_by_its_other_middleware(monkeypatch: pytest.MonkeyPatch) -> None:
    from apiome_mock.server import create_app
    from apiome_mock.settings import get_settings

    monkeypatch.setenv("APIOME_MOCK_DATABASE_URL", "postgresql://localhost/db")
    get_settings.cache_clear()
    try:
        client = TestClient(create_app())
        _assert_guarded(client.get("/health"))
        too_large = client.post("/acme/hostile/1.0.0/page", content=b"x" * (get_settings().max_request_body_bytes + 1))
        assert too_large.status_code == 413
        _assert_guarded(too_large)
    finally:
        get_settings.cache_clear()
