"""Swagger 2.0 support for contract checks — SCT-2.2 (#7379). Pure.

The check engine reads OpenAPI 3.x. A Swagger 2.0 spec is first rewritten to OpenAPI 3.0 with
the upgrade assistant's hop (:func:`app.openapi_upgrade_swagger2.upgrade_swagger2_to_30`), which
already turns ``in: body`` and ``in: formData`` parameters into a ``requestBody``, inline
parameter types into a ``schema``, ``collectionFormat`` into ``style`` / ``explode`` and
``x-nullable`` into ``nullable``.

A finding must point into the spec the user wrote, not into the rewrite, so
:class:`SwaggerPointers` maps each pointer of the rewrite back to the Swagger document:

==============================================  ============================================
Pointer in the rewrite                          Pointer in the Swagger document
==============================================  ============================================
``/components/schemas/X…``                      ``/definitions/X…``
``/components/securitySchemes/X…``              ``/securityDefinitions/X…``
``/components/parameters/X/schema…``            ``/parameters/X…`` (types are inline)
``…/parameters/{i}/schema…``                    ``…/parameters/{j}…`` (``j`` = original index)
``…/requestBody/content/{type}/schema…``        the ``in: body`` parameter's ``/schema…``
``…/requestBody/content/{type}/schema/``        the ``in: formData`` parameter named ``n``
``properties/{n}…``
``…/requestBody/content``                       the operation's ``/consumes``
``…/requestBody/required``                      the ``in: body`` parameter's ``/required``
``…/responses/{code}/content/{type}/schema…``   ``…/responses/{code}/schema…``
``…/responses/{code}/content``                  the operation's ``/produces`` (SCT-2.3)
``…/responses/{code}/headers/{n}/schema…``      ``…/responses/{code}/headers/{n}…``
``/components/responses/X…``                    ``/responses/X…`` (mapped as above)
==============================================  ============================================

Anything else maps to itself (paths, methods and status codes keep their pointers). A rewritten
response pointer that names nothing in the Swagger document falls back to its nearest ancestor
that does.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Tuple

from .change_taxonomy_enum import json_pointer_escape
from .openapi_upgrade_rules import ChangeLog
from .openapi_upgrade_swagger2 import upgrade_swagger2_to_30
from .pact_oas_schema import pointer_tokens

__all__ = ["SwaggerPointers", "is_swagger2", "upgrade_for_check"]

_BODY_LOCATIONS = ("body", "formData")


def is_swagger2(document: Mapping[str, Any]) -> bool:
    """Whether a document is Swagger 2.0.

    Args:
        document: A parsed spec.

    Returns:
        True when it has a ``swagger`` key and no ``openapi`` key.
    """
    return "swagger" in document and "openapi" not in document


def upgrade_for_check(document: Mapping[str, Any]) -> Dict[str, Any]:
    """The OpenAPI 3.0 rewrite of a Swagger 2.0 document (the input is never mutated).

    Args:
        document: A Swagger 2.0 document.

    Returns:
        The rewrite.
    """
    return upgrade_swagger2_to_30(dict(document), ChangeLog("2.0-3.0"))


def _join(*tokens: Any) -> str:
    """Build a JSON Pointer from unescaped tokens.

    Args:
        tokens: The tokens.

    Returns:
        The pointer.
    """
    return "".join(f"/{json_pointer_escape(str(token))}" for token in tokens)


class SwaggerPointers:
    """Maps pointers of the OpenAPI 3.0 rewrite back into the Swagger 2.0 document."""

    def __init__(self, swagger: Mapping[str, Any]) -> None:
        """Index the Swagger document's parameters.

        Args:
            swagger: The Swagger 2.0 document the rewrite was made from.
        """
        self._doc = swagger
        shared = swagger.get("parameters")
        self._shared: Mapping[str, Any] = shared if isinstance(shared, Mapping) else {}

    def _exists(self, pointer: str) -> bool:
        """Whether a pointer names a node of the Swagger document.

        Args:
            pointer: A JSON Pointer.

        Returns:
            True when every token leads somewhere.
        """
        node: Any = self._doc
        for token in pointer_tokens(pointer):
            if isinstance(node, Mapping) and token in node:
                node = node[token]
            elif isinstance(node, list) and token.isdigit() and int(token) < len(node):
                node = node[int(token)]
            else:
                return False
        return True

    def _resolve(self, param: Any, at: str) -> Tuple[Mapping[str, Any], str]:
        """Follow a ``#/parameters/X`` reference.

        Args:
            param: A parameter or a reference to one.
            at: Where ``param`` itself sits.

        Returns:
            ``(parameter, pointer of the parameter)``.
        """
        if isinstance(param, Mapping) and isinstance(param.get("$ref"), str):
            ref = str(param["$ref"])
            if ref.startswith("#/parameters/"):
                name = ref[len("#/parameters/") :]
                target = self._shared.get(name)
                if isinstance(target, Mapping):
                    return target, _join("parameters", name)
        return (param if isinstance(param, Mapping) else {}), at

    def _parameter_list(self, path: str, method: Optional[str]) -> List[Tuple[Mapping[str, Any], str]]:
        """The parameters declared on a path item or an operation, each with its pointer.

        Args:
            path: The path template.
            method: The method, or ``None`` for the path item's own list.

        Returns:
            ``(resolved parameter, pointer)`` pairs in declared order.
        """
        paths = self._doc.get("paths")
        item = paths.get(path) if isinstance(paths, Mapping) else None
        owner = item.get(method) if isinstance(item, Mapping) and method else item
        declared = owner.get("parameters") if isinstance(owner, Mapping) else None
        base = _join("paths", path, *([method] if method else []), "parameters")
        return [
            self._resolve(param, f"{base}/{position}")
            for position, param in enumerate(declared if isinstance(declared, list) else [])
        ]

    def translate(self, pointer: str) -> str:
        """Map a pointer of the rewrite into the Swagger document.

        Args:
            pointer: A JSON Pointer into the OpenAPI 3.0 rewrite.

        Returns:
            The pointer of the same rule in the Swagger document.
        """
        tokens = pointer_tokens(pointer)
        if len(tokens) >= 3 and tokens[0] == "components":
            home = {"schemas": "definitions", "securitySchemes": "securityDefinitions", "parameters": "parameters"}
            if tokens[1] == "responses":
                return self._response(["responses", tokens[2]], tokens[3:], None)
            if tokens[1] in home:
                rest = tokens[3:]
                if tokens[1] == "parameters" and rest[:1] == ["schema"]:
                    rest = rest[1:]
                return _join(home[tokens[1]], tokens[2], *rest)
            return pointer
        if len(tokens) < 3 or tokens[0] != "paths":
            return pointer
        path = tokens[1]
        if tokens[2] == "parameters":
            return self._parameter(path, None, tokens[3:]) or pointer
        method = tokens[2]
        if len(tokens) >= 4 and tokens[3] == "parameters":
            return self._parameter(path, method, tokens[4:]) or pointer
        if len(tokens) >= 4 and tokens[3] == "requestBody":
            return self._request_body(path, method, tokens[4:])
        if len(tokens) >= 5 and tokens[3] == "responses":
            return self._response(tokens[:5], tokens[5:], _join("paths", path, method))
        return pointer

    def _response(self, base: List[str], rest: List[str], operation: Optional[str]) -> str:
        """Map a pointer inside a response object of the rewrite — SCT-2.3 (#7380).

        Args:
            base: The tokens naming the response (``paths, {path}, {method}, responses, {code}``
                or ``responses, {name}``).
            rest: The tokens after it.
            operation: The operation's pointer, or ``None`` for a shared response.

        Returns:
            The pointer in the Swagger document: the response's ``schema`` for its content
            schema, the header itself for a header's schema, ``produces`` for the content map —
            or the nearest ancestor that exists.
        """
        tokens = list(base)
        if rest[:1] == ["content"]:
            if len(rest) == 1:
                if operation and self._exists(f"{operation}/produces"):
                    return f"{operation}/produces"
                if "produces" in self._doc:
                    return "/produces"
            elif len(rest) >= 3 and rest[2] == "schema":
                tokens += ["schema", *rest[3:]]
        elif rest[:1] == ["headers"] and len(rest) >= 3 and rest[2] == "schema":
            tokens += ["headers", rest[1], *rest[3:]]
        else:
            return _join(*base, *rest)  # Status codes and headers keep their pointers.
        while tokens and not self._exists(_join(*tokens)):
            tokens.pop()
        return _join(*tokens)

    def _parameter(self, path: str, method: Optional[str], rest: List[str]) -> Optional[str]:
        """Map ``…/parameters/{i}…`` of the rewrite.

        Args:
            path: The path template.
            method: The method, or ``None`` for path-level parameters.
            rest: The tokens after ``parameters``.

        Returns:
            The pointer, or ``None`` when the index does not map.
        """
        if not rest or not rest[0].isdigit():
            return None
        kept = [
            (param, at) for param, at in self._parameter_list(path, method) if param.get("in") not in _BODY_LOCATIONS
        ]
        position = int(rest[0])
        if position >= len(kept):
            return None
        tail = rest[1:]
        if tail[:1] == ["schema"]:
            tail = tail[1:]
        return kept[position][1] + _join(*tail)

    def _request_body(self, path: str, method: str, rest: List[str]) -> str:
        """Map ``…/requestBody…`` of the rewrite.

        Args:
            path: The path template.
            method: The method.
            rest: The tokens after ``requestBody``.

        Returns:
            The pointer in the Swagger document.
        """
        operation = _join("paths", path, method)
        body: Optional[str] = None
        form: Dict[str, str] = {}
        for param, at in self._parameter_list(path, None) + self._parameter_list(path, method):
            if param.get("in") == "body":
                body = at
            elif param.get("in") == "formData":
                form[str(param.get("name"))] = at
        if rest[:1] == ["required"] and body:
            return f"{body}/required"
        if rest[:1] != ["content"]:
            return body or operation
        if len(rest) == 1:
            if self._exists(f"{operation}/consumes"):
                return f"{operation}/consumes"
            return "/consumes" if "consumes" in self._doc else operation
        schema_tail = rest[3:] if len(rest) >= 3 and rest[2] == "schema" else None
        if schema_tail is None:
            return body or operation
        if body:
            return f"{body}/schema" + _join(*schema_tail)
        if len(schema_tail) >= 2 and schema_tail[0] == "properties" and schema_tail[1] in form:
            return form[schema_tail[1]] + _join(*schema_tail[2:])
        return operation
