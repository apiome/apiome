"""Read a JSON Schema file as the schemas of an OpenAPI document — SCT-9.4 (#7479). Pure.

The schema check (:class:`app.contract_check_schema.SchemaChecker`) and the validate route read a
schema out of an OpenAPI document, under JSON Schema 2020-12. A developer may instead hold a plain
JSON Schema file, of any draft, that may reach sibling files. :func:`as_openapi` puts every file it
reaches under ``components.schemas`` of an OpenAPI 3.1 document, so one engine gives every verdict:

* **References** are resolved here, by the rules of JSON Schema: against the nearest ``$id``, then
  against the file's own place among the files sent. A ``$ref`` to a file, an ``$id``, an ``$anchor``
  or a pointer becomes a pointer into the new document. Nothing is fetched; a reference to anything
  else is left as written, and the check then says the schema cannot be used.
* **Older drafts** (04, 06, 07, 2019-09) are written in 2020-12: tuple ``items``, ``dependencies``,
  boolean exclusive bounds, keywords beside a ``$ref``. A keyword the file's draft does not have is
  dropped, as that draft ignores it. Where a rewrite moves a node (``items/0`` to ``prefixItems/0``),
  pointers in findings name the new place.
* ``$dynamicRef`` and ``$recursiveRef`` cannot be resolved ahead of the check and are refused.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterator, List, Mapping, Optional, Set, Tuple
from urllib.parse import quote, unquote, urldefrag, urljoin

from .import_ingestion import IngestionError, parse_document
from .intake_resource_guard import IntakeLimitError
from .openapi_document_walk import join_pointer
from .openapi_spec_schema import COMPONENT_SCHEMAS_POINTER
from .schema_validation import derive_draft

__all__ = ["JsonSchemaError", "SchemaFiles", "as_openapi"]

#: Where the files sent are placed while references are resolved. The host cannot exist (RFC 6761).
_BASE = "http://files.invalid/"

#: Drafts, oldest first.
_DRAFTS = ("04", "06", "07", "2019-09", "2020-12")

#: Keywords whose value is a map of name to schema, a list of schemas, or one schema.
_MAPS = ("properties", "patternProperties", "$defs", "definitions", "dependentSchemas", "dependencies")
_LISTS = ("allOf", "anyOf", "oneOf", "prefixItems", "items")
_SINGLES = (
    "items",
    "additionalItems",
    "additionalProperties",
    "unevaluatedItems",
    "unevaluatedProperties",
    "contains",
    "propertyNames",
    "contentSchema",
    "not",
    "if",
    "then",
    "else",
)

#: The first draft that has a keyword. An older draft ignores the keyword, so it is dropped.
_SINCE = {
    "const": "06",
    "contains": "06",
    "propertyNames": "06",
    "if": "07",
    "then": "07",
    "else": "07",
    "dependentRequired": "2019-09",
    "dependentSchemas": "2019-09",
    "maxContains": "2019-09",
    "minContains": "2019-09",
    "unevaluatedItems": "2019-09",
    "unevaluatedProperties": "2019-09",
    "prefixItems": "2020-12",
}

#: Characters a JSON Pointer may carry unescaped inside a URI fragment.
_FRAGMENT_SAFE = "/~!$&'()*+,;=:@"


class JsonSchemaError(ValueError):
    """A JSON Schema file that cannot be read for a check. The message says where and why."""


@dataclass(frozen=True)
class SchemaFiles:
    """A JSON Schema file, and the files it reaches, as an OpenAPI document.

    Attributes:
        document: The OpenAPI 3.1 document; it has no operations.
        root: The pointer of the file's root schema in ``document``.
        definitions: Name to pointer (in ``document``) of each schema under the root's ``$defs`` and
            ``definitions``.
    """

    document: Dict[str, Any]
    root: str
    definitions: Dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class _Place:
    """One schema of a file: where it is, and the URI its references resolve against."""

    schema: Dict[str, Any]
    pointer: str
    base: str


def _before(draft: str, other: str) -> bool:
    """Whether ``draft`` is older than ``other``."""
    return _DRAFTS.index(draft) < _DRAFTS.index(other)


def _children(schema: Mapping[str, Any]) -> Iterator[Tuple[Tuple[Any, ...], Any]]:
    """The direct subschemas of a schema, with the tokens that lead to each."""
    for key, value in schema.items():
        if key in _MAPS and isinstance(value, dict):
            for name, child in value.items():
                yield (key, name), child
        elif key in _LISTS and isinstance(value, list):
            for index, child in enumerate(value):
                yield (key, index), child
        elif key in _SINGLES:
            yield (key,), value


class _Reader:
    """Reads a set of JSON Schema files into one document."""

    def __init__(self, root: str, title: str, members: Mapping[str, str], base: str = _BASE) -> None:
        """Hold the files.

        Args:
            root: The path of the root file.
            title: The component name of the root file's schema.
            members: The text of every file, by path.
            base: The URI the paths are under while references are resolved.
        """
        self.base = base
        self.members = members
        self.components: Dict[str, Any] = {}
        self.at: Dict[str, str] = {}
        """Absolute URI (with an anchor as its fragment) of a schema → its pointer in the document."""
        self.drafts: Dict[str, str] = {}
        self._names = {root: title}

    def pointer_of(self, path: str) -> str:
        """The pointer of a file's root schema in the document."""
        name = self._names.setdefault(path, path)
        return join_pointer(COMPONENT_SCHEMAS_POINTER, name)

    def read(self, path: str) -> None:
        """Read a file and every file it reaches.

        Args:
            path: The file.

        Raises:
            JsonSchemaError: A file is not a JSON object, or uses what cannot be resolved.
        """
        pending, seen = [path], {path}
        files: List[Tuple[str, List[_Place]]] = []
        while pending:
            current = pending.pop(0)
            places = self._index(current)
            files.append((current, places))
            for place in places:
                for target in self._files_reached(current, place):
                    if target not in seen:
                        seen.add(target)
                        pending.append(target)
        # Every file is indexed before any reference is rewritten: two files may reach each other.
        for current, places in files:
            for place in places:
                self._rewrite(current, place)

    def _index(self, path: str) -> List[_Place]:
        """Parse a file and note each schema's URI and anchors."""
        try:
            parsed = parse_document(self.members[path], source_label=path)
        except (IngestionError, IntakeLimitError) as exc:
            raise JsonSchemaError(str(exc)) from exc
        draft = derive_draft(parsed)
        if draft not in _DRAFTS:
            raise JsonSchemaError(f"{path} declares JSON Schema draft {draft}; drafts 04 to 2020-12 can be read")
        self.drafts[path] = draft
        location = urljoin(self.base, quote(path))
        pointer = self.pointer_of(path)
        self.at[location] = pointer
        self.components[self._names[path]] = parsed
        places: List[_Place] = []
        stack: List[_Place] = [_Place(parsed, pointer, location)]
        while stack:
            place = self._named(path, stack.pop(), draft)
            places.append(place)
            for tokens, child in _children(place.schema):
                if isinstance(child, dict):
                    stack.append(_Place(child, join_pointer(place.pointer, *tokens), place.base))
        return places

    def _named(self, path: str, place: _Place, draft: str) -> _Place:
        """Note the URI and anchors a schema gives itself; its ``$id`` is the base of what is inside."""
        schema = place.schema
        for keyword in ("$dynamicRef", "$recursiveRef"):
            if isinstance(schema.get(keyword), str):
                raise JsonSchemaError(f"{path} uses {keyword} at {place.pointer}, which a check cannot resolve")
        base = place.base
        identity = schema.get("id" if draft == "04" else "$id")
        # Up to draft-07 a `$ref` hides everything beside it, `$id` included.
        if isinstance(identity, str) and not ("$ref" in schema and _before(draft, "2019-09")):
            absolute, fragment = urldefrag(urljoin(base, identity))
            if fragment:
                self.at.setdefault(f"{absolute}#{unquote(fragment)}", place.pointer)
            else:
                base = absolute
                self.at.setdefault(base, place.pointer)
        for keyword in ("$anchor", "$dynamicAnchor"):
            anchor = schema.get(keyword)
            if isinstance(anchor, str):
                self.at.setdefault(f"{base}#{anchor}", place.pointer)
        return _Place(schema, place.pointer, base)

    def _targets(self, path: str, place: _Place) -> List[Tuple[str, str]]:
        """What a schema's ``$ref`` may name, best first: ``(URI, fragment)`` by ``$id``, then by file."""
        ref = place.schema.get("$ref")
        if not isinstance(ref, str):
            return []
        location = urljoin(self.base, quote(path))
        found = [urldefrag(urljoin(place.base, ref))]
        if not ref.startswith("#"):
            found.append(urldefrag(urljoin(location, ref)))
        return [(target.url, unquote(target.fragment)) for target in found]

    def _files_reached(self, path: str, place: _Place) -> List[str]:
        """The files sent that a schema's ``$ref`` may name."""
        base = self.base
        paths = [unquote(url[len(base) :]) for url, _ in self._targets(path, place) if url.startswith(base)]
        return [target for target in paths if target in self.members]

    def _rewrite(self, path: str, place: _Place) -> None:
        """Point a schema's ``$ref`` into the document and write its keywords in 2020-12, in place."""
        schema, draft = place.schema, self.drafts[path]
        for url, fragment in self._targets(path, place):
            pointer = self._resolved(url, fragment)
            if pointer is not None:
                schema["$ref"] = f"#{quote(pointer, safe=_FRAGMENT_SAFE)}"
                break
        if "$ref" in schema and _before(draft, "2019-09"):
            for keyword in [key for key in schema if key not in ("$ref", "$defs", "definitions")]:
                del schema[keyword]
        for keyword in ("$schema", "$id", "$anchor", "$dynamicAnchor", "$recursiveAnchor", "$vocabulary"):
            schema.pop(keyword, None)
        if draft == "04" and isinstance(schema.get("id"), str):
            del schema["id"]
        for keyword, since in _SINCE.items():
            if _before(draft, since):
                schema.pop(keyword, None)
        if draft == "04":
            _numeric_bounds(schema)
        if _before(draft, "2019-09"):
            _split_dependencies(schema)
        if _before(draft, "2020-12"):
            _tuple_items(schema)

    def _resolved(self, url: str, fragment: str) -> Optional[str]:
        """The pointer in the document of a reference's target, or ``None`` when no file sent has it."""
        if fragment and not fragment.startswith("/"):
            return self.at.get(f"{url}#{fragment}")
        owner = self.at.get(url)
        return None if owner is None else f"{owner}{fragment}"


