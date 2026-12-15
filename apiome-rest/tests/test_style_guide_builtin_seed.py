"""The seeded built-in style guide lists exactly the rules the live registry has.

The seed is a hand-written SQL list (the newest ``seed_builtin_style_guide`` migration). A rule
added to, or removed from, the registry without a matching migration would leave tenants with a
built-in guide that disagrees with the linter, so this test fails until the two match.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.lint_rule_registry import builtin_rule_descriptors

#: The newest migration that rewrites ``apiome.seed_builtin_style_guide``.
SEED_MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "apiome-db"
    / "scripts"
    / "V499__style_guide_builtin_reseed_without_data_contract_8016.sql"
)


def _seeded_rules() -> dict[str, str]:
    """Return ``{rule_id: severity}`` for every row the seed migration lists."""
    rows = re.findall(
        r"^\s*\('([A-Za-z0-9.\-]+)',\s*'(error|warning|info)'\)",
        SEED_MIGRATION.read_text(encoding="utf-8"),
        re.M,
    )
    return dict(rows)


def test_the_seeded_builtin_guide_matches_the_live_rule_registry() -> None:
    """Every registry rule is seeded at its default severity, and nothing else is."""
    registry = {d.rule_id: d.default_severity for d in builtin_rule_descriptors()}
    assert _seeded_rules() == registry


def test_the_seed_holds_no_rule_of_a_removed_format() -> None:
    """The copybook (SCP-3) and data-contract (SCP-4) packs are gone from the seed."""
    removed = [r for r in _seeded_rules() if r.startswith(("cobolcopybook.", "data-contract."))]
    assert removed == []
