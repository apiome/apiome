"""Generated supported-formats reference page — FMT-1.2 (#5413).

The import guide used to state *"Supported inputs: OpenAPI 3.x, Swagger 2.0,
Arazzo 1.0, JSON Schema 2020-12"*. That is true of the **Projects** importer and silent about the
Catalog importer carrying the other thirty-nine formats, so an evaluator reading our documentation
concluded Apiome supports four. A second copy of the list lived in the UI's format gallery. Three
sources of truth, no way to keep them aligned.

This module removes the prose claim by **deriving** the page from the one place that already knows
the answer: the format matrix (:func:`app.format_matrix.build_format_matrix`, FMT-1.5), which reads
the import-source registry, the emitter registry, the source-format capability registry and the
import-routing rule, and is served verbatim at ``GET /v1/formats/matrix``.

That indirection is the point. The page and the endpoint are two renderings of **one** traversal of
the registries, so they cannot disagree: there is no second walk here to fall behind, and a format
added to the registries reaches the page and the API in the same commit. Only the *presentation* —
which columns, which order, which prose — lives in this module.

The rendering is kept here (rather than in the script that writes the file) so a test can regenerate
the page in memory and compare it byte-for-byte against the committed copy. That test is the drift
gate: the pytest suite runs in CI, so a registry change that is not accompanied by a regenerated
page turns the build red.

Everything here is **pure and deterministic** — same registries in, same bytes out — because a
generator whose output wobbles between runs cannot be drift-checked at all.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from .canonical_model import ApiParadigm
from .docs_site import guide_page, render_front_matter
from .format_capability_registry import CapabilityProvenance, NativeHierarchy
from .format_matrix import (
    INTERNAL_FORMAT_KEYS,
    FormatMatrixRow,
    build_format_matrix,
    is_shipped_import_source,
    shipped_emitters,
)
from .format_maturity import FormatMaturity
from .format_version_coverage import FormatVersion, VersionCoverage, VersionSupport

__all__ = [
    "SUPPORTED_FORMATS_DOCS_PAGE",
    "REGENERATE_COMMAND",
    "INTERNAL_FORMAT_KEYS",
    "FormatRow",
    "VersionCoverage",
    "collect_format_rows",
    "is_shipped_import_source",
    "render_supported_formats_page",
    "shipped_emitters",
]

#: Path of the generated page, relative to the monorepo root.
SUPPORTED_FORMATS_DOCS_PAGE = guide_page("bring-in", "supported-formats")

#: The one command that regenerates the page. Quoted in the file header and in the drift test's
#: failure message, so a contributor who breaks the gate is told exactly how to fix it.
REGENERATE_COMMAND = "cd apiome-rest && uv run python scripts/generate_supported_formats_doc.py"

#: Paradigm section order and heading. Fixed rather than sorted so the page reads from the most
#: familiar paradigm to the most specialized, and so adding a paradigm is a deliberate edit here.
_PARADIGM_SECTIONS: Tuple[Tuple[ApiParadigm, str], ...] = (
    (ApiParadigm.REST, "REST"),
    (ApiParadigm.RPC, "RPC"),
    (ApiParadigm.EVENT, "Event"),
    (ApiParadigm.GRAPH, "Graph"),
    (ApiParadigm.DATA_SCHEMA, "Data schema"),
    (ApiParadigm.AGENT, "Agent"),
)

# ``INTERNAL_FORMAT_KEYS``, :func:`is_shipped_import_source` and :func:`shipped_emitters` are
# re-exported from :mod:`app.format_matrix`, which owns "what does this repository ship". They stay
# importable from here because the FMT-1.4 corpus parity gate reads them by this name, and because
# the set of documented formats and the set of gated formats must not drift apart.

#: The em dash used for "not applicable" cells, so an empty cell never reads as a missing fact.
_NONE = "—"


def _escape_cell(text: str) -> str:
    """Make ``text`` safe inside a Markdown table cell.

    A literal ``|`` would end the cell and silently shift every column after it, and a newline
    would end the row. Both are escaped/flattened rather than dropped, so no registry prose is lost.

    Args:
        text: Raw text from a registry descriptor or capability entry.

    Returns:
        The text with pipes escaped and all whitespace collapsed to single spaces.
    """
    return " ".join(text.replace("|", "\\|").split())


def _code_list(values: Sequence[str]) -> str:
    """Render ``values`` as comma-separated inline code, or the not-applicable dash.

    Args:
        values: Already-ordered tokens (format keys, extensions, input kinds).

    Returns:
        ``` `a`, `b` ``` style Markdown, or :data:`_NONE` when the sequence is empty.
    """
    if not values:
        return _NONE
    return ", ".join(f"`{_escape_cell(v)}`" for v in values)


@dataclass(frozen=True)
class FormatRow:
    """One format's row on the generated page.

    Every field is read from a registry — nothing here is asserted by this module — so a row is a
    view of the running system rather than a claim about it.
    """

    key: str
    label: str
    paradigm: ApiParadigm
    #: FMT-1 (#8017): ``stable`` (round-trip tested in CI) or ``beta``. Separate from the runtime
    #: availability fields below, which only say whether this deployment has the toolchain.
    maturity: FormatMaturity
    input_kinds: Tuple[str, ...]
    supports_live_discovery: bool
    format_keys: Tuple[str, ...]
    file_extensions: Tuple[str, ...]
    can_import: bool
    can_export: bool
    export_label: Optional[str]
    publishable: bool
    import_available: bool
    import_unavailable_reason: Optional[str]
    export_available: bool
    native_hierarchy: NativeHierarchy
    provenance: CapabilityProvenance
    boundary_notes: Tuple[str, ...]
    version_coverage: VersionCoverage
    #: FMT-6.10: the reviewed implementation-guide statement of an EDI-family format, else ``None``.
    implementation_guide_statement: Optional[str] = None

    @property
    def direction(self) -> str:
        """The import/export column value: what a reader can actually do with this format."""
        if self.can_import and self.can_export:
            return "Import + export"
        if self.can_import:
            return "Import only"
        if self.can_export:
            return "Export only"
        return _NONE  # pragma: no cover - a row exists because one of the two is true

    @property
    def anchor(self) -> str:
        """The stable HTML anchor for this format's boundary entry."""
        return f"format-{self.key}"


