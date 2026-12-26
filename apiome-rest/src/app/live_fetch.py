"""Shared fetch helpers for live import discovery — MFI-11.3 (#3778), MFI-13.3 (#3790), MFI-19.1 (#3979).

The live-discovery adapters (OData ``$metadata``, WSDL ``?singleWsdl``, OpenRPC ``rpc.discover``)
read documents from a user-supplied service URL. They share three rules, kept here:

* every request goes through an SSRF-guarded client (:func:`app.ssrf_guard.build_guarded_client`,
  each redirect hop re-validated) unless a test injects one;
* a credential from the credential vault is turned into request headers
  (:func:`app.mcp_auth.build_auth_headers`) — tokens travel in headers, never in the URL;
* an HTTP failure maps to the intake taxonomy: 404 → ``SOURCE_NOT_FOUND``, 401/403 →
  ``SOURCE_AUTH_REQUIRED``, a network error or any other status → ``SOURCE_UNREACHABLE``, a body
  over the limit → ``INPUT_TOO_LARGE``.

The body is read by :func:`app.bounded_http.send_bounded`: streamed, never past the limit (compressed
or not), and under one total deadline (#7560).
"""

from __future__ import annotations

import json
from typing import Any, Dict, Mapping, Optional

import httpx

from .bounded_http import ACCEPT_ENCODING, send_bounded
from .import_source import ImportSourceError
from .mcp_auth import AUTH_TYPE_NONE, CredentialPayloadError, build_auth_headers
from .ssrf_guard import SSRFError, build_guarded_client, validate_url

__all__ = [
    "LIVE_FETCH_DEADLINE_SECONDS",
    "LIVE_FETCH_TIMEOUT",
    "auth_headers",
    "check_public_url",
    "guarded_client",
    "guarded_get",
    "guarded_post_json",
]

#: Per-read (and connect) timeout for live discovery.
LIVE_FETCH_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
#: The total time one fetch may take, redirects and body included.
LIVE_FETCH_DEADLINE_SECONDS = 60.0

_UA = "apiome-live-discovery/1.0"


def auth_headers(auth_type: Optional[str], auth_payload: Optional[Mapping[str, Any]]) -> Dict[str, str]:
    """Request headers for a credential-vault entry (``{}`` for none).

    Raises:
        ImportSourceError: When the credential is missing or malformed for ``auth_type``.
    """
    if not auth_type or auth_type == AUTH_TYPE_NONE:
        return {}
    if auth_payload is None:
        raise ImportSourceError(f"auth_type={auth_type!r} requires a credential payload")
    try:
        return build_auth_headers(auth_type, dict(auth_payload))
    except CredentialPayloadError as exc:
        raise ImportSourceError(str(exc)) from exc


def check_public_url(url: str, *, what: str) -> None:
    """Refuse a URL the SSRF policy forbids, before any request is made.

    Raises:
        ImportSourceError: Naming ``what`` and the reason.
    """
    try:
        validate_url(url)
    except SSRFError as exc:
        raise ImportSourceError(f"The {what} URL is not allowed: {exc}") from exc


def guarded_client() -> httpx.Client:
    """A new SSRF-guarded client that follows (re-validated) redirects."""
    return build_guarded_client(timeout=LIVE_FETCH_TIMEOUT, follow_redirects=True)


def guarded_get(
    client: httpx.Client,
    url: str,
    *,
    accept: str,
    headers: Mapping[str, str],
    what: str,
    max_bytes: int,
) -> str:
    """GET ``url`` and return its body as text, mapping failures to intake codes.

    Args:
        client: The (guarded) client.
        url: The URL.
        accept: The ``Accept`` header.
        headers: Extra headers (auth first).
        what: What is being fetched, for messages (``"$metadata document"``).
        max_bytes: The largest body accepted.

    Raises:
        ImportSourceError: ``SOURCE_NOT_FOUND`` (404), ``SOURCE_AUTH_REQUIRED`` (401/403),
            ``SOURCE_UNREACHABLE`` (network error, other status), ``INPUT_TOO_LARGE``; a redirect
            to a forbidden address is refused without a code.
    """
    return _send(client, "GET", url, accept=accept, headers=headers, what=what, max_bytes=max_bytes)


