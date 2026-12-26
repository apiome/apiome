"""Short-lived tokens that open one private published version in a browser tab — RCU-61 (#7865).

A viewer tab (``/v1/schema``, ``/v1/swagger``, ``/v1/arazzo``, ``/v1/json``) cannot send a header, so
whatever authenticates it has to be in its URL, and a URL ends up in browser history and access logs.
The web app therefore exchanges the workspace API key for one of these tokens and puts the token there
instead of the key.

A token is ``<expiry>.<signature>``: the epoch second it stops working, and an HMAC of that and the
version's id. Nothing is stored. It opens that one version, for reading, until it expires; it cannot be
turned back into the key.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
from typing import Optional, Tuple

from pydantic import BaseModel, Field

__all__ = ["PREVIEW_TOKEN_TTL_SECONDS", "PreviewToken", "mint_preview_token", "verify_preview_token"]

#: How long a token opens its version: long enough to load and reload a tab, too short to be worth keeping.
PREVIEW_TOKEN_TTL_SECONDS = 300


class PreviewToken(BaseModel):
    """What ``POST /v1/preview-token/{tenant}/{project}/{version}`` answers."""

    token: str = Field(description="Send it as the `preview_token` query parameter of a viewer URL.")
    expires_at: int = Field(description="When the token stops working, in epoch seconds.")


def _signature(version_id: str, expires_at: int, key: Optional[bytes]) -> str:
    """The URL-safe HMAC-SHA256 of a version's id and an expiry, under ``key`` or the server's key."""
    if key is None:
        from .config import settings

        key = settings.effective_preview_token_key
    digest = hmac.new(key, f"{version_id}:{expires_at}".lower().encode("utf-8"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def mint_preview_token(
    version_id: str, *, now: Optional[float] = None, key: Optional[bytes] = None
) -> Tuple[str, int]:
    """Mint a token for one version. The caller has already checked that the reader may open it.

    Args:
        version_id: The version's record id.
        now: The clock, in epoch seconds; defaults to the current time.
        key: The signing key; defaults to the server's.

    Returns:
        The token, and the epoch second it expires.
    """
    expires_at = int(time.time() if now is None else now) + PREVIEW_TOKEN_TTL_SECONDS
    return f"{expires_at}.{_signature(version_id, expires_at, key)}", expires_at


def verify_preview_token(
    token: str, version_id: str, *, now: Optional[float] = None, key: Optional[bytes] = None
) -> bool:
    """Whether a token was minted for this version and has not expired.

    Args:
        token: The ``preview_token`` a request carried.
        version_id: The record id of the version the request asks for.
        now: The clock, in epoch seconds; defaults to the current time.
        key: The signing key; defaults to the server's.

    Returns:
        ``True`` only for an intact, unexpired token of this version.
    """
    expiry, separator, signature = token.partition(".")
    # Bounded and ASCII before int(): the value comes straight from a URL.
    if not separator or len(expiry) > 12 or not (expiry.isascii() and expiry.isdigit()):
        return False
    expires_at = int(expiry)
    expected = _signature(version_id, expires_at, key)
    if not hmac.compare_digest(expected.encode("ascii"), signature.encode("utf-8", "replace")):
        return False
    return (time.time() if now is None else now) < expires_at