def _row_from_matrix(entry: FormatMatrixRow) -> FormatRow:
    """Project one matrix row onto the page's row shape.

    A pure field mapping — every value already came from a registry when the matrix was built, so
    nothing is asserted or recomputed here.

    Args:
        entry: One row of :func:`app.format_matrix.build_format_matrix`.

    Returns:
        The page's view of that format.
    """
    return FormatRow(
        key=entry.key,
        label=entry.label,
        paradigm=entry.paradigm,
        maturity=entry.maturity,
        input_kinds=tuple(entry.import_support.input_kinds),
        supports_live_discovery=entry.import_support.supports_live_discovery,
        format_keys=tuple(entry.version_coverage),
        file_extensions=tuple(entry.file_extensions),
        can_import=entry.import_support.supported,
        can_export=entry.export_support.supported,
        export_label=entry.export_support.label,
        publishable=entry.import_support.publishable,
        import_available=entry.import_support.available,
        import_unavailable_reason=entry.import_support.unavailable_reason,
        # A format with no emitter has no export to be unavailable: the page's availability cell
        # only ever speaks about an export that exists, so "not applicable" reads as available.
        export_available=(
            entry.export_support.available if entry.export_support.supported else True
        ),
        native_hierarchy=entry.capability.native_hierarchy,
        provenance=entry.capability.provenance,
        boundary_notes=tuple(entry.capability.notes),
        version_coverage=entry.capability.version_coverage,
        implementation_guide_statement=(
            entry.capability.implementation_guide.statement
            if entry.capability.implementation_guide is not None
            else None
        ),
    )


def collect_format_rows() -> List[FormatRow]:
    """Build one :class:`FormatRow` per documented format, sorted by label then key.

    Reads :func:`app.format_matrix.build_format_matrix` — the same payload
    ``GET /v1/formats/matrix`` serves — rather than walking the registries a second time, so the
    page and the endpoint describe an identical format surface by construction.

    Returns:
        The rows, deterministically ordered.
    """
    return [_row_from_matrix(entry) for entry in build_format_matrix().formats]


