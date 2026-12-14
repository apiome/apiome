"""Emitter-registry export client: targets discovery and dry-run fidelity preview (MFX-9.4).

Thin HTTP helpers over the export surface apiome-rest exposes for the multi-format emitter registry:

* ``GET /v1/export/{tenant}/targets`` — the emitter descriptors + per-source fidelity badges an
  ``export targets`` listing renders (the inverse of ``import --list``);
* ``POST /v1/export/{tenant}/preview`` — the full fidelity envelope (tier + per-construct report +
  advisory) the ``export openapi`` command surfaces alongside the written document.

Neither endpoint emits an artifact; the document bytes come from the browse reconstruction
(:mod:`apiome_cli.client.spec_download`). These helpers only fetch JSON and hand back the parsed
mappings — all presentation lives in :mod:`apiome_cli.export_output`.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Mapping

from apiome_cli.client import api_paths
from apiome_cli.client.http import RestClient


def fetch_export_targets(
    client: RestClient,
    tenant_slug: str,
    *,
    artifact: str,
    version: str | None,
) -> dict[str, Any]:
    """Fetch the emitter registry targets + fidelity badges for one artifact revision.

    Parameters
    ----------
    client:
        Authenticated REST client (API key + tenant scope).
    tenant_slug:
        The tenant URL slug.
    artifact:
        The artifact (project) id to describe targets for.
    version:
        Revision UUID / version label, or ``None`` for the latest revision.

    Returns
    -------
    dict
        The parsed ``ExportTargetsResponse`` (``artifact``, ``version``, ``targets`` list).
    """
    params = {"artifact": artifact}
    if version is not None:
        params["version"] = version
    query = "&".join(f"{key}={value}" for key, value in params.items())
    path = f"{api_paths.export_targets(tenant_slug)}?{query}"
    return client.get(path).json()


def fetch_export_preview(
    client: RestClient,
    tenant_slug: str,
    *,
    artifact: str,
    version: str | None,
    target: str,
    options: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Fetch the dry-run fidelity preview for one (artifact, target) export.

    Parameters
    ----------
    client:
        Authenticated REST client (API key + tenant scope).
    tenant_slug:
        The tenant URL slug.
    artifact:
        The artifact (project) id being exported.
    version:
        Revision UUID / version label, or ``None`` for the latest revision.
    target:
        Target emitter key (``openapi``) or format key (``openapi-3.1``).
    options:
        Per-target emit options; ``None`` applies the target defaults. Folded into the
        snapshot hash server-side, so different options are a different snapshot.

    Returns
    -------
    dict
        The parsed ``ExportPreviewResponse`` (its ``fidelity`` envelope carries the tier,
        per-construct report, and advisory).
    """
    body: dict[str, Any] = {"artifact": artifact, "target": target}
    if version is not None:
        body["version"] = version
    if options:
        body["options"] = dict(options)
    return client.post(api_paths.export_preview(tenant_slug), json=body).json()


def projection_snapshot_hash(preview: Mapping[str, Any]) -> str | None:
    """Return ``fidelity.projection.manifest_hash`` from a preview response, when present."""
    fidelity = preview.get("fidelity")
    if not isinstance(fidelity, Mapping):
        return None
    projection = fidelity.get("projection")
    if not isinstance(projection, Mapping):
        return None
    manifest_hash = projection.get("manifest_hash")
    return manifest_hash if isinstance(manifest_hash, str) and manifest_hash.strip() else None


def preview_fidelity(preview: Mapping[str, Any]) -> dict[str, Any] | None:
    """Return the ``fidelity`` envelope from a preview response, or ``None`` when absent."""
    fidelity = preview.get("fidelity")
    return fidelity if isinstance(fidelity, dict) else None


