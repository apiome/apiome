"""Format sniffers stay linear on blank-line floods (RCH-12, #7535).

With ``re.MULTILINE`` a pattern that opens ``^\\s*`` is tried at every line start, and ``\\s*``
then swallows every following newline before it fails, so a body of n newlines costs O(n²) per
pattern. ``re`` holds the GIL for the whole call, so one ``POST /v1/import/detect`` with a
200 KB body of newlines froze the whole process for minutes.

Two guards:

* a **static** one, which reads every module under ``app/`` and fails on any line-anchored
  pattern that still opens ``^\\s*`` / ``^\\s+`` (the fix is ``^[ \\t]*``), so the shape cannot
  come back in a new parser; and
* a **timing** one, which runs every format-detection sniffer, every adapter's ``detect`` and
  ``POST /v1/import/detect`` itself on 200 KB of newlines, within a budget of milliseconds.
"""

from __future__ import annotations

import ast
import re
import time
from pathlib import Path
from typing import Iterator, List, Optional, Tuple

import pytest
from app import (
    avro_idl_parser,
    format_detection,
    pkl_parser,
    typescript_types_parser,
    zod_parser,
)
from app.auth import validate_session_credentials
from app.format_detection import (
    _SNIFFERS,
    MAX_DETECT_TEXT_CHARS,
    SNIFF_PREFIX_CHARS,
    _head_of,
    detect_format,
)
from app.import_source import DetectionInput, detect_import_source_candidates
from app.import_sources_routes import DetectFormatRequest
from app.main import app
from fastapi.testclient import TestClient
from pydantic import ValidationError

#: The source tree the static guard reads.
_APP_DIR = Path(format_detection.__file__).parent

#: ``re`` functions whose first argument is a pattern.
_RE_FUNCTIONS = frozenset(
    {"compile", "search", "match", "fullmatch", "finditer", "findall", "sub", "subn", "split"}
)

#: A line anchor followed by a newline-eating whitespace run: the quadratic shape.
_QUADRATIC_ANCHOR = re.compile(r"\^\\s[*+]")

#: 200 KB of newlines, the size the ticket times against.
_FLOOD = "\n" * (200 * 1024)

#: Per-call ceiling. A linear scan of 200 KB takes well under a millisecond; the quadratic
#: shape took minutes. The margin absorbs a slow, shared CI runner.
_BUDGET_SECONDS = 0.25


def _constant_text(node: ast.AST) -> Optional[str]:
    """Return the literal text of a pattern expression, joining ``+`` concatenations.

    Args:
        node: The pattern argument of an ``re`` call.

    Returns:
        The concatenated string literals, or ``None`` when the expression holds no literal
        (a pattern built entirely at run time, which this guard cannot read).
    """
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        parts = [_constant_text(node.left), _constant_text(node.right)]
        known = [part for part in parts if part is not None]
        return "".join(known) if known else None
    return None


def _is_multiline(call: ast.Call, pattern: str) -> bool:
    """Return whether an ``re`` call runs its pattern with ``re.MULTILINE``.

    Args:
        call: The ``re.<function>(…)`` call.
        pattern: The literal pattern text.

    Returns:
        ``True`` when the pattern carries an inline ``(?m…)`` flag or the call names ``re.M``
        / ``re.MULTILINE`` among its arguments.
    """
    if re.match(r"\(\?[a-zA-Z]*m", pattern):
        return True
    flag_nodes: List[ast.AST] = list(call.args[1:]) + [kw.value for kw in call.keywords]
    for flag_node in flag_nodes:
        for sub in ast.walk(flag_node):
            if isinstance(sub, ast.Attribute) and sub.attr in {"M", "MULTILINE"}:
                return True
    return False


def _multiline_patterns() -> Iterator[Tuple[str, int, str]]:
    """Yield every literal, multiline ``re`` pattern under ``app/``.

    Yields:
        ``(file name, line number, pattern text)`` per call.
    """
    for path in sorted(_APP_DIR.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "re"
                and node.func.attr in _RE_FUNCTIONS
                and node.args
            ):
                continue
            pattern = _constant_text(node.args[0])
            if pattern is not None and _is_multiline(node, pattern):
                yield path.relative_to(_APP_DIR).as_posix(), node.lineno, pattern


