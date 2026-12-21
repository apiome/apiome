"""Compiled JSON Schema validators, one set per OpenAPI document (RMK-22, #7746).

Validating a value used to merge the whole OpenAPI document into the schema (``{**root, **schema}``),
normalise the merged copy, check it against the metaschema and build a new validator, on every
call: 3 ms per scalar parameter on a 1.5 MB spec. A :class:`SchemaValidators` instead normalises its
document once, registers it in one shared :class:`referencing.Registry`, and builds each schema's
validator once, on first use (or ahead of time, see :func:`precompile_operation_validators`), so a
validation call is a dictionary lookup plus the validation itself.

Validators are keyed by schema *identity*: a schema dict must not be mutated once validated (spec
documents are frozen after compilation). Each set keeps at most :data:`MAX_CACHED_VALIDATORS`
validators, least recently used first out, so the throw-away schemas synthesis builds cannot grow
it without limit.
"""

from __future__ import annotations

import threading
import weakref
from collections import OrderedDict
from typing import Any, Iterable

import jsonschema
from app.regex_safety import bounded_validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

#: Validators one :class:`SchemaValidators` keeps (least recently used evicted first).
MAX_CACHED_VALIDATORS = 4096

#: Documents validated without a :class:`SchemaValidators` anchored elsewhere (by a compiled spec)
#: whose sets are kept alive anyway, most recently used first, so repeated calls reuse them.
MAX_UNANCHORED_ROOTS = 8

#: The URI a document is registered under when it declares no ``$id``.
ROOT_URI = "urn:apiome:mock-spec"

#: The answer for a document or schema nested too deeply to normalise, check or validate.
_TOO_DEEP = "<root>: schema nesting is too deep to validate"

#: Bounded validator classes (``pattern`` / ``uniqueItems`` that cannot backtrack or go
#: quadratic), one per ``jsonschema`` dialect class, built on first use.
_BOUNDED_VALIDATORS: dict[type, Any] = {}

_LOCK = threading.Lock()

#: Live sets by ``id(root)``; an entry disappears with its set. The set holds its root, so the id
#: cannot be reused while the entry exists.
_BY_ROOT: weakref.WeakValueDictionary[int, SchemaValidators] = weakref.WeakValueDictionary()

#: Strong references to the most recently used unanchored sets (see :data:`MAX_UNANCHORED_ROOTS`).
_RECENT: OrderedDict[int, SchemaValidators] = OrderedDict()


def bounded_validator_class(schema: Any, default: Any = jsonschema.Draft202012Validator) -> Any:
    """Return the bounded validator class for ``schema``'s dialect.

    Args:
        schema: A JSON Schema (its ``$schema`` picks the dialect).
        default: The validator class used when ``schema`` names no dialect.

    Returns:
        A validator class whose ``pattern`` and ``uniqueItems`` cannot stall the caller.
    """
    base = jsonschema.validators.validator_for(schema, default=default)
    bounded = _BOUNDED_VALIDATORS.get(base)
    if bounded is None:
        bounded = _BOUNDED_VALIDATORS[base] = bounded_validator(base)
    return bounded


def normalize_openapi_schema(schema: Any) -> Any:
    """Rewrite OpenAPI 3.0 boolean ``exclusiveMinimum`` / ``exclusiveMaximum`` for ``jsonschema``.

    ``{"minimum": 1, "exclusiveMinimum": true}`` becomes ``{"exclusiveMinimum": 1}``. Nodes with
    nothing to rewrite are returned as they are (not copied), so normalising a document that has no
    boolean bounds costs one walk and no memory.

    Args:
        schema: A schema, a whole document, or any JSON value inside one.

    Returns:
        The normalised value; ``schema`` itself when nothing changed.
    """
    if isinstance(schema, list):
        items = [normalize_openapi_schema(item) for item in schema]
        return schema if all(new is old for new, old in zip(items, schema)) else items
    if not isinstance(schema, dict):
        return schema
    normalized: dict[str, Any] = {}
    changed = False
    for key, value in schema.items():
        if key == "exclusiveMinimum" and value is True:
            changed = True
            minimum = schema.get("minimum")
            if isinstance(minimum, (int, float)):
                normalized["exclusiveMinimum"] = minimum
            continue
        if key == "exclusiveMaximum" and value is True:
            changed = True
            maximum = schema.get("maximum")
            if isinstance(maximum, (int, float)):
                normalized["exclusiveMaximum"] = maximum
            continue
        if key == "minimum" and schema.get("exclusiveMinimum") is True:
            changed = True
            continue
        if key == "maximum" and schema.get("exclusiveMaximum") is True:
            changed = True
            continue
        new = normalize_openapi_schema(value)
        changed = changed or new is not value
        normalized[key] = new
    return normalized if changed else schema


