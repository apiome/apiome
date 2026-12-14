"""Tests for the generated maturity blocks in the guide (FMT-4, #8020).

The **drift gate** regenerates every managed page in memory and compares it with the committed
copy, so a promoted or demoted format, or a new import page, turns the build red until
``scripts/generate_format_maturity_docs.py`` is rerun.

The **coverage gate** keeps :data:`IMPORT_PAGE_FORMATS` complete and true: every ``*-import`` page
is mapped (or listed as not a format), and every mapped key is an importable format.

The rest pins the block rendering and the placement rules on small inputs.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Dict

import pytest

from app.format_matrix import build_format_matrix
from app.format_maturity import FormatMaturity
from app.format_maturity_docs import (
    BETA_ADMONITION_MARKER,
    FORMAT_MATURITY_DOCS_PAGE,
    IMPORT_PAGE_FORMATS,
    NOT_A_FORMAT_PAGES,
    REGENERATE_COMMAND,
    STABLE_LIST_MARKER,
    apply_marked_block,
    import_page_path,
    maturity_by_key,
    render_all,
    render_beta_admonition,
    render_import_page,
    render_stable_list,
    stale_pages,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
BRING_IN = REPO_ROOT / "apiome-docs/docs/bring-in"

PAGE = """---
title: "Import a thing"
description: "A page."
---

