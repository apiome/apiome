"""Address a schema by stable reference and resolve it to a validatable document — IXH-5.1 (#5113).

``POST /v1/tenants/{slug}/schemas/{ref}/validate`` needs one addressing scheme that covers the
three places a schema can live in Apiome. This module defines that scheme and resolves it.

Reference grammar
-----------------
A reference is a ``/``-separated path whose **first segment names the kind**. It is carried in the
URL path, so it deliberately contains no ``#`` (a fragment never reaches the server) and no
percent-encoding requirements beyond ordinary path escaping::

    project/{project_slug}/{version}[/{type}]
    catalog/{item_slug_or_id}/{version}[/{type}]
    registry/{namespace}/…/{name}

* ``project`` — a **publishable** artifact (a Project). ``version`` is a source-declared version
  label (``1.0.0``), a revision UUID, or ``latest`` for the newest revision.
* ``catalog`` — a **non-publishable** artifact (a Catalog item), addressed by slug or id, with the
  same ``version`` rule. The Projects/Catalog split is enforced here, not merely echoed: a
  ``project/…`` reference will not resolve a catalog item and vice versa, so the two surfaces
  cannot be used to walk into each other's rows.
* ``registry`` — a type-registry primitive, addressed by everything after ``registry/``. That path
  is appended to :data:`app.schema_validation.REGISTRY_BASE_URL` to form the primitive's ``$id``,
  which is exactly how a relative ``$ref`` inside the registry resolves — so
  ``registry/std/v0/primitives/email`` is the same coordinate a schema would write as
  ``../primitives/email``.

``type`` is optional on ``project`` / ``catalog`` references. When given it names one canonical
type by its stable key (``acme.Pet``) or its source name (``Pet``). When omitted the reference
denotes the whole revision, which is what XML validation needs (an XSD grammar validates a
document, not a type) and which JSON validation accepts only when the revision defines exactly
one type — otherwise the caller is told which types it may name.

What a resolved reference carries
---------------------------------
For a ``project`` / ``catalog`` revision that is **OpenAPI 3.x or Swagger 2.0** (imported, or built
in the Designer), a named type is the schema of that name **in the revision's rendered OpenAPI
document** — the document a contract check reads — with its ``$ref``s resolved in that document
(:mod:`app.openapi_spec_schema`, SCT-9.1 #7476). Nothing is projected, so ``additionalProperties``,
``nullable``, ``allOf`` and every other keyword the spec writes is enforced, and
:attr:`ResolvedSchema.projected` is ``False``.

A revision imported from a **JSON Schema** file is read the same way (SCT-9.10 #7485): the file
itself is placed in an OpenAPI 3.1 document (:mod:`app.jsonschema_as_openapi`) and the named type is
the schema the file writes under that name, every keyword kept.

For every other format the JSON schema is **projected from the canonical model**
(:mod:`app.canonical_json_schema`) rather than replayed from the captured source. That is the one
choice that behaves identically for all thirty-odd import formats — a Thrift revision and an
Avro revision address their types the same way and validate under the same dialect. The price
is that a source constraint the canonical model does not carry is not enforced, and the price is
stated out loud: the projection's unmapped scalars and any ``$defs`` truncation come back as
diagnostics on the response. An OpenAPI type the rendered document does not name (or a document
that cannot be rendered) falls back to this path, and says so with ``projected: true``.

For ``registry`` the primitive's stored JSON Schema is used **verbatim**, with its ``base_uri`` as
the resolution base and a tenant-scoped retriever wired for its relative ``$ref``s — so a registry
type composed of other registry types validates as its author wrote it.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field, replace
from typing import Any, Dict, List, Mapping, Optional, Tuple

from .canonical_json_schema import (
    CanonicalSchemaProjection,
    CanonicalTypeNotFoundError,
    build_type_json_schema,
    list_projectable_types,
)
from .canonical_model import CanonicalApi
from .conversion_job import ConversionError
from .database import db
from .export_source import (
    ExportSourceError,
    build_revision_source,
    is_decomposed_openapi,
    resolve_revision_id,
)
from .jsonschema_as_openapi import JsonSchemaError, SchemaFiles, as_openapi
from .openapi_spec_schema import SpecSchema, SpecSchemas, is_openapi_document
from .primitives_scope import resolve_registry_uri
from .rendered_documents import KIND_OPENAPI_MEMBERS, rendered_document
from .revision_deprecation import is_uuid_string
from .schema_instance_validation import SchemaRetriever, ValidationDiagnostic
from .schema_validation import DRAFT_2020_12, REGISTRY_BASE_URL, derive_draft
from .xml_instance_validation import XML_SCHEMA_SOURCE_FORMATS

__all__ = [
    "KIND_CATALOG",
    "KIND_PROJECT",
    "KIND_REGISTRY",
    "SCHEMA_REFERENCE_KINDS",
    "LATEST_VERSION_TOKEN",
    "ResolvedRevisionModel",
    "ResolvedSchema",
    "SchemaReference",
    "SchemaReferenceError",
    "JSON_SCHEMA_SOURCE_FORMATS",
    "json_schema_files",
    "load_reference_artifact",
    "parse_schema_reference",
    "resolve_revision_model",
    "resolve_revision_type",
    "resolve_schema_reference",
    "revision_spec_document",
    "schema_at_pointer",
]

logger = logging.getLogger(__name__)

KIND_PROJECT = "project"
KIND_CATALOG = "catalog"
KIND_REGISTRY = "registry"

#: The three addressable kinds, in the order the API documentation lists them.
SCHEMA_REFERENCE_KINDS: Tuple[str, ...] = (KIND_PROJECT, KIND_CATALOG, KIND_REGISTRY)

#: ``version`` value meaning "the artifact's newest revision".
LATEST_VERSION_TOKEN = "latest"

#: The source formats whose captured source is a JSON Schema file, validated as written.
JSON_SCHEMA_SOURCE_FORMATS = frozenset({"json-schema", "jsonschema", "json-schema-2020-12"})

#: The name the JSON Schema importer gives a root schema without a ``title`` or an ``$id``, and the
#: identity it gives such a document.
_ROOT_SCHEMA_NAME = "Schema"
_UNTITLED_IDENTITY = "JSON Schema"

#: The path a revision's JSON Schema source is read under.
_SOURCE_PATH = "schema.json"

#: An RFC 6901 pointer that names something inside a document.
_JSON_POINTER = re.compile(r"(?:/(?:[^~/]|~[01])*)+")


class SchemaReferenceError(Exception):
    """A schema reference is malformed, or names something the caller cannot see.

    Attributes:
        status_code: HTTP status the route surfaces — ``400`` for a malformed reference,
            ``404`` for one that is well-formed but resolves to nothing visible, ``422`` for one
            that resolves to material no schema can be derived from.
        candidates: When a *type* segment missed, the type names the revision does offer, so the
            caller gets "did you mean" guidance instead of a bare miss.
    """

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 404,
        candidates: Optional[List[str]] = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.candidates = candidates or []


@dataclass(frozen=True)
class SchemaReference:
    """A parsed, syntactically valid schema reference.

    Attributes:
        kind: One of :data:`SCHEMA_REFERENCE_KINDS`.
        artifact: Project/catalog slug or id (empty for a registry reference).
        version: Version label, revision UUID, or ``latest`` (empty for a registry reference).
        type_name: The named canonical type, or ``None`` for a whole-revision reference.
        registry_path: The registry path after ``registry/`` (empty for the other kinds).
        raw: The reference exactly as the caller wrote it, echoed back on the response.
    """

    kind: str
    raw: str
    artifact: str = ""
    version: str = ""
    type_name: Optional[str] = None
    registry_path: str = ""


@dataclass
class ResolvedSchema:
    """A schema reference resolved to something a validator can run against.

    Attributes:
        reference: The parsed reference.
        document: The JSON Schema to validate JSON instances against, or ``None`` when the
            reference resolves only to an XML grammar.
        dialect: JSON Schema dialect token the document is written in.
        base_uri: Absolute URI the document's relative ``$ref``s resolve against (``""`` when
            the document has no location).
        retrieve: Tenant-scoped resolver for external ``$ref``s, or ``None`` when the document
            is self-contained and nothing external should be resolvable.
        xml_schema_text: The XML-schema grammar backing this reference, when the source format
            is one, so XML instances can be validated. ``None`` otherwise.
        source_format: The import-source format key the schema derives from (``xsd``,
            ``openapi``, ``registry`` …), for display and for choosing the XML path.
        coordinates: Resolved coordinates echoed back to the caller (artifact id, revision id,
            version label, type key …), so a caller can confirm what was validated against.
        diagnostics: Conditions that limited the derivation — an unmapped canonical scalar, a
            truncated ``$defs`` set. Never failures of the instance.
        as_written: Whether ``document`` is the schema an OpenAPI revision's rendered document
            holds (SCT-9.1) rather than a projection of the canonical model.
        spec_document: The rendered OpenAPI document that schema is in, when ``as_written``; its
            pointer is ``coordinates["schema_pointer"]``.
        pointer_prefix: Where in ``spec_document`` the file the user wrote starts (SCT-9.4: a JSON
            Schema file is read as a component schema), so that pointers can be told in that file.
        model: The revision's canonical model, for a ``project`` / ``catalog`` reference. A check in
            the schema's own language reads it (SCT-9.10: protobuf descriptors).
        source_text: The revision's captured source document, when it has one (SCT-9.10: an Avro
            schema is checked as written).
    """

    reference: SchemaReference
    document: Optional[Dict[str, Any]] = None
    dialect: str = DRAFT_2020_12
    base_uri: str = ""
    retrieve: Optional[SchemaRetriever] = None
    xml_schema_text: Optional[str] = None
    source_format: Optional[str] = None
    coordinates: Dict[str, Any] = field(default_factory=dict)
    diagnostics: List[ValidationDiagnostic] = field(default_factory=list)
    as_written: bool = False
    spec_document: Optional[Mapping[str, Any]] = None
    pointer_prefix: str = ""
    model: Optional[CanonicalApi] = field(default=None, repr=False, compare=False)
    source_text: Optional[str] = field(default=None, repr=False, compare=False)

    @property
    def projected(self) -> bool:
        """Whether ``document`` was projected from the canonical model.

        Returns:
            ``False`` when it is the schema as stored — a registry type, or the schema an OpenAPI
            revision's document holds (:attr:`as_written`) — and ``True`` otherwise.
        """
        return self.reference.kind != KIND_REGISTRY and not self.as_written


# ===========================================================================
# Parsing
# ===========================================================================


def parse_schema_reference(raw: str) -> SchemaReference:
    """Parse a reference string into a :class:`SchemaReference`.

    Args:
        raw: The reference exactly as it appeared in the URL path.

    Returns:
        The parsed reference.

    Raises:
        SchemaReferenceError: ``400`` when the reference names an unknown kind or has the
            wrong number of segments for its kind.
    """
    segments = [segment for segment in (raw or "").strip("/").split("/") if segment]
    if not segments:
        raise SchemaReferenceError(_grammar_help("A schema reference is required."), status_code=400)

    kind = segments[0]
    rest = segments[1:]
    if kind not in SCHEMA_REFERENCE_KINDS:
        raise SchemaReferenceError(
            _grammar_help(f"Unknown schema reference kind {kind!r}."), status_code=400
        )

    if kind == KIND_REGISTRY:
        if len(rest) < 2:
            raise SchemaReferenceError(
                _grammar_help(
                    "A registry reference needs at least a namespace and a type name, "
                    "for example `registry/std/v0/primitives/email`."
                ),
                status_code=400,
            )
        return SchemaReference(kind=kind, raw=raw, registry_path="/".join(rest))

    if len(rest) not in (2, 3):
        raise SchemaReferenceError(
            _grammar_help(
                f"A {kind} reference needs an artifact and a version, and may name a type, "
                f"for example `{kind}/petstore/1.0.0/Pet`."
            ),
            status_code=400,
        )
    return SchemaReference(
        kind=kind,
        raw=raw,
        artifact=rest[0],
        version=rest[1],
        type_name=rest[2] if len(rest) == 3 else None,
    )


def _grammar_help(problem: str) -> str:
    """Append the reference grammar to a parse complaint, so the caller can self-correct."""
    return (
        f"{problem} Supported forms: `project/{{project_slug}}/{{version}}[/{{type}}]`, "
        "`catalog/{item}/{version}[/{type}]`, `registry/{namespace}/{name}`. "
        "`{version}` is a version label, a revision id, or `latest`."
    )


# ===========================================================================
# Resolution
# ===========================================================================


def resolve_schema_reference(
    reference: SchemaReference, *, tenant_id: str, pointer: Optional[str] = None
) -> ResolvedSchema:
    """Resolve a parsed reference to a validatable schema, scoped to one tenant.

    Args:
        reference: The parsed reference.
        tenant_id: The caller's authenticated tenant. Every lookup is scoped by it, so a
            reference can never reach another tenant's artifact or private registry type.
        pointer: An RFC 6901 pointer to a schema of the revision's OpenAPI document (SCT-9.3). It
            takes the place of the reference's type segment.

    Returns:
        The :class:`ResolvedSchema`.

    Raises:
        SchemaReferenceError: When the reference names nothing visible (``404``), or names a
            revision from which no schema can be derived (``422``). For ``pointer``: ``400`` when
            it is malformed or the reference does not name a whole version, ``404`` when the
            document holds nothing there, ``422`` when what it holds is not a schema or the
            revision has no OpenAPI document.
    """
    if pointer is not None:
        return _resolve_pointer(reference, pointer, tenant_id=tenant_id)
    if reference.kind == KIND_REGISTRY:
        return _resolve_registry(reference, tenant_id=tenant_id)
    return _resolve_artifact(reference, tenant_id=tenant_id)


def _resolve_registry(reference: SchemaReference, *, tenant_id: str) -> ResolvedSchema:
    """Resolve a ``registry/…`` reference to a type-registry primitive's stored schema."""
    schema_id = REGISTRY_BASE_URL + reference.registry_path
    row = db.get_primitive_by_schema_id(schema_id, tenant_id)
    if not row:
        raise SchemaReferenceError(
            f"No registry type is visible at {reference.registry_path!r} "
            f"(resolved to {schema_id!r}).",
            status_code=404,
        )

    document = row.get("schema")
    if not isinstance(document, dict):
        raise SchemaReferenceError(
            f"Registry type {reference.registry_path!r} has no stored JSON Schema document.",
            status_code=422,
        )

    base_uri = row.get("base_uri") or schema_id
    return ResolvedSchema(
        reference=reference,
        document=document,
        dialect=row.get("draft") or derive_draft(document),
        base_uri=str(base_uri),
        retrieve=_registry_retriever(tenant_id),
        source_format="registry",
        coordinates={
            "kind": KIND_REGISTRY,
            "primitive_id": str(row.get("id")),
            "name": row.get("name"),
            "namespace": row.get("namespace"),
            "schema_id": schema_id,
        },
    )