def _availability_cell(row: FormatRow) -> str:
    """Render the runtime-availability cell for one row.

    A format whose adapter hard-requires an absent toolchain is reported as unavailable **with the
    reason**, because "gRPC is unsupported" and "this deployment has no `buf`" are different facts
    and only one of them is about the product.
    """
    if row.can_import and not row.import_available:
        reason = row.import_unavailable_reason or "Requires a toolchain absent from this runtime."
        return f"Needs toolchain — {_escape_cell(reason)}"
    if row.can_export and not row.export_available:
        return "Export needs a toolchain absent from this runtime"
    return "Ready"


def _maturity_cell(row: FormatRow) -> str:
    """Render the maturity cell for one row (FMT-1, #8017).

    Args:
        row: The format's row.

    Returns:
        ``Stable`` or ``Beta``. Kept apart from the ``Runtime`` cell on purpose: ``Ready`` there
        means the toolchain is present, never that the format is round-trip tested.
    """
    return "Stable" if row.maturity is FormatMaturity.STABLE else "Beta"


def _hierarchy_cell(row: FormatRow) -> str:
    """Render the analysis-fidelity cell, linking to the format's boundary entry.

    ``native`` means the analyzer keeps the format's own vocabulary (an X12 envelope stays an
    envelope); ``generic`` means the format-blind walk. A reviewed entry links to its notes.
    """
    if row.native_hierarchy is NativeHierarchy.NATIVE:
        text = "Format-native"
    elif row.native_hierarchy is NativeHierarchy.GENERIC:
        text = "Generic"
    else:
        text = _NONE
    if row.provenance is CapabilityProvenance.REVIEWED:
        return f"[{text} (reviewed)](#{row.anchor})"
    return text


def _format_table(rows: Sequence[FormatRow]) -> List[str]:
    """Render the Markdown table for one paradigm section.

    Args:
        rows: The rows in that paradigm, already ordered.

    Returns:
        The table's lines, header first.
    """
    lines = [
        "| Format | Key | Maturity | Direction | Publishable | Input kinds | Live discovery "
        "| Format keys | File extensions | Analysis | Runtime |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        lines.append(
            "| "
            + " | ".join(
                (
                    _escape_cell(row.label),
                    f"`{_escape_cell(row.key)}`",
                    _maturity_cell(row),
                    row.direction,
                    "Project" if row.publishable else "API Library",
                    _code_list(row.input_kinds),
                    "Yes" if row.supports_live_discovery else _NONE,
                    _code_list(row.format_keys),
                    _code_list(row.file_extensions),
                    _hierarchy_cell(row),
                    _availability_cell(row),
                )
            )
            + " |"
        )
    return lines


#: The page's maturity groups (FMT-4, #8020): heading, anchor prefix and the sentence under the
#: heading. The group heading's anchor is ``<prefix>-formats``; each paradigm table's is
#: ``<prefix>-<paradigm>``, e.g. ``beta-data-schema``.
_MATURITY_GROUPS = {
    FormatMaturity.STABLE: (
        "Stable formats",
        "stable",
        "Round-trip tested in CI over their import corpus. A change that breaks the round trip "
        "fails the build.",
    ),
    FormatMaturity.BETA: (
        "Beta formats",
        "beta",
        "Shipped and usable, with no fidelity promise yet: check an import or export before you "
        "rely on it. Each one's import page carries a **Beta format** note.",
    ),
}


def _maturity_group(rows: Sequence[FormatRow], maturity: FormatMaturity) -> List[str]:
    """Render one maturity group: a heading, then one table per paradigm (FMT-4, #8020).

    Args:
        rows: Every row on the page, already ordered.
        maturity: The group to render.

    Returns:
        The group's lines. Each paradigm heading carries an explicit anchor, ``stable-rest`` or
        ``beta-rest``, because the same paradigm names appear in both groups.
    """
    heading, prefix, intro = _MATURITY_GROUPS[maturity]
    lines = [f"## {heading} {{#{prefix}-formats}}", "", intro, ""]
    for paradigm, paradigm_heading in _PARADIGM_SECTIONS:
        section_rows = [
            row for row in rows if row.paradigm is paradigm and row.maturity is maturity
        ]
        if not section_rows:
            continue
        paradigm_anchor = f"{prefix}-{paradigm.value.replace('_', '-')}"
        lines.append(f"### {paradigm_heading} {{#{paradigm_anchor}}}")
        lines.append("")
        lines.extend(_format_table(section_rows))
        lines.append("")
    return lines


