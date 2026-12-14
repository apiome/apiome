"""Generated maturity blocks in the guide — FMT-4 (#8020).

FMT-1 (#8017) gave every format a **maturity**, ``stable`` or ``beta``. This module carries that
field into the hand-written guide in two places, so neither can drift from the registry:

* **A Beta admonition on every beta format's import page.** Each page in
  :data:`IMPORT_PAGE_FORMATS` names the format keys it documents. When any of them is beta, the
  page carries a ``:::caution Beta format`` block, placed straight after the front matter, that
  names the beta formats and links to the **Format maturity** page. A page whose formats are all
  stable carries no block. Promote a format and its block disappears on the next generation.
* **The stable-format list on the Format maturity page** (:data:`FORMAT_MATURITY_DOCS_PAGE`), so
  the page names the stable formats without a hand-kept copy.

Each generated block sits between an HTML-comment start and end marker. Only that span is
rewritten; the prose around it is the author's. The rewrite is pure and deterministic — same
registry in, same bytes out — so ``tests/test_format_maturity_docs.py`` can regenerate every page
in memory and fail CI when a committed page is stale.

The maturities come from :func:`app.format_matrix.build_format_matrix`, the same traversal behind
``GET /v1/formats/matrix`` and the **Supported formats** page, so the three cannot disagree.
"""

from __future__ import annotations

import re
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .docs_site import guide_page
from .format_matrix import FormatMatrixRow, build_format_matrix
from .format_maturity import FormatMaturity

__all__ = [
    "BETA_ADMONITION_MARKER",
    "FORMAT_MATURITY_DOCS_PAGE",
    "IMPORT_PAGE_FORMATS",
    "NOT_A_FORMAT_PAGES",
    "REGENERATE_COMMAND",
    "STABLE_LIST_MARKER",
    "apply_marked_block",
    "import_page_path",
    "maturity_by_key",
    "render_all",
    "render_beta_admonition",
    "render_import_page",
    "render_stable_list",
    "stale_pages",
]

#: The new **Format maturity** page: what stable and beta mean, and how a format becomes stable.
FORMAT_MATURITY_DOCS_PAGE = guide_page("bring-in", "format-maturity")

#: The one command that regenerates every block. Quoted in each block's start marker and in the
#: drift test's failure message.
REGENERATE_COMMAND = "cd apiome-rest && uv run python scripts/generate_format_maturity_docs.py"

#: Marker name of the Beta admonition on an import page.
BETA_ADMONITION_MARKER = "format-maturity:beta"

#: Marker name of the stable-format list on the Format maturity page.
STABLE_LIST_MARKER = "format-maturity:stable-list"

#: Every format import page under ``apiome-docs/docs/bring-in``, by file name without ``.md``, and
#: the registry keys of the formats it documents. A page covering several formats lists each. The
#: drift test fails when an import page is missing here, or a key here is not an importable format,
#: so a new page or a renamed key cannot slip past the admonition.
IMPORT_PAGE_FORMATS: Dict[str, Tuple[str, ...]] = {
    "a2a-agent-card-import": ("a2a",),
    "acp-agent-manifest-import": ("acp",),
    "agents-manifest-import": ("agents-manifest",),
    "apiblueprint-import": ("apiblueprint",),
    "apigee-proxy-bundle-import": ("apigee",),
    "asn1-import": ("asn1",),
    "avro-import": ("avro",),
    "aws-api-gateway-import": ("aws-apigateway",),
    "azure-api-management-import": ("azure-apim",),
    "bruno-import": ("bruno",),
    "cobol-copybook-import": ("cobolcopybook",),
    "connect-rpc-import": ("connectrpc",),
    "corba-idl-import": ("corbaidl",),
    "device-model-import": ("lwm2m", "matter"),
    "dicom-import": ("dicom",),
    "edifact-import": ("edifact",),
    "envoy-istio-route-import": ("envoy-xds", "istio"),
    "fhir-import": ("fhir",),
    "fix-orchestra-import": ("fix-orchestra",),
    "flatbuffers-capnproto-import": ("flatbuffers", "capnproto"),
    "har-import": ("har",),
    "hl7v2-import": ("hl7v2",),
    "hl7v3-cda-import": ("hl7v3",),
    "hoppscotch-import": ("hoppscotch",),
    "idoc-import": ("idoc",),
    "ims-dbd-psb-import": ("ims",),
    "insomnia-import": ("insomnia",),
    "iso20022-import": ("iso20022",),
    "iso8583-import": ("iso8583",),
    "linked-data-import": ("shacl", "owl", "jsonld"),
    "nacha-sepa-import": ("nacha",),
    "natural-ddm-import": ("natural-ddm",),
    "ncpdp-import": ("ncpdp",),
    "odata-import": ("odata",),
    "oncrpc-import": ("oncrpc",),
    "opcua-nodeset-import": ("opcua-nodeset",),
    "openrpc-import": ("openrpc",),
    "pli-structure-import": ("pli",),
    "postman-import": ("postman",),
    "pydantic-model-import": ("pydantic",),
    "raml-import": ("raml",),
    "reverse-proxy-route-import": ("traefik", "nginx", "haproxy", "consul", "tyk"),
    "ros2-import": ("ros2",),
    "smithy-import": ("smithy",),
    "soapui-import": ("soapui",),
    "sparkplug-import": ("sparkplug",),
    "swift-mt-import": ("swift-mt",),
    "thrift-import": ("thrift",),
    "thunder-client-import": ("thunder-client",),
    "tradacoms-import": ("tradacoms",),
    "trpc-router-import": ("trpc",),
    "typed-config-import": ("cue", "pkl", "dhall"),
    "typescript-types-import": ("typescript-types",),
    "typespec-import": ("typespec",),
    "vsam-cics-bms-import": ("vsam-idcams", "cics-bms"),
    "wadl-import": ("wadl",),
    "wsdl-import": ("wsdl",),
    "x12-import": ("edix12",),
    "xmlrpc-import": ("xmlrpc",),
    "xregistry-import": ("xregistry",),
    "xsd-import": ("xsd",),
    "zod-schema-import": ("zod",),
    "zos-connect-binding": ("zosconnect",),
}

