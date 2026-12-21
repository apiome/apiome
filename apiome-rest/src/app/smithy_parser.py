"""Smithy IDL parser.

Parses Smithy 2.x model text into a typed :class:`SmithyDocument` AST using a
lightweight lexer (comment stripping, brace matching, regex) so catalog imports
do not depend on the external ``smithy`` CLI.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Tuple

__all__ = [
    "SmithyParseError",
    "SmithyField",
    "SmithyStructure",
    "SmithyEnum",
    "SmithyList",
    "SmithyMap",
    "SmithyOperation",
    "SmithyService",
    "SmithyDocument",
    "is_smithy",
    "parse_smithy",
]

_SMITHY_VERSION_RE = re.compile(r"""^[ \t]*\$version\s*:\s*['"]([^'"]+)['"]""", re.MULTILINE)
_SMITHY_KEYWORD_RE = re.compile(
    r"^[ \t]*(service|structure|operation|resource|enum|list|map|union)\s+\w",
    re.MULTILINE,
)
_NAMESPACE_RE = re.compile(r"^[ \t]*namespace\s+([\w.]+)", re.MULTILINE)
_TYPESPEC_IMPORT_RE = re.compile(r"""^[ \t]*import\s+['"]@typespec/""", re.MULTILINE)
_TYPESPEC_DECL_RE = re.compile(r"^[ \t]*(model|op|interface)\s+\w", re.MULTILINE)
_SHAPE_RE = re.compile(
    r"\b(structure|union|enum|list|map|operation|service|resource)\s+(\w+)\s*\{",
    re.MULTILINE,
)


class SmithyParseError(ValueError):
    """Raised when Smithy IDL cannot be parsed."""


@dataclass(frozen=True)
class SmithyField:
    name: str
    type_name: str
    required: bool = False
    traits: Tuple[str, ...] = ()
    #: The member's ``@documentation`` (MFI-17.2; the JSON AST path only).
    documentation: Optional[str] = None
    #: Every trait's value, keyed like :attr:`traits` (``length`` → ``{"min": 1}``); a member that
    #: targets a simple shape also carries that shape's constraint traits (MFI-17.2).
    trait_values: Mapping[str, Any] = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class SmithyStructure:
    name: str
    kind: str  # structure | union | resource
    fields: Tuple[SmithyField, ...]
    documentation: Optional[str] = None
    #: The shape's trait values (``error`` → ``"client"``, ``httpError`` → ``404``) (MFI-17.2).
    trait_values: Mapping[str, Any] = field(default_factory=dict, compare=False)
    #: For a resource (MFI-17.2): ``identifiers`` (name → type), ``properties`` (name → type),
    #: ``lifecycle`` (``read`` / ``list`` / … → operation), ``operations``,
    #: ``collection_operations`` and child ``resources`` (names).
    resource: Optional[Mapping[str, Any]] = field(default=None, compare=False)


@dataclass(frozen=True)
class SmithyEnum:
    name: str
    values: Tuple[str, ...]
    documentation: Optional[str] = None
    #: Each member's ``@enumValue``, parallel to :attr:`values` (``None`` where it has none) (MFI-17.2).
    enum_values: Tuple[Any, ...] = ()
    #: Whether the shape is an ``intEnum`` (MFI-17.2).
    int_enum: bool = False


@dataclass(frozen=True)
class SmithyList:
    name: str
    member: str
    documentation: Optional[str] = None


@dataclass(frozen=True)
class SmithyMap:
    name: str
    key: str
    value: str
    documentation: Optional[str] = None


@dataclass(frozen=True)
class SmithyOperation:
    name: str
    input_type: Optional[str]
    output_type: Optional[str]
    documentation: Optional[str] = None
    #: The error structures the operation declares (MFI-17.2).
    errors: Tuple[str, ...] = ()
    #: The operation's trait values (``http``, ``readonly``, ``paginated`` …) (MFI-17.2).
    trait_values: Mapping[str, Any] = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class SmithyService:
    name: str
    version: Optional[str]
    operations: Tuple[str, ...]
    documentation: Optional[str] = None
    #: The error structures every operation of the service can return (MFI-17.2).
    errors: Tuple[str, ...] = ()
    #: The resources the service binds directly (MFI-17.2).
    resources: Tuple[str, ...] = ()
    #: The service's trait values (protocols such as ``aws.protocols#restJson1``) (MFI-17.2).
    trait_values: Mapping[str, Any] = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class SmithyDocument:
    version: Optional[str]
    namespace: Optional[str]
    structures: Tuple[SmithyStructure, ...]
    enums: Tuple[SmithyEnum, ...]
    lists: Tuple[SmithyList, ...]
    maps: Tuple[SmithyMap, ...]
    operations: Tuple[SmithyOperation, ...]
    services: Tuple[SmithyService, ...]
    raw: str
    #: Every namespace the model defines shapes in (MFI-17.1); empty for the IDL reader,
    #: which only sees the one ``namespace`` statement of a single file.
    namespaces: Tuple[str, ...] = ()
    #: SHA-256 of the assembled JSON AST when the model came through it (MFI-17.1, see
    #: :mod:`app.smithy_ast`); ``None`` for the IDL reader.
    model_sha256: Optional[str] = None
    #: Every model file the document was assembled from.
    source_files: Tuple[str, ...] = ()
    #: ``smithy validate`` events, ``smithy-linters`` included (MFI-17.3,
    #: :func:`app.smithy_ast.validate_smithy_members`): ``{"severity", "id", "shape", "file",
    #: "line", "column", "message"}``; empty without the Smithy CLI.
    validation_events: Tuple[Dict[str, Any], ...] = ()
    #: The assembled JSON AST when the model came through the Smithy CLI (MFI-17.4): the whole
    #: model that ``smithy diff`` compares when a later version is classified.
    ast: Optional[Dict[str, Any]] = field(default=None, compare=False, repr=False)
    #: SHA-256 of each shape of the JSON AST, keyed by absolute shape id (MFI-17.2); empty for the
    #: IDL reader.
    shape_hashes: Mapping[str, str] = field(default_factory=dict, compare=False, repr=False)


def is_smithy(content: str) -> bool:
    """Return ``True`` when ``content`` looks like Smithy IDL."""
    if not content or not isinstance(content, str):
        return False
    trimmed = content.strip()
    if not trimmed:
        return False
    if _TYPESPEC_IMPORT_RE.search(trimmed) or _TYPESPEC_DECL_RE.search(trimmed):
        return False
    if _SMITHY_VERSION_RE.search(trimmed):
        return True
    if _SMITHY_KEYWORD_RE.search(trimmed):
        return True
    return False


def _blank(match: re.Match) -> str:
    """Spaces in place of a comment, newlines kept — offsets into the stripped text stay offsets into the
    source, which :func:`_leading_doc` reads doc comments from."""
    return re.sub(r"[^\n]", " ", match.group(0))


def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*[\s\S]*?\*/", _blank, text)
    text = re.sub(r"//[^\n]*", _blank, text)
    text = re.sub(r"#[^\n]*", _blank, text)
    return text


def _find_matching_brace(s: str, start: int) -> int:
    depth = 1
    i = start
    while i < len(s) and depth > 0:
        if s[i] == "{":
            depth += 1
        elif s[i] == "}":
            depth -= 1
        i += 1
    return i - 1 if depth == 0 else -1


def _leading_doc(raw: str, shape_start: int) -> Optional[str]:
    prefix = raw[:shape_start]
    lines = prefix.splitlines()
    docs: List[str] = []
    for line in reversed(lines[-30:]):
        stripped = line.strip()
        if stripped.startswith("///"):
            docs.append(stripped[3:].strip())
            continue
        if stripped.startswith("@") and not docs:
            # A trait applied to the shape sits between its doc comment and the shape.
            continue
        if not stripped:
            if docs:
                break
            continue
        break
    if not docs:
        return None
    return " ".join(reversed(docs)).strip() or None


def _leading_traits(line: str) -> Tuple[List[str], str]:
    """Split the trait applications off the start of a member line: ``@range(min: 1) @required count: Integer``
    → ``(["range", "required"], "count: Integer")``. A trait's value may hold ``:`` and ``)`` inside strings."""
    names: List[str] = []
    rest = line
    while True:
        match = re.match(r"@([\w.#]+)\s*", rest)
        if not match:
            return names, rest.strip()
        names.append(match.group(1).split("#")[-1])
        rest = rest[match.end():]
        if not rest.startswith("("):
            continue
        depth, index, quoted = 0, 0, False
        while index < len(rest):
            char = rest[index]
            if quoted:
                if char == "\\":
                    index += 1
                elif char == '"':
                    quoted = False
            elif char == '"':
                quoted = True
            elif char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    break
            index += 1
        rest = rest[index + 1:].lstrip()


def _parse_fields(inner: str) -> Tuple[SmithyField, ...]:
    reserved = frozenset(
        {"version", "operations", "input", "output", "errors", "member", "key", "value"}
    )
    fields: List[SmithyField] = []
    pending_traits: List[str] = []
    for line in inner.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        inline_traits, stripped = _leading_traits(stripped)
        if not stripped:
            pending_traits.extend(inline_traits)
            continue
        field_match = re.search(r"(?P<name>\w+)\s*:\s*(?P<type>[\w.]+)", stripped)
        if not field_match:
            pending_traits = []
            continue
        name = field_match.group("name")
        if name in reserved:
            pending_traits = []
            continue
        traits = tuple(dict.fromkeys([*pending_traits, *inline_traits]))
        fields.append(
            SmithyField(
                name=name,
                type_name=field_match.group("type"),
                required="required" in traits,
                traits=traits,
            )
        )
        pending_traits = []
    return tuple(fields)


def _parse_enum_values(inner: str) -> Tuple[str, ...]:
    reserved = frozenset(
        {
            "apply",
            "enum",
            "list",
            "map",
            "member",
            "structure",
            "union",
            "service",
            "operation",
            "resource",
            "input",
            "output",
            "errors",
            "version",
            "operations",
            "key",
            "value",
        }
    )
    values: List[str] = []
    # Member values (``ACTIVE = "active"``) and trait applications are not member names.
    inner = re.sub(r'"(?:[^"\\]|\\.)*"', " ", inner)
    inner = re.sub(r"@[\w.#]+(?:\([^)]*\))?", " ", inner)
    for token in re.findall(r"\b([A-Za-z_][A-Za-z0-9_]*)\b", inner):
        if token in reserved:
            continue
        if token not in values:
            values.append(token)
    return tuple(values)


def _parse_service(inner: str) -> Tuple[Optional[str], Tuple[str, ...]]:
    version_match = re.search(r"""version\s*:\s*["']([^"']+)["']""", inner)
    version = version_match.group(1) if version_match else None
    ops_match = re.search(r"operations\s*:\s*\[([^\]]+)\]", inner)
    operations: Tuple[str, ...] = ()
    if ops_match:
        operations = tuple(
            name
            for name in re.findall(r"[\w.]+", ops_match.group(1))
            if name not in {"operations"}
        )
    return version, operations


def _parse_operation(inner: str) -> Tuple[Optional[str], Optional[str]]:
    input_match = re.search(r"input\s*:\s*([\w.]+)", inner)
    output_match = re.search(r"output\s*:\s*([\w.]+)", inner)
    input_type = input_match.group(1) if input_match else None
    output_type = output_match.group(1) if output_match else None
    return input_type, output_type


def _parse_list_member(inner: str) -> Optional[str]:
    match = re.search(r"member\s*:\s*([\w.]+)", inner)
    return match.group(1) if match else None


def _parse_map_types(inner: str) -> Tuple[Optional[str], Optional[str]]:
    key_match = re.search(r"key\s*:\s*([\w.]+)", inner)
    value_match = re.search(r"value\s*:\s*([\w.]+)", inner)
    key = key_match.group(1) if key_match else None
    value = value_match.group(1) if value_match else None
    return key, value


def parse_smithy(content: str, *, source_label: Optional[str] = None) -> SmithyDocument:
    """Parse Smithy IDL text into a :class:`SmithyDocument`."""
    if not content or not content.strip():
        raise SmithyParseError("Invalid or empty Smithy content")
    if not is_smithy(content):
        raise SmithyParseError("Content does not appear to be a Smithy IDL model")

    version_match = _SMITHY_VERSION_RE.search(content)
    version = version_match.group(1) if version_match else None
    namespace_match = _NAMESPACE_RE.search(content)
    namespace = namespace_match.group(1) if namespace_match else None

    cleaned = _strip_comments(content)
    structures: List[SmithyStructure] = []
    enums: List[SmithyEnum] = []
    lists: List[SmithyList] = []
    maps: List[SmithyMap] = []
    operations: List[SmithyOperation] = []
    services: List[SmithyService] = []

    for match in _SHAPE_RE.finditer(cleaned):
        kind, name = match.group(1), match.group(2)
        open_brace = cleaned.find("{", match.start())
        close = _find_matching_brace(cleaned, open_brace + 1)
        if close == -1:
            continue
        inner = cleaned[open_brace + 1 : close]
        documentation = _leading_doc(content, match.start())

        if kind in {"structure", "union", "resource"}:
            fields = _parse_fields(inner)
            structures.append(
                SmithyStructure(
                    name=name,
                    kind=kind,
                    fields=fields,
                    documentation=documentation,
                )
            )
        elif kind == "enum":
            values = _parse_enum_values(inner)
            if values:
                enums.append(SmithyEnum(name=name, values=values, documentation=documentation))
        elif kind == "list":
            member = _parse_list_member(inner)
            if member:
                lists.append(SmithyList(name=name, member=member, documentation=documentation))
        elif kind == "map":
            key, value = _parse_map_types(inner)
            if key and value:
                maps.append(SmithyMap(name=name, key=key, value=value, documentation=documentation))
        elif kind == "operation":
            input_type, output_type = _parse_operation(inner)
            operations.append(
                SmithyOperation(
                    name=name,
                    input_type=input_type,
                    output_type=output_type,
                    documentation=documentation,
                )
            )
        elif kind == "service":
            svc_version, svc_ops = _parse_service(inner)
            services.append(
                SmithyService(
                    name=name,
                    version=svc_version,
                    operations=svc_ops,
                    documentation=documentation,
                )
            )

    if not structures and not enums and not lists and not maps and not operations and not services:
        label = f" ({source_label})" if source_label else ""
        raise SmithyParseError(f"No Smithy shapes found in model{label}")

    return SmithyDocument(
        version=version,
        namespace=namespace,
        structures=tuple(structures),
        enums=tuple(enums),
        lists=tuple(lists),
        maps=tuple(maps),
        operations=tuple(operations),
        services=tuple(services),
        raw=content,
    )