def _header(rows: Sequence[FormatRow]) -> List[str]:
    """Render the page header: the generated-file warning and the headline counts."""
    importable = [r for r in rows if r.can_import]
    exportable = [r for r in rows if r.can_export]
    both = [r for r in rows if r.can_import and r.can_export]
    catalog = [r for r in importable if not r.publishable]
    discovery = [r for r in importable if r.supports_live_discovery]
    stable = [r for r in rows if r.maturity is FormatMaturity.STABLE]

    return [
        render_front_matter(
            "Supported formats",
            "Every format Apiome imports and exports, generated from the registries.",
            3,
            ["formats", "reference"],
        )
        + "<!-- GENERATED FILE — do not edit by hand.",
        f"     Regenerate with: {REGENERATE_COMMAND} -->",
        "",
        "Every format Apiome reads or writes, generated from the running registries — the "
        "import-source registry, the emitter registry, and the source-format capability registry. "
        "It is regenerated by one command and drift-checked in CI, so this page cannot quietly "
        "fall behind the code the way a hand-maintained list does.",
        "",
        f"- **{len(importable)} formats can be imported.**",
        f"- **{len(exportable)} formats can be exported.**",
        f"- **{len(both)} round-trip** — import *and* export.",
        f"- **{len(discovery)}** can introspect a live endpoint rather than reading a file.",
        f"- **{len(stable)} are stable** — round-trip tested in CI; the other "
        f"{len(rows) - len(stable)} are beta. See [Stable and beta](#stable-and-beta).",
        "",
        "The same answer is machine-readable at `GET /v1/formats/matrix` and printed by "
        "`apiome formats` (`--json`, `--paradigm`, `--direction`, `--stable`). This page is *rendered from "
        "that response*, so the documentation, the API and the CLI cannot disagree: there is one "
        "traversal of the registries behind all three.",
        "",
        "## Which importer handles which format",
        "",
        "Apiome has two importers, and which one a format uses is decided by the server "
        "(`app.import_routing`), not by where you started:",
        "",
        "- **OpenAPI and Swagger become a publishable Project.** They normalize onto the editable "
        "class/path model, so they can be versioned, linted and published. This is the "
        "**Projects importer**, and its four format keys (`openapi-3.0`, `openapi-3.1`, "
        "`openapi-3.2`, `swagger-2.0`) are the set the older documentation described as the whole "
        "of Apiome's format support.",
        f"- **The other {len(catalog)} formats become a library item.** Protobuf, GraphQL, "
        "AsyncAPI, Thrift, EDI X12, FHIR, HL7 v2 and the rest are imported by "
        "the **API Library importer** and stored with their own structure intact rather than being "
        "forced into the OpenAPI shape. Library items are searchable, diffable and convertible; "
        "they are not publishable until converted.",
        "",
        "The **Direction** column below says whether a format can be imported, exported, or both. "
        "The **Publishable** column says which of the two importers claims it.",
        "",
        "## Stable and beta",
        "",
        "Every format carries a **maturity**:",
        "",
        "- **Stable** formats have a round-trip test in CI over their import corpus: each example "
        "is imported, exported back to the same format, imported again, and the two imports are "
        "compared. A change that breaks that round trip fails the build. The stable formats are "
        + ", ".join(f"{_escape_cell(r.label)} (`{_escape_cell(r.key)}`)" for r in stable)
        + ".",
        "- **Beta** formats are shipped and usable, but their round-trip fidelity is not gated by "
        "CI. Check an import or export of a beta format before you rely on it.",
        "",
        "The tables below are grouped by maturity: [Stable formats](#stable-formats) first, then "
        "[Beta formats](#beta-formats). [Format maturity](./format-maturity.md) explains what each "
        "means and how a format becomes stable.",
        "",
        "Maturity is not the same as the **Runtime** column. `Ready` there means this deployment "
        "has the toolchain the format needs; it does not mean the format is tested. A stable "
        "format can be unavailable on a deployment that lacks its toolchain, and a beta format "
        "can be ready to run.",
        "",
        "## Reading the table",
        "",
        "| Column | Meaning |",
        "| --- | --- |",
        "| **Key** | The stable registry key. This is the `source_kind` the REST API "
        "and CLI take. |",
        "| **Maturity** | `Stable` (round-trip tested in CI) or `Beta`. See "
        "[Stable and beta](#stable-and-beta). |",
        "| **Direction** | Whether the format can be imported, exported, or both. |",
        "| **Publishable** | `Project` mints a publishable project; `API Library` stores a "
        "library item. Routing branches on the format a document *normalizes to*, not the "
        "tool that read it — so a format that converts to OpenAPI first (TypeSpec, say) "
        "produces a Project on that path. |",
        "| **Input kinds** | How a document can reach the adapter: uploaded `file`, `url`, "
        "pasted `paste`, live `discovery`, or a multi-file `fileset` (an archive or "
        "repository). |",
        "| **Live discovery** | The adapter can introspect a running endpoint instead of "
        "reading a document. |",
        "| **Format keys** | Every format string the adapter declares, so a specific version "
        "can be requested. A mix of version keys and detection aliases — see "
        "[Version coverage](#version-coverage) for which of them are versions. |",
        "| **File extensions** | What the file pickers offer for this format. Advisory: "
        "content sniffing decides, so an unlisted extension is still accepted. |",
        "| **Analysis** | `Format-native` keeps the format's own vocabulary (an X12 envelope "
        "stays an envelope); `Generic` uses the format-blind walk. Reviewed entries link to "
        "their boundary notes. |",
        "| **Runtime** | `Ready`, or the toolchain this deployment is missing. An unavailable "
        "format is still *supported* — this deployment just cannot run it. `Ready` says nothing "
        "about testing: that is the **Maturity** column. |",
        "",
    ]


