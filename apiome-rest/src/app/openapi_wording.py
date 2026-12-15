"""
Product wording for the generated OpenAPI document (SCP-2, #8021).

The user-facing name of the catalog is **API Library**, and a catalog item is a **library item**.
REST paths, operation ids, schema names, property names and tags keep ``catalog`` for 1.0, so the
text FastAPI and :mod:`app.openapi_enrichment` derive from those identifiers ("Get Catalog Item",
"Catalog Item Detail schema.") would still show the old name. :func:`apply_product_wording`
rewrites every ``summary`` and ``description`` of the document, and nothing else.

What is left alone: code spans, quoted literals, paths and identifiers (``/v1/catalog/{tenant}``,
``catalog_item_id``, ``'catalog'``), and third-party names (Backstage ``catalog-info.yaml``).
"""

from __future__ import annotations

import re
from typing import Any

#: The keys whose string values are prose a reader sees.
_PROSE_KEYS = frozenset({"summary", "description"})

#: ``catalog`` as a word of prose: not inside an identifier, a path, a code span or a quoted literal.
_CATALOG_WORD = re.compile(
    r"(?<![\w/.\-`'\"_{\[=$@#])(catalog(?:ue)?)(s?)(?![\w/\-`'\"_}\]=(]|\.\w)",
    re.IGNORECASE,
)

#: Words before ``catalog`` that make it a plain list (a rule catalog, a probe catalog).
_LIST_BEFORE = frozenset(
    {
        "authoring", "capability", "check", "code", "error", "family", "field", "group", "metric",
        "probe", "risk", "rule", "rules", "runtime", "scanner's", "service", "side", "spec", "stage", "state", "tool",
        "transparency",
    }
)

#: Text that keeps the word: third-party names.
_KEPT = re.compile(r"Backstage(?:'s)? (?:software )?catalogs?|Compass(?:'s)? catalogs?|Software Catalog", re.IGNORECASE)

#: The verb forms: a "cataloged" server is an imported one.
_VERB_FORM = re.compile(r"(?<![\w/.\-`'\"_])([Cc])atalog(ed|ing)(?![\w/\-`'\"_])")
#: The compounds a sentence makes of the word: "catalog-wide" reads "library-wide".
_COMPOUND = re.compile(r"(?<![\w/.\-`'\"_])([Cc])atalog-(wide|only)(?![\w\-`'\"_])")
_ARTICLE = re.compile(r"\b([Aa])( +)(API Librar)")


def product_wording(text: str) -> str:
    """Return ``text`` with the catalog named as the product names it.

    Args:
        text: One summary or description.

    Returns:
        The text with "catalog item" as "library item", "MCP catalog" as "MCP library", a generic
        catalog (a rule catalog) as a "list", "cataloged" as "imported", and any other "catalog" as
        "API Library". Text
        without the word is returned unchanged.
    """
    if "atalog" not in text and "ATALOG" not in text:
        return text
    kept: list[str] = []

    def keep(match: re.Match[str]) -> str:
        kept.append(match.group(0))
        return f"\x00{len(kept) - 1}\x00"

    def replace(match: re.Match[str]) -> str:
        word, plural = match.group(1), match.group(2)
        capital = word[:1].isupper()
        before = re.search(r"([\w']+)[ \n]+$", text_held[: match.start()])
        after = re.match(r"[ \n]+(\w+)", text_held[match.end() :])
        previous = before.group(1).lower() if before else ""
        following = after.group(1).lower() if after else ""
        if not plural and following.startswith("item"):
            return "Library" if capital else "library"
        if word.lower() == "catalogue" or previous in _LIST_BEFORE:
            return ("List" if capital else "list") + plural
        if previous == "mcp":
            stem = "Librar" if capital else "librar"
            return stem + ("ies" if plural else "y")
        return "API Libraries" if plural else "API Library"

    text_held = _KEPT.sub(keep, text)
    out = _CATALOG_WORD.sub(replace, text_held)
    out = _COMPOUND.sub(lambda m: ("L" if m.group(1) == "C" else "l") + "ibrary-" + m.group(2), out)
    out = _VERB_FORM.sub(lambda m: ("I" if m.group(1) == "C" else "i") + "mport" + m.group(2), out)
    out = _ARTICLE.sub(lambda m: f"{m.group(1)}n{m.group(2)}{m.group(3)}", out)
    return re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], out)


def apply_product_wording(node: Any) -> None:
    """Rewrite every ``summary`` and ``description`` under ``node`` in place.

    Args:
        node: The OpenAPI document, or any part of it (a dict or a list).
    """
    if isinstance(node, dict):
        for key, value in node.items():
            if key in _PROSE_KEYS and isinstance(value, str):
                node[key] = product_wording(value)
            else:
                apply_product_wording(value)
    elif isinstance(node, list):
        for value in node:
            apply_product_wording(value)
