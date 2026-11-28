"""What the pact generator reads from the mocked OpenAPI document — PFX-9.2 (#7320).

The generator (:mod:`app.pact_generate`) turns captured mock calls into a pact. The calls say what
was sent and returned; the mocked spec revision says what each part *means*: which path segments
are parameters and what they look like, which request headers are part of the contract, and, in
the ``spec`` matching mode, which formats and patterns a response field promises.

:class:`SpecView` answers those questions over one OpenAPI 3.x document. It only reads: local
``$ref`` pointers are followed (with a depth guard), nothing is fetched, and a question the
document cannot answer is answered ``None`` — the generator then falls back to the captured
values and says so in its report.

Pure: no I/O.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

__all__ = [
    "DATE_REGEX",
    "DATETIME_REGEX",
    "FORMAT_REGEXES",
    "GENERIC_SEGMENT",
    "UUID_REGEX",
    "SpecView",
    "anchored_pattern",
]

#: A path parameter whose schema says nothing more specific.
GENERIC_SEGMENT = "[^/]+"

#: ``format: uuid`` (either case).
UUID_REGEX = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"

#: ``format: date-time`` (RFC 3339).
DATETIME_REGEX = r"^\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})$"

#: ``format: date`` (RFC 3339 full-date).
DATE_REGEX = r"^\d{4}-\d{2}-\d{2}$"

#: String formats the ``spec`` mode turns into a regular expression.
FORMAT_REGEXES: Dict[str, str] = {"uuid": UUID_REGEX, "date-time": DATETIME_REGEX, "date": DATE_REGEX}

#: Placeholder examples by string format, for a redacted field the spec gives no example for.
_FORMAT_EXAMPLES: Dict[str, str] = {
    "uuid": "00000000-0000-4000-8000-000000000000",
    "date-time": "2024-01-01T00:00:00Z",
    "date": "2024-01-01",
    "email": "user@example.com",
    "uri": "https://example.com/",
}

#: Placeholder examples by type.
_TYPE_EXAMPLES: Dict[str, Any] = {
    "string": "string",
    "integer": 0,
    "number": 0,
    "boolean": True,
    "array": [],
    "object": {},
}

_MAX_REF_DEPTH = 32

#: How deep :meth:`SpecView.schema_fields` walks a (possibly recursive) schema.
_MAX_FIELD_DEPTH = 8

#: The methods a path item may declare an operation under.
_HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
_PARAM = re.compile(r"\{([^{}/]+)\}")


def anchored_pattern(pattern: str) -> str:
    """A JSON Schema ``pattern`` (a search) as a Pact ``regex`` (a full match).

    Args:
        pattern: The schema's pattern.

    Returns:
        The pattern unchanged when it is anchored at both ends, else wrapped so it may match
        anywhere in the value, as JSON Schema means it.
    """
    if pattern.startswith("^") and pattern.endswith("$") and not pattern.endswith("\\$"):
        return pattern
    return f"^.*(?:{pattern}).*$"


def _types(schema: Mapping[str, Any]) -> Set[str]:
    raw = schema.get("type")
    if isinstance(raw, str):
        return {raw}
    if isinstance(raw, list):
        return {item for item in raw if isinstance(item, str)}
    return set()


class SpecView:
    """Read-only questions over one OpenAPI 3.x document."""

    def __init__(self, document: Optional[Mapping[str, Any]]) -> None:
        """Wrap a document.

        Args:
            document: The parsed OpenAPI document, or ``None`` when it could not be rendered
                (every question is then answered ``None``).
        """
        self.document: Mapping[str, Any] = document if isinstance(document, Mapping) else {}
        paths = self.document.get("paths")
        self._paths: Mapping[str, Any] = paths if isinstance(paths, Mapping) else {}
        self._template_regexes: List[Tuple[str, "re.Pattern[str]", int]] = []
        for template in self._paths:
            if isinstance(template, str):
                literal = len(_PARAM.sub("", template))
                self._template_regexes.append((template, re.compile(self.generic_path_regex(template)), literal))
        # The most literal template wins, as OpenAPI routing prefers /users/me over /users/{id}.
        self._template_regexes.sort(key=lambda item: (-item[2], item[0]))

    @property
    def available(self) -> bool:
        """Whether a document with paths was given."""
        return bool(self._paths)

    # -- references and schemas -----------------------------------------------------------------

    def resolve(self, node: Any, depth: int = 0) -> Any:
        """Follow a local ``$ref`` chain.

        Args:
            node: A schema, parameter or response object.
            depth: References followed so far.

        Returns:
            The referenced object, or ``node`` itself; ``None`` for a reference that leaves the
            document, does not resolve, or loops.
        """
        while isinstance(node, Mapping) and isinstance(node.get("$ref"), str):
            if depth >= _MAX_REF_DEPTH:
                return None
            ref = node["$ref"]
            if not ref.startswith("#/"):
                return None
            target: Any = self.document
            for raw in ref[2:].split("/"):
                token = raw.replace("~1", "/").replace("~0", "~")
                if isinstance(target, Mapping) and token in target:
                    target = target[token]
                else:
                    return None
            node = target
            depth += 1
        return node

    def _merged(self, schema: Any) -> Optional[Dict[str, Any]]:
        """A schema with its ``allOf`` members folded in (first definition of a keyword wins)."""
        resolved = self.resolve(schema)
        if not isinstance(resolved, Mapping):
            return None
        merged: Dict[str, Any] = {key: value for key, value in resolved.items() if key != "allOf"}
        members = resolved.get("allOf")
        if isinstance(members, list):
            properties: Dict[str, Any] = dict(merged.get("properties") or {})
            for member in members:
                part = self._merged(member)
                if not part:
                    continue
                for key, value in part.items():
                    if key == "properties" and isinstance(value, Mapping):
                        for name, child in value.items():
                            properties.setdefault(name, child)
                    else:
                        merged.setdefault(key, value)
            if properties:
                merged["properties"] = properties
        return merged

    def schema_at(self, schema: Any, tokens: Sequence[Any]) -> Optional[Dict[str, Any]]:
        """The schema governing the value at ``tokens`` beneath ``schema``.

        Args:
            schema: The body schema.
            tokens: Object keys (``str``) and array indexes (``int``) from the body's root.

        Returns:
            The schema with ``allOf`` folded in, or ``None`` when the document does not say
            (a ``oneOf`` / ``anyOf`` on the way, an undeclared key, an unresolvable reference).
        """
        current = self._merged(schema)
        for token in tokens:
            if current is None or "oneOf" in current or "anyOf" in current:
                return None
            if isinstance(token, int):
                current = self._merged(current.get("items"))
            else:
                properties = current.get("properties")
                if isinstance(properties, Mapping) and token in properties:
                    current = self._merged(properties[token])
                elif isinstance(current.get("additionalProperties"), Mapping):
                    current = self._merged(current["additionalProperties"])
                else:
                    return None
        if current is not None and ("oneOf" in current or "anyOf" in current):
            return None
        return current

    def example_for(self, schema: Optional[Mapping[str, Any]]) -> Tuple[bool, Any]:
        """An example value for a schema: its own, else one shaped by its format or type.

        Args:
            schema: The (merged) schema of a field, or ``None``.

        Returns:
            ``(found, value)``; ``found`` is false when the schema gives nothing to go on.
        """
        if not schema:
            return False, None
        if "example" in schema:
            return True, schema["example"]
        examples = schema.get("examples")
        if isinstance(examples, list) and examples:
            return True, examples[0]
        if "default" in schema:
            return True, schema["default"]
        if "const" in schema:
            return True, schema["const"]
        enum = schema.get("enum")
        if isinstance(enum, list) and enum:
            return True, enum[0]
        fmt = schema.get("format")
        if isinstance(fmt, str) and fmt in _FORMAT_EXAMPLES:
            return True, _FORMAT_EXAMPLES[fmt]
        for kind in ("string", "integer", "number", "boolean", "object", "array"):
            if kind in _types(schema):
                return True, _TYPE_EXAMPLES[kind]
        return False, None

    # -- operations -------------------------------------------------------------------------------

    def operation(self, method: str, template: Optional[str]) -> Optional[Dict[str, Any]]:
        """The operation object, its path-level parameters merged in.

        Args:
            method: The HTTP method (any case).
            template: The spec path (``/invoices/{id}``).

        Returns:
            A copy of the operation with ``parameters`` resolved, or ``None``.
        """
        if not template:
            return None
        item = self.resolve(self._paths.get(template))
        if not isinstance(item, Mapping):
            return None
        operation = item.get(method.lower())
        if not isinstance(operation, Mapping):
            return None
        parameters: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for source in (item.get("parameters"), operation.get("parameters")):
            for raw in source if isinstance(source, list) else []:
                parameter = self.resolve(raw)
                if isinstance(parameter, Mapping) and isinstance(parameter.get("name"), str):
                    parameters[(str(parameter.get("in")), parameter["name"])] = dict(parameter)
        return {**operation, "parameters": list(parameters.values())}

    def parameter_schemas(self, method: str, template: Optional[str], location: str) -> Dict[str, Dict[str, Any]]:
        """The schemas of an operation's parameters in one location.

        Args:
            method: The HTTP method.
            template: The spec path.
            location: ``path``, ``query`` or ``header``.

        Returns:
            Parameter name (lowercase for headers) → merged schema (``{}`` when it has none).
        """
        operation = self.operation(method, template)
        found: Dict[str, Dict[str, Any]] = {}
        for parameter in (operation or {}).get("parameters", []):
            if parameter.get("in") != location:
                continue
            name = parameter["name"].lower() if location == "header" else parameter["name"]
            found[name] = self._merged(parameter.get("schema")) or {}
        return found

    def response_schema(
        self, method: str, template: Optional[str], status: int, media_type: Optional[str]
    ) -> Optional[Dict[str, Any]]:
        """The schema of one response body.

        Args:
            method: The HTTP method.
            template: The spec path.
            status: The response status (``"404"``, then ``"4XX"``, then ``default``).
            media_type: The response media type; the first JSON one is used when it is absent.

        Returns:
            The schema, or ``None`` when the document declares none.
        """
        operation = self.operation(method, template)
        responses = (operation or {}).get("responses")
        if not isinstance(responses, Mapping):
            return None
        response = None
        for key in (str(status), f"{str(status)[0]}XX", f"{str(status)[0]}xx", "default"):
            if key in responses:
                response = self.resolve(responses[key])
                break
        content = response.get("content") if isinstance(response, Mapping) else None
        if not isinstance(content, Mapping) or not content:
            return None
        wanted = (media_type or "").split(";", 1)[0].strip().lower()
        chosen = content.get(wanted) if wanted else None
        if chosen is None:
            for name, value in content.items():
                if "json" in str(name).lower() or name == "*/*":
                    chosen = value
                    break
        schema = chosen.get("schema") if isinstance(chosen, Mapping) else None
        return self._merged(schema) if schema is not None else None

    def operations(self) -> List[Tuple[str, str]]:
        """Every operation the document declares.

        Returns:
            ``(METHOD, template)`` pairs, in document order.
        """
        found: List[Tuple[str, str]] = []
        for template, raw in self._paths.items():
            item = self.resolve(raw)
            if not isinstance(template, str) or not isinstance(item, Mapping):
                continue
            found.extend(
                (method.upper(), template) for method in _HTTP_METHODS if isinstance(item.get(method), Mapping)
            )
        return found

    def schema_fields(self, schema: Any, prefix: str = "$", depth: int = 0) -> Set[str]:
        """The field paths a body schema declares, array items as ``[*]``.

        Args:
            schema: A body schema.
            prefix: The path so far.
            depth: Levels walked (a recursive schema stops at :data:`_MAX_FIELD_DEPTH`).

        Returns:
            Every declared property's path (``$.customer``, ``$.lines[*].sku``); nothing below a
            ``oneOf`` / ``anyOf``, where the document does not say which shape applies.
        """
        merged = self._merged(schema)
        if merged is None or depth >= _MAX_FIELD_DEPTH or "oneOf" in merged or "anyOf" in merged:
            return set()
        found: Set[str] = set()
        properties = merged.get("properties")
        if isinstance(properties, Mapping):
            for name, child in properties.items():
                path = f"{prefix}.{name}"
                found.add(path)
                found |= self.schema_fields(child, path, depth + 1)
        if "items" in merged:
            found |= self.schema_fields(merged["items"], f"{prefix}[*]", depth + 1)
        return found

    # -- paths ------------------------------------------------------------------------------------

    @staticmethod
    def generic_path_regex(template: str) -> str:
        """A full-match expression for a template with every parameter one path segment."""
        parts: List[str] = []
        last = 0
        for found in _PARAM.finditer(template):
            parts.append(re.escape(template[last : found.start()]))
            parts.append(GENERIC_SEGMENT)
            last = found.end()
        parts.append(re.escape(template[last:]))
        return "^" + "".join(parts) + "$"

    def path_regex(self, method: str, template: str) -> str:
        """A full-match regular expression for the paths a template allows.

        Each parameter takes its shape from its schema: an integer is digits, a ``uuid`` is a
        UUID, an ``enum`` of strings is one of them, anything else one path segment.

        Args:
            method: The HTTP method (for the operation's parameter schemas).
            template: The spec path.

        Returns:
            The expression, anchored at both ends.
        """
        schemas = self.parameter_schemas(method, template, "path")
        parts: List[str] = []
        last = 0
        for found in _PARAM.finditer(template):
            parts.append(re.escape(template[last : found.start()]))
            parts.append(self._segment(schemas.get(found.group(1)) or {}))
            last = found.end()
        parts.append(re.escape(template[last:]))
        return "^" + "".join(parts) + "$"

    @staticmethod
    def _segment(schema: Mapping[str, Any]) -> str:
        types = _types(schema)
        enum = schema.get("enum")
        if isinstance(enum, list) and enum and all(isinstance(item, (str, int)) for item in enum):
            return "(?:" + "|".join(re.escape(str(item)) for item in enum) + ")"
        if "integer" in types:
            return r"-?\d+"
        if "number" in types:
            return r"-?\d+(?:\.\d+)?"
        if schema.get("format") == "uuid":
            return UUID_REGEX[1:-1]
        return GENERIC_SEGMENT

    def path_parameters(self, template: str, path: str) -> Dict[str, str]:
        """The parameter values of a concrete path, by name.

        Args:
            template: The spec path.
            path: A path the template matched.

        Returns:
            Name → value; empty when the path does not fit the template.
        """
        names = _PARAM.findall(template)
        if not names:
            return {}
        pattern = self.generic_path_regex(template).replace(GENERIC_SEGMENT, f"({GENERIC_SEGMENT})")
        found = re.match(pattern, path)
        return dict(zip(names, found.groups())) if found else {}

    def match_template(self, path: str) -> Optional[str]:
        """The spec path a concrete path belongs to, the most literal one first.

        Args:
            path: A request path (query string removed).

        Returns:
            The template, or ``None`` when no path of the document fits.
        """
        for template, pattern, _literal in self._template_regexes:
            if pattern.match(path):
                return template
        return None