def _registry_retriever(tenant_id: str) -> SchemaRetriever:
    """Build the tenant-scoped resolver for registry ``$ref`` targets.

    Only URIs under :data:`app.schema_validation.REGISTRY_BASE_URL` are looked up, and the
    lookup itself (:meth:`app.database.Database.get_primitive_by_schema_id`) is scoped to
    system-core ∪ this tenant. A ``$ref`` at any other host resolves to ``None`` and is reported
    as unresolvable — this function is the *only* way a document enters the validator's
    reference registry, so there is no path by which validation performs a network fetch.
    """

    def retrieve(uri: str) -> Optional[Dict[str, Any]]:
        if not resolve_registry_uri(uri, None):
            return None
        row = db.get_primitive_by_schema_id(uri, tenant_id)
        if not row:
            return None
        document = row.get("schema")
        return document if isinstance(document, dict) else None

    return retrieve


@dataclass
class ResolvedRevisionModel:
    """A ``project/…`` or ``catalog/…`` reference resolved to its revision's canonical model.

    The revision-level counterpart of :class:`ResolvedSchema`: everything the reference
    denotes *before* a single type is projected out of it. Used by consumers that need to
    inspect the whole revision — the IXH-5.3 targets listing enumerates its types and
    operation bodies — while :func:`_resolve_artifact` builds on it to project one type.

    Attributes:
        reference: The parsed reference.
        api: The revision's rebuilt canonical model.
        coordinates: Resolved coordinates (artifact id/slug, revision id, version label,
            source format), the same bag :class:`ResolvedSchema` echoes back.
        source_format: The import-source format key the revision derives from.
        xml_schema_text: The XML-schema grammar backing the revision when its source format
            is one (``xsd`` …), else ``None``.
        source_text: The revision's captured source document, or ``None`` when it has none.
    """

    reference: SchemaReference
    api: CanonicalApi
    coordinates: Dict[str, Any]
    source_format: Optional[str]
    xml_schema_text: Optional[str]
    source_text: Optional[str] = None