def fetch_projection_evidence(
    client: RestClient,
    tenant_slug: str,
    *,
    artifact: str,
    version: str | None,
    target: str,
    options: Mapping[str, Any] | None = None,
    cursor: str | None = None,
    limit: int | None = None,
    redact_source: bool = False,
) -> dict[str, Any]:
    """Fetch one bounded page of projection evidence for a configured export (EFP-2.1).

    Parameters
    ----------
    client:
        Authenticated REST client (API key + tenant scope).
    tenant_slug:
        The tenant URL slug.
    artifact:
        The artifact (project) id being exported.
    version:
        Revision UUID / version label, or ``None`` for the latest revision.
    target:
        Target emitter key (``openapi``) or format key (``openapi-3.1``).
    options:
        Per-target emit options; ``None`` applies the target defaults. Folded into the
        snapshot hash server-side, so different options are a different snapshot.
    cursor:
        Opaque cursor from a previous page, or ``None`` to start at the beginning.
    limit:
        Maximum evidence rows per page (server clamps to its hard cap); ``None`` applies
        the server default.
    redact_source:
        When true, source-native evidence values are withheld (redaction placeholder).

    Returns
    -------
    dict
        The parsed ``ExportProjectionEvidenceResponse`` (``summary`` snapshot + ``page``
        of edges/nodes with the ``next_cursor``).
    """
    body: dict[str, Any] = {"artifact": artifact, "target": target}
    if version is not None:
        body["version"] = version
    if options is not None:
        body["options"] = dict(options)
    if cursor is not None:
        body["cursor"] = cursor
    if limit is not None:
        body["limit"] = limit
    if redact_source:
        body["redact_source"] = True
    return client.post(api_paths.export_projection_evidence(tenant_slug), json=body).json()


# User-facing target aliases that differ from the emitter registry key. ``jsonschema`` is the
# hyphen-free spelling of the ``json-schema`` target (MFX-21.5): ``apiome export jsonschema``; ``x12`` names
# the ``x12-guide`` implementation guide (MFX-24.5): ``apiome export x12``; ``edifact`` names the
# ``edifact-guide`` message guide (MFX-24.2): ``apiome export edifact``; ``hl7guide`` names the
# ``hl7v2-guide`` segment guide (MFX-26.3): ``apiome export hl7guide``.
_EXPORT_TARGET_ALIASES: dict[str, str] = {
    "grpc": "protobuf",
    # ``apiome export orchestra`` (MFX-37.4): the FIX Orchestra repository target is keyed ``fix-orchestra``.
    "orchestra": "fix-orchestra",
    "fixorchestra": "fix-orchestra",
    "fix_orchestra": "fix-orchestra",
    "jsonschema": "json-schema",
    "json_schema": "json-schema",
    # ``apiome export x12`` (MFX-24.5): the X12 implementation guide. The interchange is ``edix12``.
    "x12": "x12-guide",
    "x12guide": "x12-guide",
    # ``apiome export edifact`` (MFX-24.2): the UN/EDIFACT message implementation guide.
    "edifact": "edifact-guide",
    "edifactguide": "edifact-guide",
    # ``apiome export hl7guide`` (MFX-26.3): the HL7 v2 segment guide. The message itself is ``hl7v2``.
    "hl7guide": "hl7v2-guide",
    "hl7v2guide": "hl7v2-guide",
    # ``apiome export idl`` (MFX-28.4): the OMG IDL target (CORBA and DDS profiles) is keyed ``corbaidl``.
    "idl": "corbaidl",
    "omg-idl": "corbaidl",
    "corba-idl": "corbaidl",
    # ``apiome export capnp`` (MFX-30.4): the Cap'n Proto target is keyed ``capnproto``.
    "capnp": "capnproto",
    "capn-proto": "capnproto",
    # ``apiome export fbs`` (MFX-30.4): the FlatBuffers target, by its schema file extension.
    "fbs": "flatbuffers",
}


# Export targets that were removed, by every name a user could type, with the label the error names
# (SCP-3, #8015): Apiome covers APIs only, so the COBOL copybook target (and its PL/I output mode) is
# gone. ``apiome export copybook`` says so instead of listing it as an unknown format. The six
# data-platform formats followed (SCP-4, #8016): the SQL DDL target with its DBML / Prisma / Liquibase /
# Flyway outputs, the Arrow target with its Parquet / BigQuery / Spark modes, Iceberg, ODCS, dbt and
# Kafka Connect.
_REMOVED_EXPORT_TARGETS: dict[str, str] = {
    "copybook": "COBOL copybook (`cobolcopybook`)",
    "cobol": "COBOL copybook (`cobolcopybook`)",
    "cobol-copybook": "COBOL copybook (`cobolcopybook`)",
    "cobolcopybook": "COBOL copybook (`cobolcopybook`)",
    "pli": "PL/I structures (`pli`, the COBOL copybook target's PL/I mode)",
    "pl1": "PL/I structures (`pli`, the COBOL copybook target's PL/I mode)",
    "sql": "SQL DDL (`sql-ddl`)",
    "sql-ddl": "SQL DDL (`sql-ddl`)",
    "sql_ddl": "SQL DDL (`sql-ddl`)",
    "ddl": "SQL DDL (`sql-ddl`)",
    "dbml": "DBML (`dbml`, the SQL DDL target's DBML output)",
    "prisma": "Prisma schema (`prisma`, the SQL DDL target's Prisma output)",
    "liquibase": "Liquibase changelog (`liquibase`, the SQL DDL target's Liquibase output)",
    "flyway": "Flyway migration (`flyway`, the SQL DDL target's Flyway output)",
    "arrow": "Apache Arrow (`arrow`)",
    "parquet": "Parquet (`parquet`, the Apache Arrow target's Parquet output)",
    "bigquery": "BigQuery schema (`bigquery`, the Apache Arrow target's BigQuery mode)",
    "spark": "Spark schema (`spark`, the Apache Arrow target's Spark mode)",
    "iceberg": "Apache Iceberg (`iceberg`)",
    "odcs": "Open Data Contract Standard (`odcs`)",
    "dbt": "dbt (`dbt`)",
    "kafka-connect": "Kafka Connect (`kafka-connect`)",
    "kafka_connect": "Kafka Connect (`kafka-connect`)",
    "kafkaconnect": "Kafka Connect (`kafka-connect`)",
}


