"""Mask credential header values on this machine before an upload — RCC-7 (#7672).

``apiome usage upload --sample-bodies`` and ``apiome contract check`` send recorded traffic to the
server. A HAR or curl capture carries live ``Authorization``, ``Cookie``, ``Set-Cookie`` and
``X-API-Key`` values; the server redacts them before anything is stored (SCT-3.7), but they would
still cross the wire. This module replaces them locally, with the same placeholders the server's
storage redaction (``app.contract_redaction``) writes, so a check still sees what it reads:

* ``Authorization`` / ``Proxy-Authorization`` keep their scheme word: ``Bearer redacted-token``,
  ``Basic cmVkYWN0ZWQ6cmVkYWN0ZWQ=`` (base64 of ``redacted:redacted``);
* ``Cookie`` keeps every cookie name; each value becomes ``redacted``;
* ``Set-Cookie`` keeps the cookie name and its attributes; the value becomes ``redacted``;
* every other credential header (:data:`CREDENTIAL_HEADERS`) becomes ``redacted-credential``.

The header list is the mock's always-on list (``app.mock_capture.ALWAYS_REDACTED_HEADERS``), the
one the server's contracts redaction uses. Names are compared without case or separators
(``X-API-Key`` = ``x_api_key``). Pure: no I/O.
"""

from __future__ import annotations

import base64
from typing import Any, Dict, Iterable, List, Mapping, Sequence, Tuple

__all__ = [
    "BASIC_PLACEHOLDER",
    "COOKIE_PLACEHOLDER",
    "CREDENTIAL_HEADERS",
    "CREDENTIAL_PLACEHOLDER",
    "TOKEN_PLACEHOLDER",
    "is_credential_header",
    "mask_exchanges",
    "mask_header_pairs",
    "mask_header_value",
]

#: Headers whose values always carry a credential (``app.mock_capture.ALWAYS_REDACTED_HEADERS``).
CREDENTIAL_HEADERS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "x-api-key",
        "api-key",
        "apikey",
        "x-auth-token",
        "x-access-token",
        "x-refresh-token",
        "x-session-token",
        "x-amz-security-token",
        "x-amz-content-sha256",
        "x-goog-api-key",
        "x-csrf-token",
        "x-xsrf-token",
        "authentication",
    }
)

#: What follows the scheme word of a masked ``Authorization`` header (``Bearer redacted-token``).
TOKEN_PLACEHOLDER = "redacted-token"

#: The credentials of a masked ``Basic`` header: base64 of ``redacted:redacted``.
BASIC_PLACEHOLDER = base64.b64encode(b"redacted:redacted").decode("ascii")

#: What a cookie value becomes.
COOKIE_PLACEHOLDER = "redacted"

#: What any other credential header value becomes.
CREDENTIAL_PLACEHOLDER = "redacted-credential"

_AUTHORIZATION_HEADERS = frozenset({"authorization", "proxyauthorization"})


def _normalize(name: str) -> str:
    """Lower-case a header name and drop separators (``X-API-Key`` -> ``xapikey``)."""
    return "".join(ch for ch in name.lower() if ch.isalnum())


_CREDENTIAL_KEYS = frozenset(_normalize(name) for name in CREDENTIAL_HEADERS)


def is_credential_header(name: str) -> bool:
    """Whether a header always carries a credential.

    Args:
        name: A header name, any case, with or without separators.

    Returns:
        True for ``Authorization``, ``Cookie``, ``Set-Cookie``, ``X-API-Key`` and the rest of
        :data:`CREDENTIAL_HEADERS`.
    """
    return _normalize(str(name)) in _CREDENTIAL_KEYS


def _mask_cookie(value: str) -> str:
    """``a=1; b=2`` -> ``a=redacted; b=redacted``; a piece without ``=`` is dropped."""
    names = []
    for piece in value.split(";"):
        name, has_value, _ = piece.partition("=")
        if has_value and name.strip():
            names.append(f"{name.strip()}={COOKIE_PLACEHOLDER}")
    return "; ".join(names) if names else COOKIE_PLACEHOLDER


def mask_header_value(name: str, value: str) -> str:
    """The value to send for one header: masked when it is a credential, unchanged otherwise.

    Args:
        name: The header name.
        value: Its value as recorded.

    Returns:
        ``value``, or its placeholder (see the module docstring).
    """
    key = _normalize(str(name))
    if key not in _CREDENTIAL_KEYS:
        return value
    text = str(value)
    if key in _AUTHORIZATION_HEADERS:
        scheme, sep, _ = text.strip().partition(" ")
        if not sep:
            return TOKEN_PLACEHOLDER
        return f"{scheme} {BASIC_PLACEHOLDER if scheme.lower() == 'basic' else TOKEN_PLACEHOLDER}"
    if key == "cookie":
        return _mask_cookie(text)
    if key == "setcookie":
        first, sep, attributes = text.partition(";")
        cookie, has_value, _ = first.partition("=")
        if not has_value or not cookie.strip():
            return COOKIE_PLACEHOLDER
        return f"{cookie.strip()}={COOKIE_PLACEHOLDER}{sep}{attributes}"
    return CREDENTIAL_PLACEHOLDER


def mask_header_pairs(pairs: Iterable[Tuple[str, str]]) -> List[Tuple[str, str]]:
    """Mask every credential value in ``(name, value)`` pairs, keeping order and names.

    Args:
        pairs: Headers as ``(name, value)`` tuples.

    Returns:
        New pairs; non-credential headers are unchanged.
    """
    return [(name, mask_header_value(name, value)) for name, value in pairs]


def _mask_side(side: Any) -> Tuple[Any, int]:
    """One request / response side with its ``[{name, value}]`` headers masked, and the count."""
    if not isinstance(side, Mapping) or not isinstance(side.get("headers"), list):
        return side, 0
    masked = 0
    headers: List[Any] = []
    for header in side["headers"]:
        if isinstance(header, Mapping) and is_credential_header(str(header.get("name", ""))):
            value = mask_header_value(str(header["name"]), str(header.get("value", "")))
            if value != header.get("value"):
                masked += 1
            headers.append({**header, "value": value})
        else:
            headers.append(header)
    return {**side, "headers": headers}, masked


def mask_exchanges(exchanges: Sequence[Mapping[str, Any]]) -> Tuple[List[Dict[str, Any]], int]:
    """Mask the credential headers of ``apiome.contract.exchange/v1`` exchanges.

    The request's, the response's and a message's ``headers`` (ordered ``{name, value}`` pairs) are masked;
    bodies, URLs and every other field are left as they were. The input is not changed.

    Args:
        exchanges: Canonical exchanges.

    Returns:
        ``(exchanges, masked)``: copies with credential values replaced, and how many header values
        were replaced.
    """
    result: List[Dict[str, Any]] = []
    total = 0
    for exchange in exchanges:
        copy = dict(exchange)
        for direction in ("request", "response", "message"):
            if direction in copy:
                copy[direction], masked = _mask_side(copy[direction])
                total += masked
        result.append(copy)
    return result, total
