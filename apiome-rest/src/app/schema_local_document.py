"""Validate a payload against a spec file that is not imported — SCT-9.4 (#7479).

``POST …/schemas/{ref}/validate`` names its schema by reference. With ``spec_document`` the request
carries the file itself, as a contract check may (:mod:`app.contract_local_spec`, SCT-5.7), and the
reference is ``local`` or ``local/{name}``:

* an **OpenAPI 3.x or Swagger 2.0** document is normalized and rendered as a check of a sent spec
  renders it; ``name`` is a component schema. It needs no operations.
* a **JSON Schema** file, of any draft from 04, is read by :mod:`app.jsonschema_as_openapi`; ``local``
  is the file's own schema and ``name`` one under ``$defs`` or ``definitions``.

``pointer`` takes the place of ``name``. It and the pointers in the report are into the rendered
OpenAPI document, or into the JSON Schema file. Nothing is stored.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Dict, List, Mapping, Optional, Union

from .contract_local_document import LocalDocument
from .contract_local_spec import (
    LOCAL_KIND,
    invalid_document,
    local_coordinates,
    read_local_source,
    render_local_openapi,
)
from .fileset import IntakeFileset
from .import_ingestion import IngestionError, parse_document
from .intake_resource_guard import IntakeLimitError
from .jsonschema_as_openapi import JsonSchemaError, as_openapi
from .jsonschema_import_source import JSON_SCHEMA_FORMAT, is_jsonschema_document
from .openapi_spec_schema import SpecSchema, SpecSchemas
from .schema_reference import ResolvedSchema, SchemaReference, SchemaReferenceError, schema_at_pointer

__all__ = ["LocalSchemas", "local_schema_name", "read_local_schemas", "resolve_local_schema"]

#: What ``spec_document`` may hold here, for messages.
_WHAT = "an OpenAPI, Swagger or JSON Schema document"
#: The version markers of the documents :func:`render_local_openapi` reads.
_OPENAPI_MARKERS = ("openapi", "swagger", "swaggerVersion")
#: Endings a JSON Schema file's name has beside its own.
_SCHEMA_SUFFIXES = re.compile(r"(\.schema)?\.(json|ya?ml)$", re.IGNORECASE)


def _parsed(text: str, label: str) -> Optional[Dict[str, Any]]:
    """A file's JSON or YAML object, or ``None`` when it is not one."""
    try:
        return parse_document(text, source_label=label)
    except (IngestionError, IntakeLimitError):
        return None


def _json_schema_root(source: Union[str, IntakeFileset], document: LocalDocument) -> Optional[str]:
    """The path of the JSON Schema file to check against, or ``None`` when the document is not one.

    Args:
        source: The text or the files sent.
        document: The document sent.

    Returns:
        The path (``document.name`` for one file). An archive without a ``root`` that holds an OpenAPI
        document is that document.
    """
    if isinstance(source, str):
        return document.name if is_jsonschema_document(_parsed(source, document.name)) else None
    if not is_jsonschema_document(_parsed(source.members.get(source.root, ""), source.root)):
        return None
    if document.root is None:
        parsed = (_parsed(text, path) for path, text in source.members.items())
        if any(marker in (item or {}) for item in parsed for marker in _OPENAPI_MARKERS):
            return None
    return source.root


def local_schema_name(schema_ref: str) -> Optional[str]:
    """The schema a ``local[/{name}]`` reference names.

    Args:
        schema_ref: The reference from the URL path.

    Returns:
        The name (it may hold ``/``), or ``None`` for ``local``.

    Raises:
        SchemaReferenceError: 400 for a reference of another kind.
    """
    kind, _, name = schema_ref.strip("/").partition("/")
    if kind != LOCAL_KIND:
        raise SchemaReferenceError(
            "A request with `spec_document` checks against that document: use the reference `local` or "
            "`local/{schema name}`.",
            status_code=400,
        )
    return name or None


def _missing(name: str, document: LocalDocument, names: List[str]) -> SchemaReferenceError:
    """A 404 naming the schemas the document does have."""
    return SchemaReferenceError(f"{document.name} has no schema named {name!r}.", status_code=404, candidates=names)


@dataclass(frozen=True)
class LocalSchemas:
    """The schemas of a document sent with a request.

    Attributes:
        spec: The OpenAPI document they are read in.
        json_schema: Whether the document is a JSON Schema file.
        prefix: Where a JSON Schema file starts in ``spec``; ``""`` for an OpenAPI document.
        title: What a JSON Schema file's own schema is called; ``""`` for an OpenAPI document.
        definitions: Name to pointer (in ``spec``) of each definition of a JSON Schema file.
    """

    spec: Mapping[str, Any]
    json_schema: bool = False
    prefix: str = ""
    title: str = ""
    definitions: Mapping[str, str] = field(default_factory=dict)


