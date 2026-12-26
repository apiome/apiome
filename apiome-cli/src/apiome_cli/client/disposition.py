"""File names offered by the server: the one parser of ``Content-Disposition`` (#7669).

A name from a response header or a job result is untrusted text. Before it is joined to a
local folder it goes through :func:`safe_filename`, which keeps the last path segment only.
"""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote

__all__ = ["filename_from_disposition", "safe_filename"]

_FILENAME_STAR = re.compile(r"filename\*\s*=\s*UTF-8''([^;]+)", re.IGNORECASE)
_FILENAME = re.compile(r'filename\s*=\s*"([^"]*)"', re.IGNORECASE)


def safe_filename(name: str | None) -> str | None:
    """Reduce a server-supplied name to a bare file name.

    Args:
        name: The name the server sent; ``\\`` counts as a separator, like ``/``.

    Returns:
        The last path segment, or ``None`` when nothing usable is left: empty, ``.``,
        ``..``, or a name holding a control character.
    """
    bare = Path((name or "").replace("\\", "/")).name.strip()
    if bare in ("", ".", "..") or not bare.isprintable():
        return None
    return bare


def filename_from_disposition(disposition: str | None) -> str | None:
    """The file name a ``Content-Disposition`` header offers, never a path.

    Args:
        disposition: The header's value, or ``None``. RFC 5987 ``filename*=UTF-8''…``
            wins over ``filename="…"``.

    Returns:
        A bare file name (see :func:`safe_filename`), or ``None`` when the header names no
        usable file.
    """
    if not disposition:
        return None
    star = _FILENAME_STAR.search(disposition)
    if star:
        return safe_filename(unquote(star.group(1).strip()))
    plain = _FILENAME.search(disposition)
    return safe_filename(plain.group(1)) if plain else None