#: Marker appended to a version whose support is qualified — reached through a projection or a
#: downgrade, or not gated on a version marker at all. The marked versions' notes are listed under
#: the table rather than crammed into a cell, so the table stays readable and no note is lost.
_QUALIFIED_MARK = "*"


def _version_cell(versions: Sequence[FormatVersion]) -> str:
    """Render one direction's versions as a table cell.

    Args:
        versions: The read or write rows, already in declaration order.

    Returns:
        The versions comma-separated, each qualified one carrying :data:`_QUALIFIED_MARK`, or
        :data:`_NONE` when the format is not read/written at all.
    """
    if not versions:
        return _NONE
    return ", ".join(
        _escape_cell(entry.version)
        + (_QUALIFIED_MARK if entry.support is not VersionSupport.FULL else "")
        for entry in versions
    )


def _qualified_versions(coverage: VersionCoverage) -> List[Tuple[str, FormatVersion]]:
    """Return every qualified version in one format's coverage, tagged with its direction.

    Args:
        coverage: One format's declared coverage.

    Returns:
        ``(direction, version)`` pairs for the rows whose support is not ``full``, reads first.
    """
    return [
        (direction, entry)
        for direction, entries in (("Reads", coverage.reads), ("Writes", coverage.writes))
        for entry in entries
        if entry.support is not VersionSupport.FULL
    ]


def _overlay_version_row() -> str:
    """The OpenAPI Overlay row of the version table (GVM-4.1).

    An Overlay is not a format with an import adapter of its own — the OpenAPI adapter applies it
    to its base — so it has no matrix row; its revisions come from the declared table
    :data:`app.openapi_overlay.OVERLAY_READ_VERSIONS`, evidenced by a corpus fileset per revision.
    """
    from .openapi_overlay import SUPPORTED_REVISIONS

    return (
        "| OpenAPI Overlay (applied by `openapi`) | `overlay` | "
        + ", ".join(SUPPORTED_REVISIONS)
        + f" | {_NONE} | {_NONE} |"
    )