#: Pages named ``*-import`` that document something other than a format, so carry no maturity:
#: a Spectral ruleset and a Schematron rule set both become lint rules, not catalog items.
NOT_A_FORMAT_PAGES: Tuple[str, ...] = ("schematron-import", "spectral-import")

#: Where a generated block goes when a page has none yet: straight after the front matter.
_FRONT_MATTER_RE = re.compile(r"\A---\n.*?\n---\n", re.DOTALL)


def import_page_path(slug: str) -> str:
    """Return the monorepo-relative path of an import page.

    Args:
        slug: The page's file name without ``.md``, a key of :data:`IMPORT_PAGE_FORMATS`.

    Returns:
        The path, e.g. ``apiome-docs/docs/bring-in/raml-import.md``.
    """
    return guide_page("bring-in", slug)


def maturity_by_key(rows: Optional[Sequence[FormatMatrixRow]] = None) -> Dict[str, FormatMatrixRow]:
    """Index the format matrix by registry key.

    Args:
        rows: The matrix rows; read from :func:`build_format_matrix` when omitted.

    Returns:
        Registry key → its matrix row, which carries ``label`` and ``maturity``.
    """
    if rows is None:
        rows = build_format_matrix().formats
    return {row.key: row for row in rows}


def _start_marker(name: str) -> str:
    """The comment that opens a generated block, naming the command that rewrites it."""
    return f"<!-- {name}:start — generated, do not edit. Regenerate with: {REGENERATE_COMMAND} -->"


def _end_marker(name: str) -> str:
    """The comment that closes a generated block."""
    return f"<!-- {name}:end -->"


def _block_re(name: str) -> re.Pattern[str]:
    """Match one whole generated block — start marker to end marker — and its trailing newline."""
    return re.compile(
        rf"<!-- {re.escape(name)}:start\b.*?-->\n.*?<!-- {re.escape(name)}:end -->\n",
        re.DOTALL,
    )


def _join_labels(labels: Sequence[str]) -> str:
    """Join labels as prose: ``A``, ``A and B``, ``A, B and C``."""
    if len(labels) <= 1:
        return "".join(labels)
    return ", ".join(labels[:-1]) + " and " + labels[-1]


def render_beta_admonition(labels: Sequence[str], maturity_link: str) -> str:
    """Render the Beta admonition block for an import page, markers included.

    Args:
        labels: Display labels of the page's **beta** formats, in page order. Must not be empty.
        maturity_link: Relative link from the page to the Format maturity page.

    Returns:
        The block, newline-terminated.

    Raises:
        ValueError: When ``labels`` is empty; a page with no beta format gets no block.
    """
    if not labels:
        raise ValueError("A Beta admonition needs at least one beta format.")
    if len(labels) == 1:
        subject = f"{labels[0]} is a **beta** format: it works, but its"
    else:
        subject = f"{_join_labels(labels)} are **beta** formats: they work, but their"
    return "\n".join(
        [
            _start_marker(BETA_ADMONITION_MARKER),
            ":::caution Beta format",
            "",
            f"{subject} round-trip fidelity is not tested in CI, so Apiome makes "
            "no fidelity promise. Check an import or export before you rely on it. Feedback is "
            f"welcome. See [Format maturity]({maturity_link}).",
            "",
            ":::",
            _end_marker(BETA_ADMONITION_MARKER),
            "",
        ]
    )


