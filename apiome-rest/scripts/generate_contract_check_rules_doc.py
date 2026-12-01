#!/usr/bin/env python3
"""
Write the contract-check codes × strictness profiles table (SCT-2.4, #7381).

Writes:
  - apiome-docs/docs/ship/contracts/contract-findings.mdx (only the region between its
    `contract-check-rules:begin` and `contract-check-rules:end` markers)
  - apiome-docs/static/contracts/contract-check-rules.json (the machine-readable table)

Both come from `app.contract_check_findings.profile_table`. `tests/test_contract_check_findings.py`
regenerates them in memory and fails when the committed files drift.

Run from apiome-rest:
    uv run python scripts/generate_contract_check_rules_doc.py

Pass `--check` to write nothing and exit non-zero when either file is stale.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent
src = project_root / "src"
if str(src) not in sys.path:
    sys.path.insert(0, str(src))

from app.contract_check_rules_doc import (  # noqa: E402
    REGENERATE_COMMAND,
    RULES_JSON_PATH,
    RULES_PAGE,
    apply_rules_table,
    render_rules_json,
)

MONOREPO = project_root.parent


def main() -> int:
    """Write (or check) the generated table and JSON file.

    Returns:
        ``0`` on success; ``1`` when ``--check`` found a committed file stale.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Do not write; exit non-zero when a file is stale.")
    args = parser.parse_args()

    page = MONOREPO / RULES_PAGE
    data = MONOREPO / RULES_JSON_PATH
    outputs = {page: apply_rules_table(page.read_text(encoding="utf-8")), data: render_rules_json()}

    if args.check:
        stale = [
            path for path, text in outputs.items() if not path.is_file() or path.read_text(encoding="utf-8") != text
        ]
        for path in stale:
            print(
                f"{path.relative_to(MONOREPO)} is out of date. Regenerate with: {REGENERATE_COMMAND}", file=sys.stderr
            )
        return 1 if stale else 0

    for path, text in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"Wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
