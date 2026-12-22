"""Memo of verified, compiled bundles for the internal sandbox and preview hops (#7747, RMK-23).

apiome-rest relays every ``/v1/mock/{id}/…`` request and every preview to this service with the
whole portable bundle attached. Without a memo each request re-verified the bundle (canonicalise
and hash every part), recompiled it into a :class:`~apiome_mock.spec_loader.CompiledSpec`, and —
on the sandbox's ``/graphql`` route — rebuilt the GraphQL schema from up to 2 MB of SDL, all on the
event loop.

This module keeps the result of that work in two small LRUs:

* **Bundles**, keyed by ``(scope, manifestDigest)``. An entry is only ever written under the digest
  :func:`~apiome_mock.bundle.load_bundle_document` *recomputed* while verifying the bundle, so the
  key names exactly the verified content. A later request whose document publishes the same
  ``manifestDigest`` is served that verified content and skips verification. A document that
  publishes a digest it does not match can therefore never place anything in the cache; at worst
  it is answered with the genuine content that digest names. The scope (the sandbox id, or the
  preview namespace) keeps one caller's entries apart from another's.
* **GraphQL schemas**, keyed by ``(scope, manifestDigest, sha256(sdl))``. Only schemas that build
  are kept; an SDL that fails to build is rebuilt on each request (#7763 covers that path).

Both caches are bounded and process-local, so the worst case is a re-verification, never a stale
answer: a changed bundle has a different digest and therefore a different key.
"""

from __future__ import annotations

import hashlib
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Generic, Hashable, Mapping, TypeVar

from graphql import GraphQLSchema, build_schema

from apiome_mock.bundle import LoadedBundle, load_bundle_document
from apiome_mock.spec_loader import CompiledSpec

__all__ = [
    "DEFAULT_MAX_BUNDLES",
    "DEFAULT_MAX_SCHEMAS",
    "PREVIEW_SCOPE",
    "VerifiedBundle",
    "VerifiedBundleCache",
]

#: How many verified bundles one process keeps. Each holds a compiled spec, so the bound is small.
DEFAULT_MAX_BUNDLES = 64

#: How many built GraphQL schemas one process keeps.
DEFAULT_MAX_SCHEMAS = 16

#: Scope used by the preview endpoint, which has no sandbox id. The double underscores keep it
#: apart from any sandbox id apiome-rest issues.
PREVIEW_SCOPE = "__preview__"

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")


class _Lru(Generic[K, V]):
    """A minimal bounded least-recently-used map.

    Args:
        max_entries: Largest number of entries kept; at least one.
    """

    def __init__(self, max_entries: int) -> None:
        self._max_entries = max(1, max_entries)
        self._entries: OrderedDict[K, V] = OrderedDict()

    def get(self, key: K) -> V | None:
        """Return the value for ``key`` and mark it most recently used, or ``None`` on a miss."""
        value = self._entries.get(key)
        if value is not None:
            self._entries.move_to_end(key)
        return value

    def put(self, key: K, value: V) -> None:
        """Store ``value`` under ``key``, evicting the least recently used entries over the bound."""
        self._entries[key] = value
        self._entries.move_to_end(key)
        while len(self._entries) > self._max_entries:
            self._entries.popitem(last=False)

    def __len__(self) -> int:
        return len(self._entries)


@dataclass(frozen=True)
class VerifiedBundle:
    """A bundle that passed verification, with its compiled serving unit.

    Attributes:
        bundle: The verified :class:`~apiome_mock.bundle.LoadedBundle`.
        compiled: ``bundle.to_compiled_spec()``, built once.
    """

    bundle: LoadedBundle
    compiled: CompiledSpec


def _published_digest(document: Any) -> str | None:
    """Return the ``manifestDigest`` a bundle document publishes, or ``None`` when it has none."""
    if not isinstance(document, Mapping):
        return None
    digest = document.get("manifestDigest")
    return digest if isinstance(digest, str) and digest else None


def _sdl_digest(sdl: str) -> str:
    """Return a SHA-256 hex digest of a GraphQL SDL string."""
    return hashlib.sha256(sdl.encode("utf-8")).hexdigest()


class VerifiedBundleCache:
    """Process-local LRUs of verified bundles and built GraphQL schemas.

    Not thread-safe: it is used from the event loop only, and nothing in it awaits.

    Args:
        max_bundles: How many verified bundles to keep.
        max_schemas: How many built GraphQL schemas to keep.
    """

    def __init__(self, *, max_bundles: int = DEFAULT_MAX_BUNDLES, max_schemas: int = DEFAULT_MAX_SCHEMAS) -> None:
        self._bundles: _Lru[tuple[str, str], VerifiedBundle] = _Lru(max_bundles)
        self._schemas: _Lru[tuple[str, str, str], GraphQLSchema] = _Lru(max_schemas)

    def load(self, scope: str, document: Any) -> VerifiedBundle:
        """Return the verified, compiled form of a bundle document, verifying it only on a miss.

        Args:
            scope: Who the bundle is served for: a sandbox id, or :data:`PREVIEW_SCOPE`.
            document: The bundle document as received.

        Returns:
            The verified bundle and its compiled spec.

        Raises:
            MockBundleIncompatibleError: On a miss, when the bundle targets another runtime.
            MockBundleError: On a miss, when the bundle fails verification. Failures are never cached.
        """
        published = _published_digest(document)
        if published is not None:
            cached = self._bundles.get((scope, published))
            if cached is not None:
                return cached
        bundle = load_bundle_document(document)
        verified = VerifiedBundle(bundle=bundle, compiled=bundle.to_compiled_spec())
        # Keyed by the digest verification recomputed, never by what the document claimed.
        self._bundles.put((scope, bundle.digest), verified)
        return verified

    def graphql_schema(self, scope: str, bundle: LoadedBundle, sdl: str) -> GraphQLSchema:
        """Return the GraphQL schema built from ``sdl``, building it only on a miss.

        Args:
            scope: Who the schema is served for: a sandbox id.
            bundle: The verified bundle the schema is served beside.
            sdl: The GraphQL SDL to build.

        Returns:
            The built schema.

        Raises:
            GraphQLError: The SDL does not describe a valid schema. Failures are never cached.
            TypeError: ``build_schema`` rejected the SDL's shape. Failures are never cached.
        """
        key = (scope, bundle.digest, _sdl_digest(sdl))
        schema = self._schemas.get(key)
        if schema is None:
            schema = build_schema(sdl)
            self._schemas.put(key, schema)
        return schema

    @property
    def bundle_count(self) -> int:
        """How many verified bundles are cached."""
        return len(self._bundles)

    @property
    def schema_count(self) -> int:
        """How many built GraphQL schemas are cached."""
        return len(self._schemas)