def resolve_revision_model(
    reference: SchemaReference, *, tenant_id: str
) -> ResolvedRevisionModel:
    """Resolve a ``project/…`` or ``catalog/…`` reference to its revision's canonical model.

    Args:
        reference: The parsed reference. Its kind must be ``project`` or ``catalog``; a
            ``registry`` reference names a single stored schema, not a revision.
        tenant_id: The caller's authenticated tenant; every lookup is scoped by it.

    Returns:
        The :class:`ResolvedRevisionModel`.

    Raises:
        SchemaReferenceError: ``400`` for a ``registry`` reference, ``404`` when the artifact
            or version names nothing visible, ``422`` when no canonical model can be rebuilt.
    """
    if reference.kind == KIND_REGISTRY:
        raise SchemaReferenceError(
            "A registry reference names one stored schema, not a revision.", status_code=400
        )

    publishable = reference.kind == KIND_PROJECT
    artifact = _load_artifact(reference.artifact, tenant_id=tenant_id, publishable=publishable)
    artifact_id = str(artifact["id"])

    requested_version = (
        None if reference.version.strip().lower() == LATEST_VERSION_TOKEN else reference.version
    )
    try:
        revision_id = resolve_revision_id(tenant_id, artifact_id, requested_version)
    except ExportSourceError as exc:
        raise SchemaReferenceError(str(exc), status_code=exc.status_code) from exc

    projection = db.get_version_source_projection(revision_id, tenant_id)
    if projection is None or str(projection["id"]) != artifact_id:
        raise SchemaReferenceError(
            f"Version {reference.version!r} was not found for {reference.kind} "
            f"{reference.artifact!r}.",
            status_code=404,
        )

    item: Dict[str, Any] = {
        "id": artifact_id,
        "slug": projection.get("project_slug"),
        "source_format": projection.get("source_format"),
        "protocol": projection.get("protocol"),
        "format_metadata": projection.get("format_metadata"),
        "tool_versions": projection.get("tool_versions"),
        "metadata": projection.get("metadata"),
    }
    try:
        # The shared revision loader: a decomposed OpenAPI project (no captured source) has its
        # document rebuilt from the database, so the bench, validation, synthesis and suites see
        # its classes rather than a 422.
        source = build_revision_source(item, tenant_id=tenant_id, revision_id=revision_id)
    except ConversionError as exc:
        raise SchemaReferenceError(str(exc), status_code=exc.status_code) from exc

    source_format = source.source_format or projection.get("source_format")
    coordinates: Dict[str, Any] = {
        "kind": reference.kind,
        "artifact_id": artifact_id,
        "artifact_slug": projection.get("project_slug") or artifact.get("slug"),
        "revision_id": revision_id,
        "version_label": projection.get("version_label"),
        "source_format": source_format,
    }

    xml_schema_text = (
        source.source_text
        if (source_format or "").lower() in XML_SCHEMA_SOURCE_FORMATS
        else None
    )
    return ResolvedRevisionModel(
        reference=reference,
        api=source.api,
        coordinates=coordinates,
        source_format=source_format,
        xml_schema_text=xml_schema_text,
        source_text=source.source_text,
    )