Intro paragraph.
"""


def _read(path: str) -> str:
    """Read a monorepo-relative file as UTF-8."""
    return (REPO_ROOT / path).read_text(encoding="utf-8")


def _row(key: str, label: str, maturity: FormatMaturity) -> SimpleNamespace:
    """A stand-in matrix row carrying only what this module reads."""
    return SimpleNamespace(key=key, label=label, maturity=maturity)


@pytest.fixture(scope="module")
def rows_by_key() -> Dict[str, object]:
    """The real matrix, by key."""
    return maturity_by_key()


# ===========================================================================
# Drift and coverage gates
# ===========================================================================


def test_committed_pages_match_a_fresh_generation() -> None:
    stale = stale_pages(_read)
    assert not stale, f"Stale maturity blocks in {stale}. Regenerate with: {REGENERATE_COMMAND}"


def test_every_import_page_is_mapped() -> None:
    on_disk = {
        path.stem
        for path in BRING_IN.glob("*.md")
        if path.stem.endswith("-import") or path.stem == "zos-connect-binding"
    }
    mapped = set(IMPORT_PAGE_FORMATS) | set(NOT_A_FORMAT_PAGES)
    assert on_disk - mapped == set(), "import pages with no format mapping"
    assert mapped - on_disk == set(), "mapped pages that no longer exist"


def test_every_mapped_key_is_an_importable_format(rows_by_key: Dict[str, object]) -> None:
    for slug, keys in IMPORT_PAGE_FORMATS.items():
        assert keys, slug
        for key in keys:
            assert key in rows_by_key, f"{slug}: {key!r} is not a registry key"
            assert rows_by_key[key].import_support.supported, f"{slug}: {key!r} is not importable"


def test_every_beta_page_carries_the_admonition(rows_by_key: Dict[str, object]) -> None:
    for slug, keys in IMPORT_PAGE_FORMATS.items():
        text = _read(import_page_path(slug))
        has_beta = any(rows_by_key[k].maturity is FormatMaturity.BETA for k in keys)
        has_block = f"<!-- {BETA_ADMONITION_MARKER}:start" in text
        assert has_block == has_beta, slug
        if has_beta:
            assert "](./format-maturity.md)" in text, slug


def test_stable_pages_carry_no_admonition() -> None:
    """Avro and Postman are stable: their pages stay clean."""
    for slug in ("avro-import", "postman-import"):
        assert ":::caution Beta format" not in _read(import_page_path(slug)), slug


def test_format_maturity_page_lists_every_stable_format() -> None:
    page = _read(FORMAT_MATURITY_DOCS_PAGE)
    for row in build_format_matrix().formats:
        listed = f"(`{row.key}`)" in page
        assert listed == (row.maturity is FormatMaturity.STABLE), row.key


def test_render_all_covers_every_page() -> None:
    rendered = render_all(_read)
    assert FORMAT_MATURITY_DOCS_PAGE in rendered
    for slug in IMPORT_PAGE_FORMATS:
        assert import_page_path(slug) in rendered


# ===========================================================================
# Rendering
# ===========================================================================


def test_admonition_names_one_beta_format() -> None:
    block = render_beta_admonition(["RAML"], "./format-maturity.md")
    assert ":::caution Beta format" in block
    assert "RAML is a **beta** format" in block
    assert "[Format maturity](./format-maturity.md)" in block
    assert block.endswith(f"<!-- {BETA_ADMONITION_MARKER}:end -->\n")


def test_admonition_names_several_beta_formats() -> None:
    block = render_beta_admonition(["CUE", "Pkl", "Dhall"], "./format-maturity.md")
    assert "CUE, Pkl and Dhall are **beta** formats" in block


def test_admonition_refuses_no_formats() -> None:
    with pytest.raises(ValueError):
        render_beta_admonition([], "./format-maturity.md")


def test_stable_list_is_sorted_and_skips_beta() -> None:
    rows = [
        _row("b", "Beta one", FormatMaturity.BETA),
        _row("z", "Zed", FormatMaturity.STABLE),
        _row("a", "alpha", FormatMaturity.STABLE),
    ]
    block = render_stable_list(rows)
    assert "- **alpha** (`a`)\n- **Zed** (`z`)" in block
    assert "`b`" not in block
    assert block.startswith(f"<!-- {STABLE_LIST_MARKER}:start")


# ===========================================================================
# Placement
# ===========================================================================


def test_block_is_inserted_after_the_front_matter() -> None:
    block = render_beta_admonition(["RAML"], "./format-maturity.md")
    out = apply_marked_block(PAGE, BETA_ADMONITION_MARKER, block)
    _front, body = out.split("---\n\n", 1)
    assert body.startswith(f"<!-- {BETA_ADMONITION_MARKER}:start")
    assert body.endswith("\n\nIntro paragraph.\n")


def test_insertion_is_idempotent() -> None:
    block = render_beta_admonition(["RAML"], "./format-maturity.md")
    once = apply_marked_block(PAGE, BETA_ADMONITION_MARKER, block)
    assert apply_marked_block(once, BETA_ADMONITION_MARKER, block) == once


def test_block_is_replaced_in_place() -> None:
    old = render_beta_admonition(["RAML"], "./format-maturity.md")
    new = render_beta_admonition(["RAML", "WADL"], "./format-maturity.md")
    page = apply_marked_block(PAGE, BETA_ADMONITION_MARKER, old)
    out = apply_marked_block(page, BETA_ADMONITION_MARKER, new)
    assert "RAML and WADL are" in out
    assert out.count(f"<!-- {BETA_ADMONITION_MARKER}:start") == 1


def test_removing_the_block_restores_the_page() -> None:
    """A promoted format loses its block and the page reads as before."""
    block = render_beta_admonition(["RAML"], "./format-maturity.md")
    page = apply_marked_block(PAGE, BETA_ADMONITION_MARKER, block)
    assert apply_marked_block(page, BETA_ADMONITION_MARKER, None) == PAGE


def test_removing_an_absent_block_is_a_no_op() -> None:
    assert apply_marked_block(PAGE, BETA_ADMONITION_MARKER, None) == PAGE


def test_page_without_front_matter_is_refused() -> None:
    block = render_beta_admonition(["RAML"], "./format-maturity.md")
    with pytest.raises(ValueError):
        apply_marked_block("No front matter.\n", BETA_ADMONITION_MARKER, block)


def test_render_import_page_follows_maturity() -> None:
    rows = {
        "raml": _row("raml", "RAML", FormatMaturity.BETA),
        "avro": _row("avro", "Avro", FormatMaturity.STABLE),
    }
    assert "RAML is a **beta** format" in render_import_page(PAGE, ("raml",), rows)
    assert render_import_page(PAGE, ("avro",), rows) == PAGE
    mixed = render_import_page(PAGE, ("avro", "raml"), rows)
    assert "RAML is a **beta** format" in mixed and "Avro" not in mixed


def test_render_import_page_refuses_an_unknown_key() -> None:
    with pytest.raises(KeyError):
        render_import_page(PAGE, ("nope",), {})
