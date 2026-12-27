"""Combine the speed budgets of several benchmark runs into the committed baseline (REL-15, #8105).

    uv run python scripts/merge_speed_budgets.py --into tests/scale/scale_budgets.json RUN1 RUN2 RUN3

Each RUN is the budget file one run of the workflow uploaded. The new baseline holds the median of
each number. Every stage that grew more than three times is printed: each needs a written reason in
``docs/scale_benchmarks.md``. Steps: ``apiome-docs/docs/admin/speed-checks.mdx``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from scale_benchmark import load_budgets, merge_budgets, save_budgets  # noqa: E402

#: A budget that grows by more than this needs a written reason.
NEEDS_A_REASON = 3.0


def grown(old: Dict[str, Any], new: Dict[str, Any]) -> List[str]:
    """One line for each stage whose time budget grew more than :data:`NEEDS_A_REASON` times."""
    lines = []
    for name, entry in new["fixtures"].items():
        before = (old.get("fixtures") or {}).get(name, {}).get("stages", {})
        for stage, budget in entry["stages"].items():
            was = before.get(stage, {}).get("wall_ms")
            if was and budget["wall_ms"] > was * NEEDS_A_REASON:
                lines.append(f"{name} · {stage}: {was} ms to {budget['wall_ms']} ms ({budget['wall_ms'] / was:.1f}x)")
    return lines


def main(argv: Optional[List[str]] = None) -> int:
    """Merge the runs into the baseline.

    Args:
        argv: The arguments; the process's own when left out.

    Returns:
        The exit status: ``0``, or ``1`` when the runs cannot be combined (nothing is written).
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("runs", nargs="+", type=Path, help="budget files, one for each run")
    parser.add_argument("--into", required=True, type=Path, help="the committed budget file to replace")
    args = parser.parse_args(argv)
    for path in args.runs:
        if not path.is_file():
            parser.error(f"no such file: {path}")

    old = load_budgets(args.into)
    try:
        new = merge_budgets([load_budgets(path) for path in args.runs])
    except ValueError as error:
        print(f"not merged: {error}", file=sys.stderr)
        return 1
    save_budgets(new, args.into)
    print(f"{args.into}: the median of {len(args.runs)} runs")
    for line in grown(old, new):
        print(f"needs a reason: {line}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