def _timed(fn, *args) -> float:
    """Return how long ``fn(*args)`` takes, in seconds."""
    start = time.perf_counter()
    fn(*args)
    return time.perf_counter() - start


# ---------------------------------------------------------------------------
# Static guard
# ---------------------------------------------------------------------------


def test_static_guard_reads_the_sniffers():
    # The guard must actually see the patterns it protects, or it passes vacuously.
    found = {(name, pattern) for name, _, pattern in _multiline_patterns()}
    assert ("format_detection.py", format_detection._API_BLUEPRINT_RE.pattern) in found
    assert ("format_detection.py", format_detection._GRAPHQL_RE.pattern) in found


def test_quadratic_anchor_detector_flags_the_old_shape():
    assert _QUADRATIC_ANCHOR.search(r"^\s*FORMAT\s*:\s*1A\b")
    assert _QUADRATIC_ANCHOR.search(r"(?m)^\s+bind")
    assert not _QUADRATIC_ANCHOR.search(r"^[ \t]*FORMAT\s*:\s*1A\b")


def test_no_multiline_pattern_opens_with_a_newline_eating_run():
    offenders = [
        f"{name}:{line}: {pattern[:70]}"
        for name, line, pattern in _multiline_patterns()
        if _QUADRATIC_ANCHOR.search(pattern)
    ]
    assert offenders == [], (
        "line-anchored patterns must open `^[ \\t]*`, not `^\\s*` (O(n²) on blank lines):\n"
        + "\n".join(offenders)
    )


# ---------------------------------------------------------------------------
# Timing guard: 200 KB of newlines, every sniffer, milliseconds
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name",
    [
        "_API_BLUEPRINT_RE",
        "_SMITHY_VERSION_RE",
        "_SMITHY_KEYWORD_RE",
        "_NAMESPACE_RE",
        "_TYPESPEC_IMPORT_RE",
        "_TYPESPEC_DECL_RE",
        "_GRAPHQL_RE",
    ],
)
def test_format_detection_pattern_is_linear_on_blank_lines(name):
    pattern = getattr(format_detection, name)
    assert _timed(pattern.search, _FLOOD) < _BUDGET_SECONDS


@pytest.mark.parametrize("sniffer", _SNIFFERS, ids=lambda fn: fn.__name__)
def test_every_sniffer_is_fast_on_blank_lines(sniffer):
    payload = DetectionInput(text=_FLOOD)
    assert _timed(sniffer, payload) < _BUDGET_SECONDS


def test_adapter_detection_is_fast_on_blank_lines():
    # Every registered adapter's ``detect`` together (the import auto-detect path).
    elapsed = _timed(lambda: list(detect_import_source_candidates(DetectionInput(text=_FLOOD))))
    assert elapsed < _BUDGET_SECONDS * 8


def test_detect_format_is_fast_on_blank_lines():
    detection = None

    def run():
        nonlocal detection
        detection = detect_format(DetectionInput(text=_FLOOD))

    assert _timed(run) < _BUDGET_SECONDS * 8
    assert detection is not None and not detection.matched


def test_detect_route_answers_blank_line_flood_quickly():
    app.dependency_overrides[validate_session_credentials] = lambda: {
        "tenant_id": "t1",
        "user_id": "u1",
        "auth_method": "jwt",
    }
    try:
        client = TestClient(app)
        start = time.perf_counter()
        response = client.post("/v1/import/detect", json={"text": _FLOOD})
        elapsed = time.perf_counter() - start
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    assert response.json()["matched"] is False
    assert elapsed < _BUDGET_SECONDS * 8