def load_reference_artifact(reference: SchemaReference, *, tenant_id: str) -> Dict[str, Any]:
    """Load the project or catalog item a ``project/…`` / ``catalog/…`` reference names.

    The Projects / Catalog split is kept: a ``project/…`` reference never loads a catalog item.

    Args:
        reference: The parsed reference (``project`` or ``catalog`` kind).
        tenant_id: The caller's tenant.

    Returns:
        The artifact row (``id``, ``slug``, ``publishable``, …).

    Raises:
        SchemaReferenceError: ``400`` for a ``registry`` reference, ``404`` when nothing visible
            matches.
    """
    if reference.kind == KIND_REGISTRY:
        raise SchemaReferenceError(
            "A registry reference names one stored schema, not a revision.", status_code=400
        )
    return _load_artifact(
        reference.artifact, tenant_id=tenant_id, publishable=reference.kind == KIND_PROJECT
    )


def _resolve_artifact(reference: SchemaReference, *, tenant_id: str) -> ResolvedSchema:
    """Resolve a ``project/…`` or ``catalog/…`` reference through the revision's captured source."""
    revision = resolve_revision_model(reference, tenant_id=tenant_id)
    coordinates = revision.coordinates
    document, dialect, diagnostics = _project_document(
        revision.api,
        reference,
        coordinates,
        has_xml_grammar=revision.xml_schema_text is not None,
    )
    spec_document = revision_spec_document(revision, tenant_id=tenant_id) if document is not None else None
    spec_schema = _spec_schema(revision, spec_document) if spec_document is not None else None
    if spec_document is not None and spec_schema is not None:
        # The spec's own schema replaces the projection, and the projection's diagnostics with it.
        return _as_written(revision, spec_schema, spec_document)
    files = json_schema_files(revision) if document is not None else None
    file_schema = _file_schema(revision, files) if files is not None else None
    if files is not None and file_schema is not None:
        return _as_written(revision, file_schema, files.document, prefix=files.root)
    if document is not None and _written_as_json_schema(revision.source_format):
        diagnostics = [*diagnostics, _NOT_AS_WRITTEN]
    return ResolvedSchema(
        reference=reference,
        document=document,
        dialect=dialect,
        base_uri="",
        retrieve=None,
        xml_schema_text=revision.xml_schema_text,
        source_format=revision.source_format,
        coordinates=coordinates,
        diagnostics=diagnostics,
        model=revision.api,
        source_text=revision.source_text,
    )