def _numeric_bounds(schema: Dict[str, Any]) -> None:
    """Draft-04: a boolean ``exclusiveMinimum`` / ``exclusiveMaximum`` as the bound itself, in place."""
    for bound, exclusive in (("minimum", "exclusiveMinimum"), ("maximum", "exclusiveMaximum")):
        if isinstance(schema.get(exclusive), bool):
            if schema.pop(exclusive) and bound in schema:
                schema[exclusive] = schema.pop(bound)


def _split_dependencies(schema: Dict[str, Any]) -> None:
    """Up to draft-07: ``dependencies`` as ``dependentRequired`` and ``dependentSchemas``, in place."""
    dependencies = schema.get("dependencies")
    if not isinstance(dependencies, dict):
        return
    del schema["dependencies"]
    required = {name: value for name, value in dependencies.items() if isinstance(value, list)}
    schemas = {name: value for name, value in dependencies.items() if not isinstance(value, list)}
    if required:
        schema["dependentRequired"] = required
    if schemas:
        schema["dependentSchemas"] = schemas


def _tuple_items(schema: Dict[str, Any]) -> None:
    """Up to 2019-09: an ``items`` list as ``prefixItems``, with ``additionalItems`` as the rest, in place."""
    rest = schema.pop("additionalItems", None)
    if not isinstance(schema.get("items"), list):
        return  # Without a list of `items`, `additionalItems` means nothing.
    prefix = schema.pop("items")
    if prefix:
        schema["prefixItems"] = prefix
    if rest is not None:
        schema["items"] = rest


