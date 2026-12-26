"""Secrets carried in URLs are never printed or forwarded (#7673).

A provider API key in a URL's path or query, and ``user:password@`` userinfo, must stay out of
the CLI's output (CI logs keep it) and out of what is sent to Apiome about the source. The tests
run the real commands against mocked servers.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from apiome_cli.import_ import fetch
from apiome_cli.import_.a2a import discover_agent_card_url
from apiome_cli.import_.agents_manifest import discover_site_manifest_url
from apiome_cli.import_.bulk import load_bulk_payload
from apiome_cli.import_.source import load_document_bytes, read_document_text
from apiome_cli.import_.wsdl import discover_wsdl_url
from apiome_cli.main import app
from helpers import strip_ansi

runner = CliRunner()

_KEY = "0123456789abcdef0123456789abcdef"
_PASSWORD = "password"
_TOKEN = "example-token"
_ENDPOINT = f"https://mainnet.example.io/v3/{_KEY}"
_SECRET_URL = f"https://user:password@host.example.com/v3/{_KEY}?access_token={_TOKEN}"
_SECRETS = (_KEY, _PASSWORD, _TOKEN)
_API = "http://localhost:8000/v1"
_IMPORT_URL = f"{_API}/tenants/acme-corp/imports"
_PREFLIGHT_URL = f"{_API}/tenants/acme-corp/import/preflight"
_REGISTRY = "https://registry.example.com"
_SCHEMA_URL = f"{_REGISTRY}/subjects/orders-value/versions/latest/schema"
_SCHEMA = (Path(__file__).parent / "fixtures" / "orders-avro.avsc").read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def api_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tier-2 import commands require an API key and tenant scope."""
    monkeypatch.setenv("APIOME_API_KEY", "test-import-key")
    monkeypatch.setenv("APIOME_TENANT_ID", "acme-corp")
    monkeypatch.delenv("APIOME_REGISTRY_AUTHORIZATION", raising=False)


def _assert_no_secret(text: str) -> None:
    """Fail when any of the test secrets appears in ``text``."""
    for secret in _SECRETS:
        assert secret not in text, text


def _mock_api(httpx_mock: object, source_format: str) -> None:
    """The REST calls of a ``--dry-run``-free, ``--no-wait`` adapter import."""
    httpx_mock.add_response(  # type: ignore[attr-defined]
        url=f"{_API}/import/sources",
        json={"sources": [{"key": source_format, "label": source_format, "input_kinds": ["url"]}]},
    )
    httpx_mock.add_response(  # type: ignore[attr-defined]
        url=_IMPORT_URL, method="POST", status_code=202, json={"job_id": "j1", "state": "pending"}
    )


def _request_to(httpx_mock: object, url: str) -> httpx.Request:
    """The one recorded request to ``url``."""
    (request,) = [r for r in httpx_mock.get_requests() if str(r.url) == url]  # type: ignore[attr-defined]
    return request


@pytest.mark.parametrize(
    "url, expected",
    [
        (_ENDPOINT, "https://mainnet.example.io/v3/…"),
        (_SECRET_URL, "https://host.example.com/v3/…"),
        (f"https://rpc.example.com/{_KEY}", "https://rpc.example.com/…"),
        (f"https://rpc.example.com:8545/?key={_TOKEN}#f", "https://rpc.example.com:8545/"),
        ("https://example.com", "https://example.com"),
        ("https://example.com/petstore-openapi.yaml", "https://example.com/petstore-openapi.yaml"),
        ("https://example.com/api/", "https://example.com/api"),
        (f"https://user:{_PASSWORD}/x@example.com/", "<url>"),
        ("https://[broken", "<url>"),
    ],
)
def test_redact_url(url: str, expected: str) -> None:
    assert fetch.redact_url(url) == expected


def test_redact_urls_finds_urls_inside_text() -> None:
    text = fetch.redact_urls(f"tried {_SECRET_URL}, then ({_ENDPOINT}).")
    assert text == "tried https://host.example.com/v3/…, then (https://mainnet.example.io/v3/…)."