def render_stable_list(rows: Sequence[FormatMatrixRow]) -> str:
    """Render the Format maturity page's list of stable formats, markers included.

    Args:
        rows: The format matrix rows.

    Returns:
        One bullet per stable format, label then registry key, sorted by label; newline-terminated.
    """
    stable = sorted(
        (row for row in rows if row.maturity is FormatMaturity.STABLE),
        key=lambda row: (row.label.lower(), row.key),
    )
    lines = [_start_marker(STABLE_LIST_MARKER)]
    lines.extend(f"- **{row.label}** (`{row.key}`)" for row in stable)
    lines.extend([_end_marker(STABLE_LIST_MARKER), ""])
    return "\n".join(lines)


def apply_marked_block(text: str, name: str, block: Optional[str]) -> str:
    """Put a generated block into a page, replacing any earlier copy.

    Args:
        text: The page's full text.
        name: The block's marker name.
        block: The new block from a ``render_*`` function, or ``None`` to remove the block.

    Returns:
        The page with the block replaced. A page without the block gets it straight after its
        front matter, followed by a blank line. With ``block`` ``None`` the block and the blank
        line after it are removed. Text outside the block is untouched.

    Raises:
        ValueError: When the block must be inserted and the page has no front matter.
    """
    pattern = _block_re(name)
    if pattern.search(text):
        if block is None:
            return re.sub(rf"{pattern.pattern}\n?", "", text, count=1, flags=re.DOTALL)
        return pattern.sub(lambda _match: block, text, count=1)
    if block is None:
        return text
    front_matter = _FRONT_MATTER_RE.match(text)
    if front_matter is None:
        raise ValueError(f"Cannot place the {name} block: the page has no front matter.")
    rest = text[front_matter.end() :].lstrip("\n")
    return f"{front_matter.group(0)}\n{block}\n{rest}"


def render_import_page(
    text: str,
    format_keys: Sequence[str],
    rows_by_key: Mapping[str, FormatMatrixRow],
) -> str:
    """Bring one import page's Beta admonition up to date.

    Args:
        text: The page's committed text.
        format_keys: The registry keys the page documents.
        rows_by_key: The matrix, from :func:`maturity_by_key`.

    Returns:
        The page with a Beta admonition naming its beta formats, or with none when all are stable.

    Raises:
        KeyError: When a key is not in the matrix (a renamed or removed format).
    """
    beta = [
        rows_by_key[key].label
        for key in format_keys
        if rows_by_key[key].maturity is not FormatMaturity.STABLE
    ]
    block = render_beta_admonition(beta, "./format-maturity.md") if beta else None
    return apply_marked_block(text, BETA_ADMONITION_MARKER, block)


def render_all(
    read_text: Callable[[str], str],
    rows: Optional[Sequence[FormatMatrixRow]] = None,
) -> Dict[str, str]:
    """Render every page this module manages.

    Args:
        read_text: Callable taking a monorepo-relative path and returning the committed text.
        rows: The matrix rows; read from the registry when omitted.

    Returns:
        Monorepo-relative path → the page's full intended text.
    """
    if rows is None:
        rows = build_format_matrix().formats
    rows_by_key = maturity_by_key(rows)
    rendered: Dict[str, str] = {}
    for slug, keys in IMPORT_PAGE_FORMATS.items():
        path = import_page_path(slug)
        rendered[path] = render_import_page(read_text(path), keys, rows_by_key)
    rendered[FORMAT_MATURITY_DOCS_PAGE] = apply_marked_block(
        read_text(FORMAT_MATURITY_DOCS_PAGE), STABLE_LIST_MARKER, render_stable_list(rows)
    )
    return rendered


def stale_pages(
    read_text: Callable[[str], str],
    rows: Optional[Sequence[FormatMatrixRow]] = None,
) -> List[str]:
    """List the managed pages whose committed text differs from a fresh generation.

    Args:
        read_text: As for :func:`render_all`.
        rows: As for :func:`render_all`.

    Returns:
        Monorepo-relative paths, sorted; empty when every page is current.
    """
    return sorted(
        path for path, text in render_all(read_text, rows).items() if read_text(path) != text
    )