def resolve_revision_type(revision: ResolvedRevisionModel, type_key: str) -> ResolvedSchema:
    """One type of a revision by its canonical projection — SCT-9.12 (#7487).

    For a revision whose schemas no document writes as JSON Schema; trying every type of a revision
    would otherwise load the revision once per type.

    Args:
        revision: The resolved revision. Its coordinates are copied, not changed.
        type_key: The type's stable key.

    Returns:
        The schema, as a reference to the type resolves.

    Raises:
        SchemaReferenceError: ``404`` when the revision has no such type.
    """
    reference = replace(revision.reference, type_name=type_key)
    coordinates = dict(revision.coordinates)
    document, dialect, diagnostics = _project_document(revision.api, reference, coordinates, has_xml_grammar=False)
    if _written_as_json_schema(revision.source_format):
        diagnostics = [*diagnostics, _NOT_AS_WRITTEN]
    return ResolvedSchema(
        reference=reference,
        document=document,
        dialect=dialect,
        source_format=revision.source_format,
        coordinates=coordinates,
        diagnostics=diagnostics,
        model=revision.api,
        source_text=revision.source_text,
    )


def _as_written(
    revision: ResolvedRevisionModel, schema: SpecSchema, spec_document: Mapping[str, Any], *, prefix: str = ""
) -> ResolvedSchema:
    """A schema of the revision's OpenAPI document as the resolved reference.

    Args:
        revision: The resolved revision. Its coordinates gain ``schema_pointer``.
        schema: The schema.
        spec_document: The document it is in.
        prefix: Where the revision's JSON Schema file starts in ``spec_document`` (SCT-9.10);
            ``schema_pointer`` is then told in that file.

    Returns:
        The :class:`ResolvedSchema`.
    """
    revision.coordinates["schema_pointer"] = schema.pointer[len(prefix) :]
    return ResolvedSchema(
        reference=revision.reference,
        document=schema.document,
        dialect=schema.dialect,
        base_uri="",
        retrieve=schema.retrieve,
        xml_schema_text=revision.xml_schema_text,
        source_format=revision.source_format,
        coordinates=revision.coordinates,
        as_written=True,
        spec_document=spec_document,
        pointer_prefix=prefix,
        model=revision.api,
        source_text=revision.source_text,
    )


