"""The codes × strictness profiles table, generated into the docs (SCT-2.4, #7381). Pure.

Two outputs come from :func:`app.contract_check_findings.profile_table`:

* the table on *Contract findings* (``ship/contracts/contract-findings.mdx``), between its
  ``contract-check-rules:begin`` and ``contract-check-rules:end`` markers;
* the published JSON file ``apiome-docs/static/contracts/contract-check-rules.json``, which the
  page links to so a pipeline can read every code and its severity per profile.

``scripts/generate_contract_check_rules_doc.py`` writes both; ``tests/test_contract_check_findings.py``
regenerates them in memory and fails when the committed files drift.
"""

from __future__ import annotations

import json
from typing import Any, Dict

from .contract_check_findings import PROFILES, profile_table
from .docs_site import DOCS_SITE_PAGES_ROOT

__all__ = [
    "BEGIN_MARKER",
    "END_MARKER",
    "REGENERATE_COMMAND",
    "RULES_JSON_PATH",
    "RULES_JSON_URL",
    "RULES_PAGE",
    "apply_rules_table",
    "render_rules_json",
    "render_rules_table",
]

#: The docs page (monorepo-relative).
RULES_PAGE = f"{DOCS_SITE_PAGES_ROOT}/ship/contracts/contract-findings.mdx"
#: The published JSON file (monorepo-relative) and the site path it is served at.
RULES_JSON_PATH = "apiome-docs/static/contracts/contract-check-rules.json"
RULES_JSON_URL = "/contracts/contract-check-rules.json"
#: How to regenerate both, from the monorepo root.
REGENERATE_COMMAND = "cd apiome-rest && uv run python scripts/generate_contract_check_rules_doc.py"

BEGIN_MARKER = (
    "{/* contract-check-rules:begin — generated, do not edit by hand. Regenerate with: " f"{REGENERATE_COMMAND} */}}"
)
END_MARKER = "{/* contract-check-rules:end */}"


def render_rules_json() -> str:
    """The published JSON file's text.

    Returns:
        :func:`profile_table` as indented JSON with a trailing newline.
    """
    table: Dict[str, Any] = profile_table()
    return json.dumps(table, indent=2, ensure_ascii=False) + "\n"


def render_rules_table() -> str:
    """The generated region of the docs page, markers included.

    Returns:
        The begin marker, a header row (the default profile's column marked "(default)"), one row
        per code with its severity in each profile, and the end marker, with no trailing newline.
    """
    table = profile_table()
    default = table["defaultProfile"]
    headings = [f"{name} (default)" if name == default else name for name in PROFILES]
    lines = [
        BEGIN_MARKER,
        "",
        "| Code | " + " | ".join(heading.capitalize() for heading in headings) + " |",
        "| --- |" + " --- |" * len(PROFILES),
    ]
    for row in table["rules"]:
        cells = " | ".join(row["severities"][name] for name in PROFILES)
        lines.append(f"| `{row['code']}` | {cells} |")
    lines.extend(["", END_MARKER])
    return "\n".join(lines)


def apply_rules_table(text: str) -> str:
    """Replace the generated region of the page with a fresh rendering.

    Args:
        text: The page's current text.

    Returns:
        The page with everything from the begin marker to the end marker replaced.

    Raises:
        ValueError: When the page does not hold exactly one begin marker followed by one end marker.
    """
    begin = text.find(BEGIN_MARKER)
    end = text.find(END_MARKER)
    if begin < 0 or end < begin or text.count(BEGIN_MARKER) != 1 or text.count(END_MARKER) != 1:
        raise ValueError(f"{RULES_PAGE} must hold one '{BEGIN_MARKER}' followed by one '{END_MARKER}'.")
    return text[:begin] + render_rules_table() + text[end + len(END_MARKER) :]
