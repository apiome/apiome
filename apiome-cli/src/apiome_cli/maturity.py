"""Format maturity on job results — what the CLI prints for it (FMT-3, #8019).

Import, export and conversion results carry ``maturity`` (``stable`` or ``beta``) and ``warnings``
(a beta format adds one sentence saying its round-trip fidelity is not tested in CI). The UI badges
a beta format; this module gives the command line the same signal, in one place, so the three
commands word it identically.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

#: The ``maturity`` value of a format Apiome stands behind with a round-trip test in CI.
STABLE = "stable"
#: The ``maturity`` value of every other format: shipped and usable, but not gated by CI.
BETA = "beta"
#: The values the API sends. Anything else is shown as-is rather than guessed at.
MATURITIES: tuple[str, ...] = (STABLE, BETA)


def maturity_label(value: Any) -> str:
    """Render a ``maturity`` value for a table cell.

    Args:
        value: The row's ``maturity`` field.

    Returns:
        ``Stable`` or ``Beta``; an unknown string as it came; an empty cell when absent.
    """
    if not isinstance(value, str) or not value:
        return ""
    return value.capitalize() if value in MATURITIES else value


def maturity_notice_lines(payload: Mapping[str, Any] | None) -> list[str]:
    """Build the lines a job result prints for its format's maturity.

    Args:
        payload: A job result (import, export or conversion) that may carry ``maturity`` and
            ``warnings``.

    Returns:
        Nothing for a stable format or a result without the fields; for a beta format a
        ``Format maturity: beta`` line followed by one ``Warning:`` line per string warning.
    """
    if not isinstance(payload, Mapping) or payload.get("maturity") != BETA:
        return []
    lines = ["Format maturity: beta"]
    warnings = payload.get("warnings")
    if isinstance(warnings, list):
        lines.extend(f"Warning: {item}" for item in warnings if isinstance(item, str) and item)
    return lines
