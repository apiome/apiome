"""Maturity on job results — what an import, export or conversion says about its format (FMT-3, #8019).

The UI badges a beta format (FMT-2). People and agents who drive Apiome from the CLI, the MCP
server or the REST API need the same signal, so every import, export and conversion job result
carries two fields:

* ``maturity`` — ``stable`` or ``beta``, the maturity of the format the job read or wrote
  (:class:`~app.format_maturity.FormatMaturity`).
* ``warnings`` — human-readable notes. A beta format adds one :func:`beta_warning` entry; a stable
  format adds none.

One lookup and one wording live here so the three job kinds, the CLI and the MCP tools cannot
describe the same format differently.
"""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

from .format_maturity import FormatMaturity

__all__ = ["beta_warning", "format_maturity_for", "maturity_and_warnings", "worst_maturity"]


def beta_warning(label: str) -> str:
    """The warning a beta format adds to a job result.

    Args:
        label: The format's key or label, as the caller knows it.

    Returns:
        A one-line sentence naming the format and what *beta* means.
    """
    return (
        f"{label} is a beta format: its round-trip fidelity is not tested in CI, "
        "so check the result before relying on it."
    )


def format_maturity_for(key: Optional[str]) -> FormatMaturity:
    """Look up the maturity of a format by import-source key, alias or export target key.

    An import adapter declares its own maturity. A key with no adapter (an export-only
    destination, or a key this deployment does not know) is ``beta``: a stable format needs an
    adapter to close its round trip, and anything not promised is labelled honestly.

    Args:
        key: An import-source key (``grpc``), an alias (``protobuf``) or an export target key
            (``openapi-3.1``). ``None`` or empty counts as unknown.

    Returns:
        The format's maturity; :attr:`FormatMaturity.BETA` when it cannot be resolved.
    """
    if not key or not key.strip():
        return FormatMaturity.BETA
    from .emitter import get_emitter
    from .import_source import get_import_source, resolve_import_source_key

    candidates = [key]
    emitter = get_emitter(key)
    if emitter is not None:
        candidates.append(emitter.descriptor().key)
    for candidate in candidates:
        adapter = get_import_source(resolve_import_source_key(candidate))
        if adapter is not None and isinstance(adapter.maturity, FormatMaturity):
            return adapter.maturity
    return FormatMaturity.BETA


def maturity_and_warnings(key: Optional[str]) -> Tuple[str, List[str]]:
    """The ``maturity`` and ``warnings`` a job result carries for one format.

    Args:
        key: The format's key (see :func:`format_maturity_for`).

    Returns:
        ``(maturity value, warnings)`` — a beta format yields one :func:`beta_warning` entry.
    """
    maturity = format_maturity_for(key)
    warnings = [beta_warning(key or "This format")] if maturity is FormatMaturity.BETA else []
    return maturity.value, warnings


def worst_maturity(values: Sequence[str]) -> Optional[str]:
    """The least mature of several maturities, for a job that touches more than one format.

    Args:
        values: Maturity values (``stable`` / ``beta``).

    Returns:
        ``beta`` if any value is beta, ``stable`` if all are, ``None`` when empty.
    """
    if not values:
        return None
    return FormatMaturity.BETA.value if FormatMaturity.BETA.value in values else FormatMaturity.STABLE.value