# ---------------------------------------------------------------------------
# Timing guard: repeated non-blank lines a cross-line run used to swallow
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("module", "name", "line"),
    [
        (avro_idl_parser, "_PROTOCOL_MARKER_RE", "@a\n"),
        (avro_idl_parser, "_DECLARATION_MARKER_RE", "@a\n"),
        (pkl_parser, "_DECLARATION_RE", "open\n"),
        (zod_parser, "_EXPORTED_SCHEMA_RE", "export const a:\n"),
        (typescript_types_parser, "_DECLARATION_RE", "export type A<\n"),
    ],
    ids=["avro-protocol", "avro-declaration", "pkl", "zod", "typescript"],
)
def test_pattern_is_linear_on_repeated_lines(module, name, line):
    pattern = getattr(module, name)
    flood = line * (len(_FLOOD) // len(line))
    assert _timed(pattern.search, flood) < _BUDGET_SECONDS


@pytest.mark.parametrize(
    ("module", "name", "text"),
    [
        (avro_idl_parser, "_PROTOCOL_MARKER_RE", '@namespace("a.b")\n  @x(1)\nprotocol Demo {\n}\n'),
        (avro_idl_parser, "_DECLARATION_MARKER_RE", '@aliases(["B"])\nrecord A {\n}\n'),
        (pkl_parser, "_DECLARATION_RE", "open abstract class Pet {\n}\n"),
        (zod_parser, "_EXPORTED_SCHEMA_RE", "export const A: z.ZodType<Pet> = z.lazy(() => B);\n"),
        (typescript_types_parser, "_DECLARATION_RE", "export type Box<T> = { value: T };\n"),
    ],
    ids=["avro-protocol", "avro-declaration", "pkl", "zod", "typescript"],
)
def test_repeated_line_patterns_still_match_their_markers(module, name, text):
    assert getattr(module, name).search(text)


# ---------------------------------------------------------------------------
# The fix keeps detecting what it detected
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("FORMAT: 1A\n# My API\n", "api-blueprint"),
        ("\n\n   FORMAT: 1A\n", "api-blueprint"),
        ('$version: "2.0"\nnamespace example.weather\nservice Weather {}\n', "smithy"),
        ('\t$version: "2"\n\n\n  structure Foo {}\n', "smithy"),
        ('import "@typespec/http";\n\nnamespace Demo;\nmodel Pet { name: string; }\n', "typespec"),
        ("\n\n  type Query {\n  hello: String\n}\n", "graphql"),
        ("schema {\n  query: Q\n}\n", "graphql"),
    ],
)
def test_sniffers_still_name_indented_and_blank_led_markers(text, expected):
    formats = {candidate.format for candidate in detect_format(DetectionInput(text=text)).candidates}
    assert expected in formats


def test_markers_after_crlf_line_endings_still_match():
    text = "# notes\r\n\r\n  FORMAT: 1A\r\n# My API\r\n"
    assert format_detection._API_BLUEPRINT_RE.search(text)


# ---------------------------------------------------------------------------
# Bounded input
# ---------------------------------------------------------------------------


def test_regex_sniffers_read_only_the_head():
    text = "x" * (SNIFF_PREFIX_CHARS + 10)
    assert len(_head_of(DetectionInput(text=text))) == SNIFF_PREFIX_CHARS
    assert _head_of(DetectionInput(text=None)) == ""


def test_marker_past_the_head_is_not_sniffed():
    # A marker buried past the bounded prefix is out of the sniffer's reach by design.
    text = "\n" * SNIFF_PREFIX_CHARS + "FORMAT: 1A\n"
    assert format_detection._sniff_api_blueprint(DetectionInput(text=text)).matched is False
    assert format_detection._sniff_api_blueprint(DetectionInput(text="FORMAT: 1A\n")).matched


def test_detect_request_text_is_capped():
    assert DetectFormatRequest(text="x" * MAX_DETECT_TEXT_CHARS).text is not None
    with pytest.raises(ValidationError):
        DetectFormatRequest(text="x" * (MAX_DETECT_TEXT_CHARS + 1))


def test_detect_request_cap_is_published_in_openapi():
    schema = app.openapi()["components"]["schemas"]["DetectFormatRequest"]["properties"]["text"]
    variants = schema.get("anyOf", [schema])
    assert any(variant.get("maxLength") == MAX_DETECT_TEXT_CHARS for variant in variants)