def guarded_post_json(
    client: httpx.Client,
    url: str,
    payload: Any,
    *,
    headers: Mapping[str, str],
    what: str,
    max_bytes: int,
) -> str:
    """POST ``payload`` as JSON to ``url`` and return the body as text (MFI-19.1).

    Used for a JSON-RPC call such as ``rpc.discover``. Failures map to the same intake codes as
    :func:`guarded_get`.

    Args:
        client: The (guarded) client.
        url: The URL.
        payload: The JSON-serialisable request body.
        headers: Extra headers (auth first).
        what: What is being fetched, for messages (``"OpenRPC document"``).
        max_bytes: The largest body accepted.

    Raises:
        ImportSourceError: As :func:`guarded_get`.
    """
    return _send(
        client,
        "POST",
        url,
        accept="application/json",
        headers=headers,
        what=what,
        max_bytes=max_bytes,
        json_body=payload,
    )


def _send(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    accept: str,
    headers: Mapping[str, str],
    what: str,
    max_bytes: int,
    json_body: Any = None,
) -> str:
    """Send one request and return its body as text, mapping failures to intake codes.

    Args:
        client: The (guarded) client.
        method: ``GET`` or ``POST``.
        url: The URL.
        accept: The ``Accept`` header.
        headers: Extra headers (auth first).
        what: What is being fetched, for messages.
        max_bytes: The largest body accepted.
        json_body: A JSON body to send (``POST``); ``None`` sends none.

    Raises:
        ImportSourceError: As :func:`guarded_get`.
    """
    request_headers = {"User-Agent": _UA, "Accept": accept, "Accept-Encoding": ACCEPT_ENCODING, **dict(headers)}
    body = b""
    if json_body is not None:
        request_headers["Content-Type"] = "application/json"
        body = json.dumps(json_body).encode("utf-8")
    try:
        response = send_bounded(
            client,
            method,
            url,
            content=body,
            headers=request_headers,
            deadline_seconds=LIVE_FETCH_DEADLINE_SECONDS,
            # One byte more than allowed, to tell a body over the limit from one exactly at it.
            max_bytes=max_bytes + 1,
            follow_redirects=client.follow_redirects,
        )
    except SSRFError as exc:
        raise ImportSourceError(f"The {what} URL is not allowed: {exc}") from exc
    except httpx.HTTPError as exc:
        raise ImportSourceError(f"Could not reach the {what} at {url}: {exc}", code="SOURCE_UNREACHABLE") from exc
    if response.status_code == 404:
        raise ImportSourceError(f"The {what} was not found at {url} (HTTP 404).", code="SOURCE_NOT_FOUND")
    if response.status_code in (401, 403):
        raise ImportSourceError(
            f"The {what} at {url} needs credentials (HTTP {response.status_code}).",
            code="SOURCE_AUTH_REQUIRED",
        )
    if response.status_code >= 400:
        raise ImportSourceError(f"The {what} at {url} returned HTTP {response.status_code}.", code="SOURCE_UNREACHABLE")
    if response.unsupported_encoding:
        raise ImportSourceError(
            f"The {what} at {url} uses a Content-Encoding that is not accepted ({response.unsupported_encoding}).",
            code="SOURCE_UNREACHABLE",
        )
    if len(response.content) > max_bytes:
        raise ImportSourceError(f"The {what} exceeds the {max_bytes}-byte limit.", code="INPUT_TOO_LARGE")
    if response.truncated:
        raise ImportSourceError(f"The {what} at {url} did not finish arriving in time.", code="SOURCE_UNREACHABLE")
    return response.content.decode("utf-8", errors="replace")