#: Said when a type whose source writes JSON Schema is validated by the projection after all.
_NOT_AS_WRITTEN = ValidationDiagnostic(
    code="INPUT_SEMANTIC_INVALID",
    message=(
        "This type could not be read from the source as it is written, so it was validated against a "
        "projection that does not carry every keyword (`additionalProperties`, `allOf`, `pattern` and "
        "numeric bounds among them). Values those keywords would refuse are accepted."
    ),
)


def _written_as_json_schema(source_format: Optional[str]) -> bool:
    """Whether a revision's source writes its types as JSON Schema (OpenAPI, Swagger, JSON Schema)."""
    return is_decomposed_openapi(source_format) or (source_format or "").lower() in JSON_SCHEMA_SOURCE_FORMATS


def json_schema_files(revision: ResolvedRevisionModel) -> Optional[SchemaFiles]:
    """A revision's JSON Schema source as an OpenAPI document — SCT-9.10 (#7485).

    Args:
        revision: The resolved revision.

    Returns:
        The file as :func:`app.jsonschema_as_openapi.as_openapi` reads it, or ``None`` when the
        revision was not imported from a JSON Schema file, has no captured source, or the file
        cannot be read that way (the caller then keeps the projection).
    """
    if (revision.source_format or "").lower() not in JSON_SCHEMA_SOURCE_FORMATS or not revision.source_text:
        return None
    identity = revision.api.identity.name if revision.api.identity is not None else None
    title = identity if identity and identity != _UNTITLED_IDENTITY else _ROOT_SCHEMA_NAME
    try:
        return as_openapi(_SOURCE_PATH, {_SOURCE_PATH: revision.source_text}, title=title)
    except JsonSchemaError as exc:
        revision_id = revision.coordinates.get("revision_id")
        logger.warning("spec schema: JSON Schema source not readable revision_id=%s: %s", revision_id, exc)
        return None


def _file_schema(revision: ResolvedRevisionModel, files: SchemaFiles) -> Optional[SpecSchema]:
    """The selected type as the revision's JSON Schema file writes it.

    The importer names one type per entry of ``$defs`` / ``definitions``, and one more for the
    file's own schema.

    Args:
        revision: The resolved revision; its coordinates name the selected type.
        files: The file (:func:`json_schema_files`).

    Returns:
        The schema, or ``None`` when the file does not write the type under its name.
    """
    name = str(revision.coordinates.get("type_name") or "")
    root_name = pointer_name(files.root)
    pointer = files.definitions.get(name) or (files.root if name == root_name else None)
    return SpecSchemas(files.document).at(pointer) if pointer else None


def pointer_name(pointer: str) -> str:
    """The last token of a JSON Pointer, unescaped (``/components/schemas/a~1b`` → ``a/b``)."""
    return pointer.rsplit("/", 1)[-1].replace("~1", "/").replace("~0", "~")