class SchemaValidators:
    """The compiled validators for the schemas of one document.

    ``$ref`` pointers in every schema resolve against the document, which is normalised once and
    registered in one registry shared by all its validators. Safe to use from several threads.

    Attributes:
        root: The document (``None`` for standalone schemas whose ``$ref``s point into themselves).
    """

    def __init__(self, root: dict[str, Any] | None) -> None:
        """Normalise ``root`` and register it.

        Args:
            root: The document ``$ref`` pointers resolve against, or ``None``.
        """
        self.root = root
        self._lock = threading.Lock()
        self._cache: OrderedDict[int, tuple[Any, Any]] = OrderedDict()
        self._registry: Registry[Any] | None = None
        self._base_uri = ROOT_URI
        self._default_class: Any = jsonschema.Draft202012Validator
        self._root_error: str | None = None
        if root is not None:
            try:
                normalized = normalize_openapi_schema(root)
                self._default_class = jsonschema.validators.validator_for(
                    normalized, default=jsonschema.Draft202012Validator
                )
                resource = Resource.from_contents(normalized, default_specification=DRAFT202012)
                self._base_uri = resource.id() or ROOT_URI
                self._registry = Registry().with_resource(self._base_uri, resource)
                bounded_validator_class(normalized, self._default_class).check_schema(normalized)
            except jsonschema.SchemaError as exc:
                self._root_error = f"invalid schema: {exc.message}"
            except RecursionError:
                self._root_error = _TOO_DEEP
            except Exception as exc:  # a malformed published document must not fail compile_spec
                self._root_error = f"invalid schema: {exc}"

    def __len__(self) -> int:
        """How many validators are cached."""
        return len(self._cache)

    def validator_for(self, schema: dict[str, Any]) -> Any:
        """Return the validator for ``schema``, building and caching it on first use.

        Args:
            schema: A schema in (or ``$ref``-ing into) :attr:`root`; must not be mutated afterwards.

        Returns:
            A ``jsonschema`` validator, or the ``"invalid schema: ..."`` message when ``schema`` (or
            the document) fails its metaschema.
        """
        key = id(schema)
        with self._lock:
            entry = self._cache.get(key)
            if entry is not None and entry[0] is schema:
                self._cache.move_to_end(key)
                return entry[1]
        built = self._build(schema)
        with self._lock:
            self._cache[key] = (schema, built)
            self._cache.move_to_end(key)
            while len(self._cache) > MAX_CACHED_VALIDATORS:
                self._cache.popitem(last=False)
        return built

    def _build(self, schema: dict[str, Any]) -> Any:
        """Build one validator (see :meth:`validator_for`)."""
        if self._root_error is not None:
            return self._root_error
        try:
            normalized = normalize_openapi_schema(schema)
            validator_cls = bounded_validator_class(normalized, self._default_class)
            validator_cls.check_schema(normalized)
            if self._registry is None:
                return validator_cls(normalized)
            # The schema's keys over the document's top level (a shallow merge, not a copy of the
            # document), so ``#/components/...``, the schema's own ``#/$defs/...`` and a schema's
            # own ``$id`` all resolve as they did when the whole document was merged in.
            document = self._registry.contents(self._base_uri)
            merged = {**document, **normalized} if isinstance(document, dict) else normalized
            resource = Resource.from_contents(merged, default_specification=DRAFT202012)
            base_uri = resource.id() or ROOT_URI
            registry = self._registry.with_resource(base_uri, resource)
            return validator_cls(normalized, registry=registry, _resolver=registry.resolver(base_uri=base_uri))
        except jsonschema.SchemaError as exc:
            return f"invalid schema: {exc.message}"
        except RecursionError:
            return _TOO_DEEP
        except Exception as exc:  # a malformed published schema must not fail compile_spec
            return f"invalid schema: {exc}"

    def validate(self, value: Any, schema: dict[str, Any]) -> str | None:
        """Validate ``value`` against ``schema``; return an error message or ``None``.

        Args:
            value: The instance to check.
            schema: The schema (see :meth:`validator_for`).

        Returns:
            ``"<location>: <message>"`` for the best-matching error, ``"invalid schema: ..."``, or
            ``None`` when valid.
        """
        try:
            validator = self.validator_for(schema)
            if isinstance(validator, str):
                return validator
            error = jsonschema.exceptions.best_match(validator.iter_errors(value))
        except RecursionError:
            return _TOO_DEEP
        if error is None:
            return None
        location = "/".join(str(p) for p in error.absolute_path) or "<root>"
        return f"{location}: {error.message}"


