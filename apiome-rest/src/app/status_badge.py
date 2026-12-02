"""Drawing a flat two-part status badge — the look the Pact (PFX-1.10) and Contracts (SCT-7.3) badges share.

Pure: text in, an SVG document or a shields.io endpoint document out.
"""

from __future__ import annotations

from typing import Any, Dict
from xml.sax.saxutils import escape

__all__ = ["FAILING_COLOUR", "PASSING_COLOUR", "UNKNOWN_COLOUR", "badge_label", "draw_badge", "shields_document"]

#: The right-hand colours (hex, so the SVG stands alone).
PASSING_COLOUR = "#2ea44f"
FAILING_COLOUR = "#d1242f"
UNKNOWN_COLOUR = "#8b949e"
_LABEL_COLOUR = "#555555"

#: Approximate width of one character of the 11px Verdana the badge uses, and the padding per side.
_CHAR_WIDTH = 6.6
_PADDING = 10
_MAX_LABEL = 60


def badge_label(label: str, fallback: str) -> str:
    """A label made safe to draw.

    Args:
        label: The text.
        fallback: Used when nothing printable is left.

    Returns:
        The text without control characters, cut at 60 characters.
    """
    text = "".join(ch for ch in label if ch.isprintable()).strip() or fallback
    return text if len(text) <= _MAX_LABEL else text[: _MAX_LABEL - 1] + "…"


def _width(text: str) -> int:
    """The drawn width of a piece of badge text, padding included."""
    return int(len(text) * _CHAR_WIDTH + 2 * _PADDING)


def draw_badge(label: str, message: str, colour: str) -> str:
    """Draw ``<label> | <message>``.

    Args:
        label: The left-hand text, from :func:`badge_label`. Escaped here.
        message: The right-hand word. Escaped here.
        colour: The right-hand colour (one of this module's constants).

    Returns:
        A standalone SVG document (``role="img"`` with an accessible name).
    """
    left_width, right_width = _width(label), _width(message)
    total = left_width + right_width
    left_x = left_width / 2
    right_x = left_width + right_width / 2
    name = escape(f"{label}: {message}", {'"': "&quot;"})
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total}" height="20" role="img" aria-label="{name}">'
        f"<title>{name}</title>"
        f'<clipPath id="r"><rect width="{total}" height="20" rx="3"/></clipPath><g clip-path="url(#r)">'
        f'<rect width="{left_width}" height="20" fill="{_LABEL_COLOUR}"/>'
        f'<rect x="{left_width}" width="{right_width}" height="20" fill="{colour}"/>'
        "</g>"
        '<g fill="#fff" text-anchor="middle" font-family="Verdana,Geneva,DejaVu Sans,sans-serif" font-size="11">'
        f'<text x="{left_x}" y="14">{escape(label)}</text>'
        f'<text x="{right_x}" y="14">{escape(message)}</text>'
        "</g></svg>"
    )


def shields_document(label: str, message: str, colour: str) -> Dict[str, Any]:
    """The JSON document shields.io's ``/endpoint`` badge reads.

    Args:
        label: The left-hand text.
        message: The right-hand word.
        colour: A shields.io colour name.

    Returns:
        ``{"schemaVersion": 1, "label", "message", "color"}``.
    """
    return {"schemaVersion": 1, "label": label, "message": message, "color": colour}