def removed_export_target_notice(format_ref: str) -> str | None:
    """The sentence that tells a user an export target was removed, or ``None`` when it was not.

    Args:
        format_ref: A target name as typed (any case, surrounding whitespace ignored).

    Returns:
        ``"<label> export is no longer supported: Apiome covers APIs only."`` when ``format_ref`` names a
        removed target (:data:`_REMOVED_EXPORT_TARGETS`), else ``None``.
    """
    removed = _REMOVED_EXPORT_TARGETS.get(format_ref.strip().lower())
    if removed is None:
        return None
    return f"{removed} export is no longer supported: Apiome covers APIs only."


def resolve_export_target(format_ref: str, targets: Sequence[Any]) -> str:
    """Resolve a user-supplied format name to a registered emitter key.

    Raises
    ------
    ValueError
        When no registered target matches ``format_ref``.
    """
    normalized = format_ref.strip().lower()
    if not normalized:
        raise ValueError("format cannot be empty")
    alias = _EXPORT_TARGET_ALIASES.get(normalized, normalized)

    keys: list[str] = []
    for entry in targets:
        if not isinstance(entry, Mapping):
            continue
        descriptor = entry.get("descriptor")
        if not isinstance(descriptor, Mapping):
            continue
        key = descriptor.get("key")
        fmt = descriptor.get("format")
        if isinstance(key, str) and key.strip():
            keys.append(key.strip().lower())
            if alias == key.strip().lower():
                return key.strip()
        if isinstance(fmt, str) and fmt.strip():
            if alias == fmt.strip().lower():
                return key.strip() if isinstance(key, str) and key.strip() else fmt.strip()

    raise ValueError(normalized)


def unavailable_export_target_reason(target_key: str, targets: Sequence[Any]) -> str | None:
    """Why ``target_key`` cannot export here, or ``None`` when it can (E1-6, #6221).

    Reads the registry's own ``descriptor.available`` / ``unavailable_reason`` — a toolchain this
    deployment lacks, or a source the target cannot carry — so the CLI refuses the target before
    submitting a job that would fail, with the same reason the app shows on the card.

    Parameters
    ----------
    target_key:
        The resolved registry key (from :func:`resolve_export_target`).
    targets:
        The ``targets`` list from ``GET …/export/targets``.

    Returns
    -------
    str | None
        The reason, or ``None`` when the target is available (or its availability is not stated).
    """
    for entry in targets:
        if not isinstance(entry, Mapping):
            continue
        descriptor = entry.get("descriptor")
        if not isinstance(descriptor, Mapping) or descriptor.get("key") != target_key:
            continue
        if descriptor.get("available") is False:
            reason = descriptor.get("unavailable_reason")
            return reason if isinstance(reason, str) and reason.strip() else "It is not available here."
        return None
    return None


def unknown_export_target_message(format_ref: str, targets: Sequence[Any]) -> str:
    """Build an actionable error when ``format_ref`` is not in the registry."""
    available: list[str] = []
    for entry in targets:
        if not isinstance(entry, Mapping):
            continue
        descriptor = entry.get("descriptor")
        if not isinstance(descriptor, Mapping):
            continue
        key = descriptor.get("key")
        if isinstance(key, str) and key.strip():
            available.append(key.strip())
    joined = ", ".join(sorted(set(available))) if available else "(none)"
    removed = removed_export_target_notice(format_ref)
    if removed is not None:
        return f"{removed} Available targets: {joined}."
    return f"Unknown export format {format_ref!r}. Available targets: {joined}."