def as_openapi(root: str, members: Mapping[str, str], *, title: str, base: str = _BASE) -> SchemaFiles:
    """Read a JSON Schema file, and the files it reaches, as an OpenAPI document.

    Args:
        root: The path of the file to check against, a key of ``members``.
        members: The text (JSON or YAML) of every file sent, by path. Only those reached are read.
        title: The name the root schema gets under ``components.schemas``.
        base: The URI the paths of ``members`` are under while references are resolved. The default
            is a host that cannot exist; registry types (SCT-9.10) pass the registry's own base, so
            that a ``$ref`` written as a registry URL names a member.

    Returns:
        The document and where its schemas are.

    Raises:
        JsonSchemaError: A file reached is not a JSON object, declares a draft that cannot be read, or
            uses ``$dynamicRef`` or ``$recursiveRef``.
    """
    # A sibling file may have the root's title as its path; the root's component must stay its own.
    taken: Set[str] = set(members) - {root}
    name = title
    while name in taken:
        name = f"{name}_"
    reader = _Reader(root, name, members, base)
    reader.read(root)
    pointer = reader.pointer_of(root)
    schema = reader.components[name]
    definitions: Dict[str, str] = {}
    for keyword in ("$defs", "definitions"):
        entries = schema.get(keyword)
        for key, value in entries.items() if isinstance(entries, dict) else ():
            if isinstance(value, dict):
                definitions.setdefault(str(key), join_pointer(pointer, keyword, key))
    document = {
        "openapi": "3.1.0",
        "info": {"title": title, "version": "0"},
        "paths": {},
        "components": {"schemas": reader.components},
    }
    return SchemaFiles(document=document, root=pointer, definitions=definitions)
