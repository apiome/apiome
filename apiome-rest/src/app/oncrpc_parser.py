"""ONC RPC / XDR (RPCL) parser — MFI-21.6.

Parses rpcgen ``.x`` source text into a typed :class:`OncRpcDocument` AST using lightweight
regex and brace matching (no external ``rpcgen`` dependency). Syntax errors surface as
:class:`OncRpcParseError`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

__all__ = [
    "OncRpcParseError",
    "OncRpcEnum",
    "OncRpcTypedef",
    "OncRpcField",
    "OncRpcUnionCase",
    "OncRpcStruct",
    "OncRpcProcedure",
    "OncRpcVersion",
    "OncRpcProgram",
    "OncRpcDocument",
    "is_oncrpc",
    "parse_oncrpc",
]

_XDR_BASE_TYPES = frozenset(
    {
        "int",
        "unsigned",
        "short",
        "unsigned short",
        "long",
        "unsigned long",
        "hyper",
        "unsigned hyper",
        "float",
        "double",
        "bool",
        "string",
        "opaque",
        "void",
        "char",
        "wchar",
    }
)


class OncRpcParseError(ValueError):
    """Raised when ONC RPC / XDR RPCL cannot be parsed."""


@dataclass(frozen=True)
class OncRpcEnum:
    name: str
    values: Tuple[Tuple[str, Optional[int]], ...]


@dataclass(frozen=True)
class OncRpcTypedef:
    name: str
    type_expr: str


@dataclass(frozen=True)
class OncRpcField:
    name: str
    type_expr: str


@dataclass(frozen=True)
class OncRpcUnionCase:
    label: str
    fields: Tuple[OncRpcField, ...]


@dataclass(frozen=True)
class OncRpcStruct:
    name: str
    kind: str  # struct | union
    fields: Tuple[OncRpcField, ...] = ()
    switch_type: Optional[str] = None
    switch_field: Optional[str] = None
    cases: Tuple[OncRpcUnionCase, ...] = ()


@dataclass(frozen=True)
class OncRpcProcedure:
    name: str
    number: int
    arg_type: str
    return_type: str


@dataclass(frozen=True)
class OncRpcVersion:
    name: str
    number: int
    procedures: Tuple[OncRpcProcedure, ...]


@dataclass(frozen=True)
class OncRpcProgram:
    name: str
    number: int
    versions: Tuple[OncRpcVersion, ...]


@dataclass(frozen=True)
class OncRpcDocument:
    enums: Tuple[OncRpcEnum, ...]
    typedefs: Tuple[OncRpcTypedef, ...]
    structs: Tuple[OncRpcStruct, ...]
    programs: Tuple[OncRpcProgram, ...]
    raw: str


def is_oncrpc(content: str) -> bool:
    """Return ``True`` when ``content`` looks like ONC RPC / XDR RPCL."""
    if not content or not isinstance(content, str):
        return False
    trimmed = content.strip()
    if not trimmed:
        return False
    if re.search(r"\bprogram\s+\w+\s*\{", trimmed):
        return True
    if re.search(r"\bunion\s+\w+\s+switch\s*\(", trimmed):
        return True
    if re.search(r"\bstruct\s+\w+\s*\{", trimmed) and re.search(
        r"\b(enum|typedef|program)\b", trimmed
    ):
        return True
    return is_xdr_types_only(trimmed)


#: Markers of the C-family IDLs whose ``struct X { … };`` looks like XDR: an OMG IDL ``module`` or
#: ``interface``, a C preprocessor line, a Cap'n Proto ordinal.
_NOT_XDR_RE = re.compile(r"\b(module|interface)\s+\w+|^[ \t]*#\s*(include|define|pragma)\b|@\d+\b", re.MULTILINE)


def is_xdr_types_only(content: str) -> bool:
    """Return ``True`` for an XDR file that declares only structs — COA-3.3 (#7054).

    RPCL with no ``program``, ``union … switch``, ``enum`` or ``typedef`` is still a valid XDR file:
    the ONC RPC export of a data-schema source writes only ``struct X { … };`` declarations, and
    it did not re-import. Such a file is recognized when every brace block is a struct terminated
    by ``};`` and nothing marks it as OMG IDL, C or Cap'n Proto.

    Args:
        content: The document text.

    Returns:
        Whether it reads as types-only XDR.
    """
    cleaned = _strip_comments(content).strip()
    if not cleaned or _NOT_XDR_RE.search(cleaned):
        return False
    structs = re.findall(r"\bstruct\s+\w+\s*\{[^{}]*\}\s*;", cleaned)
    if not structs:
        return False
    remainder = re.sub(r"\bstruct\s+\w+\s*\{[^{}]*\}\s*;", "", cleaned)
    remainder = re.sub(r"\bconst\s+\w+\s*=\s*[^;]+;", "", remainder)
    return not remainder.strip()


def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*[\s\S]*?\*/", " ", text)
    text = re.sub(r"//[^\n]*", " ", text)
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


def _parse_enum_values(inner: str) -> Tuple[Tuple[str, Optional[int]], ...]:
    values: List[Tuple[str, Optional[int]]] = []
    for match in re.finditer(r"(\w+)\s*(?:=\s*(-?[\w.]+))?\s*[,;]?", inner):
        name = match.group(1)
        if not name:
            continue
        raw_value = match.group(2)
        numeric: Optional[int] = None
        if raw_value is not None:
            try:
                numeric = int(raw_value, 0)
            except ValueError:
                numeric = None
        values.append((name, numeric))
    return tuple(values)


#: One XDR declaration (RFC 4506 §6.3 ``declaration``), without its ``;``: an optional
#: ``unsigned`` qualifier, the type, an optional ``*`` (optional-data), the identifier and an
#: optional ``<N>`` / ``<>`` (variable-length, bounded or not) or ``[N]`` (fixed-length) suffix.
_DECLARATION = re.compile(
    r"^((?:unsigned\s+)?[\w.]+)\s*(\*)?\s*(\w+)\s*(?:<(\d*)>|\[(\d+)\])?\s*$"
)


def _declaration(chunk: str) -> Optional[Tuple[str, str]]:
    """Parse one declaration into ``(name, type_expr)``.

    The type expression keeps the declaration's shape so the normalizer and the lint pack can
    read it back: ``string<256>`` (bounded), ``opaque<>`` (unbounded), ``int[4]`` (fixed-length
    array), ``node*`` (optional-data pointer), ``unsigned int``.

    Args:
        chunk: The declaration text, ``;`` and surrounding whitespace removed.

    Returns:
        ``(identifier, type_expr)``, or ``None`` when the text is not a declaration.
    """
    match = _DECLARATION.match(chunk.strip())
    if not match:
        return None
    base, pointer, name, var_bound, fixed_size = match.groups()
    type_expr = re.sub(r"\s+", " ", base.strip())
    if pointer:
        type_expr += "*"
    if var_bound is not None:
        type_expr += f"<{var_bound}>"
    elif fixed_size is not None:
        type_expr += f"[{fixed_size}]"
    return name, type_expr


def _parse_struct_fields(inner: str) -> Tuple[OncRpcField, ...]:
    fields: List[OncRpcField] = []
    for part in inner.split(";"):
        chunk = part.strip()
        if not chunk:
            continue
        parsed = _declaration(chunk)
        if parsed is None:
            continue
        name, type_expr = parsed
        fields.append(OncRpcField(name=name, type_expr=type_expr))
    return tuple(fields)


def _parse_union_cases(inner: str) -> Tuple[OncRpcUnionCase, ...]:
    cases: List[OncRpcUnionCase] = []
    for match in re.finditer(
        r"(case\s+([\w.]+)|default)\s*:\s*([\s\S]*?)(?=(?:case\s+[\w.]+|default)\s*:|$)",
        inner,
    ):
        label = match.group(2) if match.group(1).startswith("case") else "default"
        body = match.group(3).strip()
        if body == "void" or not body:
            cases.append(OncRpcUnionCase(label=label, fields=()))
            continue
        parsed = _declaration(body.rstrip(";")) if ";" not in body.rstrip(";") else None
        if parsed is not None:
            name, type_expr = parsed
            cases.append(
                OncRpcUnionCase(label=label, fields=(OncRpcField(name=name, type_expr=type_expr),))
            )
        else:
            cases.append(OncRpcUnionCase(label=label, fields=_parse_struct_fields(body)))
    return tuple(cases)


def _parse_procedures(inner: str) -> Tuple[OncRpcProcedure, ...]:
    procedures: List[OncRpcProcedure] = []
    for match in re.finditer(
        r"([\w.<>, \t]+?)\s+(\w+)\s*\(\s*([\w.<>, \t]*)\s*\)\s*=\s*(\d+)\s*;",
        inner,
    ):
        procedures.append(
            OncRpcProcedure(
                name=match.group(2),
                number=int(match.group(4)),
                arg_type=match.group(3).strip() or "void",
                return_type=match.group(1).strip(),
            )
        )
    return tuple(procedures)


def _parse_typedefs(cleaned: str) -> Tuple[OncRpcTypedef, ...]:
    typedefs: List[OncRpcTypedef] = []
    for match in re.finditer(r"typedef\s+([^;{}]+?)\s*;", cleaned):
        parsed = _declaration(match.group(1))
        if parsed is None:
            continue
        name, type_expr = parsed
        typedefs.append(OncRpcTypedef(name=name, type_expr=type_expr))
    return tuple(typedefs)


def _parse_versions(inner: str) -> Tuple[OncRpcVersion, ...]:
    versions: List[OncRpcVersion] = []
    for match in re.finditer(r"version\s+(\w+)\s*\{", inner):
        name = match.group(1)
        start = match.end()
        end = _find_matching_brace(inner, start)
        if end < 0:
            raise OncRpcParseError(f"Unclosed version `{name}`")
        body = inner[start:end]
        tail = inner[end + 1 : end + 32]
        number_match = re.match(r"\s*=\s*(\d+)\s*;", tail)
        if not number_match:
            raise OncRpcParseError(f"Version `{name}` is missing a numeric assignment")
        versions.append(
            OncRpcVersion(
                name=name,
                number=int(number_match.group(1)),
                procedures=_parse_procedures(body),
            )
        )
    return tuple(versions)


def _parse_programs(cleaned: str) -> Tuple[OncRpcProgram, ...]:
    programs: List[OncRpcProgram] = []
    for match in re.finditer(r"program\s+(\w+)\s*\{", cleaned):
        name = match.group(1)
        start = match.end()
        end = _find_matching_brace(cleaned, start)
        if end < 0:
            raise OncRpcParseError(f"Unclosed program `{name}`")
        inner = cleaned[start:end]
        tail = cleaned[end + 1 : end + 32]
        number_match = re.match(r"\s*=\s*(0x[\da-fA-F]+|\d+)\s*;", tail)
        if not number_match:
            raise OncRpcParseError(f"Program `{name}` is missing a numeric assignment")
        programs.append(
            OncRpcProgram(
                name=name,
                number=int(number_match.group(1), 0),
                versions=_parse_versions(inner),
            )
        )
    return tuple(programs)


def parse_oncrpc(content: str, *, source_label: Optional[str] = None) -> OncRpcDocument:
    """Parse ONC RPC / XDR RPCL text into an :class:`OncRpcDocument`."""
    if not content or not content.strip():
        raise OncRpcParseError("Invalid or empty ONC RPC document")
    if not is_oncrpc(content):
        label = f" ({source_label})" if source_label else ""
        raise OncRpcParseError(f"Content does not appear to be ONC RPC / XDR RPCL{label}")

    cleaned = _strip_comments(content)
    enums: List[OncRpcEnum] = []
    for match in re.finditer(r"enum\s+(\w+)\s*\{([^}]*)\}\s*;", cleaned):
        enums.append(OncRpcEnum(name=match.group(1), values=_parse_enum_values(match.group(2))))

    typedefs = _parse_typedefs(cleaned)

    structs: List[OncRpcStruct] = []
    for match in re.finditer(
        r"union\s+(\w+)\s+switch\s*\(\s*([\w.<>, \t]+?)\s+(\w+)\s*\)\s*\{",
        cleaned,
    ):
        name = match.group(1)
        start = match.end()
        end = _find_matching_brace(cleaned, start)
        if end < 0:
            raise OncRpcParseError(f"Unclosed union `{name}`")
        structs.append(
            OncRpcStruct(
                name=name,
                kind="union",
                switch_type=match.group(2).strip(),
                switch_field=match.group(3).strip(),
                cases=_parse_union_cases(cleaned[start:end]),
            )
        )

    for match in re.finditer(r"struct\s+(\w+)\s*\{", cleaned):
        name = match.group(1)
        start = match.end()
        end = _find_matching_brace(cleaned, start)
        if end < 0:
            raise OncRpcParseError(f"Unclosed struct `{name}`")
        structs.append(
            OncRpcStruct(
                name=name,
                kind="struct",
                fields=_parse_struct_fields(cleaned[start:end]),
            )
        )

    programs = _parse_programs(cleaned)
    if not structs and not enums and not programs:
        label = f" ({source_label})" if source_label else ""
        raise OncRpcParseError(f"No ONC RPC types or programs found{label}")

    return OncRpcDocument(
        enums=tuple(enums),
        typedefs=tuple(typedefs),
        structs=tuple(structs),
        programs=tuple(programs),
        raw=content,
    )