def _version_coverage_section(rows: Sequence[FormatRow]) -> List[str]:
    """Render the declared read/write version coverage for every format (FMT-3.8).

    The answer to "which versions?" that used to live in adapter docstrings and sales decks. Each
    listed version is backed by a fixture — a corpus example that detects at it for a read, a
    round-trip matrix row for a write — so this table states what is demonstrated rather than what
    is intended.
    """
    lines = [
        "## Version coverage",
        "",
        "Which **versions** of each format Apiome reads and writes, from the source-format "
        "capability registry (`GET /v1/import/format-capabilities` → `version_coverage`, also on "
        "every matrix row under `capability.version_coverage`).",
        "",
        "This table is **evidence, not intent**: a conformance suite requires a corpus example "
        "that detects at every listed read version and a round-trip matrix row for every listed "
        "write version, so a version cannot be claimed here without a fixture that demonstrates "
        "it.",
        "",
        f"A version marked {_QUALIFIED_MARK} is qualified — reached through a projection or a "
        "downgrade, or not gated on a version marker at all because the format carries none. "
        "Every qualified version's reason is listed under the table. How completely a format's "
        "*constructs* are modelled is a different question, answered by "
        "[Format boundaries](#format-boundaries) below.",
        "",
        "| Format | Key | Reads | Writes | Default export |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in rows:
        coverage = row.version_coverage
        lines.append(
            "| "
            + " | ".join(
                (
                    _escape_cell(row.label),
                    f"`{_escape_cell(row.key)}`",
                    _version_cell(coverage.reads),
                    _version_cell(coverage.writes),
                    _escape_cell(coverage.default_write) if coverage.default_write else _NONE,
                )
            )
            + " |"
        )
    lines.append(_overlay_version_row())

    qualified = [(row, _qualified_versions(row.version_coverage)) for row in rows]
    qualified = [(row, entries) for row, entries in qualified if entries]
    if qualified:
        lines.extend(["", f"### Where support is qualified ({_QUALIFIED_MARK})", ""])
        for row, entries in qualified:
            lines.append(f"**{_escape_cell(row.label)}**")
            lines.append("")
            for direction, entry in entries:
                note = " ".join((entry.note or "").split())
                lines.append(
                    f"- {direction} **{_escape_cell(entry.version)}** "
                    f"({entry.support.value}) — {note}"
                )
            lines.append("")
    else:  # pragma: no cover - the shipped table declares qualified versions
        lines.append("")
    return lines


def _boundaries_section(rows: Sequence[FormatRow]) -> List[str]:
    """Render the reviewed-boundary notes.

    Only formats whose capability entry is **reviewed** contribute prose. A derived entry states
    only what the adapter declared about itself, which is not a boundary statement anyone reviewed,
    and printing it here would dress an inference up as a promise.
    """
    reviewed = [r for r in rows if r.provenance is CapabilityProvenance.REVIEWED and r.boundary_notes]
    lines = [
        "## Format boundaries",
        "",
        "What these formats knowingly do **not** model, from the source-format capability registry "
        "(`GET /v1/import/format-capabilities`). Only reviewed entries appear: every other format's "
        "entry is derived from its adapter's own declarations, which is not a reviewed claim about "
        "boundaries and is not presented as one here.",
        "",
    ]
    if not reviewed:  # pragma: no cover - the registry ships reviewed entries
        lines.extend(["*No reviewed boundary entries are registered.*", ""])
        return lines

    for row in reviewed:
        lines.append(f"### {row.label} {{#{row.anchor}}}")
        lines.append("")
        if row.implementation_guide_statement:
            lines.append(f"- **Implementation guides:** {row.implementation_guide_statement}")
        for note in row.boundary_notes:
            lines.append(f"- {' '.join(note.split())}")
        lines.append("")
    return lines


def render_supported_formats_page() -> str:
    """Render the whole supported-formats page (:data:`SUPPORTED_FORMATS_DOCS_PAGE`).

    Deterministic: the same registries always produce the same bytes, which is what makes the
    committed page drift-checkable.

    Returns:
        The complete Markdown document, newline-terminated.
    """
    rows = collect_format_rows()
    lines: List[str] = list(_header(rows))

    for maturity in (FormatMaturity.STABLE, FormatMaturity.BETA):
        lines.extend(_maturity_group(rows, maturity))

    lines.extend(_version_coverage_section(rows))
    lines.extend(_boundaries_section(rows))

    lines.extend(
        [
            "## Related",
            "",
            "- [Import a specification](./import-a-spec.md)",
            "- [Format maturity](./format-maturity.md) — what stable and beta mean.",
            "- [Export a spec](../ship/export-a-spec.md)",
            "- [Library item format details](./library-item-format-details.md) — what a library item "
            "records per format.",
            "- [Export fidelity](../ship/export-fidelity.md) — what survives a conversion between "
            "formats.",
            "",
        ]
    )

    return "\n".join(lines).rstrip("\n") + "\n"
