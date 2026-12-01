"""Which header and query names carry credentials, for Contracts — SCT-3.7 (#7391).

One definition, the mock's always-on redaction lists (:data:`app.mock_capture.ALWAYS_REDACTED_HEADERS`
and :data:`app.mock_capture.ALWAYS_REDACTED_QUERY_PARAMS`), shared by the two halves of Contracts
that must never show a credential:

* the redaction of stored exchanges (:mod:`app.contract_redaction`), which replaces those values
  before a case is saved;
* the stateless check engine (SCT-2.2 / 2.3 / 2.5), which stores nothing but never echoes a
  credential's value in a finding (:func:`is_credential_header`, :func:`is_credential_query`) or
  in the request target its report repeats (:func:`mask_target`).

Kept apart from :mod:`app.contract_redaction` so the check modules can import it without an import
cycle (redaction reads the check engine's resolver). Pure: no I/O.
"""

from __future__ import annotations

from typing import Callable, List, Optional, Tuple
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from .mock_capture import ALWAYS_REDACTED_HEADERS, ALWAYS_REDACTED_QUERY_PARAMS

__all__ = [
    "CREDENTIAL_PLACEHOLDER",
    "is_credential_header",
    "is_credential_query",
    "mask_target",
    "query_pairs",
    "rewrite_target",
]

#: What a credential value becomes (an API key header, an ``access_token`` query value).
CREDENTIAL_PLACEHOLDER = "redacted-credential"


def _normalize(name: str) -> str:
    """Lower-case a name and drop separators, as the mock does (``X-API-Key`` = ``x_api_key``)."""
    return "".join(ch for ch in name.lower() if ch.isalnum())


_CREDENTIAL_HEADER_KEYS = frozenset(_normalize(name) for name in ALWAYS_REDACTED_HEADERS)
_CREDENTIAL_QUERY_KEYS = frozenset(_normalize(name) for name in ALWAYS_REDACTED_QUERY_PARAMS)


def is_credential_header(name: str) -> bool:
    """Whether a header always carries a credential (the mock's always-on list).

    Args:
        name: A header name, any case.

    Returns:
        True for ``Authorization``, ``Cookie``, ``Set-Cookie``, ``X-API-Key`` and the like.
    """
    return _normalize(str(name)) in _CREDENTIAL_HEADER_KEYS


def is_credential_query(name: str) -> bool:
    """Whether a query parameter always carries a credential (the mock's always-on list).

    Args:
        name: A query parameter name.

    Returns:
        True for ``access_token``, ``api_key``, ``token`` and the like.
    """
    return _normalize(str(name)) in _CREDENTIAL_QUERY_KEYS


def mask_target(target: Optional[str]) -> Optional[str]:
    """A request URL or path with its credentials masked, for reports that echo it.

    The password of URL user information and the value of every credential query parameter
    (:func:`is_credential_query`) become :data:`CREDENTIAL_PLACEHOLDER`; everything else is kept
    as written.

    Args:
        target: ``https://user:pw@api.example.com/pets?api_key=…`` or ``/pets?token=…``.

    Returns:
        The masked target (``None`` and ``""`` are returned as given).
    """
    if not isinstance(target, str) or not target:
        return target

    def replace(index: int, name: str, value: str) -> Optional[str]:
        return CREDENTIAL_PLACEHOLDER if is_credential_query(name) else None

    masked, _ = rewrite_target(target, replace)
    return masked


def rewrite_target(
    target: str, replace: Callable[[int, str, str], Optional[str]], *, userinfo: bool = True
) -> Tuple[str, bool]:
    """Rewrite the query values (and URL password) of a URL or a path with a query.

    Args:
        target: The URL or path.
        replace: ``(pair index, decoded name, decoded value) -> new value or None`` (keep).
        userinfo: Whether to mask the password of URL user information.

    Returns:
        ``(target, changed)``.
    """
    parts = urlsplit(target)
    changed = False
    netloc = parts.netloc
    if userinfo and "@" in netloc:
        info, _, host = netloc.rpartition("@")
        user, sep, password = info.partition(":")
        if sep and password:
            netloc = f"{user}:{CREDENTIAL_PLACEHOLDER}@{host}"
            changed = True
    items: List[str] = []
    for index, item in enumerate(item for item in parts.query.split("&") if item):
        name, sep, raw = item.partition("=")
        new = replace(index, unquote(name), unquote(raw))
        if new is None:
            items.append(item)
        else:
            items.append(f"{name}={quote(new, safe='')}")
            changed = True
    if not changed:
        return target, False
    query = "&".join(items)
    return urlunsplit((parts.scheme, netloc, parts.path, query, parts.fragment)), True


def query_pairs(target: str) -> List[Tuple[str, str]]:
    """The decoded ``(name, value)`` query pairs of a URL or a path, in order."""
    pairs: List[Tuple[str, str]] = []
    for item in urlsplit(target).query.split("&"):
        if item:
            name, _, raw = item.partition("=")
            pairs.append((unquote(name), unquote(raw)))
    return pairs