def read_local_schemas(document: LocalDocument) -> LocalSchemas:
    """Read the document a request carries.

    Args:
        document: The ``spec_document``.

    Returns:
        Its schemas.

    Raises:
        CheckError: 413 or 422 for a document that is too large or cannot be read.
    """
    source = read_local_source(document, what=_WHAT, location="spec_document")
    root = _json_schema_root(source, document)
    if root is not None:
        members = {root: source} if isinstance(source, str) else source.members
        title = _SCHEMA_SUFFIXES.sub("", PurePosixPath(root).name) or "Schema"
        try:
            files = as_openapi(root, members, title=title)
        except JsonSchemaError as exc:
            raise invalid_document(document, _WHAT, str(exc), "spec_document") from exc
        return LocalSchemas(files.document, True, files.root, title, files.definitions)
    if isinstance(source, str):
        parsed = _parsed(source, document.name)
        if parsed is not None and not any(marker in parsed for marker in _OPENAPI_MARKERS):
            why = "it has no `openapi` or `swagger` version marker and does not look like a JSON Schema"
            raise invalid_document(document, _WHAT, why, "spec_document")
    return LocalSchemas(render_local_openapi(source, document))


def resolve_local_schema(schema_ref: str, document: LocalDocument, *, pointer: Optional[str] = None) -> ResolvedSchema:
    """The schema a request names in the document it carries.

    Args:
        schema_ref: ``local`` or ``local/{name}``.
        document: The ``spec_document``.
        pointer: An RFC 6901 pointer, in place of a name.

    Returns:
        The resolved schema, always ``as_written``; its coordinates are those of a sent spec, with
        ``schema_pointer`` and ``type_name``.

    Raises:
        SchemaReferenceError: 400 for a reference of another kind, a name with a ``pointer`` or a
            malformed ``pointer``; 404 for a schema the document does not have; 422 when no schema is
            named and the document has several, or ``pointer`` names something else.
        CheckError: 413 or 422 for a document that is too large or cannot be read.
    """
    name = local_schema_name(schema_ref)
    if name is not None and pointer is not None:
        raise SchemaReferenceError("Name the schema in the reference or by `pointer`, not both.", status_code=400)
    local = read_local_schemas(document)
    spec, prefix = local.spec, local.prefix
    type_name: Optional[str]
    if local.json_schema:
        found = _json_schema_target(local.definitions, SpecSchemas(spec), document, name, pointer, prefix)
        type_name = name if name is not None else local.title if pointer is None else None
    else:
        found = _openapi_target(SpecSchemas(spec), document, name, pointer)
        type_name = found.name
    coordinates = local_coordinates(document, spec)
    coordinates["schema_pointer"] = found.pointer[len(prefix) :]
    if type_name is not None:
        coordinates["type_name"] = type_name
    return ResolvedSchema(
        reference=SchemaReference(kind=LOCAL_KIND, raw=schema_ref, type_name=name),
        document=found.document,
        dialect=found.dialect,
        retrieve=found.retrieve,
        source_format=JSON_SCHEMA_FORMAT if local.json_schema else "openapi",
        coordinates=coordinates,
        as_written=True,
        spec_document=spec,
        pointer_prefix=prefix,
    )


def _openapi_target(
    schemas: SpecSchemas, document: LocalDocument, name: Optional[str], pointer: Optional[str]
) -> SpecSchema:
    """The schema named in an OpenAPI document; without a name or a pointer, its only one."""
    if pointer is not None:
        return schema_at_pointer(schemas, pointer)
    names = schemas.names()
    if name is None:
        if len(names) != 1:
            raise SchemaReferenceError(
                f"{document.name} defines {len(names)} schemas, so the reference must name one, for example "
                f"`local/{names[0] if names else 'Order'}`.",
                status_code=422,
                candidates=names,
            )
        name = names[0]
    found = schemas.named(name)
    if found is None:
        raise _missing(name, document, names)
    return found


def _json_schema_target(
    definitions: Mapping[str, str],
    schemas: SpecSchemas,
    document: LocalDocument,
    name: Optional[str],
    pointer: Optional[str],
    root: str,
) -> SpecSchema:
    """The schema named in a JSON Schema file; without a name or a pointer, the file's own."""
    if pointer is not None:
        return schema_at_pointer(schemas, pointer, prefix=root)
    if name is not None and name not in definitions:
        raise _missing(name, document, sorted(definitions))
    found = schemas.at(root if name is None else definitions[name])
    if found is None:  # pragma: no cover - the pointers are those of objects of this document
        raise _missing(str(name), document, sorted(definitions))
    return found
