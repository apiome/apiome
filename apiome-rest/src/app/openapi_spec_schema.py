"""A schema of an OpenAPI document, as the spec writes it — SCT-9.1 (#7476). Pure.

The single-schema validator (IXH-5.1) used to check an OpenAPI type against a JSON Schema
projected from the canonical model, which keeps no ``additionalProperties``, no ``nullable`` and
no ``allOf``. This module gives it the schema the document holds instead, read the way a contract
check reads a request body (:class:`app.pact_oas_schema.ProviderSchemas`, request view):

* JSON Schema 2020-12, with OpenAPI 3.0's ``nullable`` and boolean ``exclusiveMinimum`` /
  ``exclusiveMaximum`` lifted;
* a Swagger 2.0 document read as its OpenAPI 3.0 rewrite
  (:func:`app.contract_check_swagger.upgrade_for_check`), so ``#/definitions/X`` is
  ``#/components/schemas/X``;
* every ``$ref`` resolved inside the document — nothing is ever fetched.

A schema is addressed by its component name (:meth:`SpecSchemas.named`) or by a JSON Pointer
(:meth:`SpecSchemas.at`). What comes back is a small ``{"$ref": …}`` schema and the resolver that
serves the document, ready for :func:`app.schema_instance_validation.validate_json_instance` and
:func:`app.schema_instance_synthesis.synthesize_instances`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional

from .change_taxonomy_enum import json_pointer_escape
from .contract_check_swagger import is_swagger2, upgrade_for_check
from .openapi_document_walk import walk_document
from .pact_oas_schema import REQUEST, ProviderSchemas
from .schema_instance_validation import SchemaRetriever
from .schema_validation import DRAFT_2020_12

__all__ = ["COMPONENT_SCHEMAS_POINTER", "SpecSchema", "SpecSchemas", "is_openapi_document"]

#: Where an OpenAPI 3.x document (and the rewrite of a Swagger 2.0 one) keeps its named schemas.
COMPONENT_SCHEMAS_POINTER = "/components/schemas"


def is_openapi_document(document: Any) -> bool:
    """Whether a parsed document is OpenAPI 3.x or Swagger 2.0.

    Args:
        document: Anything; only a mapping can be a document.

    Returns:
        True for a mapping with an ``openapi`` version starting ``3.``, or a ``swagger`` key and
        no ``openapi`` key.
    """
    if not isinstance(document, Mapping):
        return False
    if is_swagger2(document):
        return True
    return str(document.get("openapi", "")).strip().startswith("3.")


@dataclass(frozen=True)
class SpecSchema:
    """One schema of an OpenAPI document, ready to validate against or to generate from.

    Attributes:
        name: Its component name, or ``None`` when it was addressed by pointer.
        pointer: JSON Pointer of the schema in the document as it is read (for a Swagger 2.0
            document, in its OpenAPI 3.0 rewrite).
        document: The schema to hand a validator: a ``$ref`` to ``pointer``.
        dialect: The JSON Schema dialect ``document`` is read under (always 2020-12).
        retrieve: The resolver ``document`` needs; it serves the OpenAPI document and nothing else.
    """

    name: Optional[str]
    pointer: str
    document: Dict[str, Any]
    dialect: str
    retrieve: SchemaRetriever


class SpecSchemas:
    """The schemas of one OpenAPI 3.x or Swagger 2.0 document."""

    def __init__(self, document: Mapping[str, Any]) -> None:
        """Read a document.

        Args:
            document: An OpenAPI 3.x or Swagger 2.0 document (see :func:`is_openapi_document`).
                It is not mutated.
        """
        self.swagger = is_swagger2(document)
        self.document: Dict[str, Any] = upgrade_for_check(document) if self.swagger else dict(document)
        self.schemas = ProviderSchemas(self.document)

    def names(self) -> List[str]:
        """The component schema names the document defines.

        Returns:
            The names, sorted.
        """
        named = self.schemas.node(COMPONENT_SCHEMAS_POINTER)
        return sorted(str(name) for name in named) if isinstance(named, Mapping) else []

    def named(self, name: str) -> Optional[SpecSchema]:
        """The component schema with a name.

        Args:
            name: The name under ``components.schemas`` (``definitions`` in Swagger 2.0).

        Returns:
            The schema, or ``None`` when the document defines no schema of that name.
        """
        found = self.at(f"{COMPONENT_SCHEMAS_POINTER}/{json_pointer_escape(name)}")
        if found is None:
            return None
        return SpecSchema(
            name=name, pointer=found.pointer, document=found.document, dialect=found.dialect, retrieve=found.retrieve
        )

    def is_schema(self, pointer: str) -> bool:
        """Whether a JSON Pointer names a schema — not just an object — of the document (SCT-9.3).

        Args:
            pointer: RFC 6901 pointer into the document as it is read.

        Returns:
            True for a Schema Object anywhere the OpenAPI grammar puts one (a component, a body, a
            parameter, a property, a branch). False for any other object, for example data under
            ``example`` or an extension, and for a boolean schema, which describes nothing.
        """
        return any(node.kind == "schema" and node.pointer == pointer for node in walk_document(self.document))

    def at(self, pointer: str) -> Optional[SpecSchema]:
        """The schema at a JSON Pointer of the document.

        Args:
            pointer: RFC 6901 pointer into the document as it is read (the OpenAPI 3.0 rewrite
                of a Swagger 2.0 document).

        Returns:
            The schema, or ``None`` when the pointer names nothing that can be a schema (a
            mapping, or a boolean schema).
        """
        node = self.schemas.node(pointer)
        if not isinstance(node, (Mapping, bool)):
            return None
        return SpecSchema(
            name=None,
            pointer=pointer,
            document=self.schemas.reference(REQUEST, pointer),
            dialect=DRAFT_2020_12,
            retrieve=self.schemas.retriever(REQUEST),
        )