def test_openrpc_discover_keeps_the_key_to_the_endpoint(httpx_mock: object) -> None:
    _mock_api(httpx_mock, "openrpc")
    httpx_mock.add_response(url=_ENDPOINT, method="POST", json={"result": {"openrpc": "1.3.2"}})  # type: ignore[attr-defined]
    httpx_mock.add_response(url=_PREFLIGHT_URL, method="POST", json={"ok": True, "lint": {"grade": "A", "score": 95}})  # type: ignore[attr-defined]

    result = runner.invoke(
        app, ["import", "openrpc", "--discover", _ENDPOINT, "--min-grade", "F", "--no-wait"]
    )

    output = strip_ansi(result.output)
    _assert_no_secret(output)
    assert "Discovered OpenRPC document at https://mainnet.example.io/v3/…" in output
    assert "Uploading openrpc document discovered.openrpc.json" in output
    preflight = json.loads(_request_to(httpx_mock, _PREFLIGHT_URL).content)
    assert "url" not in preflight
    assert preflight["input_kind"] == "discovery"
    for url in (_PREFLIGHT_URL, _IMPORT_URL):
        _assert_no_secret(_request_to(httpx_mock, url).content.decode())


@pytest.mark.parametrize("verb", ["avro", "openapi"])
def test_url_import_forwards_no_secret(httpx_mock: object, verb: str) -> None:
    spec = json.dumps({"openapi": "3.1.0", "info": {"title": "T", "version": "1.0.0"}, "paths": {}})
    if verb == "avro":
        _mock_api(httpx_mock, "avro")
    else:
        httpx_mock.add_response(  # type: ignore[attr-defined]
            url=_IMPORT_URL, method="POST", status_code=202, json={"job_id": "j1", "state": "pending"}
        )
    # httpx signs in with the userinfo and requests the URL with it.
    httpx_mock.add_response(url=_SECRET_URL, text=spec)  # type: ignore[attr-defined]
    httpx_mock.add_response(url=_PREFLIGHT_URL, method="POST", json={"ok": True, "lint": {"grade": "A", "score": 95}})  # type: ignore[attr-defined]

    source = ["--url", _SECRET_URL] if verb == "avro" else [_SECRET_URL]
    result = runner.invoke(app, ["import", verb, *source, "--min-grade", "F", "--no-wait"])

    assert result.exit_code == 0, result.output
    _assert_no_secret(strip_ansi(result.output))
    for url in (_PREFLIGHT_URL, _IMPORT_URL):
        content = _request_to(httpx_mock, url).content.decode("utf-8", errors="replace")
        _assert_no_secret(content)


@pytest.mark.parametrize(
    "load",
    [
        load_document_bytes,
        read_document_text,
        discover_agent_card_url,
        discover_wsdl_url,
        discover_site_manifest_url,
    ],
)
@pytest.mark.parametrize("failure", ["status", "transport"])
def test_fetch_failures_are_redacted(httpx_mock: object, load, failure: str) -> None:
    if failure == "status":
        httpx_mock.add_response(status_code=500)  # type: ignore[attr-defined]
    else:
        httpx_mock.add_exception(httpx.ConnectError(f"cannot reach {_SECRET_URL}"))  # type: ignore[attr-defined]
    # A path ending in .json is the descriptor itself for the discovery helpers.
    url = f"https://user:password@host.example.com/{_KEY}/card.json?access_token={_TOKEN}"

    with pytest.raises(OSError) as failed:
        load(url)

    _assert_no_secret(str(failed.value))
    assert "host.example.com" in str(failed.value)


def test_a_key_as_the_last_path_segment_is_not_a_file_name(httpx_mock: object) -> None:
    httpx_mock.add_response(url=_ENDPOINT, text="{}")  # type: ignore[attr-defined]
    assert load_document_bytes(_ENDPOINT) == (b"{}", None)


def test_fetch_stops_at_the_byte_cap(httpx_mock: object) -> None:
    httpx_mock.add_response(content=b"x" * 11)  # type: ignore[attr-defined]
    with pytest.raises(OSError, match="more than 10 bytes"):
        fetch.fetch_external(_ENDPOINT, max_bytes=10)


def test_fetch_allows_a_document_of_exactly_the_cap(httpx_mock: object) -> None:
    httpx_mock.add_response(content=b"x" * 10)  # type: ignore[attr-defined]
    assert fetch.fetch_external(_ENDPOINT, max_bytes=10).content == b"x" * 10