def _resolve_pointer(reference: SchemaReference, pointer: str, *, tenant_id: str) -> ResolvedSchema:
    """Resolve a version reference and a pointer to the schema it names — SCT-9.3 (#7478).

    Args:
        reference: The parsed reference.
        pointer: An RFC 6901 pointer into the revision's OpenAPI document.
        tenant_id: The caller's tenant.

    Returns:
        The :class:`ResolvedSchema`, always ``as_written``.

    Raises:
        SchemaReferenceError: As :func:`resolve_schema_reference` says for ``pointer``.
    """
    if reference.kind == KIND_REGISTRY or reference.type_name is not None:
        raise SchemaReferenceError(
            "`pointer` goes with a whole version: `project/{project_slug}/{version}` or "
            "`catalog/{item}/{version}`, without a type segment.",
            status_code=400,
        )
    _require_pointer(pointer)
    revision = resolve_revision_model(reference, tenant_id=tenant_id)
    document = revision_spec_document(revision, tenant_id=tenant_id)
    if document is None:
        files = json_schema_files(revision)
        if files is not None:
            found = schema_at_pointer(SpecSchemas(files.document), pointer, prefix=files.root)
            return _as_written(revision, found, files.document, prefix=files.root)
        raise SchemaReferenceError(
            "`pointer` names a schema of an OpenAPI 3.x or Swagger 2.0 document or of a JSON Schema file, and this "
            "version has none.",
            status_code=422,
        )
    return _as_written(revision, schema_at_pointer(SpecSchemas(document), pointer), document)


def _require_pointer(pointer: str) -> None:
    """Refuse (400) a ``pointer`` that is not an RFC 6901 pointer to something inside a document."""
    if not _JSON_POINTER.fullmatch(pointer):
        raise SchemaReferenceError(
            f"`pointer` {pointer!r} is not an RFC 6901 JSON Pointer such as "
            "`/components/schemas/Order` (no leading `#`; write `/` inside a name as `~1`, `~` as `~0`).",
            status_code=400,
        )


def schema_at_pointer(schemas: SpecSchemas, pointer: str, *, prefix: str = "") -> SpecSchema:
    """The schema a ``pointer`` names in an OpenAPI document.

    Args:
        schemas: The document.
        pointer: The pointer as requested.
        prefix: The place in the document ``pointer`` starts from (SCT-9.4: the root of a JSON Schema
            file).

    Returns:
        The schema.

    Raises:
        SchemaReferenceError: ``400`` when ``pointer`` is malformed, ``404`` when the document holds
            nothing there, ``422`` when what it holds is not a schema.
    """
    _require_pointer(pointer)
    at = f"{prefix}{pointer}"
    kind = "JSON Schema file" if prefix else "OpenAPI document"
    examples = "a component schema, or the `schema` of a body"
    if prefix:
        examples = "a definition, or the schema of a property"
    if not schemas.is_schema(at):
        if schemas.schemas.node(at) is None:
            raise SchemaReferenceError(f"The {kind} holds nothing at {pointer!r}.", status_code=404)
        raise SchemaReferenceError(
            f"{pointer!r} is not a schema of the {kind}. Name a schema object: {examples}.",
            status_code=422,
        )
    found = schemas.at(at)
    if found is None:  # pragma: no cover - is_schema() answered for an object
        raise SchemaReferenceError(f"{pointer!r} is not a schema.", status_code=422)
    return found


def revision_spec_document(revision: ResolvedRevisionModel, *, tenant_id: str) -> Optional[Mapping[str, Any]]:
    """The OpenAPI document of a revision, as a workspace member reads it.

    Args:
        revision: The resolved revision.
        tenant_id: The caller's tenant, which must own the revision.

    Returns:
        The rendered document, or ``None`` when the revision is not OpenAPI 3.x / Swagger 2.0 or its
        document cannot be rendered.
    """
    if not is_decomposed_openapi(revision.source_format):
        return None
    revision_id = str(revision.coordinates.get("revision_id") or "")
    try:
        rendered = rendered_document(revision_id, KIND_OPENAPI_MEMBERS, tenant_id=tenant_id, database=db)
        document = rendered.json() if rendered is not None else None
    except Exception as exc:  # noqa: BLE001 - a document that cannot be rendered leaves the projection
        logger.warning("spec schema: no rendered document revision_id=%s: %s", revision_id, type(exc).__name__)
        return None
    return document if is_openapi_document(document) else None


def _spec_schema(revision: ResolvedRevisionModel, document: Mapping[str, Any]) -> Optional[SpecSchema]:
    """The selected type as the revision's rendered OpenAPI document writes it — SCT-9.1 (#7476).

    Args:
        revision: The resolved revision; its coordinates name the selected type (``type_name``,
            ``type_key``).
        document: The revision's document (:func:`revision_spec_document`).

    Returns:
        The schema, or ``None`` when the document names no such schema. The caller then keeps the
        projection.
    """
    schemas = SpecSchemas(document)
    for name in (revision.coordinates.get("type_name"), revision.coordinates.get("type_key")):
        found = schemas.named(str(name)) if name else None
        if found is not None:
            return found
    return None


