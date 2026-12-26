"""Human output of ``apiome pact capture-settings show|set`` — RMK-6 (#7730).

Prints what the Pacts **Settings → Mock capture** tab shows; ``json`` is handled by the command (the
server's document as it is).
"""

from __future__ import annotations

from typing import Any, Mapping

__all__ = ["settings_lines"]


def settings_lines(settings: Mapping[str, Any], fmt: str, *, saved: bool = False) -> list[str]:
    """``show`` and ``set``: who may record without a key, the retention, and what was refused.

    Args:
        settings: The ``GET`` / ``PUT …/pact-captures/settings`` document.
        fmt: ``table`` or ``markdown``.
        saved: Lead with "Mock capture settings saved." (``set``).

    Returns:
        The lines to print.
    """
    bullet = "- " if fmt == "markdown" else "  "
    lines = ["Mock capture settings saved."] if saved else []
    cidrs = [str(cidr) for cidr in settings.get("allowed_cidrs") or []]
    if cidrs:
        lines.append("Calls tagged X-Mock-Capture are recorded without an API key only from:")
        lines += [bullet + cidr for cidr in cidrs]
    else:
        lines.append(
            "Calls tagged X-Mock-Capture are recorded only with an API key of this workspace; "
            "no address may record without one."
        )
    days = int(settings.get("retention_days") or 0)
    lines.append(f"Captured calls are kept {days} day{'' if days == 1 else 's'}.")
    refused = int(settings.get("refused_calls") or 0)
    if refused:
        reason = settings.get("last_refused_reason")
        lines.append(
            f"{refused:,} tagged call{'' if refused == 1 else 's'} had no session to go to"
            + (f"; last reason: {reason}." if reason else ".")
        )
    if not settings.get("can_edit"):
        lines.append("You can read these settings; changing them needs the Pacts admin permission (pacts:delete).")
    return lines