# --- registry authentication -----------------------------------------------------------------


def _registry_import(*extra: str):
    """Run ``import avro --registry`` for ``orders-value``."""
    return runner.invoke(
        app,
        ["import", "avro", "--registry", _REGISTRY, "--subject", "orders-value", "--no-wait", *extra],
    )


def test_registry_header_signs_in(httpx_mock: object) -> None:
    _mock_api(httpx_mock, "avro")
    httpx_mock.add_response(url=_SCHEMA_URL, text=_SCHEMA)  # type: ignore[attr-defined]

    result = _registry_import("--header", f"X-Registry-Key: {_KEY}")

    assert result.exit_code == 0, result.output
    assert _request_to(httpx_mock, _SCHEMA_URL).headers["X-Registry-Key"] == _KEY
    _assert_no_secret(strip_ansi(result.output))
    body = json.loads(_request_to(httpx_mock, _IMPORT_URL).content)
    assert base64.b64decode(body["document_base64"]).decode() == _SCHEMA
    assert "X-Registry-Key" not in _request_to(httpx_mock, _IMPORT_URL).headers


def test_registry_authorization_comes_from_the_environment(
    httpx_mock: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APIOME_REGISTRY_AUTHORIZATION", f"Bearer {_TOKEN}")
    _mock_api(httpx_mock, "avro")
    httpx_mock.add_response(url=_SCHEMA_URL, text=_SCHEMA)  # type: ignore[attr-defined]

    result = _registry_import()

    assert result.exit_code == 0, result.output
    assert _request_to(httpx_mock, _SCHEMA_URL).headers["Authorization"] == f"Bearer {_TOKEN}"


def test_an_authorization_header_overrides_the_environment(
    httpx_mock: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APIOME_REGISTRY_AUTHORIZATION", "Bearer from-env")
    _mock_api(httpx_mock, "avro")
    httpx_mock.add_response(url=_SCHEMA_URL, text=_SCHEMA)  # type: ignore[attr-defined]

    result = _registry_import("--header", "authorization: Bearer from-flag")

    assert result.exit_code == 0, result.output
    assert _request_to(httpx_mock, _SCHEMA_URL).headers.get_list("Authorization") == ["Bearer from-flag"]


def test_an_authorization_header_replaces_the_urls_userinfo(httpx_mock: object) -> None:
    httpx_mock.add_response(url=_SCHEMA_URL, text=_SCHEMA)  # type: ignore[attr-defined]

    fetch.fetch_external(
        _SCHEMA_URL.replace("://", "://user:password@"), headers={"Authorization": f"Bearer {_TOKEN}"}
    )

    assert _request_to(httpx_mock, _SCHEMA_URL).headers.get_list("Authorization") == [f"Bearer {_TOKEN}"]


def test_added_headers_do_not_follow_a_redirect_to_another_host(httpx_mock: object) -> None:
    elsewhere = "https://elsewhere.example.net/schema"
    httpx_mock.add_response(url=_SCHEMA_URL, status_code=302, headers={"Location": elsewhere})  # type: ignore[attr-defined]
    httpx_mock.add_response(url=elsewhere, text=_SCHEMA)  # type: ignore[attr-defined]

    fetch.fetch_external(_SCHEMA_URL, headers={"X-Registry-Key": _KEY})

    assert "X-Registry-Key" not in _request_to(httpx_mock, elsewhere).headers


@pytest.mark.parametrize("header", [f"no-colon-{_KEY}", ": value", "Name:", f"X-Key: {_KEY}é"])
def test_a_malformed_header_is_refused_without_echoing_it(header: str) -> None:
    result = _registry_import("--header", header)
    assert result.exit_code == 2
    _assert_no_secret(strip_ansi(result.output))


def test_header_needs_a_registry() -> None:
    result = runner.invoke(app, ["import", "avro", "schema.avsc", "--header", "A: b"])
    assert result.exit_code == 2
    assert "--registry" in strip_ansi(result.output)


def test_bulk_import_of_a_url_does_not_print_it() -> None:
    with pytest.raises(ValueError) as refused:
        load_bulk_payload(_SECRET_URL)

    _assert_no_secret(str(refused.value))
