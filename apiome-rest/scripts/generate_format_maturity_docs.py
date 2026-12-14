#!/usr/bin/env python3
"""
Write the registry-derived maturity blocks into the guide (FMT-4, #8020).

Writes:
  - apiome-docs/docs/bring-in/*-import.md      (a Beta admonition on every beta format's page)
  - apiome-docs/docs/bring-in/format-maturity.md (the list of stable formats)

Only the marked blocks are rewritten; the rest of each page is hand-written. Every maturity comes
from `app.format_matrix`, the traversal behind `GET /v1/formats/matrix`, so promoting a format to
stable removes its Beta admonition on the next run.

Run from apiome-rest:
    uv run python scripts/generate_format_maturity_docs.py

Exits non-zero when `--check` is passed and any page is stale, so the same script is usable as a
CI gate. `tests/test_format_maturity_docs.py` asserts the same thing.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

project_root = Path(__file__).resolve().parent.parent
src = project_root / "src"
if str(src) not in sys.path:
    sys.path.insert(0, str(src))

from app.format_maturity_docs import REGENERATE_COMMAND, render_all  # noqa: E402

MONOREPO = project_root.parent


def _read(path: str) -> str:
    """Read a monorepo-relative file as UTF-8.

    Args:
        path: Monorepo-relative path.

    Returns:
        The file's text.
    """
    return (MONOREPO / path).read_text(encoding="utf-8")


def main() -> int:
    """Write (or check) every managed page.

    Returns:
        ``0`` on success; ``1`` when ``--check`` found a stale page.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Do not write; exit non-zero if any managed page differs from a fresh generation.",
    )
    args = parser.parse_args()

    stale = []
    for path, text in sorted(render_all(_read).items()):
        if _read(path) == text:
            continue
        if args.check:
            stale.append(path)
            continue
        (MONOREPO / path).write_text(text, encoding="utf-8")
        print(f"Wrote {path}")

    if stale:
        print(
            "Format maturity blocks are out of date in:\n  "
            + "\n  ".join(stale)
            + f"\nRegenerate with: {REGENERATE_COMMAND}",
            file=sys.stderr,
        )
        return 1
    if args.check:
        print("Format maturity blocks are up to date on every managed page.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