def _load_artifact(
    identifier: str, *, tenant_id: str, publishable: bool
) -> Dict[str, Any]:
    """Load a project (``publishable``) or catalog item by slug or id, scoped to the tenant.

    Args:
        identifier: The artifact's slug or its UUID.
        tenant_id: The caller's tenant.
        publishable: ``True`` to accept only Projects, ``False`` to accept only Catalog items.
            The flag is checked rather than assumed, which is what keeps a ``project/…``
            reference from reaching a catalog row and vice versa.

    Returns:
        The artifact row.

    Raises:
        SchemaReferenceError: ``404`` when nothing visible matches.
    """
    kind = KIND_PROJECT if publishable else KIND_CATALOG
    row: Optional[Dict[str, Any]] = None
    # ``is_uuid_string`` first: the id lookups bind a ``uuid`` parameter, and handing them a
    # slug would raise a database error rather than simply missing.
    if is_uuid_string(identifier):
        row = (
            db.get_project_core(identifier, tenant_id)
            if publishable
            else db.get_catalog_item_by_id(identifier, tenant_id)
        )
    if row is None:
        row = db.get_project_by_slug(identifier, tenant_id)
    if row is None or bool(row.get("publishable")) is not publishable:
        raise SchemaReferenceError(
            f"No {kind} named {identifier!r} is visible in this tenant.", status_code=404
        )
    return row


def _project_document(
    api: CanonicalApi,
    reference: SchemaReference,
    coordinates: Dict[str, Any],
    *,
    has_xml_grammar: bool,
) -> Tuple[Optional[Dict[str, Any]], str, List[ValidationDiagnostic]]:
    """Project the revision's canonical model into the JSON Schema the reference denotes.

    Args:
        api: The rebuilt canonical model.
        reference: The parsed reference (its ``type_name`` selects the type).
        coordinates: Mutated in place with the resolved type key/name when one is selected.
        has_xml_grammar: Whether an XML grammar is also available. When it is, a
            whole-revision reference that cannot pick a single JSON root is *not* an error —
            the reference is still usable for XML instances.

    Returns:
        ``(document, dialect, diagnostics)``. ``document`` is ``None`` only when no JSON root
        could be chosen and an XML grammar covers the reference instead.

    Raises:
        SchemaReferenceError: ``404`` when a named type does not exist; ``422`` when a
            whole-revision reference is ambiguous and no XML grammar covers it.
    """
    type_name = reference.type_name
    if type_name is None:
        if len(api.types) == 1:
            type_name = api.types[0].key
        elif has_xml_grammar:
            # An XSD-backed reference validates whole documents; there is no JSON root to pick.
            return None, DRAFT_2020_12, []
        else:
            candidates = list_projectable_types(api)
            raise SchemaReferenceError(
                f"This revision defines {len(api.types)} types, so the reference must name "
                "one, for example "
                f"`{reference.kind}/{reference.artifact}/{reference.version}/"
                f"{candidates[0] if candidates else 'TypeName'}`.",
                status_code=422,
                candidates=candidates,
            )

    try:
        projection: CanonicalSchemaProjection = build_type_json_schema(api, type_name)
    except CanonicalTypeNotFoundError as exc:
        raise SchemaReferenceError(
            str(exc), status_code=404, candidates=exc.candidates
        ) from exc

    coordinates["type_key"] = projection.type_key
    coordinates["type_name"] = projection.type_name
    return projection.document, projection.dialect, _projection_diagnostics(projection)


def _projection_diagnostics(
    projection: CanonicalSchemaProjection,
) -> List[ValidationDiagnostic]:
    """Turn a projection's honesty metadata into diagnostics the API surfaces."""
    diagnostics: List[ValidationDiagnostic] = []
    if projection.unmapped_scalars:
        names = ", ".join(projection.unmapped_scalars)
        diagnostics.append(
            ValidationDiagnostic(
                code="INPUT_SEMANTIC_INVALID",
                message=(
                    "These source scalar types have no JSON Schema equivalent and therefore "
                    f"constrain nothing in this validation: {names}. Values at those positions "
                    "are accepted whatever they hold."
                ),
            )
        )
    if projection.truncated:
        diagnostics.append(
            ValidationDiagnostic(
                code="INPUT_EXPANSION_LIMIT",
                message=(
                    "This type reaches more referenced types than one validation document may "
                    "hold, so the deepest ones were left out and their references are reported "
                    "as unresolved rather than silently ignored."
                ),
            )
        )
    return diagnostics