def validators_for_root(root: dict[str, Any] | None) -> SchemaValidators:
    """Return the validator set for ``root``, creating it on first use.

    A set anchored by a compiled spec (:func:`precompile_operation_validators`) is found while that
    spec lives; any other set is kept among the :data:`MAX_UNANCHORED_ROOTS` most recently used.

    Args:
        root: The document, or ``None`` for standalone schemas.

    Returns:
        The set; the same object for the same ``root`` object while it is kept.
    """
    key = id(root)
    with _LOCK:
        found = _BY_ROOT.get(key)
        if found is not None and found.root is root:
            if key in _RECENT:
                _RECENT.move_to_end(key)
            return found
    created = SchemaValidators(root)
    with _LOCK:
        found = _BY_ROOT.get(key)
        if found is not None and found.root is root:
            return found
        _BY_ROOT[key] = created
        _RECENT[key] = created
        _RECENT.move_to_end(key)
        while len(_RECENT) > MAX_UNANCHORED_ROOTS:
            _RECENT.popitem(last=False)
    return created


def _resolve_ref(ref: str, root: dict[str, Any]) -> Any:
    """Follow a local ``#/...`` pointer; ``None`` when it does not resolve."""
    if not ref.startswith("#/"):
        return None
    node: Any = root
    for token in ref[2:].split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, dict) or token not in node:
            return None
        node = node[token]
    return node


def operation_request_schemas(operation: dict[str, Any], root: dict[str, Any]) -> list[dict[str, Any]]:
    """List the parameter and request-body schemas an operation's requests are validated against.

    Args:
        operation: The OpenAPI operation object.
        root: The document parameter ``$ref``s resolve against.

    Returns:
        Each non-empty schema object, in declaration order.
    """
    schemas: list[dict[str, Any]] = []
    params = operation.get("parameters")
    for param in params if isinstance(params, list) else []:
        if isinstance(param, dict) and isinstance(param.get("$ref"), str):
            param = _resolve_ref(param["$ref"], root)
        schema = param.get("schema") if isinstance(param, dict) else None
        if isinstance(schema, dict) and schema:
            schemas.append(schema)
    body = operation.get("requestBody")
    content = body.get("content") if isinstance(body, dict) else None
    for media in content.values() if isinstance(content, dict) else []:
        schema = media.get("schema") if isinstance(media, dict) else None
        if isinstance(schema, dict) and schema:
            schemas.append(schema)
    return schemas


def precompile_operation_validators(root: dict[str, Any], operations: Iterable[Any]) -> SchemaValidators:
    """Normalise ``root`` and build the validator of every parameter and request-body schema.

    Runs in :func:`apiome_mock.spec_loader.compile_spec`, in a worker thread, so requests find their
    validators ready. The caller keeps the returned set (on the compiled spec), which anchors it.

    Args:
        root: The OpenAPI document.
        operations: The routing table (``MockOperation`` objects with an ``operation`` dict).

    Returns:
        The document's validator set.
    """
    validators = validators_for_root(root)
    for operation in operations:
        op_obj = getattr(operation, "operation", None)
        if isinstance(op_obj, dict):
            for schema in operation_request_schemas(op_obj, root):
                validators.validator_for(schema)
    return validators
