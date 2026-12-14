"""Stable-format round-trip gate — FMT-1 (#8017).

A format is **stable** only when CI proves its round trip over its import corpus: every valid
corpus example is imported, exported back to the same format, imported again, and the two imports
are compared. This module is that proof, and the gate that keeps the label honest:

* :data:`STABLE_ROUNDTRIP_TARGETS` lists every stable format and the emit target its round trip
  writes through. **Promoting a format to stable means adding it here.** A stable adapter missing
  from the map — or a map entry whose adapter is not stable — fails
  :func:`test_stable_adapters_and_roundtrip_tests_agree`, so the label and the test cannot drift.
* :func:`test_stable_format_roundtrips` runs one case per corpus entry through
  :func:`app.roundtrip_matrix.run_roundtrip` — the same import → emit → re-import →
  :func:`~app.import_source.canonical_diff` → fidelity-reconcile contract the IXH-1.7 round-trip
  matrix uses. A cell passes when every difference between the two imports is one the fidelity
  engine predicted, and nothing it promised to keep was lost.
* :data:`KNOWN_ROUNDTRIP_GAPS` records the corpus entries that do not yet round-trip. Each is a
  **strict** xfail: fixing the emitter or the adapter turns the case into an unexpected pass and
  fails the suite until the entry is removed, so the map can only shrink.
  :func:`test_every_stable_format_has_a_passing_entry` stops a format from being waived wholesale.

Cases whose import or export toolchain (``buf``, ``asyncapi-parser``) is missing in this runtime are
skipped locally. Under CI (``CI`` set, as GitHub Actions does) they **fail** instead: the nightly
job installs both, so a missing tool there is a broken install, and skipping would leave the gate
green with no coverage.
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Dict, List, Tuple

import pytest
from corpus_adapter_support import (
    KNOWN_DETECTION_BUGS,
    KNOWN_IMPORT_BUGS,
    adapter_for,
    detection_input_for,
    missing_tools,
    parse_native,
    valid_entries,
)
from corpus_loader import CorpusEntry

from app.canonical_model import CanonicalApi
from app.emitter import EmitterTarget, describe_emit_targets, load_builtin_emitters
from app.format_matrix import INTERNAL_FORMAT_KEYS, is_shipped_import_source
from app.format_maturity import FormatMaturity
from app.import_source import describe_import_sources, resolve_import_source_key
from app.roundtrip_matrix import MatrixCellStatus, run_roundtrip

#: Every stable format: import-source registry key → the emit-target key its round trip writes
#: through (the same format, so the export is re-imported by the same adapter). Promoting a format
#: to stable means adding it here *and* declaring ``maturity = FormatMaturity.STABLE`` on its
#: adapter; demoting it means the reverse. The two must agree or the gate below fails.
STABLE_ROUNDTRIP_TARGETS: Dict[str, str] = {
    "arazzo": "arazzo",
    "asyncapi": "asyncapi",
    "avro": "avro",
    "graphql": "graphql",
    "grpc": "protobuf",
    "json-schema": "json-schema",
    "openapi": "openapi",
    "postman": "postman",
}

#: Corpus entries of a stable format that do not round-trip yet: path → what goes wrong. Strict
#: xfail — a fixed entry fails the suite until it is removed from this map, so it only shrinks.
#: Recorded from the first run of this gate (2026-12-14); each reason names the observed
#: difference between the first and the second import.
KNOWN_ROUNDTRIP_GAPS: Dict[str, str] = {
    # --- OpenAPI ---------------------------------------------------------------------------------
    "openapi/30-openapi-3.0-petstore.yaml": "Root metadata changes on re-import (changed root).",
    "openapi/32-openapi-3.2.0-minimal.yaml": "Root metadata changes on re-import (changed root).",
    "openapi/38-terraform-crud-conventions.yaml": (
        "Root metadata changes on re-import (changed root)."
    ),
    # --- AsyncAPI --------------------------------------------------------------------------------
    "asyncapi/04-iot-telemetry-stress-2.6.yaml": (
        "The exported document fails the AsyncAPI parser on re-import (a schema item without "
        "`type`)."
    ),
    # --- GraphQL ---------------------------------------------------------------------------------
    "graphql/13-federation-set/products.graphql": (
        "Federated subgraph operations and the Query service change on re-import."
    ),
    # --- Protocol Buffers (editions) -------------------------------------------------------------
    "protobuf-editions/01-minimal-edition-2023.proto": (
        "Fidelity over-claims a message as kept intact (editions features)."
    ),
    "protobuf-editions/02-typical-orders-edition-2023.proto": (
        "An enum changes on re-import; fidelity over-claims messages (editions features)."
    ),
    "protobuf-editions/03-imports-set/orders.proto": (
        "Fidelity over-claims imported messages as kept intact (editions features)."
    ),
    "protobuf-editions/04-stress-feature-overrides.proto": (
        "Enums with feature overrides change on re-import (editions features)."
    ),
    "protobuf-editions/05-real-world-telemetry-edition-2023.proto": (
        "An enum changes on re-import; fidelity over-claims messages (editions features)."
    ),
    "protobuf-editions/06-typical-edition-2024.proto": (
        "Fidelity over-claims messages as kept intact (edition 2024)."
    ),
    "protobuf-editions/07-composition-nested-and-extended.proto": (
        "A nested enum changes on re-import; fidelity over-claims messages (editions features)."
    ),
    # --- JSON Schema -----------------------------------------------------------------------------
    "json-schema/03-multiple-defs.json": "Re-import adds a type named after the document title.",
    "json-schema/07-anyof-flexible.json": "An `anyOf` type changes on re-import.",
    "json-schema/10-comprehensive-ecommerce.json": (
        "Re-import adds a type named after the document title."
    ),
    # --- Avro ------------------------------------------------------------------------------------
    "avro/01-user-record.avsc": "Root metadata changes on re-import (changed root).",
    "avro/02-order-record.avsc": "Root metadata changes on re-import (changed root).",
    "avro/04-shared-types.avsc": "Root changes and a synthesized map type is dropped.",
    "avro/05-stress-mixed-types.avsc": "The exported schema is not detected as Avro on re-import.",
    "avro/06-stripe-charge-shape.avsc": "Root changes; an enum and a map type are dropped.",
    "avro-idl/01-minimal-record.avdl": "Root metadata changes on re-import (changed root).",
    "avro-idl/02-typical-orders-protocol.avdl": (
        "The protocol (service) and an enum are dropped: the `.avsc` export carries no protocol."
    ),
    "avro-idl/03-composition-named-type-reuse.avdl": (
        "Export fails: a synthesized map schema references a named type it does not define."
    ),
    "avro-idl/04-stress-grammar-corners.avdl": (
        "The protocol (service) and enums are dropped: the `.avsc` export carries no protocol."
    ),
    "avro-idl/05-real-world-payments-protocol.avdl": (
        "The protocol (service) and enums are dropped: the `.avsc` export carries no protocol."
    ),
    "avro-idl/06-imports-set/main.avdl": (
        "The protocol (service) is dropped: the `.avsc` export carries no protocol."
    ),
    # --- Postman ---------------------------------------------------------------------------------
    "postman-v2/04-stress-auth-bodies-and-scripts.json": (
        "A request with auth, bodies and scripts changes on re-import."
    ),
}


def _stable_adapter_keys() -> List[str]:
    """Every shipped import adapter that declares ``maturity = FormatMaturity.STABLE``.

    Returns:
        The registry keys, sorted.
    """
    return sorted(
        descriptor.key
        for descriptor in describe_import_sources()
        if descriptor.maturity is FormatMaturity.STABLE
        and descriptor.key not in INTERNAL_FORMAT_KEYS
        and is_shipped_import_source(descriptor.key)
    )


def _entries_for(adapter_key: str) -> List[CorpusEntry]:
    """The valid corpus entries owned by ``adapter_key``, minus known corpus-harness bugs.

    Args:
        adapter_key: An import-source registry key.

    Returns:
        The entries, sorted by path.
    """
    return sorted(
        (
            entry
            for entry in valid_entries()
            if entry.adapter_key is not None
            and resolve_import_source_key(entry.adapter_key) == adapter_key
            and entry.path not in KNOWN_DETECTION_BUGS
            and entry.path not in KNOWN_IMPORT_BUGS
        ),
        key=lambda entry: entry.path,
    )


def _cases() -> List[object]:
    """One pytest case per (stable format, corpus entry), with known gaps as strict xfails."""
    cases: List[object] = []
    for adapter_key in sorted(STABLE_ROUNDTRIP_TARGETS):
        for entry in _entries_for(adapter_key):
            marks = []
            if entry.path in KNOWN_ROUNDTRIP_GAPS:
                marks.append(
                    pytest.mark.xfail(strict=True, reason=KNOWN_ROUNDTRIP_GAPS[entry.path])
                )
            cases.append(pytest.param(adapter_key, entry, id=entry.path, marks=marks))
    return cases


@lru_cache(maxsize=None)
def _emit_target(emit_key: str) -> EmitterTarget:
    """The registered emit target ``emit_key`` names.

    Args:
        emit_key: An emit-target registry key from :data:`STABLE_ROUNDTRIP_TARGETS`.

    Returns:
        The target.

    Raises:
        AssertionError: When no target is registered under that key — the map names a target that
            does not exist, which is a broken gate rather than a skipped case.
    """
    load_builtin_emitters()
    targets = {target.descriptor.key: target for target in describe_emit_targets()}
    assert emit_key in targets, f"no emit target registered under {emit_key!r}"
    return targets[emit_key]


def _running_in_ci() -> bool:
    """Whether this run is under CI, where the toolchain is installed and must be present.

    Returns:
        ``True`` when the ``CI`` environment variable is set to a truthy value.
    """
    return os.environ.get("CI", "").strip().lower() not in ("", "0", "false", "no")


def _skip_or_fail_in_ci(reason: str) -> None:
    """Skip a round-trip case whose toolchain is missing locally, but fail it under CI.

    Under CI a missing tool means the install step broke; skipping would hollow out the gate while
    it still reports green.

    Args:
        reason: Why the case cannot run here.
    """
    if _running_in_ci():
        pytest.fail(f"{reason} (CI must install the round-trip toolchain; not skipping)")
    pytest.skip(reason)


def _import(entry: CorpusEntry) -> CanonicalApi:
    """Import one corpus entry to a canonical model: detect, parse, normalize.

    Args:
        entry: A valid corpus entry.

    Returns:
        The canonical model of the first import.
    """
    adapter = adapter_for(entry)
    adapter.detect(detection_input_for(entry))
    return adapter.normalize(parse_native(adapter, entry), include_raw=False)


# ===========================================================================
# The gate: the stable label and the round-trip test cover the same formats
# ===========================================================================


def test_stable_adapters_and_roundtrip_tests_agree() -> None:
    """Every stable adapter has a round-trip test here, and every test here is of a stable adapter.

    This is the check that makes "stable" mean something: declaring an adapter stable without
    adding its round trip fails CI, and so does leaving a demoted format in the map.
    """
    stable = _stable_adapter_keys()
    covered = sorted(STABLE_ROUNDTRIP_TARGETS)
    missing = sorted(set(stable) - set(covered))
    stale = sorted(set(covered) - set(stable))
    assert not missing, (
        f"stable formats without a round-trip test: {missing}. Add each to "
        "STABLE_ROUNDTRIP_TARGETS in tests/test_stable_format_roundtrip.py, or declare it "
        "FormatMaturity.BETA."
    )
    assert not stale, (
        f"round-trip tests for formats that are not stable: {stale}. Remove them from "
        "STABLE_ROUNDTRIP_TARGETS, or declare the adapter FormatMaturity.STABLE."
    )


def test_confirmed_stable_list() -> None:
    """The stable list confirmed on 2026-12-13 (#8017). Changing it is a product decision."""
    assert _stable_adapter_keys() == [
        "arazzo",
        "asyncapi",
        "avro",
        "graphql",
        "grpc",
        "json-schema",
        "openapi",
        "postman",
    ]


def test_every_stable_format_has_corpus_entries() -> None:
    """A round trip over an empty corpus proves nothing, so a stable format needs examples."""
    empty = [key for key in sorted(STABLE_ROUNDTRIP_TARGETS) if not _entries_for(key)]
    assert not empty, f"stable formats with no valid corpus entries: {empty}"


def test_every_stable_format_has_a_passing_entry() -> None:
    """A stable format cannot have its whole corpus waived as known gaps."""
    waived = [
        key
        for key in sorted(STABLE_ROUNDTRIP_TARGETS)
        if all(entry.path in KNOWN_ROUNDTRIP_GAPS for entry in _entries_for(key))
    ]
    assert not waived, f"stable formats whose every corpus entry is a known gap: {waived}"


def test_known_gaps_name_stable_corpus_entries() -> None:
    """Every known gap is a live corpus entry of a stable format, so the map cannot rot."""
    stable_paths = {
        entry.path for key in STABLE_ROUNDTRIP_TARGETS for entry in _entries_for(key)
    }
    stale = sorted(set(KNOWN_ROUNDTRIP_GAPS) - stable_paths)
    assert not stale, f"KNOWN_ROUNDTRIP_GAPS entries that are not stable corpus entries: {stale}"


def test_roundtrip_targets_write_the_same_format() -> None:
    """Each target re-imports through the stable adapter itself, so the loop is closed in-format."""
    from app.roundtrip_matrix import import_adapter_for_emit

    mismatched: List[Tuple[str, str, object]] = []
    for adapter_key, emit_key in sorted(STABLE_ROUNDTRIP_TARGETS.items()):
        descriptor = _emit_target(emit_key).descriptor
        reimporter = import_adapter_for_emit(descriptor.key, descriptor.format)
        if reimporter != adapter_key:
            mismatched.append((adapter_key, emit_key, reimporter))
    assert not mismatched, f"(adapter, emit target, re-import adapter) mismatches: {mismatched}"


@pytest.mark.parametrize("value", ["true", "1", "TRUE"])
def test_missing_toolchain_fails_under_ci(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    """Under CI a missing round-trip tool fails the case, so a broken install cannot hide."""
    monkeypatch.setenv("CI", value)
    with pytest.raises(pytest.fail.Exception, match="buf"):
        _skip_or_fail_in_ci("import toolchain unavailable here: buf")


@pytest.mark.parametrize("value", [None, "", "false", "0"])
def test_missing_toolchain_skips_outside_ci(
    monkeypatch: pytest.MonkeyPatch, value: object
) -> None:
    """Outside CI a missing round-trip tool only skips the case."""
    if value is None:
        monkeypatch.delenv("CI", raising=False)
    else:
        monkeypatch.setenv("CI", str(value))
    with pytest.raises(pytest.skip.Exception, match="buf"):
        _skip_or_fail_in_ci("import toolchain unavailable here: buf")


# ===========================================================================
# The round trips
# ===========================================================================


@pytest.mark.parametrize(("adapter_key", "entry"), _cases())
def test_stable_format_roundtrips(adapter_key: str, entry: CorpusEntry) -> None:
    """Import, export, re-import and compare one corpus entry of a stable format."""
    target = _emit_target(STABLE_ROUNDTRIP_TARGETS[adapter_key])
    missing = missing_tools(adapter_key)
    if missing:
        _skip_or_fail_in_ci(f"import toolchain unavailable here: {', '.join(missing)}")
    if not target.descriptor.available:
        _skip_or_fail_in_ci(target.descriptor.unavailable_reason or "emitter unavailable here")

    result = run_roundtrip(
        _import(entry),
        target,
        source_format=entry.format,
        corpus_path=entry.path,
    )
    assert result.status is MatrixCellStatus.PASS, (
        f"{entry.path} does not round-trip through {target.descriptor.key!r}: "
        f"{result.status.value} — {result.reason}"
    )
