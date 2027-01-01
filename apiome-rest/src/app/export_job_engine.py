"""Async export jobs — the export-side mirror of :mod:`app.spec_import_engine` — MFX-3.1 (#3844).

Large exports (multi-file, toolchain-backed targets) need the same asynchronous job
lifecycle the spec-import path has: submit → poll → terminal state. This module is that
engine. A job is submitted with the source coordinates (artifact/version), a target
(emitter key or format key), optional per-target emit options, and a ``dry_run`` flag,
and then runs through the export pipeline in the background:

1. **load source** — rebuild the revision's :class:`~app.canonical_model.CanonicalApi`
   (:func:`app.export_source.load_export_source`, the MFX-2.5 loader);
2. **analyze fidelity** — compute the full :class:`~app.export_fidelity.ExportFidelity`
   envelope (:func:`app.export_fidelity.build_export_fidelity`), byte-identical to what
   ``POST /export/preview`` returns for the same inputs;
3. **dry-run gate** — a ``dry_run`` job completes here: the result carries the fidelity
   report and **no artifact**;
4. **emit** — run the registered emitter through the Emitter SPI
   (:func:`app.export_service.emit_canonical`), with field-identity persistence;
5. **validate** — the MFX-EPIC-5 check (:func:`app.export_validation.validate_emitted_artifact`,
   MFX-5.1): feed the emitted output back through its matching MFI import parser. A buggy
   emitter's illegal output fails the job here (``EMITTED_ARTIFACT_INVALID``) before delivery;
   a format whose parser needs an unavailable toolchain is reported *skipped*, not failed;
6. **delivery gate** — the IXH-2.5 check (:func:`app.export_delivery_gate.evaluate_delivery`):
   fold that validation verdict together with the *source's* lint grade, the projected fidelity
   floor, and the tenant's export quality policy into one delivery decision. A blocked delivery
   fails here (``EXPORT_DELIVERY_BLOCKED``, or ``EMITTED_ARTIFACT_INVALID`` when the validator
   was the blocker) **before any artifact bytes are packaged or stored**, so the download route
   has nothing to serve. An allowed delivery carries the decision — and, once the bytes exist, a
   signed attestation naming them — on ``result.delivery``;
7. **package** — the MFX-EPIC-4 seam (:func:`build_result_manifest`): reduce the emitted
   files to a download manifest and store the delivery bytes in the shared artifact store
   (:mod:`app.export_artifact_store`) — a single file inline (MFX-4.1) or, for a multi-file
   target (protobuf packages, WSDL+XSD, per-subject Avro), a **zip bundle** carrying every
   emitted file plus a ``manifest.json`` (MFX-4.2, :func:`build_export_zip`).

**Where it runs (JOB-1.14, #7997).** The API process runs none of this. A submit
(:func:`schedule_export_job`) validates the request, enqueues one ``export.run`` job
(:mod:`app.export_jobs`) and writes the ``queued`` poll payload to ``apiome.async_job``; a worker
runs :func:`run_export_job` in a child process of its own, which mirrors every snapshot to that
row. Polls, lists, cancels and downloads read the shared row and the artifact store, so any API
instance answers them and nothing is kept in the API's memory (#7547). The running job's record
(:data:`_jobs`) lives only in the worker's child, for as long as the job runs.

The artifact is **temporary** (MFX-4.3): a completed job records an expiry
(``export_artifact_retention_hours`` after emit, or never when that setting is non-positive),
surfaced to the poller on ``result.download_expires_at`` and kept on the artifact's row; past
it the download route answers ``410 Gone`` and the scheduled reaper clears the bytes. The download
itself is **streamed** in fixed-size chunks (:func:`iter_download_chunks`) rather than buffered
whole, so a large bundle does not force a second full copy through the response layer.

The status/polling contract matches the import engine's: the same state vocabulary (a subset —
exports have no two-phase commit, so no ``pending-approval``/``committing``/``rolled-back``),
the ``{job_id, state, percent, events, progress, result}`` poll payload shape, and the
same 202-accepted + ``status_path`` submission response (with the job API's submit-and-wait,
JOB-1.7, on the route).

Terminal jobs make the poll payload self-describing for UI/CLI pollers (MFX-3.4): a
``completed`` real export carries a ``result`` whose ``download_path`` points at the
delivery route (MFX-4.x) that serves the retained bytes, alongside the fidelity report;
a ``failed`` job carries a structured :class:`ExportJobError`
(``code``/``category``/``message``/``remediation``/``retriable``/``context``) on
``status.error`` — the machine-readable twin of the terminal error event (IXH-6.4) —
so a poller renders the failure without scraping the event log.

Blocking stages run via :func:`asyncio.to_thread` so the child's loop stays responsive, and a
cancel request takes effect at the next stage boundary (or at once, when the worker stops the
child).
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import threading
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Iterator, List, Literal, Optional, Tuple, Union

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .config import settings
from .db_timeouts import long_statements
from .delivery_error_taxonomy import delivery_error_fields
from .emitter import EmitResult
from .format_maturity_result import maturity_and_warnings, worst_maturity
from .export_delivery_gate import (
    DeliveryDimension,
    DeliveryGateReport,
    DeliverySeverity,
    build_delivery_attestation,
    delivery_tool_versions,
    evaluate_delivery,
    lint_delivery_source,
)
from .export_fidelity import ExportFidelity, build_export_fidelity
from .export_fidelity_rollup import ExportFidelityRollup, build_fidelity_rollup
from .export_job_health import export_job_health
from .export_overlay import (
    MAX_EXPORT_OVERLAYS,
    ExportOverlay,
    ExportOverlayError,
    ExportOverlayReport,
    overlay_events,
)
from . import version_overlay_store
from .export_run_ledger import actor_from_auth, build_ledger_row, record_export_run
from .keyset_pagination import encode_time_id_cursor
from .export_service import (
    ExportError,
    ExportPersistenceContext,
    emit_canonical,
    resolve_emit_format,
    resolve_emit_options,
    resolve_emitter,
)
from .export_source import ExportSource, ExportSourceError, load_export_source
from .export_validation import EmittedArtifactValidation, validate_emitted_artifact
from .export_validation_gate import EmittedValidationReport, build_validation_report
from .import_export_metrics import import_export_metrics
from .logging_config import bind_contextvars
from .lossiness import LossinessSeverity
from .projection_telemetry import projection_telemetry
from .quality_rank_telemetry import observe_delivery
from .transcoding_guards import TranscodeGuard, classify_transcode
from .zip_bundle import ZIP_EPOCH, write_zip_entry

logger = logging.getLogger(__name__)

#: The most delivery profiles one export job may deliver with on completion (MFX-38.4).
MAX_EXPORT_DELIVERY_PROFILES = 5

__all__ = [
    "ExportJobState",
    "ExportJobEvent",
    "ExportJobProgress",
    "ExportJobItemRef",
    "ExportJobStartRequest",
    "ExportJobTargetSpec",
    "ExportJobFile",
    "ExportJobTargetResult",
    "ExportJobResult",
    "MAX_EXPORT_TARGETS",
    "MAX_BATCH_VERSIONS",
    "MAX_BATCH_ITEMS",
    "ExportBatchItem",
    "ExportBatchSummary",
    "ExportJobError",
    "ExportJobStatus",
    "ExportJobListItem",
    "ExportJobListResponse",
    "ExportJobAccepted",
    "schedule_export_job",
    "get_export_job_status",
    "list_export_jobs",
    "cancel_export_job",
    "job_principal",
    "export_artifact_ref",
    "run_export_job",
    "build_validation_events",
    "build_delivery_events",
    "build_result_manifest",
    "build_bundle_manifest",
    "build_export_zip",
    "build_multi_target_manifest",
    "build_multi_target_zip",
    "write_parts_zip",
    "target_directory",
    "safe_bundle_segment",
    "delivery_failure",
    "serialize_file_content",
    "ExportDownloadArtifact",
    "resolve_export_download",
    "iter_download_chunks",
    "DOWNLOAD_CHUNK_SIZE",
]


# ===========================================================================
# Job models (the poll contract — field-for-field the import job shapes)
# ===========================================================================

# The import state vocabulary minus the two-phase-commit states: an export never holds an
# open transaction, so there is nothing to approve, commit, or roll back.
ExportJobState = Literal["queued", "running", "completed", "failed", "canceled"]

# A pending event as (level, code, message, context), before it is sequenced onto a job.
_EventTuple = tuple[str, str, str, Optional[Dict[str, Any]]]

_TERMINAL_STATES = frozenset({"completed", "failed", "canceled"})

# Pipeline stages in run order, with the percent the job reports while the stage runs.
# ``finalizing`` percent is implicit (100 on completion).
_STAGE_PERCENT = {
    "loading-source": 10,
    "analyzing-fidelity": 30,
    "emitting": 55,
    "validating": 75,
    "packaging": 90,
}
_STAGES: List[str] = list(_STAGE_PERCENT)


class ExportJobEvent(BaseModel):
    """Structured log line from an export job (same shape as an import job event)."""

    model_config = ConfigDict(extra="allow")

    id: str
    ts: int
    level: Literal["info", "warn", "error"]
    code: str
    message: str
    context: Optional[Dict[str, Any]] = None


class ExportJobProgress(BaseModel):
    """Coarse-grained progress snapshot (mirrors the import job's progress shape)."""

    model_config = ConfigDict(extra="forbid")

    phase: Literal[
        "loading-source",
        "analyzing-fidelity",
        "emitting",
        "validating",
        "packaging",
    ]
    total: int = Field(description="Total pipeline stages for this job.")
    completed: int = Field(description="Stages finished so far.")
    current_item: Optional[str] = Field(
        default=None, description="Human hint for the stage (e.g. the target key)."
    )


#: Most targets one multi-target job may name (MFX-39.1). Each target is a full fidelity walk,
#: emit, and re-parse, so the cap bounds one job's work and its combined bundle.
MAX_EXPORT_TARGETS = 16

#: Most versions a batch export may name in its ``versions`` list (MFX-39.2).
MAX_BATCH_VERSIONS = 50

#: Most (version × target) items one batch export may run (MFX-39.2). Checked at submit for an
#: explicit ``versions`` list and when the job resolves ``all_versions``.
MAX_BATCH_ITEMS = 100


class ExportJobTargetSpec(BaseModel):
    """One entry of a multi-target export's ``targets`` list (MFX-39.1).

    Options and the acknowledged preview snapshot are per target: emit options valid for one
    emitter are usually invalid for another, and each target previews to its own snapshot hash.
    """

    model_config = ConfigDict(extra="forbid")

    target: str = Field(
        description="Target emitter key (``openapi``) or format key (``openapi-3.1``).",
    )
    options: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Emit options for this target (MFX-1.4); null or empty applies its defaults.",
    )
    acknowledged_snapshot: Optional[str] = Field(
        default=None,
        description="This target's previewed projection snapshot hash (EFP-2.1). When set and "
        "it no longer matches, the whole job fails with `STALE_PREVIEW` naming this target.",
    )


class ExportJobItemRef(BaseModel):
    """One source of a multi-item batch export (E1-3, #6219): an artifact and, optionally, a version."""

    model_config = ConfigDict(extra="forbid")

    artifact: str = Field(description="The artifact (library item or project) id to export.")
    version: Optional[str] = Field(
        default=None,
        description="Revision UUID or version label; null exports the artifact's latest revision.",
    )


class ExportJobStartRequest(BaseModel):
    """Submit an export job: source coordinates + target(s) + options + dry-run flag.

    The source half matches ``POST /export/preview`` / ``POST /export/document``
    (MFX-2.5/11.5); ``dry_run`` selects the preview-only path (fidelity report, no
    artifact), the async twin of the synchronous ``/export/preview`` endpoint.

    Name **either** one ``target`` (with optional ``options`` / ``acknowledged_snapshot``) **or**
    a ``targets`` list (MFX-39.1) — one job then emits the version to every listed target into a
    single zip bundle with per-target subdirectories and a root manifest, and its result carries
    per-target fidelity reports plus a merged rollup.
    """

    model_config = ConfigDict(extra="forbid")

    artifact: Optional[str] = Field(
        default=None,
        description="The artifact (project) id to export. Required unless ``items`` is given.",
    )
    version: Optional[str] = Field(
        default=None,
        description="Revision UUID, version label (``1.0.0``), or null for the latest revision.",
    )
    target: Optional[str] = Field(
        default=None,
        description="Target emitter key (``openapi``) or format key (``openapi-3.1``) for a "
        "single-target export. Required unless ``targets`` is given; never both.",
    )
    targets: Optional[List[ExportJobTargetSpec]] = Field(
        default=None,
        min_length=1,
        max_length=MAX_EXPORT_TARGETS,
        description="The targets of a multi-target export (MFX-39.1), each with its own options "
        f"and acknowledged snapshot; 1–{MAX_EXPORT_TARGETS} entries, each resolving to a distinct "
        "format. Mutually exclusive with ``target`` / ``options`` / ``acknowledged_snapshot``.",
    )
    options: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Per-target emit options (MFX-1.4); null or empty applies the target defaults. "
        "Single-target only — a multi-target job sets options per ``targets`` entry.",
    )
    dry_run: bool = Field(
        default=False,
        description="When true, stop after the fidelity report: no artifact is emitted.",
    )
    confirm: bool = Field(
        default=False,
        description="When true, proceed with a **severe** conversion (MFX-3.3) the transcoding "
        "guard would otherwise fail the job on. Ignored for non-severe conversions and dry-runs.",
    )
    acknowledged_snapshot: Optional[str] = Field(
        default=None,
        description="The projection snapshot hash (``fidelity.projection.manifest_hash``) the "
        "caller previewed and acknowledged (EFP-2.1). When set, the job recomputes the snapshot "
        "for its actual inputs and **fails with `STALE_PREVIEW`** if the hashes differ — the "
        "source revision, options, emitter version, or registry changed since the preview, so "
        "the acknowledgement no longer describes what would be generated. Null skips the check. "
        "Single-target only — a multi-target job acknowledges per ``targets`` entry.",
    )
    min_severity: LossinessSeverity = Field(
        default=LossinessSeverity.INFO,
        description="Lowest loss severity that raises the advisory (MFX-2.4); does not affect "
        "the report or counts.",
    )
    versions: Optional[List[str]] = Field(
        default=None,
        min_length=1,
        max_length=MAX_BATCH_VERSIONS,
        description="A batch export over these versions of the artifact (MFX-39.2): revision "
        f"UUIDs or version labels, 1–{MAX_BATCH_VERSIONS} distinct entries. Every version is "
        "exported to every target into one archive, and a version or target that fails is "
        "reported on its item without failing the batch. Mutually exclusive with ``version`` "
        "and ``all_versions``.",
    )
    items: Optional[List[ExportJobItemRef]] = Field(
        default=None,
        min_length=1,
        max_length=MAX_BATCH_ITEMS,
        description="A batch export over several artifacts (E1-3): each entry an artifact and an "
        "optional version (latest when omitted). Every item is exported to every target into one "
        "archive with a folder per item, and an item that fails is reported on its own without "
        f"failing the batch. At most {MAX_BATCH_ITEMS} item × target pairs. Replaces ``artifact``; "
        "mutually exclusive with ``version``, ``versions`` and ``all_versions``.",
    )
    overlays: Optional[List[ExportOverlay]] = Field(
        default=None,
        min_length=1,
        max_length=MAX_EXPORT_OVERLAYS,
        description="Overlay 1.0 / 1.1 / 1.2 documents applied, in this order, to the source's "
        "OpenAPI document before anything else runs (GVM-4.2): fidelity, the emitter, validation "
        "and the export quality policy all judge the post-overlay document. "
        f"1–{MAX_EXPORT_OVERLAYS} entries; the result's ``overlay`` lists every changed leaf and "
        "every action that could not be applied. A source not built from OpenAPI fails with "
        "`OVERLAY_SOURCE_UNSUPPORTED`. Not combinable with a batch export.",
    )
    apply_stored_overlays: bool = Field(
        default=True,
        description="Apply the revision's stored overlay chain (GVM-4.3, "
        "`/v1/versions/{t}/{p}/{v}/overlays`) before any inline ``overlays``. Set false to export "
        "the source without its stored chain. A batch export never applies stored chains.",
    )
    all_versions: bool = Field(
        default=False,
        description="When true, a batch export over every version of the artifact (MFX-39.2), "
        f"newest first; the job fails with `EXPORT_BATCH_TOO_LARGE` when versions × targets "
        f"exceeds {MAX_BATCH_ITEMS}. Mutually exclusive with ``version`` and ``versions``.",
    )

    delivery_profiles: Optional[List[str]] = Field(
        default=None,
        min_length=1,
        max_length=MAX_EXPORT_DELIVERY_PROFILES,
        description="Delivery profiles (MFX-38.4, `GET /v1/export/{tenant}/delivery-profiles`) the export "
        "is delivered with as soon as it completes, in this order — each through its channel's own "
        "delivery, recorded on the job (`GET …/jobs/{job_id}/deliveries`) and audited. 1–"
        f"{MAX_EXPORT_DELIVERY_PROFILES} distinct ids; needs `versions:publish`. Not combinable with "
        "``dry_run``. A delivery's outcome never changes the job's state: each adds an "
        "`EXPORT_DELIVERED` or `EXPORT_DELIVERY_FAILED` event.",
    )

    preset: Optional[str] = Field(
        default=None,
        max_length=120,
        description="An export preset (MFX-39.3, `GET /v1/export/{tenant}/presets`), by id or name. Its "
        "targets and their options stand in for ``target`` / ``targets`` / ``options`` — which must then "
        "be left out — and its delivery profile is added ahead of ``delivery_profiles``. Everything else "
        "(the source, ``version``, ``items``, ``overlays``, ``confirm``, ``dry_run``) is this request's own. "
        "`400` for an unknown preset or one whose targets no longer validate.",
    )

    @model_validator(mode="after")
    def _delivery_shape(self) -> "ExportJobStartRequest":
        """Keep ``delivery_profiles`` distinct and off dry runs (which have nothing to deliver).

        Returns:
            The validated request.

        Raises:
            ValueError: For a repeated or blank profile id, or profiles on a dry run (a 422).
        """
        if self.delivery_profiles is None:
            return self
        ids = [str(value).strip() for value in self.delivery_profiles]
        if any(not value for value in ids):
            raise ValueError("'delivery_profiles' cannot contain a blank id.")
        if len(set(ids)) != len(ids):
            raise ValueError("'delivery_profiles' cannot name a profile twice.")
        if self.dry_run:
            raise ValueError("A dry run has no files to deliver; drop 'delivery_profiles' or 'dry_run'.")
        self.delivery_profiles = ids
        return self

    @model_validator(mode="after")
    def _one_target_shape(self) -> "ExportJobStartRequest":
        """Require exactly one of ``target`` / ``targets`` and keep per-target fields consistent.

        Returns:
            The validated request.

        Raises:
            ValueError: When both or neither of ``target`` / ``targets`` is set, or a
                single-target field (``options`` / ``acknowledged_snapshot``) accompanies
                ``targets`` (surfaced by FastAPI as a 422).
        """
        if self.preset is not None:
            if self.target is not None or self.targets is not None or self.options is not None:
                raise ValueError(
                    "A 'preset' names its own targets and options; drop 'target', 'targets' and 'options'."
                )
            if not self.preset.strip():
                raise ValueError("'preset' cannot be blank.")
            return self
        if self.targets is None:
            if self.target is None:
                raise ValueError(
                    "Name a 'target', a 'targets' list for a multi-target export, or a 'preset'."
                )
            return self
        if self.target is not None:
            raise ValueError("Set either 'target' or 'targets', not both.")
        if self.options is not None or self.acknowledged_snapshot is not None:
            raise ValueError(
                "'options' and 'acknowledged_snapshot' apply to a single target; set them on "
                "each 'targets' entry instead."
            )
        return self

    @model_validator(mode="after")
    def _source_shape(self) -> "ExportJobStartRequest":
        """Require exactly one source: ``artifact``, or an ``items`` list (E1-3).

        Returns:
            The validated request.

        Raises:
            ValueError: When both or neither of ``artifact`` / ``items`` is set; when ``items`` is
                combined with ``version`` / ``versions`` / ``all_versions``; when an entry repeats;
                or when items × targets exceeds :data:`MAX_BATCH_ITEMS`.
        """
        if self.items is None:
            if not (self.artifact or "").strip():
                raise ValueError("Name an 'artifact', or an 'items' list for a multi-item batch export.")
            return self
        if self.artifact is not None:
            raise ValueError("Set either 'artifact' or 'items', not both.")
        if self.version is not None or self.versions is not None or self.all_versions:
            raise ValueError(
                "'items' names each item's version; do not combine it with 'version', 'versions' "
                "or 'all_versions'."
            )
        keys = []
        for entry in self.items:
            entry.artifact = entry.artifact.strip()
            entry.version = entry.version.strip() if entry.version and entry.version.strip() else None
            if not entry.artifact:
                raise ValueError("'items' entries need an 'artifact'.")
            keys.append((entry.artifact, entry.version))
        if len(set(keys)) != len(keys):
            raise ValueError("'items' entries must be distinct.")
        pairs = len(self.items) * len(self.target_specs)
        if pairs > MAX_BATCH_ITEMS:
            raise ValueError(
                f"A batch export runs at most {MAX_BATCH_ITEMS} item × target pairs; this request "
                f"names {pairs}."
            )
        return self

    @model_validator(mode="after")
    def _batch_shape(self) -> "ExportJobStartRequest":
        """Keep a batch export's version selection consistent (MFX-39.2).

        Returns:
            The validated request.

        Raises:
            ValueError: When ``versions`` / ``all_versions`` are combined with each other or with
                ``version``; when a ``versions`` entry is blank or repeated; when an acknowledged
                snapshot is set (a snapshot names one version, so it cannot be acknowledged for a
                batch); or when an explicit ``versions`` list × targets exceeds
                :data:`MAX_BATCH_ITEMS`.
        """
        if not self.is_batch or self.items is not None:
            return self
        if self.version is not None:
            raise ValueError(
                "Set either 'version' or a batch selection ('versions' / 'all_versions'), not both."
            )
        if self.versions is not None and self.all_versions:
            raise ValueError("Set either 'versions' or 'all_versions', not both.")
        if self.acknowledged_snapshot is not None or any(
            spec.acknowledged_snapshot is not None for spec in self.targets or []
        ):
            raise ValueError(
                "'acknowledged_snapshot' names one version's preview and cannot be set on a "
                "batch export."
            )
        if self.versions is not None:
            cleaned = [entry.strip() for entry in self.versions]
            if any(not entry for entry in cleaned):
                raise ValueError("'versions' entries must not be blank.")
            if len(set(cleaned)) != len(cleaned):
                raise ValueError("'versions' entries must be distinct.")
            self.versions = cleaned
            items = len(cleaned) * len(self.target_specs)
            if items > MAX_BATCH_ITEMS:
                raise ValueError(
                    f"A batch export runs at most {MAX_BATCH_ITEMS} version × target items; "
                    f"this request names {items}."
                )
        return self

    @model_validator(mode="after")
    def _overlay_shape(self) -> "ExportJobStartRequest":
        """Keep overlays to one source (GVM-4.2).

        Returns:
            The validated request.

        Raises:
            ValueError: When ``overlays`` accompanies a batch export (``versions`` /
                ``all_versions`` / ``items``) — an overlay is written against one document.
        """
        if self.overlays is not None and self.is_batch:
            raise ValueError(
                "'overlays' are written against one source document; they cannot be combined "
                "with a batch export ('versions', 'all_versions' or 'items')."
            )
        return self

    @property
    def is_batch(self) -> bool:
        """True when the job exports a set of sources: ``versions`` / ``all_versions`` (MFX-39.2)
        or ``items`` (E1-3)."""
        return self.versions is not None or self.all_versions or self.items is not None

    @property
    def artifact_label(self) -> str:
        """The artifact for list rows and events: its id, or ``"<n> items"`` for an ``items`` batch."""
        if self.items is not None:
            return f"{len(self.items)} items"
        return self.artifact or ""

    @property
    def target_specs(self) -> List[ExportJobTargetSpec]:
        """The requested targets as specs, whichever shape was submitted.

        The ``targets`` list as given, or the single ``target`` with its ``options`` as a
        one-entry list — so a batch export treats both shapes alike.
        """
        if self.targets is not None:
            return list(self.targets)
        return [ExportJobTargetSpec(target=self.target or "", options=self.options)]

    @property
    def is_multi_target(self) -> bool:
        """True when the job was submitted with a ``targets`` list (MFX-39.1)."""
        return self.targets is not None

    @property
    def target_label(self) -> str:
        """The requested target(s) as one string for list rows, logs, and metrics.

        The single ``target`` as submitted, or the multi-target list joined with commas.
        """
        if self.targets is not None:
            return ",".join(spec.target for spec in self.targets)
        return self.target or ""


class ExportJobFile(BaseModel):
    """One emitted file's manifest entry — metadata only, never the content.

    The delivery epics (MFX-4.x) serve the bytes; the job result carries just enough
    for a caller to show what was produced and how large it is.
    """

    model_config = ConfigDict(extra="forbid")

    path: str = Field(description="Relative path within the output bundle.")
    media_type: Optional[str] = Field(
        default=None, description="The file's media type when it differs from the bundle default."
    )
    size_bytes: int = Field(description="Serialized size of the file's content in bytes.")
    subject: Optional[str] = Field(
        default=None,
        description="Schema Registry subject when the target assigns one (e.g. Avro).",
    )


class ExportJobTargetResult(BaseModel):
    """One target's outcome inside a completed multi-target export (MFX-39.1).

    The per-target half of what a single-target :class:`ExportJobResult` carries at its top
    level: the resolved target, its snapshot hash and options, its full fidelity envelope and
    transcode guard, and — for a real export — its validation report, delivery decision (with an
    attestation naming the combined bundle), and the files it contributed to the bundle.
    """

    model_config = ConfigDict(extra="forbid")

    target: str = Field(description="The resolved target format key (e.g. ``openapi-3.1``).")
    directory: str = Field(
        description="The bundle subdirectory holding this target's files (``<directory>/…``)."
    )
    snapshot_hash: str = Field(
        description="This target's projection snapshot hash (EFP-2.1)."
    )
    options: Optional[Dict[str, Any]] = Field(
        default=None, description="The emit options this target ran with; null for defaults."
    )
    fidelity: ExportFidelity = Field(
        description="This target's full fidelity envelope (tier + report + advisory).",
    )
    guard: TranscodeGuard = Field(description="This target's transcoding guard (MFX-3.3).")
    validation: Optional[EmittedValidationReport] = Field(
        default=None,
        description="This target's emitted-artifact validation report; null for a dry-run.",
    )
    delivery: Optional[DeliveryGateReport] = Field(
        default=None,
        description="This target's delivery gate decision, with an attestation whose subject is "
        "the combined bundle; null for a dry-run.",
    )
    files: List[ExportJobFile] = Field(
        default_factory=list,
        description="The files this target contributed, at their bundle paths "
        "(``<directory>/<path>``); empty for a dry-run.",
    )
    media_type: Optional[str] = Field(
        default=None, description="This target's primary media type; null for a dry-run."
    )


class ExportJobResult(BaseModel):
    """What a terminal ``completed`` export job produced.

    Carries the resolved source coordinates, the resolved target, the full
    :class:`~app.export_fidelity.ExportFidelity` envelope (identical to a ``/export/preview``
    of the same inputs), and — for a real (non-dry-run) export — the emitted file manifest.

    A multi-target job (MFX-39.1) leaves the single-target fields (``target``, ``snapshot_hash``,
    ``options``, ``fidelity``, ``guard``, ``validation``, ``delivery``) empty and instead carries
    one :class:`ExportJobTargetResult` per target on ``targets`` plus the merged
    ``fidelity_rollup``; ``files`` then lists every bundle entry and ``media_type`` is
    ``application/zip``.
    """

    model_config = ConfigDict(extra="forbid")

    artifact: str = Field(description="The artifact (project) id the job exported.")
    version_record_id: Optional[str] = Field(
        default=None,
        description="The resolved revision (``versions.id``); null for a batch export, whose "
        "revisions are on ``batch.items[]``.",
    )
    version_label: Optional[str] = Field(
        default=None, description="The resolved revision's version label (e.g. ``1.0.0``)."
    )
    target: Optional[str] = Field(
        default=None,
        description="The resolved target format key (e.g. ``openapi-3.1``); null for a "
        "multi-target or batch job (see ``targets`` / ``batch``).",
    )
    dry_run: bool = Field(description="True when the job stopped after the fidelity report.")
    snapshot_hash: str = Field(
        default="",
        description="The projection snapshot hash this job computed (EFP-2.1) — the same "
        "``fidelity.projection.manifest_hash`` a preview/verify of identical inputs returns. "
        "Recorded so the completed job is attributable to one exact snapshot.",
    )
    options: Optional[Dict[str, Any]] = Field(
        default=None,
        description="The per-target emit options the job was submitted with (EFP-2.1) — the "
        "configuration half of the snapshot record; null when the target defaults applied.",
    )
    fidelity: Optional[ExportFidelity] = Field(
        default=None,
        description="The full fidelity envelope (target + tier + report + advisory); null for a "
        "multi-target job, whose envelopes are on ``targets[].fidelity``.",
    )
    guard: Optional[TranscodeGuard] = Field(
        default=None,
        description="The pre-flight transcoding guard (MFX-3.3): the conversion band and why. "
        "A severe conversion only completes when it was submitted with ``confirm``. Null for a "
        "multi-target job (see ``targets[].guard``).",
    )
    validation: Optional[EmittedValidationReport] = Field(
        default=None,
        description="The emitted-artifact validation gate + report (MFX-5.3). Set on a "
        "completed real export after the MFX-5.1 re-parse; null for a dry-run (no artifact).",
    )
    delivery: Optional[DeliveryGateReport] = Field(
        default=None,
        description="The delivery gate decision (IXH-2.5): the single ``allow`` / "
        "``allow_with_warning`` / ``block`` verdict over the emitted validation, the source's "
        "lint grade, the projected fidelity floor, and the tenant's export policy — with its "
        "named reasons and the signed attestation attached to the delivered artifact. Null for "
        "a dry-run (nothing is delivered).",
    )
    files: List[ExportJobFile] = Field(
        default_factory=list,
        description="Manifest of emitted files; empty for a dry-run.",
    )
    media_type: Optional[str] = Field(
        default=None,
        description="The bundle's primary media type; null for a dry-run.",
    )
    download_path: Optional[str] = Field(
        default=None,
        description="Relative URL a poller dereferences to fetch the emitted artifact "
        "bundle (served by the delivery epics, MFX-4.x). Set once a real export completes; "
        "null for a dry-run (no artifact was emitted).",
    )
    download_expires_at: Optional[int] = Field(
        default=None,
        description="Epoch-ms deadline after which the retained artifact is dropped and the "
        "download route returns 410 (MFX-4.3, temp artifact retention). Null for a dry-run "
        "(no artifact) or when retention is disabled (kept until it is deleted).",
    )
    targets: Optional[List[ExportJobTargetResult]] = Field(
        default=None,
        description="Per-target outcomes of a multi-target job (MFX-39.1), in submission order; "
        "null for a single-target job.",
    )
    fidelity_rollup: Optional[ExportFidelityRollup] = Field(
        default=None,
        description="The merged fidelity summary across a multi-target job's targets (worst "
        "tier, preserved-% floor and mean, per-tier counts); null for a single-target job. For a "
        "batch export it covers the completed items, each labelled ``<version>/<target>``.",
    )
    batch: Optional["ExportBatchSummary"] = Field(
        default=None,
        description="Per-item outcomes of a batch export (MFX-39.2); null for any other job.",
    )
    overlay: Optional[ExportOverlayReport] = Field(
        default=None,
        description="What the request's ``overlays`` did (GVM-4.2): the applied chain, one ledger "
        "row per changed leaf (plus a truncation row at the 500-row cap) and one finding per action "
        "that could not be applied (``overlay.unmatched-target``, …). Null without overlays.",
    )
    maturity: Optional[str] = Field(
        default=None,
        description="Maturity of the format this job wrote (FMT-3, #8019): ``stable`` or ``beta``. "
        "A multi-target job reports the least mature of its targets; null for a batch export.",
    )
    warnings: List[str] = Field(
        default_factory=list,
        description="Non-fatal notes (FMT-3, #8019): one entry per beta target saying its "
        "round-trip fidelity is not tested in CI. Empty for stable formats.",
    )

    @model_validator(mode="after")
    def _fill_maturity(self) -> "ExportJobResult":
        """Derive ``maturity`` and ``warnings`` from the target(s) unless the caller set them."""
        if self.maturity is not None:
            return self
        keys = [item.target for item in self.targets] if self.targets else [self.target]
        keys = [key for key in keys if key]
        if not keys:
            return self
        values: List[str] = []
        for key in keys:
            value, notes = maturity_and_warnings(key)
            values.append(value)
            self.warnings.extend(note for note in notes if note not in self.warnings)
        self.maturity = worst_maturity(values)
        return self


class ExportJobError(BaseModel):
    """Structured terminal error for a ``failed`` export job (MFX-3.4 / IXH-6.4).

    The machine-readable twin of a job's terminal error event: a poller shows ``message``
    and branches on ``code`` (e.g. distinguish ``TRANSCODE_CONFIRMATION_REQUIRED`` — resubmit
    with ``confirm`` — from ``SOURCE_LOAD_FAILED``) without scraping the free-form event log.

    ``code`` / ``category`` / ``remediation`` / ``retriable`` come from the delivery error
    taxonomy (:mod:`app.delivery_error_taxonomy`) and are additive-only, so UI remediation
    copy and CLI exit codes can key off them safely.
    """

    model_config = ConfigDict(extra="forbid")

    code: str = Field(
        description="Stable delivery-taxonomy error code (additive-only; same as the "
        "terminal error event).",
    )
    category: str = Field(
        description="Taxonomy category: input, format, capability, policy, resource, "
        "transport, or internal.",
    )
    message: str = Field(description="Human-readable failure description.")
    remediation: str = Field(description="Actionable, user-facing next step.")
    retriable: bool = Field(
        description="Whether retrying the identical request may succeed without "
        "changing the input.",
    )
    context: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Structured detail (e.g. an upstream ``status_code`` or guard reasons).",
    )
    correlation_id: Optional[str] = Field(
        default=None,
        description="Correlation id of the request that started the job (IXH-6.6) — "
        "equal to the X-Request-ID echoed on the submitting 202 response. Quote it in "
        "bug reports; it links the failure to every log line the job emitted.",
    )


ExportBatchItemState = Literal["completed", "failed"]


class ExportBatchItem(BaseModel):
    """One (version × target) item of a batch export and how it ended (MFX-39.2).

    A batch export never fails because one item did: each item carries its own state, and a
    failed item carries the same structured :class:`ExportJobError` a failed single-target job
    would. A completed item contributed its files to the combined archive under ``directory``.

    The fidelity is reduced to its tier and preserved share (a batch can run up to
    :data:`MAX_BATCH_ITEMS` items, so full envelopes would bloat the poll payload); a single-
    or multi-target job (or ``POST /export/preview``) of the same version gives the full report.
    """

    model_config = ConfigDict(extra="forbid")

    artifact: Optional[str] = Field(
        default=None,
        description="The item's artifact id (set on every item; differs per item in an ``items`` "
        "batch, E1-3).",
    )
    version: str = Field(
        description="The version as requested (a ``versions`` entry or an ``items`` entry's version, "
        "``latest`` when it named none), or the revision id for an ``all_versions`` batch.",
    )
    version_record_id: Optional[str] = Field(
        default=None, description="The resolved revision; null when the version did not load."
    )
    version_label: Optional[str] = Field(
        default=None, description="The resolved revision's version label (e.g. ``1.0.0``)."
    )
    target: str = Field(
        description="The resolved target format key, or the target as requested when it did "
        "not resolve.",
    )
    directory: Optional[str] = Field(
        default=None,
        description="The archive folder holding this item's files (``<version>/<target>``); "
        "null when the version did not load.",
    )
    state: ExportBatchItemState = Field(
        description="``completed`` (emitted, or planned for a dry-run) or ``failed``.",
    )
    snapshot_hash: Optional[str] = Field(
        default=None, description="This item's projection snapshot hash (EFP-2.1)."
    )
    options: Optional[Dict[str, Any]] = Field(
        default=None, description="The emit options this item ran with; null for defaults."
    )
    tier: Optional[str] = Field(
        default=None, description="This item's fidelity tier; null when it failed before fidelity."
    )
    preserved_percent: Optional[int] = Field(
        default=None, description="Share of source constructs preserved for this item."
    )
    guard: Optional[TranscodeGuard] = Field(
        default=None, description="This item's transcoding guard (MFX-3.3)."
    )
    validation: Optional[EmittedValidationReport] = Field(
        default=None, description="This item's emitted-artifact validation report."
    )
    delivery: Optional[DeliveryGateReport] = Field(
        default=None,
        description="This item's delivery decision, with an attestation whose subject is the "
        "combined archive; null for a dry-run or a failed item.",
    )
    files: List[ExportJobFile] = Field(
        default_factory=list,
        description="The files this item contributed, at their archive paths; empty for a "
        "dry-run or a failed item.",
    )
    media_type: Optional[str] = Field(
        default=None, description="This item's primary media type; null when nothing was emitted."
    )
    error: Optional[ExportJobError] = Field(
        default=None, description="Why the item failed; set only when ``state`` is ``failed``."
    )


class ExportBatchSummary(BaseModel):
    """The per-item outcome table of a batch export (MFX-39.2)."""

    model_config = ConfigDict(extra="forbid")

    version_count: int = Field(description="Versions the batch covered.")
    target_count: int = Field(description="Targets each version was exported to.")
    item_count: int = Field(description="Version × target items the batch ran.")
    completed_count: int = Field(description="Items that completed.")
    failed_count: int = Field(description="Items that failed (see each item's ``error``).")
    items: List[ExportBatchItem] = Field(
        default_factory=list,
        description="Every item, version by version, each version's targets in request order.",
    )


ExportJobResult.model_rebuild()


class ExportJobStatus(BaseModel):
    """Poll payload for an export job (same shape as the import job status).

    A terminal job is self-describing: ``completed`` carries ``result`` (with a
    ``download_path`` for a real export), ``failed`` carries a structured ``error`` (MFX-3.4).
    """

    job_id: str
    state: ExportJobState
    percent: int = Field(0, ge=0, le=100)
    events: List[ExportJobEvent] = Field(default_factory=list)
    progress: Optional[ExportJobProgress] = None
    result: Optional[ExportJobResult] = None
    error: Optional[ExportJobError] = Field(
        default=None,
        description="Structured failure detail; set only in the ``failed`` terminal state.",
    )
    correlation_id: Optional[str] = Field(
        default=None,
        description="Correlation id of the request that started the job (IXH-6.6); "
        "matches the X-Request-ID of the submitting request and every log line the "
        "job emitted.",
    )


class ExportJobListItem(BaseModel):
    """Summary row for GET …/jobs (no event log, no full fidelity envelope)."""

    model_config = ConfigDict(extra="forbid")

    job_id: str
    state: ExportJobState
    percent: int = Field(0, ge=0, le=100)
    status_path: str = Field(description="Relative URL for GET …/jobs/{job_id}.")
    artifact: str = Field(description="The artifact (project) id being exported.")
    target: str = Field(description="The requested target (as submitted).")
    dry_run: bool = Field(description="True when the job is a fidelity-only dry-run.")
    progress: Optional[ExportJobProgress] = None


class ExportJobListResponse(BaseModel):
    """Paginated tenant-scoped export jobs (IXH-6.3)."""

    model_config = ConfigDict(extra="forbid")

    jobs: List[ExportJobListItem]
    total: Optional[int] = Field(
        None,
        ge=0,
        description=(
            "Total jobs matching the filter (not just this page), counted up to 10,000. Present only "
            "when the request set `include_total`."
        ),
    )
    limit: int = Field(50, ge=1, le=200, description="Page size applied to this response.")
    offset: int = Field(
        0,
        ge=0,
        description="Number of matching jobs skipped before this page (deprecated; `0` when paging by cursor).",
    )
    has_more: bool = Field(False, description="Whether another page exists.")
    next_cursor: Optional[str] = Field(
        None, description="Pass as `cursor` to read the next page; null on the last page."
    )


class ExportJobAccepted(BaseModel):
    """Returned when a job is accepted (HTTP 202) — mirrors the import acceptance."""

    job_id: str
    status_path: str = Field(
        description="Relative URL path for GET …/jobs/{job_id} until the job reaches a terminal state.",
    )


# ===========================================================================
# In-memory job store (per-process, tenant-scoped — same model as imports)
# ===========================================================================


@dataclass
class ExportDownloadArtifact:
    """The materialized bytes of an export ready to serve (MFX-4.1 / MFX-4.2).

    Produced by :func:`resolve_export_download` from the shared artifact store (IXH-6.1, any
    instance; JOB-1.14); the delivery route wraps it in an HTTP download response
    (content-type + ``Content-Disposition`` filename + integrity headers).

    Two shapes flow through the same dataclass:

    * a **single-file** export (MFX-4.1) — ``body`` is the serialized document *text*
      (UTF-8 encodable), byte-identical to what the job manifest's ``size_bytes`` measured,
      served with the emitted file's media type;
    * a **multi-file** export (MFX-4.2) — ``body`` is the ``application/zip`` *bytes* of a
      bundle carrying every emitted file plus a ``manifest.json``, served with a ``.zip``
      filename.

    Attributes:
        filename: The download filename (a single file's basename, or ``<target>.zip``).
        media_type: The response content type (the file's, the bundle's, ``application/zip``,
            or a default).
        body: The response payload — serialized document ``str`` (single file) or zip
            ``bytes`` (multi-file bundle). FastAPI's ``Response`` accepts either.
        content_sha256: ``sha256:<hex>`` over the exact download body bytes (IXH-6.1);
            exposed on the download response for integrity checking.
    """

    filename: str
    media_type: str
    body: Union[str, bytes]
    content_sha256: Optional[str] = None

    @property
    def content_length(self) -> int:
        """The download body's size in bytes (a ``str`` body measured as UTF-8).

        Lets the streaming delivery route advertise a ``Content-Length`` up front — a
        chunked :class:`~fastapi.responses.StreamingResponse` otherwise sends none, so a
        client could not show download progress for a large bundle (MFX-4.3).
        """
        body = self.body
        return len(body.encode("utf-8")) if isinstance(body, str) else len(body)


@dataclass
class _ExportJobRecord:
    """One tracked export job. Mutated only under :data:`_jobs_lock`."""

    tenant_slug: str
    tenant_id: str
    job_id: str
    state: str
    status: ExportJobStatus
    request: ExportJobStartRequest
    cancel_requested: bool = False
    # Sequence for event ids ("export-1", "export-2", …) within this job.
    event_seq: int = 0
    # Where the stored artifact is (JOB-1.14): the object's URI, or ``export-artifact:<tenant>/<job>``
    # for one kept on its database row. Set once the bytes are persisted; the job's ``result_ref``.
    artifact_ref: Optional[str] = None
    # IXH-6.6: correlation id of the request that started the job, stamped onto every
    # published status; plus the whole-job clock and the in-flight stage for metrics.
    correlation_id: Optional[str] = None
    started_monotonic: float = 0.0
    current_stage: Optional[str] = None
    stage_started_monotonic: Optional[float] = None
    # MFX-38.4: the submitter, as the job payload carries it (:func:`job_principal`, no credentials),
    # so the deliveries named by ``request.delivery_profiles`` run — and are audited — as them.
    auth_data: Optional[Dict[str, Any]] = None
    # MFX-46.1: when the job was submitted, the source's name once loaded, and whether its finished run
    # is already in the export history ledger (written once, at the first terminal mirror).
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    source_name: Optional[str] = None
    ledger_recorded: bool = False


#: The job a worker's child is running, by id (JOB-1.14): created by :func:`run_export_job` and
#: removed when it returns. The API process never holds one; every poll reads the shared row.
_jobs: Dict[str, _ExportJobRecord] = {}
# A *threading* lock, not an asyncio one: critical sections are short, purely synchronous
# dict/model mutations (no awaits while held), touched from the child's event loop and its
# worker threads alike.
_jobs_lock = threading.Lock()

# Kind discriminator for the shared async-job store (apiome.async_job, migration V158): the poll
# payload every instance reads.
_SHARED_JOB_KIND = "export"

#: Export states a job never leaves by itself.
_SETTLED_STATES = _TERMINAL_STATES

def _leave_to_worker(job_id: str, payload: Dict[str, Any]) -> None:
    """After a submit: nothing — a worker claims the job from the queue."""


#: Called with ``(job_id, payload)`` once a job is accepted. A seam for the route tests, which have
#: no worker: ``tests/conftest.py`` swaps in a runner that drives the job in the test process.
_after_submit: Callable[[str, Dict[str, Any]], None] = _leave_to_worker


def _mirror_export_job(job_id: str) -> None:
    """Best-effort mirror of a job's current poll payload into the shared store.

    Called (off the lock) after each :func:`_publish` so any instance can answer GET/list from
    Postgres. Synchronous — it runs inside a ``to_thread`` worker of the running job — and never
    raises: a mirror failure must not disturb the running export.
    """
    with _jobs_lock:
        rec = _jobs.get(job_id)
        if rec is None:
            return
        tenant_slug = rec.tenant_slug
        state = rec.state
        status_json = rec.status.model_dump(mode="json")
        request_json = rec.request.model_dump(mode="json")
        rec_target_label = rec.request.target_label
        # MFX-46.1: a finished job goes into the export history ledger once, with its actor and reports.
        ledger_row = None
        if state in _TERMINAL_STATES and not rec.ledger_recorded:
            rec.ledger_recorded = True
            ledger_row = build_ledger_row(
                tenant_id=rec.tenant_id,
                job_id=job_id,
                state=state,
                request=request_json,
                result=status_json.get("result"),
                error=status_json.get("error"),
                artifact_name=rec.source_name,
                actor=actor_from_auth(rec.auth_data),
                created_at=rec.created_at,
            )
    # List rows carry request metadata that isn't part of the poll payload; stash the fields
    # the list endpoint needs so any instance can render its rows from the shared store.
    extra = {
        "artifact": rec.request.artifact_label,
        "target": rec_target_label,
        "dry_run": request_json.get("dry_run"),
    }
    try:
        from .database import db

        db.upsert_async_job(
            job_id=job_id,
            kind=_SHARED_JOB_KIND,
            tenant_slug=tenant_slug,
            state=state,
            status=status_json,
            extra=extra,
        )
    except Exception:  # noqa: BLE001 - mirroring is best-effort
        logger.warning("Failed to mirror export job %s to shared store", job_id, exc_info=True)
    # MFX-46.1: after the shared store has the terminal state, so the history never delays a poll.
    if ledger_row is not None:
        record_export_run(ledger_row)


def _sync_export_cancel_flag(job_id: str) -> None:
    """Pull a cross-instance cancel request into the in-memory record (best-effort).

    A ``DELETE …/jobs/{job_id}`` may land on an instance that does not drive the job; it sets
    ``cancel_requested`` in the shared store. The driver calls this at each :func:`_publish`
    boundary so the flag it already honors reflects the request.
    """
    try:
        from .database import db

        requested = db.async_job_cancel_requested(job_id)
    except Exception:  # noqa: BLE001 - cancel propagation is best-effort
        return
    if requested:
        with _jobs_lock:
            rec = _jobs.get(job_id)
            if rec is not None:
                rec.cancel_requested = True

def _now_ms() -> int:
    """Current wall-clock time in epoch milliseconds (event timestamps)."""
    return int(time.time() * 1000)


def _artifact_expiry_from(now_ms: int) -> Optional[int]:
    """The retention deadline for an artifact retained at ``now_ms`` (MFX-4.3).

    Reads ``export_artifact_retention_hours`` at call time so a config change (or a test
    override) takes effect on the next completed job. A non-positive setting disables expiry
    (the artifact is kept until it is deleted), signalled by ``None``.

    Args:
        now_ms: The epoch-ms instant the artifact became available.

    Returns:
        The epoch-ms deadline after which the artifact expires, or ``None`` when retention
        is disabled.
    """
    hours = settings.export_artifact_retention_hours
    if hours <= 0:
        return None
    return now_ms + hours * 3_600_000


def _next_event(rec: _ExportJobRecord, level: str, code: str, message: str,
                context: Optional[Dict[str, Any]] = None) -> ExportJobEvent:
    """Build the next sequenced event for ``rec``. Call under :data:`_jobs_lock`."""
    rec.event_seq += 1
    return ExportJobEvent(
        id=f"export-{rec.event_seq}",
        ts=_now_ms(),
        level=level,  # type: ignore[arg-type]
        code=code,
        message=message,
        context=context,
    )


def _log_event(job_id: str, event: ExportJobEvent) -> None:
    """Mirror a job event into the REST log at its level (like import event logging)."""
    line = f"export job={job_id} [{event.code}] {event.message}"
    if event.level == "error":
        logger.error(line)
    elif event.level == "warn":
        logger.warning(line)
    else:
        logger.info(line)


async def _publish(
    job_id: str,
    *,
    state: Optional[str] = None,
    percent: Optional[int] = None,
    stage: Optional[str] = None,
    event: Optional[_EventTuple] = None,
    result: Optional[ExportJobResult] = None,
    error: Optional[ExportJobError] = None,
    current_item: Optional[str] = None,
) -> bool:
    """Apply one snapshot update to the job record; return False if the job is gone/canceled.

    ``event`` is ``(level, code, message, context)``; ``stage`` updates the progress
    snapshot (its position in :data:`_STAGES` gives total/completed); ``error`` attaches the
    structured terminal failure (MFX-3.4). A job whose cancel flag is set is finalized to
    ``canceled`` here — the single stage-boundary cancel point. ``current_item`` overrides the
    progress hint (default: the requested target) — a multi-target job names the target in
    flight (MFX-39.1).
    """
    # Honor a cross-instance cancel request before applying this snapshot.
    await asyncio.to_thread(_sync_export_cancel_flag, job_id)
    logged: Optional[ExportJobEvent] = None
    canceled = False
    # Stage closures collected under the lock, recorded after release (IXH-6.6): the
    # metrics registry takes its own lock and must never be entered under _jobs_lock.
    closed_stages: List[tuple] = []
    now = time.monotonic()
    with _jobs_lock:
        rec = _jobs.get(job_id)
        if rec is None:
            return False
        if rec.cancel_requested and rec.state not in _TERMINAL_STATES:
            rec.state = "canceled"
            rec.status = ExportJobStatus(
                job_id=job_id,
                state="canceled",
                percent=rec.status.percent,
                events=rec.status.events,
                progress=rec.status.progress,
                # The canceled rebuild must keep the correlation id (IXH-6.6).
                correlation_id=rec.correlation_id,
            )
            if rec.current_stage and rec.stage_started_monotonic is not None:
                closed_stages.append(
                    (rec.current_stage, (now - rec.stage_started_monotonic) * 1000.0, "canceled")
                )
                rec.current_stage = None
                rec.stage_started_monotonic = None
            canceled = True
        else:
            if state is not None:
                rec.state = state
                rec.status.state = state  # type: ignore[assignment]
            if percent is not None:
                rec.status.percent = percent
            if stage is not None:
                rec.status.progress = ExportJobProgress(
                    phase=stage,  # type: ignore[arg-type]
                    total=len(_STAGES),
                    completed=_STAGES.index(stage),
                    current_item=current_item or rec.request.target_label,
                )
                # Stage transition: close the previous stage's clock (IXH-6.6).
                if stage != rec.current_stage:
                    if rec.current_stage and rec.stage_started_monotonic is not None:
                        closed_stages.append(
                            (
                                rec.current_stage,
                                (now - rec.stage_started_monotonic) * 1000.0,
                                "completed",
                            )
                        )
                    rec.current_stage = stage
                    rec.stage_started_monotonic = now
            if event is not None:
                level, code, message, context = event
                logged = _next_event(rec, level, code, message, context)
                rec.status.events.append(logged)
            if result is not None:
                rec.status.result = result
            if error is not None:
                rec.status.error = error
            # A terminal state closes the in-flight stage under its outcome.
            if (
                state in _TERMINAL_STATES
                and rec.current_stage
                and rec.stage_started_monotonic is not None
            ):
                outcome = "completed" if state == "completed" else state
                closed_stages.append(
                    (rec.current_stage, (now - rec.stage_started_monotonic) * 1000.0, outcome)
                )
                rec.current_stage = None
                rec.stage_started_monotonic = None
            rec.status.correlation_id = rec.correlation_id
            if rec.status.error is not None and not rec.status.error.correlation_id:
                rec.status.error.correlation_id = rec.correlation_id
    # Log outside the lock (logging handlers can block).
    if logged is not None:
        _log_event(job_id, logged)
    for closed_stage, duration_ms, outcome in closed_stages:
        try:
            import_export_metrics.record_stage(
                kind="export", stage=closed_stage, duration_ms=duration_ms, outcome=outcome
            )
        except Exception:  # noqa: BLE001 - metrics must never affect the job
            logger.debug("Failed to record export stage metric", exc_info=True)
    # Mirror the new snapshot to the shared store so any instance can serve polls.
    await asyncio.to_thread(_mirror_export_job, job_id)
    return not canceled


def current_stage(job_id: str) -> Optional[str]:
    """The pipeline stage a job is in now, or ``None`` before its first and after its last."""
    with _jobs_lock:
        rec = _jobs.get(job_id)
        return rec.current_stage if rec is not None else None


async def _fail(job_id: str, code: str, message: str,
                context: Optional[Dict[str, Any]] = None) -> None:
    """Move a job to ``failed`` with one terminal error event and structured error (IXH-6.4).

    The delivery taxonomy fills ``category`` / ``remediation`` / ``retriable``; internal
    codes sanitize ``message`` to a generic sentence plus the correlation id.
    The same ``(code, message, context)`` is recorded as an ``error``-level event and as
    :class:`ExportJobError` on ``status.error`` so a poller can render either surface.

    Also the failure-counter funnel (IXH-6.6): every terminal export failure increments
    ``failures.export.<taxonomy code>.<target>``.
    """
    with _jobs_lock:
        rec = _jobs.get(job_id)
        correlation_id = (rec.correlation_id if rec is not None else None) or job_id
        target = rec.request.target_label if rec is not None else ""
        stage = rec.current_stage if rec is not None else None
    fields = delivery_error_fields(
        code, message, context=context, correlation_id=correlation_id
    )
    error = ExportJobError(**fields)
    try:
        import_export_metrics.record_failure(
            kind="export", code=error.code, adapter_or_target=target, stage=stage
        )
    except Exception:  # noqa: BLE001 - metrics must never affect the job
        logger.debug("Failed to record export failure metric", exc_info=True)
    # Event context may still carry diagnostic detail (status codes, etc.); never put a
    # stringified internal exception into the user-facing structured message.
    event_context = dict(context) if context else {}
    if fields["category"] == "internal" and message and message.strip():
        event_context.setdefault("detail", message.strip()[:500])
    await _publish(
        job_id,
        state="failed",
        event=("error", error.code, error.message, event_context or None),
        error=error,
    )


# ===========================================================================
# EPIC seams (replaced/extended by later roadmap tickets)
# ===========================================================================


def build_validation_events(validation: EmittedArtifactValidation) -> List[_EventTuple]:
    """Translate a **non-failing** emitted-artifact validation into job event tuples (MFX-5.1).

    The failing case (a validator ran and rejected the artifact) is handled by the pipeline as
    a terminal ``EMITTED_ARTIFACT_INVALID`` failure, never here. This builds the log line for
    the three cases the job survives:

    * **passed** — the artifact re-parsed cleanly through its matching MFI import parser;
    * **skipped** — a matching parser exists but its toolchain was unavailable, so the artifact
      was not re-validated (a ``warn``: the export ships without this guarantee);
    * **not applicable** — no validator exists for the format (the sample no-op target); the
      line says the artifact was **not validated** (COA-3.4, #7055).

    Args:
        validation: A validation whose
            :attr:`~app.export_validation.EmittedArtifactValidation.failed` is ``False``.

    Returns:
        A single event tuple ``(level, code, message, context)`` for the job's event log.
    """
    target = validation.target
    if not validation.applicable:
        return [(
            "info",
            "VALIDATION_NOT_APPLICABLE",
            validation.detail
            or f"Apiome has no validator for the {target!r} target, so the artifact was not validated.",
            {"target": target},
        )]
    if not validation.validated:
        return [(
            "warn",
            "VALIDATION_SKIPPED",
            validation.detail
            or f"The emitted {target!r} artifact could not be re-validated in this runtime.",
            {"target": target},
        )]
    return [(
        "info",
        "ARTIFACT_VALIDATED",
        f"The emitted {target!r} artifact re-parsed cleanly through its matching import parser.",
        {"target": target},
    )]


def build_delivery_events(delivery: DeliveryGateReport) -> List[_EventTuple]:
    """Translate a **non-blocking** delivery gate decision into job event tuples (IXH-2.5).

    A blocked delivery is a terminal ``EXPORT_DELIVERY_BLOCKED`` failure handled by the pipeline,
    never here. This logs the decision the job survives so the event log records *why* an artifact
    shipped annotated rather than silently:

    * ``allow`` — one ``info`` line naming the decision;
    * ``allow_with_warning`` — one ``warn`` line per warning reason, each carrying its stable
      reason code, plus the decision line.

    Args:
        delivery: A decision whose :attr:`~app.export_delivery_gate.DeliveryGateReport.blocks_delivery`
            is ``False``.

    Returns:
        Event tuples ``(level, code, message, context)`` for the job's event log.
    """
    events: List[_EventTuple] = [(
        "info",
        "DELIVERY_GATE_DECIDED",
        delivery.message,
        {
            "decision": delivery.decision.value,
            "target": delivery.target,
            "policy_verdict": delivery.policy.verdict,
            "reasons": [reason.code.value for reason in delivery.reasons],
        },
    )]
    for reason in delivery.reasons:
        if reason.severity is not DeliverySeverity.WARNING:
            continue
        events.append((
            "warn",
            reason.code.value,
            reason.message,
            {"dimension": reason.dimension.value, "target": delivery.target},
        ))
    return events


async def _fail_delivery(
    job_id: str,
    delivery: DeliveryGateReport,
    validation: EmittedArtifactValidation,
    target_format: str,
) -> None:
    """Fail a job the delivery gate blocked, with the reasons and the override path (IXH-2.5).

    The taxonomy code is chosen from the *leading* blocking reason so an existing client keeps
    its recovery workflow: a validator rejection stays ``EMITTED_ARTIFACT_INVALID`` (route the
    user to the Verify lenses), while a policy refusal is the new ``EXPORT_DELIVERY_BLOCKED``
    (show the reasons and the waiver path). No artifact is packaged or persisted either way.

    Args:
        job_id: The job to fail.
        delivery: The blocking decision.
        validation: The emitted-artifact validation, for the findings a validator rejection
            carries.
        target_format: The resolved target format key.
    """
    code, message, context = delivery_failure(delivery, validation, target_format)
    await _fail(job_id, code, message, context)


def delivery_failure(
    delivery: DeliveryGateReport,
    validation: EmittedArtifactValidation,
    target_format: str,
) -> Tuple[str, str, Dict[str, Any]]:
    """The ``(code, message, context)`` of a blocked delivery (IXH-2.5).

    Shared by :func:`_fail_delivery` (which fails the job) and a batch export (MFX-39.2), which
    records the same failure on one item instead.

    Args:
        delivery: The blocking decision.
        validation: The emitted-artifact validation, for the findings a validator rejection
            carries.
        target_format: The resolved target format key.

    Returns:
        The taxonomy code, the message, and the structured context.
    """
    blocking = [
        reason for reason in delivery.reasons if reason.severity is DeliverySeverity.BLOCKING
    ]
    invalid_artifact = any(
        reason.dimension is DeliveryDimension.VALIDATION for reason in blocking
    )
    context: Dict[str, Any] = {
        "target": target_format,
        "delivery": delivery.model_dump(mode="json", exclude_none=True),
    }
    if invalid_artifact:
        context.update(
            {
                "errors": validation.errors,
                "findings": [f.model_dump(exclude_none=True) for f in validation.findings],
                "validation": build_validation_report(validation).model_dump(exclude_none=True),
            }
        )
    code = "EMITTED_ARTIFACT_INVALID" if invalid_artifact else "EXPORT_DELIVERY_BLOCKED"
    return code, delivery.message, context



def _source_error_context(exc: ExportSourceError) -> Dict[str, Any]:
    """The ``SOURCE_LOAD_FAILED`` error context for a source that could not be loaded.

    Always the HTTP ``status_code``; for a revision with no source to rebuild (E1-6) also its
    ``source_code`` (``source-not-captured`` / ``source-withheld``) and ``reimport: true``, so a
    job's failure card can offer **Re-import** without parsing the message.

    Args:
        exc: The source-load failure.

    Returns:
        The context bag.
    """
    context: Dict[str, Any] = {"status_code": exc.status_code}
    if exc.code:
        context.update(source_code=exc.code, reimport=True, artifact_id=exc.artifact_id)
    return context

def serialize_file_content(content: Any) -> str:
    """Serialize one emitted file's content to its canonical download string form.

    A structured (``dict``) document is pretty-printed JSON (two-space indent, non-ASCII
    preserved); any other payload (plain text such as a ``.proto`` or GraphQL SDL) is its
    verbatim string form. This is the single source of truth for the emitted bytes: both the
    manifest's :func:`_serialized_size` and the single-file download (MFX-4.1) go through it,
    so the byte count a poller reads in the manifest matches the bytes the download serves.

    Args:
        content: An :class:`~app.emitter.EmittedFile` ``content`` value.

    Returns:
        The serialized document as a string, ready to be UTF-8 encoded for the wire.
    """
    if isinstance(content, dict):
        return json.dumps(content, indent=2, ensure_ascii=False)
    return str(content)


def _serialized_size(content: Any) -> int:
    """Byte size of an emitted file's content as it would be serialized for download."""
    return len(serialize_file_content(content).encode("utf-8"))


def build_result_manifest(result: EmitResult) -> List[ExportJobFile]:
    """Packaging seam (MFX-EPIC-4): reduce an emit result to a download manifest.

    MFX-4.1/4.2 add single-file download and zip bundling on top of the retained
    :class:`~app.emitter.EmitResult`; the job result itself carries only this metadata
    manifest so poll payloads stay small.

    Args:
        result: The emitter's output bundle.

    Returns:
        One :class:`ExportJobFile` per emitted file, in the emitter's (path-sorted) order.
    """
    return [
        ExportJobFile(
            path=f.path,
            media_type=f.media_type,
            size_bytes=_serialized_size(f.content),
            subject=f.subject,
        )
        for f in result.files
    ]


# The media type and in-bundle manifest name for a multi-file zip delivery (MFX-4.2).
BUNDLE_MEDIA_TYPE = "application/zip"
_BUNDLE_MANIFEST_NAME = "manifest.json"
#: The pinned entry timestamp that makes bundle bytes reproducible, shared with the SDK-3.3
#: client kit via :mod:`app.zip_bundle` so the two bundle builders cannot drift apart.
_ZIP_EPOCH = ZIP_EPOCH


def _bundle_manifest_name(result: EmitResult) -> str:
    """The manifest filename to use inside the zip, disambiguated from emitted paths.

    Emitters do not emit a ``manifest.json`` today, but a target could in principle claim
    that path; rather than let the manifest overwrite (or be overwritten by) an emitted
    file, pick a deterministic non-colliding name.
    """
    taken = {f.path for f in result.files}
    if _BUNDLE_MANIFEST_NAME not in taken:
        return _BUNDLE_MANIFEST_NAME
    candidate = "export-manifest.json"
    counter = 1
    while candidate in taken:
        counter += 1
        candidate = f"export-manifest-{counter}.json"
    return candidate


def build_bundle_manifest(
    result: EmitResult,
    target_format: str,
    *,
    manifest_name: str = _BUNDLE_MANIFEST_NAME,
    provenance: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build the ``manifest.json`` document embedded at the root of a zip bundle (MFX-4.2).

    A machine-readable table of contents for the bundle: the resolved target, the bundle's
    primary media type, and one entry per emitted file (path, media type, serialized size,
    Schema Registry subject) — the same per-file metadata the job's poll manifest carries
    (:func:`build_result_manifest`), so a consumer sees identical file facts whether it reads
    the job status or unzips the bundle. The manifest describes the *emitted* files only; it
    never lists itself.

    When ``provenance`` is set (EFP-3.1), the manifest also records the projection snapshot
    hash and the minimum auditable version metadata (emitter/registry/apiome versions, source
    revision, options) that produced the bundle — without retaining unredacted source content.

    Args:
        result: The emitter's output bundle.
        target_format: The resolved target format key (e.g. ``protobuf-3``).
        manifest_name: The manifest's own filename within the bundle (recorded so a reader
            knows which entry to skip); defaults to ``manifest.json``.
        provenance: Optional snapshot + version provenance block for the export job.

    Returns:
        The manifest as a JSON-serializable dict.
    """
    files = build_result_manifest(result)
    manifest: Dict[str, Any] = {
        "target": target_format,
        "media_type": result.media_type,
        "manifest": manifest_name,
        "file_count": len(files),
        "files": [f.model_dump() for f in files],
    }
    if provenance:
        manifest["provenance"] = provenance
    return manifest


def _write_zip_entry(archive: zipfile.ZipFile, name: str, text: str) -> None:
    """Write one UTF-8 text entry to ``archive`` with a pinned timestamp (deterministic bytes)."""
    write_zip_entry(archive, name, text)


def build_export_zip(
    result: EmitResult,
    target_format: str,
    *,
    provenance: Optional[Dict[str, Any]] = None,
) -> bytes:
    """Package a multi-file emit result into a deterministic zip bundle (MFX-4.2).

    The bundle carries every emitted file at its bundle-relative path — each serialized by
    :func:`serialize_file_content`, so its bytes match the size the manifest reported — plus a
    root ``manifest.json`` table of contents (:func:`build_bundle_manifest`). Entries are
    written in the emitter's (path-sorted) order with a pinned timestamp, so the same emit
    result always packages to byte-identical bundle bytes.

    Args:
        result: The emitter's output bundle (typically multi-file, but valid for one file too).
        target_format: The resolved target format key, recorded in the manifest.
        provenance: Optional snapshot + version provenance for the bundle manifest (EFP-3.1).

    Returns:
        The zip archive as raw bytes, ready to serve as ``application/zip``.
    """
    manifest_name = _bundle_manifest_name(result)
    manifest = build_bundle_manifest(
        result, target_format, manifest_name=manifest_name, provenance=provenance
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for emitted in result.files:
            _write_zip_entry(archive, emitted.path, serialize_file_content(emitted.content))
        _write_zip_entry(
            archive, manifest_name, json.dumps(manifest, indent=2, ensure_ascii=False)
        )
    return buffer.getvalue()


def _bundle_filename(target_format: str) -> str:
    """The download filename for a zip bundle, derived from the resolved target format."""
    stem = _download_filename(target_format)
    if stem == "document":  # _download_filename's fallback when the input is unusable
        stem = "export"
    return f"{stem}.zip"


# ---------------------------------------------------------------------------
# Multi-target bundle (MFX-39.1)
# ---------------------------------------------------------------------------

#: Download filename of a multi-target job's combined bundle.
MULTI_TARGET_BUNDLE_FILENAME = "export-multi-target.zip"
#: The ``kind`` a multi-target bundle manifest declares, so a reader can tell it from the
#: single-target ``manifest.json`` (which has no ``kind``).
MULTI_TARGET_MANIFEST_KIND = "multi-target"

_UNSAFE_DIRECTORY_CHARS = re.compile(r"[^A-Za-z0-9._-]+")


def target_directory(target_format: str) -> str:
    """The bundle subdirectory for one target of a multi-target export (MFX-39.1).

    The resolved format key with anything outside ``[A-Za-z0-9._-]`` replaced by ``-`` and
    leading/trailing dots and dashes trimmed, so the name can never escape the bundle root
    (``..``) or carry a path separator.

    Args:
        target_format: The resolved target format key (e.g. ``openapi-3.1``).

    Returns:
        A safe, non-empty directory name (``target`` when nothing usable remains).
    """
    return safe_bundle_segment(target_format, "target")


def safe_bundle_segment(value: Optional[str], fallback: str) -> str:
    """Reduce ``value`` to one safe bundle path segment (MFX-39.1 / MFX-39.2).

    Anything outside ``[A-Za-z0-9._-]`` becomes ``-`` and leading/trailing dots and dashes are
    trimmed, so the segment can never be ``..`` or carry a path separator.

    Args:
        value: The raw name (a format key, a version label, a revision id).
        fallback: The name to use when nothing usable remains.

    Returns:
        A safe, non-empty path segment.
    """
    cleaned = _UNSAFE_DIRECTORY_CHARS.sub("-", value or "").strip(".-")
    return cleaned or fallback


@dataclass
class MultiTargetBundlePart:
    """One target's contribution to a multi-target bundle (MFX-39.1).

    Attributes:
        target: The resolved target format key.
        directory: The bundle subdirectory (:func:`target_directory`).
        emit_result: The target's emitted files.
        fidelity: The target's fidelity envelope (its summary is recorded in the manifest).
        provenance: The target's snapshot + version provenance (:func:`_bundle_provenance`).
    """

    target: str
    directory: str
    emit_result: EmitResult
    fidelity: ExportFidelity
    provenance: Dict[str, Any]


def _part_files(part: MultiTargetBundlePart) -> List[ExportJobFile]:
    """A part's manifest entries at their bundle paths (``<directory>/<path>``)."""
    return [
        f.model_copy(update={"path": f"{part.directory}/{f.path}"})
        for f in build_result_manifest(part.emit_result)
    ]


def build_multi_target_manifest(
    parts: List[MultiTargetBundlePart],
    *,
    artifact: str,
    version_record_id: str,
    version_label: Optional[str],
    rollup: ExportFidelityRollup,
) -> Dict[str, Any]:
    """Build the root ``manifest.json`` of a multi-target bundle (MFX-39.1).

    A table of contents for the combined zip: the source coordinates, one section per target
    (its directory, media type, files at their bundle paths, fidelity tier and preserved share,
    and its snapshot + version provenance), and the merged fidelity rollup. Every emitted file
    lives under a target directory, so the root manifest can never collide with one.

    Args:
        parts: The targets' contributions, in submission order.
        artifact: The exported artifact (project) id.
        version_record_id: The resolved revision id.
        version_label: The resolved revision's label.
        rollup: The merged fidelity summary across the targets.

    Returns:
        The manifest as a JSON-serializable dict.
    """
    sections: List[Dict[str, Any]] = []
    for part in parts:
        files = _part_files(part)
        sections.append(
            {
                "target": part.target,
                "directory": part.directory,
                "media_type": part.emit_result.media_type,
                "file_count": len(files),
                "files": [f.model_dump() for f in files],
                "fidelity": {
                    "tier": part.fidelity.summary.tier.value,
                    "preserved_percent": part.fidelity.summary.preserved_percent,
                },
                "provenance": part.provenance,
            }
        )
    return {
        "kind": MULTI_TARGET_MANIFEST_KIND,
        "manifest": _BUNDLE_MANIFEST_NAME,
        "artifact": artifact,
        "version_record_id": version_record_id,
        "version_label": version_label,
        "target_count": len(parts),
        "file_count": sum(section["file_count"] for section in sections),
        "targets": sections,
        "fidelity_rollup": rollup.model_dump(mode="json"),
    }


def build_multi_target_zip(
    parts: List[MultiTargetBundlePart],
    *,
    artifact: str,
    version_record_id: str,
    version_label: Optional[str],
    rollup: ExportFidelityRollup,
) -> bytes:
    """Package every target of a multi-target export into one deterministic zip (MFX-39.1).

    Each target's files are written under its own subdirectory (``openapi-3.1/openapi.json``,
    ``protobuf-3/widgets.proto``, …), serialized exactly as a single-target download would be,
    followed by the root ``manifest.json`` (:func:`build_multi_target_manifest`). Entries use the
    pinned zip timestamp, so the same inputs always package to byte-identical bytes.

    Args:
        parts: The targets' contributions, in submission order.
        artifact: The exported artifact (project) id.
        version_record_id: The resolved revision id.
        version_label: The resolved revision's label.
        rollup: The merged fidelity summary across the targets.

    Returns:
        The zip archive as raw bytes, ready to serve as ``application/zip``.
    """
    manifest = build_multi_target_manifest(
        parts,
        artifact=artifact,
        version_record_id=version_record_id,
        version_label=version_label,
        rollup=rollup,
    )
    return write_parts_zip(parts, manifest)


def write_parts_zip(parts: List[MultiTargetBundlePart], manifest: Dict[str, Any]) -> bytes:
    """Write bundle parts under their directories plus a root ``manifest.json`` (deterministic).

    Each part's files land at ``<directory>/<path>``, serialized exactly as a single-target
    download would be, followed by ``manifest``. Entries use the pinned zip timestamp, so the
    same inputs always produce byte-identical bytes. Shared by the multi-target bundle
    (MFX-39.1) and the batch archive (MFX-39.2).

    Args:
        parts: The parts to write, in order.
        manifest: The root manifest document.

    Returns:
        The zip archive as raw bytes.
    """
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for part in parts:
            for emitted in part.emit_result.files:
                _write_zip_entry(
                    archive,
                    f"{part.directory}/{emitted.path}",
                    serialize_file_content(emitted.content),
                )
        _write_zip_entry(
            archive, _BUNDLE_MANIFEST_NAME, json.dumps(manifest, indent=2, ensure_ascii=False)
        )
    return buffer.getvalue()


# ===========================================================================
# Shared pipeline steps (single- and multi-target)
# ===========================================================================


def _bundle_provenance(
    snapshot_hash: str,
    source: ExportSource,
    options: Optional[Dict[str, Any]],
    fidelity: ExportFidelity,
) -> Dict[str, Any]:
    """The snapshot + version provenance block a bundle manifest records for one target (EFP-3.1).

    Args:
        snapshot_hash: The target's projection snapshot hash.
        source: The loaded source revision.
        options: The emit options the target ran with (null for defaults).
        fidelity: The target's fidelity envelope (carries the tool versions).

    Returns:
        The JSON-serializable provenance dict — never any source content.
    """
    return {
        "snapshot_hash": snapshot_hash,
        "version_record_id": source.version_record_id,
        "version_label": source.version_label,
        "options": options,
        "emitter_version": fidelity.projection.target.emitter_version,
        "registry_version": fidelity.projection.target.registry_version,
        "apiome_version": fidelity.projection.target.apiome_version,
    }


async def _gate_delivery(
    *,
    tenant_id: str,
    tenant_slug: str,
    source: ExportSource,
    source_lint: Any,
    target_format: str,
    fidelity: ExportFidelity,
    validation_report: EmittedValidationReport,
) -> DeliveryGateReport:
    """Run the delivery gate for one target and trend its grade (IXH-2.5 / IXH-2.7).

    The quality-rank observation is recorded before the caller branches on a block, so a refused
    delivery is trended too. Both calls block on the DB driver, so they run off-thread.

    Args:
        tenant_id: The authenticated tenant id.
        tenant_slug: The tenant slug (policy + waiver lookup).
        source: The loaded source revision.
        source_lint: The source's lint report (:func:`lint_delivery_source`), computed once per
            job because it depends only on the source.
        target_format: The resolved target format key.
        fidelity: The target's fidelity envelope (projected preserved share).
        validation_report: The target's emitted-artifact validation report.

    Returns:
        The delivery decision for this target.
    """
    target_key = fidelity.target.key or target_format
    delivery = await asyncio.to_thread(
        evaluate_delivery,
        tenant_id=tenant_id,
        tenant_slug=tenant_slug,
        target_format=target_format,
        target_key=target_key,
        version_record_id=source.version_record_id,
        validation=validation_report,
        lint=source_lint,
        preserved_percent=fidelity.summary.preserved_percent,
    )
    # Append the delivery grade to the quality-rank series (IXH-2.7); best-effort by contract.
    await asyncio.to_thread(
        observe_delivery,
        delivery,
        tenant_id=tenant_id,
        lint=source_lint,
        adapter_key=target_key,
        project_id=source.artifact_id,
        version_record_id=source.version_record_id,
    )
    return delivery


async def _persist_download(
    job_id: str,
    tenant_slug: str,
    build_download: Callable[[], ExportDownloadArtifact],
    expires_at_ms: Optional[int],
) -> Optional[Tuple[ExportDownloadArtifact, Any]]:
    """Materialize delivery bytes and persist them to the shared store (IXH-6.1).

    Every instance serves the download from this store, so a size-cap, store, or
    materialization failure fails the job rather than completing it with an undeliverable
    artifact. On success the store's content digest is stamped onto the download.

    Args:
        job_id: The job the artifact belongs to.
        tenant_slug: The owning tenant slug.
        build_download: Builds the download (filename, media type, body); called inside the
            failure guard so a packaging fault fails the job like a store fault.
        expires_at_ms: The retention deadline (MFX-4.3), or ``None`` for no expiry.

    Returns:
        ``(download, stored record)``, or ``None`` when packaging/persisting failed and the job
        has already been moved to ``failed``.
    """
    from .export_artifact_store import (
        ExportArtifactStoreNotConfigured,
        ExportArtifactTooLarge,
        body_as_bytes,
        put_export_artifact,
    )

    try:
        download = build_download()
        stored = await asyncio.to_thread(
            put_export_artifact,
            job_id=job_id,
            tenant_slug=tenant_slug,
            body=body_as_bytes(download.body),
            media_type=download.media_type,
            filename=download.filename,
            expires_at_ms=expires_at_ms,
        )
    except ExportArtifactTooLarge as exc:
        await _fail(
            job_id,
            "EXPORT_ARTIFACT_TOO_LARGE",
            str(exc),
            {"size_bytes": exc.size_bytes, "max_bytes": exc.max_bytes},
        )
        return None
    except ExportArtifactStoreNotConfigured as exc:
        await _fail(
            job_id,
            "EXPORT_ARTIFACT_STORE_UNAVAILABLE",
            str(exc),
            {"size_bytes": exc.size_bytes, "db_max_bytes": exc.db_max_bytes},
        )
        return None
    except Exception as exc:  # noqa: BLE001 - persist failure must fail the job, not hang
        logger.exception("Failed to persist export artifact job=%s", job_id)
        await _fail(
            job_id,
            "EXPORT_ARTIFACT_PERSIST_FAILED",
            f"Failed to persist the export artifact for download: {exc}",
            None,
        )
        return None
    download.content_sha256 = stored.content_sha256
    with _jobs_lock:
        rec = _jobs.get(job_id)
        if rec is not None:
            rec.artifact_ref = export_artifact_ref(tenant_slug, job_id, stored)
    return download, stored


def export_artifact_ref(tenant_slug: str, job_id: str, stored: Any = None) -> str:
    """The reference a finished export job keeps to its artifact (its ``result_ref``, JOB-1.14).

    Args:
        tenant_slug: The job's tenant.
        job_id: The job.
        stored: The persisted artifact record, when at hand.

    Returns:
        The object's URI when the bytes are in object storage, else
        ``export-artifact:<tenant>/<job>`` — the artifact store's row for the job, which the
        download route reads either way.
    """
    uri = getattr(stored, "storage_uri", None)
    return str(uri) if uri else f"export-artifact:{tenant_slug}/{job_id}"


def _attest_delivery(
    delivery: DeliveryGateReport,
    *,
    job_id: str,
    tenant_id: str,
    tenant_slug: str,
    source: ExportSource,
    target_format: str,
    snapshot_hash: str,
    options: Optional[Dict[str, Any]],
    fidelity: ExportFidelity,
    validation_report: EmittedValidationReport,
    download: ExportDownloadArtifact,
    stored: Any,
    files: List[str],
) -> DeliveryGateReport:
    """Attach the signed delivery attestation for one target's delivery (IXH-2.5).

    The statement's subject is the exact bytes the download route serves — the target's own
    document or bundle, or, for a multi-target job, the combined bundle (``files`` then names
    the target's entries inside it).

    Args:
        delivery: The target's allowed delivery decision.
        job_id: The job id.
        tenant_id: The tenant id.
        tenant_slug: The tenant slug.
        source: The loaded source revision.
        target_format: The resolved target format key.
        snapshot_hash: The target's projection snapshot hash.
        options: The emit options the target ran with.
        fidelity: The target's fidelity envelope (tool versions).
        validation_report: The target's validation report (validator tool version).
        download: The served download (filename + media type).
        stored: The persisted artifact record (digest + size).
        files: The emitted file paths the attestation lists.

    Returns:
        The decision carrying its attestation (see :func:`build_delivery_attestation`).
    """
    from .export_artifact_store import content_sha256_hex_only

    return build_delivery_attestation(
        delivery,
        tenant_id=tenant_id,
        delivery={
            "jobId": job_id,
            "tenantSlug": tenant_slug,
            "artifactId": source.artifact_id,
            "versionRecordId": source.version_record_id,
            "versionLabel": source.version_label,
            "target": target_format,
            "snapshotHash": snapshot_hash,
            "options": options,
            "downloadPath": _download_path(tenant_slug, job_id),
        },
        artifact={
            "filename": download.filename,
            # Plain hex, not the ``sha256:`` prefixed store form: an in-toto subject digest
            # is the bare value a consumer gets from ``sha256sum`` on the downloaded file.
            "contentSha256": content_sha256_hex_only(stored.content_sha256),
            "sizeBytes": stored.size_bytes,
            "mediaType": download.media_type,
            "files": files,
        },
        tools=delivery_tool_versions(
            target_format=target_format,
            emitter_version=fidelity.projection.target.emitter_version,
            registry_version=fidelity.projection.target.registry_version,
            apiome_version=fidelity.projection.target.apiome_version,
            validation=validation_report,
        ),
    )


def _attestation_event(
    delivery: DeliveryGateReport, stored: Any, *, target: Optional[str] = None
) -> Optional[_EventTuple]:
    """The ``DELIVERY_ATTESTED`` event for an attested delivery, or ``None`` when unattested.

    Args:
        delivery: The decision after :func:`_attest_delivery`.
        stored: The persisted artifact record (digest).
        target: The target format key, recorded in the context for a multi-target job.

    Returns:
        The event tuple, or ``None`` when no attestation could be built.
    """
    from .export_artifact_store import content_sha256_hex_only

    if delivery.attestation is None:
        return None
    context: Dict[str, Any] = {
        "predicate_type": delivery.attestation.predicate_type,
        "signed": delivery.attestation.signed,
        "content_sha256": content_sha256_hex_only(stored.content_sha256),
    }
    if target is not None:
        context["target"] = target
    return (
        "info",
        "DELIVERY_ATTESTED",
        "Attached a signed delivery attestation to the artifact."
        if delivery.attestation.signed
        else "Attached an unsigned delivery attestation (no signing secret is "
        "configured on this server).",
        context,
    )


# ===========================================================================
# Pipeline
# ===========================================================================


async def _drive_export_job(job_id: str) -> None:
    """Drive a job to a terminal state, then record its IXH-6.6 job metrics.

    It runs in the worker, so the submitting request's contextvars are **not** carried
    here — the correlation id from the job payload is bound explicitly, which is the
    contract the correlation tests pin. The wrapper (not the pipeline) owns the
    whole-job wall clock and the terminal metrics because every path exits through it.
    """
    with _jobs_lock:
        rec = _jobs.get(job_id)
        if rec is not None:
            rec.started_monotonic = time.monotonic()
            correlation_id = rec.correlation_id
        else:
            correlation_id = None
    bind_contextvars(request_id=correlation_id, export_job_id=job_id)
    if rec is not None and rec.request.is_batch:
        # Imported here: the batch driver builds on this module's pipeline helpers.
        from .export_batch import drive_batch_job_inner

        pipeline = drive_batch_job_inner(job_id)
    elif rec is not None and rec.request.is_multi_target:
        pipeline = _drive_multi_target_job_inner(job_id)
    else:
        pipeline = _drive_export_job_inner(job_id)
    timeout = export_job_timeout_seconds()
    # Exports read whole versions: their statements run under the long ceiling, not the 30 s
    # request one (DBP-1.2, #7185). The task wait_for starts inherits it, as do its to_thread calls.
    with long_statements():
        try:
            await asyncio.wait_for(pipeline, timeout=timeout)
        except asyncio.TimeoutError:
            await _fail_timed_out(job_id, timeout)
        finally:
            _record_terminal_export_metrics(job_id)
        await _deliver_completed_job(job_id)


async def _deliver_completed_job(job_id: str) -> None:
    """Deliver a completed job with the delivery profiles it was submitted with (MFX-38.4).

    Runs after the job is terminal, outside the job's wall-clock cap. Each profile is delivered in
    turn through :func:`app.export_delivery_profile_routes.deliver_with_profile` — the same path as
    ``POST …/jobs/{job_id}/deliveries`` — and adds one event to the job: ``EXPORT_DELIVERED``, or
    ``EXPORT_DELIVERY_FAILED`` with the channel's ``errorCode`` (or the refusal's code when the delivery
    could not start). A delivery never changes the job's state, and one failing never stops the next.

    Delivers once (JOB-1.14): a profile the job already has a delivery event or a delivery attempt
    for — a second run of the job after its worker stopped — is skipped.

    Args:
        job_id: The job, just finished.
    """
    with _jobs_lock:
        rec = _jobs.get(job_id)
        if rec is None or rec.state != "completed" or not rec.request.delivery_profiles:
            return
        if rec.request.dry_run or rec.auth_data is None:
            return
        tenant_slug, tenant_id = rec.tenant_slug, rec.tenant_id
        profile_ids = list(rec.request.delivery_profiles)
        auth_data = dict(rec.auth_data)
        events = list(rec.status.events)
    done = _delivered_profiles(events) | await asyncio.to_thread(_attempted_profiles, tenant_id, job_id)
    # Imported here: the delivery routes build on this module.
    from .export_delivery_profile_routes import deliver_with_profile

    for profile_id in profile_ids:
        if profile_id in done:
            continue
        context: Dict[str, Any] = {"profile_id": profile_id}
        try:
            attempt = await deliver_with_profile(tenant_slug, tenant_id, job_id, profile_id, auth_data)
        except HTTPException as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
            context.update(status_code=exc.status_code, error_code=detail.get("code"))
            message = str(detail.get("message") or "; ".join(detail.get("errors") or []) or "refused")
            await _publish(job_id, event=("error", "EXPORT_DELIVERY_FAILED",
                                          f"Delivery with profile {profile_id} could not start: {message}",
                                          context))
            continue
        except Exception:  # noqa: BLE001 - one broken delivery must not stop the next
            logger.warning("Export delivery with profile %s failed for job %s", profile_id, job_id, exc_info=True)
            context["error_code"] = "export-delivery-profile-internal-error"
            await _publish(job_id, event=("error", "EXPORT_DELIVERY_FAILED",
                                          f"Delivery with profile {profile_id} failed unexpectedly.", context))
            continue
        context.update(channel=attempt.channel, run_id=attempt.run_id, status=attempt.status,
                       outcome=attempt.outcome, profile_name=attempt.profile_name,
                       destination=attempt.destination, error_code=attempt.error_code)
        if attempt.outcome == "failed":
            await _publish(job_id, event=("error", "EXPORT_DELIVERY_FAILED",
                                          f"Delivery with profile {attempt.profile_name!r} failed: "
                                          f"{attempt.error_message or attempt.error_code}", context))
        else:
            await _publish(job_id, event=("info", "EXPORT_DELIVERED",
                                          f"Delivered with profile {attempt.profile_name!r} to "
                                          f"{attempt.destination} ({attempt.status}).", context))


#: Job events that record one delivery with a profile (``context.profile_id``).
_DELIVERY_EVENT_CODES = frozenset({"EXPORT_DELIVERED", "EXPORT_DELIVERY_FAILED"})


def _delivered_profiles(events: List[ExportJobEvent]) -> set:
    """The profiles a job's events say it was already delivered with (or tried to be).

    Args:
        events: The job's events.

    Returns:
        Profile ids.
    """
    return {
        str((event.context or {}).get("profile_id"))
        for event in events
        if event.code in _DELIVERY_EVENT_CODES and (event.context or {}).get("profile_id")
    }


def _attempted_profiles(tenant_id: str, job_id: str) -> set:
    """The profiles the delivery tables already hold an attempt of this job for (blocking).

    Covers a delivery that started but whose job event was never written (the worker stopped in
    between). Best-effort: an unreadable table answers an empty set.

    Args:
        tenant_id: The job's tenant.
        job_id: The job.

    Returns:
        Profile ids.
    """
    try:
        from .database import db

        rows = db.list_export_delivery_attempts(tenant_id, job_id=job_id, limit=500)
    except Exception:  # noqa: BLE001 - the job's own events still guard against a repeat
        logger.debug("Could not read the delivery attempts of export job %s", job_id, exc_info=True)
        return set()
    return {str(row["delivery_profile_id"]) for row in rows or [] if row.get("delivery_profile_id")}


async def _fail_timed_out(job_id: str, timeout: Optional[float]) -> None:
    """Fail a job that outran the wall-clock cap (X5): ``EXPORT_JOB_TIMED_OUT``, naming the limit.

    The pipeline coroutine has been cancelled at its current ``await``; a stage already running
    in a worker thread finishes there, but nothing reads its result.

    Args:
        job_id: The job.
        timeout: The cap that elapsed, in seconds.
    """
    seconds = int(timeout or 0)
    with _jobs_lock:
        rec = _jobs.get(job_id)
        if rec is None or rec.state in _TERMINAL_STATES:
            return
    await _fail(
        job_id,
        "EXPORT_JOB_TIMED_OUT",
        f"The export ran longer than {seconds} seconds, the most one export job may run "
        "(APIOME_EXPORT_JOB_TIMEOUT_SECONDS), and was stopped.",
        {"timeout_seconds": seconds},
    )


def _record_terminal_export_metrics(job_id: str) -> None:
    """Record the terminal job total for one export (best-effort)."""
    try:
        with _jobs_lock:
            rec = _jobs.get(job_id)
            if rec is None:
                return
            state = rec.state
            target = rec.request.target_label
            started = rec.started_monotonic
            result = rec.status.result
        if state == "completed":
            outcome = "completed"
        elif state == "canceled":
            outcome = "canceled"
        else:
            outcome = "failed"
        bytes_out: Optional[int] = None
        files = getattr(result, "files", None) if result is not None else None
        if files:
            bytes_out = sum(int(getattr(f, "size_bytes", 0) or 0) for f in files)
        duration_ms = (time.monotonic() - started) * 1000.0 if started else None
        import_export_metrics.record_job(
            kind="export",
            adapter_or_target=target,
            format_key=target,
            outcome=outcome,
            duration_ms=duration_ms,
            bytes_out=bytes_out,
        )
        # X8 (#6229): the whole-job duration histogram and the failure-rate alert window.
        export_job_health.observe(outcome=outcome, duration_ms=duration_ms)
    except Exception:  # noqa: BLE001 - metrics must never affect the job
        logger.debug("Failed to record terminal export metrics", exc_info=True)


async def _load_job_source(
    job_id: str, request: ExportJobStartRequest, tenant_id: str
) -> Optional[Tuple[ExportSource, Optional[ExportOverlayReport]]]:
    """Load a single-source job's canonical model and apply its overlays (GVM-4.2).

    Both blocking steps run off-thread. A failure fails the job (``SOURCE_LOAD_FAILED``, or the
    overlay error's own code) and returns ``None``.

    Args:
        job_id: The job being driven.
        request: Its submitted request (``artifact`` / ``version`` / ``overlays``).
        tenant_id: The authenticated tenant id.

    Returns:
        ``(source, overlay_report)`` — the post-overlay source and what the overlays did (``None``
        without overlays) — or ``None`` when the job was failed.
    """
    try:
        source: ExportSource = await asyncio.to_thread(
            load_export_source, tenant_id, request.artifact, request.version
        )
    except ExportSourceError as exc:
        await _fail(job_id, "SOURCE_LOAD_FAILED", str(exc), _source_error_context(exc))
        return None
    # MFX-46.1: the export history names the source, not just its id.
    with _jobs_lock:
        rec = _jobs.get(job_id)
        if rec is not None:
            rec.source_name = source.api.title or source.api.identity.name or None
    try:
        # GVM-4.3: the revision's stored chain first, then the request's inline overlays.
        return await asyncio.to_thread(
            version_overlay_store.resolve_for_export,
            tenant_id,
            source,
            request.overlays,
            apply_stored=request.apply_stored_overlays,
        )
    except ExportOverlayError as exc:
        await _fail(job_id, exc.code, str(exc), {"status_code": exc.status_code})
        return None


async def _publish_overlay_events(job_id: str, report: Optional[ExportOverlayReport]) -> bool:
    """Publish the overlay summary and one warning per overlay finding; False once canceled."""
    for event in overlay_events(report):
        if not await _publish(job_id, event=event):
            return False
    return True


async def _drive_export_job_inner(job_id: str) -> None:
    """Run one export job through the pipeline, publishing progress after each stage.

    Every blocking stage (DB-backed source load, fidelity walk, emit) runs in a worker
    thread; the cancel flag is honoured at each stage boundary via :func:`_publish`.
    Any fault is converted to a terminal ``failed`` status — this task never raises.
    """
    with _jobs_lock:
        rec = _jobs.get(job_id)
        if rec is None:
            return
        request = rec.request
        tenant_id = rec.tenant_id
        tenant_slug = rec.tenant_slug

    try:
        if not await _publish(
            job_id,
            state="running",
            percent=_STAGE_PERCENT["loading-source"],
            stage="loading-source",
            event=(
                "info",
                "EXPORT_STARTED",
                f"Export to {request.target!r} started"
                + (" (dry-run: fidelity report only)" if request.dry_run else ""),
                {"artifact": request.artifact, "target": request.target,
                 "dry_run": request.dry_run},
            ),
        ):
            return

        # --- Stage 1: load the source canonical model (DB-bound), then its overlays --
        loaded = await _load_job_source(job_id, request, tenant_id)
        if loaded is None:
            return
        source, overlay_report = loaded

        if not await _publish(
            job_id,
            percent=_STAGE_PERCENT["analyzing-fidelity"],
            stage="analyzing-fidelity",
            event=(
                "info",
                "SOURCE_LOADED",
                f"Loaded revision {source.version_record_id} "
                f"(version {source.version_label or 'latest'}) of artifact {source.artifact_id}",
                {"version_record_id": source.version_record_id,
                 "version_label": source.version_label},
            ),
        ):
            return
        if not await _publish_overlay_events(job_id, overlay_report):
            return

        # --- Stage 2: fidelity envelope (pure CPU; same builder as /export/preview) -
        try:
            emitter_cls = type(resolve_emitter(request.target))
            target_format = resolve_emit_format(request.target)
        except ExportError as exc:
            # The submit path validates the target, but the registry is re-consulted
            # here; a mid-flight registry change must fail the job, not crash the task.
            await _fail(job_id, "UNSUPPORTED_TARGET", str(exc),
                        {"status_code": exc.status_code})
            return

        fidelity: ExportFidelity = await asyncio.to_thread(
            build_export_fidelity,
            source.api,
            emitter_cls,
            min_severity=request.min_severity,
            options=request.options,
        )
        # --- Stale-acknowledgement gate (EFP-2.1) ------------------------------------
        # The snapshot hash folds source content, target, normalized options, and the
        # emitter/registry versions; if the caller acknowledged a different snapshot than
        # the one these inputs produce, the acknowledgement no longer describes what would
        # be generated — reject with a structured error so the caller re-previews.
        snapshot_hash = fidelity.projection.manifest_hash
        if (
            request.acknowledged_snapshot is not None
            and request.acknowledged_snapshot != snapshot_hash
        ):
            projection_telemetry.record("stale_acknowledgement")
            await _fail(
                job_id,
                "STALE_PREVIEW",
                "The acknowledged preview snapshot no longer matches this export's inputs "
                "(the source revision, options, emitter, or capability registry changed). "
                "Request a new preview and acknowledge the current snapshot.",
                {
                    "acknowledged_snapshot": request.acknowledged_snapshot,
                    "current_snapshot": snapshot_hash,
                },
            )
            return

        # Classify the conversion off the envelope's report (MFX-3.3), so the job's guard and
        # the /preview guard agree and the pre-flight gate can refuse a severe conversion.
        guard: TranscodeGuard = classify_transcode(
            source.api, emitter_cls, report=fidelity.report
        )

        if not await _publish(
            job_id,
            event=(
                "info",
                "FIDELITY_COMPUTED",
                f"Fidelity: {fidelity.summary.tier.value}, "
                f"{fidelity.summary.preserved_percent}% preserved "
                f"({fidelity.summary.total} constructs); transcode guard: {guard.verdict.value}",
                {"tier": fidelity.summary.tier.value,
                 "preserved_percent": fidelity.summary.preserved_percent,
                 "guard": guard.verdict.value},
            ),
        ):
            return

        # --- Dry-run gate: report only, no artifact ---------------------------------
        if request.dry_run:
            result = ExportJobResult(
                artifact=source.artifact_id,
                overlay=overlay_report,
                version_record_id=source.version_record_id,
                version_label=source.version_label,
                target=target_format,
                dry_run=True,
                snapshot_hash=snapshot_hash,
                options=request.options,
                fidelity=fidelity,
                guard=guard,
                files=[],
                media_type=None,
            )
            await _publish(
                job_id,
                state="completed",
                percent=100,
                result=result,
                event=("info", "DRY_RUN_COMPLETED",
                       "Dry-run finished: fidelity report attached, no artifact emitted.",
                       None),
            )
            return

        # --- Transcode guard gate (MFX-3.3): a severe conversion needs explicit confirmation ---
        if guard.requires_confirmation and not request.confirm:
            await _fail(
                job_id,
                "TRANSCODE_CONFIRMATION_REQUIRED",
                guard.message,
                {"verdict": guard.verdict.value,
                 "reasons": guard.reasons,
                 "preserved_percent": guard.preserved_percent},
            )
            return

        # --- Stage 3: emit through the Emitter SPI ----------------------------------
        if not await _publish(job_id, percent=_STAGE_PERCENT["emitting"], stage="emitting"):
            return
        try:
            emit_result: EmitResult = await asyncio.to_thread(
                emit_canonical,
                source.api,
                request.target,
                opts=request.options,
                persistence=ExportPersistenceContext(
                    tenant_id=tenant_id, artifact_id=source.artifact_id
                ),
            )
        except ExportError as exc:
            await _fail(job_id, "EMIT_FAILED", str(exc), {"status_code": exc.status_code})
            return

        if not emit_result.files:
            await _fail(
                job_id,
                "EMPTY_EMIT",
                f"Target {request.target!r} produced no document for this source.",
                None,
            )
            return

        if not await _publish(
            job_id,
            percent=_STAGE_PERCENT["validating"],
            stage="validating",
            event=("info", "EMITTED",
                   f"Emitted {len(emit_result.files)} file(s)",
                   {"files": [f.path for f in emit_result.files]}),
        ):
            return

        # --- Stage 4: validate the emitted artifact (MFX-5.1) -----------------------
        # Feed the emitted output back through its matching MFI import parser: a buggy emitter
        # that produced illegal output is caught here and fails the job before delivery. A
        # format whose parser needs an unavailable toolchain is reported skipped (not failed).
        validation = await validate_emitted_artifact(
            target_format, emit_result, api=source.api, options=request.options
        )
        validation_report = build_validation_report(validation)

        # --- Stage 4b: the delivery gate (IXH-2.5) ----------------------------------
        # One decision over four dimensions — the emitted-validation verdict, the *source's*
        # lint grade, the projected fidelity floor, and the tenant's export policy. It runs
        # before packaging, so a blocked delivery never materializes artifact bytes and its
        # download route has nothing to serve.
        source_lint = await asyncio.to_thread(
            lint_delivery_source,
            source.api,
            tenant_id=tenant_id,
            project_id=source.artifact_id,
        )
        delivery = await _gate_delivery(
            tenant_id=tenant_id,
            tenant_slug=tenant_slug,
            source=source,
            source_lint=source_lint,
            target_format=target_format,
            fidelity=fidelity,
            validation_report=validation_report,
        )
        if delivery.blocks_delivery:
            await _fail_delivery(job_id, delivery, validation, target_format)
            return
        for level, code, message, context in build_validation_events(validation):
            if not await _publish(job_id, event=(level, code, message, context)):
                return
        for level, code, message, context in build_delivery_events(delivery):
            if not await _publish(job_id, event=(level, code, message, context)):
                return

        # --- Stage 5: packaging seam (MFX-EPIC-4) -----------------------------------
        if not await _publish(job_id, percent=_STAGE_PERCENT["packaging"], stage="packaging"):
            return
        manifest = build_result_manifest(emit_result)
        bundle_provenance = _bundle_provenance(snapshot_hash, source, request.options, fidelity)

        # Keep the artifact under a temp-retention window (MFX-4.3): compute the expiry once
        # so the stored row and the poller-facing result advertise the same deadline.
        artifact_expires_at = _artifact_expiry_from(_now_ms())

        # Materialize delivery bytes and persist to the shared artifact store (IXH-6.1) so any
        # instance can serve the download. Fail the job on size-cap / store errors
        # rather than completing with an undeliverable artifact.
        persisted = await _persist_download(
            job_id,
            tenant_slug,
            lambda: _materialize_download_artifact(
                emit_result,
                target_format=target_format,
                bundle_provenance=bundle_provenance,
            ),
            artifact_expires_at,
        )
        if persisted is None:
            return
        download, stored = persisted

        # The artifact now exists and has a content digest, so the delivery can be attested to
        # (IXH-2.5): the statement names the exact bytes the download route will serve.
        delivery = _attest_delivery(
            delivery,
            job_id=job_id,
            tenant_id=tenant_id,
            tenant_slug=tenant_slug,
            source=source,
            target_format=target_format,
            snapshot_hash=snapshot_hash,
            options=request.options,
            fidelity=fidelity,
            validation_report=validation_report,
            download=download,
            stored=stored,
            files=[f.path for f in emit_result.files],
        )
        attested = _attestation_event(delivery, stored)
        if attested is not None and not await _publish(job_id, event=attested):
            return

        result = ExportJobResult(
            artifact=source.artifact_id,
            overlay=overlay_report,
            version_record_id=source.version_record_id,
            version_label=source.version_label,
            target=target_format,
            dry_run=False,
            snapshot_hash=snapshot_hash,
            options=request.options,
            fidelity=fidelity,
            guard=guard,
            validation=validation_report,
            delivery=delivery,
            files=manifest,
            media_type=emit_result.media_type,
            download_path=_download_path(tenant_slug, job_id),
            download_expires_at=artifact_expires_at,
        )

        await _publish(
            job_id,
            state="completed",
            percent=100,
            result=result,
            event=("info", "EXPORT_COMPLETED",
                   f"Export to {target_format!r} completed "
                   f"({len(manifest)} file(s), {sum(f.size_bytes for f in manifest)} bytes)",
                   None),
        )
    except Exception as exc:  # noqa: BLE001 - a background task must never raise
        logger.exception("export job crashed job=%s", job_id)
        await _fail(job_id, "EXPORT_EXCEPTION", str(exc), None)


# Percent bands of a multi-target job (MFX-39.1): every target's fidelity walk shares
# 30–50%, every target's emit + validate shares 50–90%, so percent only ever rises.
_MULTI_FIDELITY_BAND = (30, 50)
_MULTI_EMIT_BAND = (50, 90)


def _band_percent(band: Tuple[int, int], step: int, steps: int) -> int:
    """The percent for sub-step ``step`` of ``steps`` within ``band`` (start inclusive)."""
    low, high = band
    return low + ((high - low) * step) // max(steps, 1)


@dataclass
class _PlannedTarget:
    """One target of a multi-target job as it moves through the pipeline (MFX-39.1)."""

    spec: ExportJobTargetSpec
    target_format: str
    directory: str
    fidelity: ExportFidelity
    guard: TranscodeGuard
    snapshot_hash: str
    emit_result: Optional[EmitResult] = None
    validation_report: Optional[EmittedValidationReport] = None
    delivery: Optional[DeliveryGateReport] = None


def _target_result(planned: _PlannedTarget, files: List[ExportJobFile]) -> ExportJobTargetResult:
    """The poll-payload view of one planned target (MFX-39.1)."""
    return ExportJobTargetResult(
        target=planned.target_format,
        directory=planned.directory,
        snapshot_hash=planned.snapshot_hash,
        options=planned.spec.options,
        fidelity=planned.fidelity,
        guard=planned.guard,
        validation=planned.validation_report,
        delivery=planned.delivery,
        files=files,
        media_type=planned.emit_result.media_type if planned.emit_result else None,
    )


async def _drive_multi_target_job_inner(job_id: str) -> None:
    """Run one multi-target export job (MFX-39.1): one source version → N targets, one bundle.

    The source loads once. Then, in two passes:

    1. **plan** — for every target: resolve it, compute its fidelity envelope, check its
       acknowledged snapshot (EFP-2.1), and classify its transcode guard. A dry-run completes
       here with every target's report plus the merged rollup. Otherwise a severe conversion on
       *any* target fails the job (``TRANSCODE_CONFIRMATION_REQUIRED``) unless ``confirm`` was
       set — before anything is emitted;
    2. **emit** — for every target: emit, re-parse (MFX-5.1), and run the delivery gate
       (IXH-2.5).

    The job is all-or-nothing: the first target that fails any step fails the whole job, with
    ``target`` in the error context, and no bundle is stored. Once every target passes, their
    files are packaged into one zip (per-target subdirectories + root manifest), persisted for
    download, and each target's delivery is attested against the combined bundle's digest.

    Any fault is converted to a terminal ``failed`` status — this task never raises.
    """
    with _jobs_lock:
        rec = _jobs.get(job_id)
        if rec is None:
            return
        request = rec.request
        tenant_id = rec.tenant_id
        tenant_slug = rec.tenant_slug
    specs = request.targets or []
    count = len(specs)

    try:
        if not await _publish(
            job_id,
            state="running",
            percent=_STAGE_PERCENT["loading-source"],
            stage="loading-source",
            event=(
                "info",
                "EXPORT_STARTED",
                f"Export to {count} targets ({request.target_label}) started"
                + (" (dry-run: fidelity reports only)" if request.dry_run else ""),
                {"artifact": request.artifact,
                 "targets": [spec.target for spec in specs],
                 "dry_run": request.dry_run},
            ),
        ):
            return

        loaded = await _load_job_source(job_id, request, tenant_id)
        if loaded is None:
            return
        source, overlay_report = loaded

        if not await _publish(
            job_id,
            event=(
                "info",
                "SOURCE_LOADED",
                f"Loaded revision {source.version_record_id} "
                f"(version {source.version_label or 'latest'}) of artifact {source.artifact_id}",
                {"version_record_id": source.version_record_id,
                 "version_label": source.version_label},
            ),
        ):
            return
        if not await _publish_overlay_events(job_id, overlay_report):
            return

        # --- Pass 1: plan every target (fidelity, stale check, guard) ---------------
        planned: List[_PlannedTarget] = []
        for index, spec in enumerate(specs):
            try:
                emitter_cls = type(resolve_emitter(spec.target))
                target_format = resolve_emit_format(spec.target)
            except ExportError as exc:
                await _fail(job_id, "UNSUPPORTED_TARGET", str(exc),
                            {"status_code": exc.status_code, "target": spec.target})
                return
            if not await _publish(
                job_id,
                percent=_band_percent(_MULTI_FIDELITY_BAND, index, count),
                stage="analyzing-fidelity",
                current_item=f"{target_format} ({index + 1}/{count})",
            ):
                return
            fidelity: ExportFidelity = await asyncio.to_thread(
                build_export_fidelity,
                source.api,
                emitter_cls,
                min_severity=request.min_severity,
                options=spec.options,
            )
            snapshot_hash = fidelity.projection.manifest_hash
            if (
                spec.acknowledged_snapshot is not None
                and spec.acknowledged_snapshot != snapshot_hash
            ):
                projection_telemetry.record("stale_acknowledgement")
                await _fail(
                    job_id,
                    "STALE_PREVIEW",
                    f"The acknowledged preview snapshot for target {target_format!r} no longer "
                    "matches this export's inputs (the source revision, options, emitter, or "
                    "capability registry changed). Request a new preview and acknowledge the "
                    "current snapshot.",
                    {
                        "target": target_format,
                        "acknowledged_snapshot": spec.acknowledged_snapshot,
                        "current_snapshot": snapshot_hash,
                    },
                )
                return
            guard: TranscodeGuard = classify_transcode(
                source.api, emitter_cls, report=fidelity.report
            )
            if not await _publish(
                job_id,
                event=(
                    "info",
                    "FIDELITY_COMPUTED",
                    f"Fidelity for {target_format!r}: {fidelity.summary.tier.value}, "
                    f"{fidelity.summary.preserved_percent}% preserved "
                    f"({fidelity.summary.total} constructs); transcode guard: "
                    f"{guard.verdict.value}",
                    {"target": target_format,
                     "tier": fidelity.summary.tier.value,
                     "preserved_percent": fidelity.summary.preserved_percent,
                     "guard": guard.verdict.value},
                ),
            ):
                return
            planned.append(
                _PlannedTarget(
                    spec=spec,
                    target_format=target_format,
                    directory=target_directory(target_format),
                    fidelity=fidelity,
                    guard=guard,
                    snapshot_hash=snapshot_hash,
                )
            )

        rollup = build_fidelity_rollup(
            [(p.target_format, p.fidelity, p.guard) for p in planned]
        )

        if request.dry_run:
            await _publish(
                job_id,
                state="completed",
                percent=100,
                result=ExportJobResult(
                    artifact=source.artifact_id,
                    overlay=overlay_report,
                    version_record_id=source.version_record_id,
                    version_label=source.version_label,
                    dry_run=True,
                    targets=[_target_result(p, []) for p in planned],
                    fidelity_rollup=rollup,
                ),
                event=("info", "DRY_RUN_COMPLETED",
                       f"Dry-run finished: fidelity reports for {count} targets attached, "
                       "no artifact emitted.",
                       {"tier": rollup.tier.value,
                        "min_preserved_percent": rollup.min_preserved_percent}),
            )
            return

        # --- Transcode guard gate (MFX-3.3), across every target, before any emit ----
        severe = [p for p in planned if p.guard.requires_confirmation]
        if severe and not request.confirm:
            await _fail(
                job_id,
                "TRANSCODE_CONFIRMATION_REQUIRED",
                severe[0].guard.message if len(severe) == 1 else (
                    f"{len(severe)} targets are severe conversions "
                    f"({', '.join(p.target_format for p in severe)}); resubmit with confirm "
                    "to export them anyway."
                ),
                {"target": severe[0].target_format,
                 "targets": [
                     {"target": p.target_format,
                      "verdict": p.guard.verdict.value,
                      "reasons": p.guard.reasons,
                      "preserved_percent": p.guard.preserved_percent}
                     for p in severe
                 ],
                 "verdict": severe[0].guard.verdict.value,
                 "reasons": severe[0].guard.reasons,
                 "preserved_percent": severe[0].guard.preserved_percent},
            )
            return

        # --- Pass 2: emit, validate, and gate every target ----------------------------
        source_lint = await asyncio.to_thread(
            lint_delivery_source,
            source.api,
            tenant_id=tenant_id,
            project_id=source.artifact_id,
        )
        for index, item in enumerate(planned):
            target_format = item.target_format
            hint = f"{target_format} ({index + 1}/{count})"
            if not await _publish(
                job_id,
                percent=_band_percent(_MULTI_EMIT_BAND, 2 * index, 2 * count),
                stage="emitting",
                current_item=hint,
            ):
                return
            try:
                emit_result: EmitResult = await asyncio.to_thread(
                    emit_canonical,
                    source.api,
                    item.spec.target,
                    opts=item.spec.options,
                    persistence=ExportPersistenceContext(
                        tenant_id=tenant_id, artifact_id=source.artifact_id
                    ),
                )
            except ExportError as exc:
                await _fail(job_id, "EMIT_FAILED", str(exc),
                            {"status_code": exc.status_code, "target": target_format})
                return
            if not emit_result.files:
                await _fail(
                    job_id,
                    "EMPTY_EMIT",
                    f"Target {item.spec.target!r} produced no document for this source.",
                    {"target": target_format},
                )
                return
            if not await _publish(
                job_id,
                percent=_band_percent(_MULTI_EMIT_BAND, 2 * index + 1, 2 * count),
                stage="validating",
                current_item=hint,
                event=("info", "EMITTED",
                       f"Emitted {len(emit_result.files)} file(s) for {target_format!r}",
                       {"target": target_format,
                        "files": [f.path for f in emit_result.files]}),
            ):
                return

            validation = await validate_emitted_artifact(
                target_format, emit_result, api=source.api, options=item.spec.options
            )
            validation_report = build_validation_report(validation)
            delivery = await _gate_delivery(
                tenant_id=tenant_id,
                tenant_slug=tenant_slug,
                source=source,
                source_lint=source_lint,
                target_format=target_format,
                fidelity=item.fidelity,
                validation_report=validation_report,
            )
            if delivery.blocks_delivery:
                await _fail_delivery(job_id, delivery, validation, target_format)
                return
            for event in build_validation_events(validation) + build_delivery_events(delivery):
                if not await _publish(job_id, event=event):
                    return
            item.emit_result = emit_result
            item.validation_report = validation_report
            item.delivery = delivery

        # --- Package: one zip, per-target subdirectories + root manifest --------------
        if not await _publish(
            job_id, percent=_STAGE_PERCENT["packaging"], stage="packaging",
            current_item=f"{count} targets",
        ):
            return
        parts = [
            MultiTargetBundlePart(
                target=p.target_format,
                directory=p.directory,
                emit_result=p.emit_result,  # type: ignore[arg-type]  # set in pass 2
                fidelity=p.fidelity,
                provenance=_bundle_provenance(p.snapshot_hash, source, p.spec.options, p.fidelity),
            )
            for p in planned
        ]
        artifact_expires_at = _artifact_expiry_from(_now_ms())
        persisted = await _persist_download(
            job_id,
            tenant_slug,
            lambda: ExportDownloadArtifact(
                filename=MULTI_TARGET_BUNDLE_FILENAME,
                media_type=BUNDLE_MEDIA_TYPE,
                body=build_multi_target_zip(
                    parts,
                    artifact=source.artifact_id,
                    version_record_id=source.version_record_id,
                    version_label=source.version_label,
                    rollup=rollup,
                ),
            ),
            artifact_expires_at,
        )
        if persisted is None:
            return
        download, stored = persisted

        # Attest each target's delivery against the combined bundle's digest (IXH-2.5).
        target_results: List[ExportJobTargetResult] = []
        all_files: List[ExportJobFile] = []
        for item, part in zip(planned, parts):
            files = _part_files(part)
            item.delivery = _attest_delivery(
                item.delivery,  # type: ignore[arg-type]  # set in pass 2
                job_id=job_id,
                tenant_id=tenant_id,
                tenant_slug=tenant_slug,
                source=source,
                target_format=item.target_format,
                snapshot_hash=item.snapshot_hash,
                options=item.spec.options,
                fidelity=item.fidelity,
                validation_report=item.validation_report,  # type: ignore[arg-type]
                download=download,
                stored=stored,
                files=[f.path for f in files],
            )
            attested = _attestation_event(item.delivery, stored, target=item.target_format)
            if attested is not None and not await _publish(job_id, event=attested):
                return
            target_results.append(_target_result(item, files))
            all_files.extend(files)

        result = ExportJobResult(
            artifact=source.artifact_id,
            overlay=overlay_report,
            version_record_id=source.version_record_id,
            version_label=source.version_label,
            dry_run=False,
            files=all_files,
            media_type=BUNDLE_MEDIA_TYPE,
            download_path=_download_path(tenant_slug, job_id),
            download_expires_at=artifact_expires_at,
            targets=target_results,
            fidelity_rollup=rollup,
        )
        await _publish(
            job_id,
            state="completed",
            percent=100,
            result=result,
            event=("info", "EXPORT_COMPLETED",
                   f"Export to {count} targets completed "
                   f"({len(all_files)} file(s), {sum(f.size_bytes for f in all_files)} bytes; "
                   f"worst tier: {rollup.tier.value})",
                   None),
        )
    except Exception as exc:  # noqa: BLE001 - a background task must never raise
        logger.exception("multi-target export job crashed job=%s", job_id)
        await _fail(job_id, "EXPORT_EXCEPTION", str(exc), None)


# ===========================================================================
# Public engine API (mirrors the spec-import engine's surface)
# ===========================================================================


def _status_path(tenant_slug: str, job_id: str) -> str:
    """Relative poll URL for a job (matches the router's path layout)."""
    return f"/v1/export/{tenant_slug}/jobs/{job_id}"


def _download_path(tenant_slug: str, job_id: str) -> str:
    """Relative URL for the emitted artifact of a completed job (MFX-3.4 → MFX-4.x seam).

    The reference a poller puts on a completed job's ``result.download_path``; the delivery
    routes serve the retained bytes at this path — a single file inline (MFX-4.1) or a zip
    bundle for a multi-file target (MFX-4.2).
    """
    return f"/v1/export/{tenant_slug}/jobs/{job_id}/download"


def _current_export_correlation_id(job_id: str) -> str:
    """The request id the observability middleware bound, else the job id (IXH-6.6)."""
    try:
        from structlog.contextvars import get_contextvars

        value = get_contextvars().get("request_id")
        if isinstance(value, str) and value:
            return value
    except Exception:  # noqa: BLE001 - correlation must never fail scheduling
        pass
    return job_id


def _validate_target_specs(specs: List[ExportJobTargetSpec]) -> None:
    """Validate a multi-target job's targets at submit time (MFX-39.1).

    Each target must resolve, its options must validate for it, and no two targets may land in
    the same bundle directory (e.g. ``openapi`` and ``openapi-3.1`` resolve to one format).

    Args:
        specs: The submitted ``targets`` list.

    Raises:
        ExportError: 400 for an unknown or duplicate target; 422 for invalid options.
    """
    seen: Dict[str, str] = {}
    for spec in specs:
        resolve_emit_options(spec.target, spec.options)
        directory = target_directory(resolve_emit_format(spec.target))
        if directory in seen:
            raise ExportError(
                f"Target {spec.target!r} resolves to the same format as {seen[directory]!r}; "
                "each target of a multi-target export must be a distinct format.",
                status_code=400,
            )
        seen[directory] = spec.target


# ===========================================================================
# Export limits (X5, #6226)
# ===========================================================================

#: How far back the shared store is read for a tenant's active jobs when the job time cap is
#: off. With the cap on, a job older than the cap cannot still be running (it was failed with
#: ``EXPORT_JOB_TIMED_OUT``), so a row left ``running`` by a crashed instance stops counting.
_ACTIVE_JOB_WINDOW_WITHOUT_TIMEOUT_SECONDS = 6 * 3600


def export_job_timeout_seconds() -> Optional[float]:
    """The job wall-clock cap in seconds, or ``None`` when ``export_job_timeout_seconds`` <= 0."""
    seconds = settings.export_job_timeout_seconds
    return float(seconds) if seconds > 0 else None


def _shared_active_job_ids(tenant_slug: str) -> set:
    """The tenant's queued and running export jobs in the shared store (every instance's).

    Best-effort: an unreachable store answers an empty set, and the in-memory view still counts.

    Args:
        tenant_slug: The tenant whose jobs to read.

    Returns:
        The job ids, limited to jobs created within the time cap (see
        :data:`_ACTIVE_JOB_WINDOW_WITHOUT_TIMEOUT_SECONDS`).
    """
    from .database import db

    window = export_job_timeout_seconds() or _ACTIVE_JOB_WINDOW_WITHOUT_TIMEOUT_SECONDS
    since = datetime.fromtimestamp(time.time() - window, tz=timezone.utc)
    ids: set = set()
    try:
        for state in ("queued", "running"):
            page = db.list_async_jobs(
                tenant_slug, _SHARED_JOB_KIND, limit=200, state=state, created_after=since
            )
            ids.update(str(row["status"]["job_id"]) for row in page["jobs"])
    except Exception:  # noqa: BLE001 - shared store is best-effort; the local view still counts
        logger.warning("Could not read active export jobs for %s", tenant_slug, exc_info=True)
    return ids


def _concurrency_refusal(tenant_slug: str, shared_active: set) -> Optional[ExportError]:
    """The ``429`` refusal when the tenant is at its concurrent-job cap.

    Args:
        tenant_slug: The submitting tenant.
        shared_active: Its queued and running job ids in the shared store
            (:func:`_shared_active_job_ids`) — every instance's and every worker's.

    Returns:
        The error naming the limit and its setting, or ``None`` when the job may start.
    """
    cap = settings.export_max_concurrent_jobs_per_tenant
    if cap <= 0:
        return None
    active = len(shared_active)
    if active < cap:
        return None
    return ExportError(
        f"This workspace already has {active} export jobs queued or running; one workspace runs at "
        f"most {cap} at once (APIOME_EXPORT_MAX_CONCURRENT_JOBS_PER_TENANT). Wait for one to "
        "finish, or cancel one, then try again.",
        status_code=429,
    )


# ===========================================================================
# The request side: submit, status, list, cancel (JOB-1.14, #7997)
# ===========================================================================

#: The submitter's fields an ``export.run`` payload keeps, for its deliveries and the export
#: history: who they are, never a credential (no token, no key material).
_PRINCIPAL_KEYS = (
    "tenant_id",
    "user_id",
    "user_email",
    "email",
    "user_name",
    "name",
    "auth_method",
    "api_key_id",
    "api_key_name",
)

#: A request whose JSON is larger than this (inline overlays, up to 10 MiB) is stored in the
#: document store and the payload carries its reference, keeping the payload under 64 KiB.
_INLINE_REQUEST_MAX_BYTES = 32 * 1024


def job_principal(auth_data: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The part of a submitter's context an export job payload may carry.

    The payload is stored in the job table, so it keeps identity only — the fields the delivery
    channels and the export history read (:data:`_PRINCIPAL_KEYS`), and only plain values.

    Args:
        auth_data: The submitter's authenticated context, or ``None``.

    Returns:
        The kept fields, or ``None`` when there is no submitter.
    """
    if not auth_data:
        return None
    kept = {
        key: auth_data[key]
        for key in _PRINCIPAL_KEYS
        if key in auth_data and isinstance(auth_data[key], (str, int, float, bool))
    }
    return {key: str(value) if key.endswith("_id") else value for key, value in kept.items()} or None


def _list_extra(request: ExportJobStartRequest) -> Dict[str, Any]:
    """The list-row fields outside the poll payload (artifact, target, dry-run)."""
    return {
        "artifact": request.artifact_label,
        "target": request.target_label,
        "dry_run": request.dry_run,
    }


def _enqueue_export(tenant_id: str, payload: Dict[str, Any]) -> str:
    """Store a large request in the document store, then enqueue the job (blocking).

    Args:
        tenant_id: The submitting tenant.
        payload: The job payload; ``request`` is moved to ``request_document`` when it is larger
            than :data:`_INLINE_REQUEST_MAX_BYTES`.

    Returns:
        The queue job's id, which is the export job id.
    """
    from . import job_submit
    from .export_jobs import EXPORT_RUN

    encoded = json.dumps(payload["request"], separators=(",", ":")).encode("utf-8")
    if len(encoded) > _INLINE_REQUEST_MAX_BYTES:
        payload["request_document"] = job_submit.stash_job_document(tenant_id, encoded, "application/json")
        payload["request"] = None
    return job_submit.submit_job(EXPORT_RUN, payload, tenant_id=tenant_id).id


async def schedule_export_job(
    tenant_slug: str,
    tenant_id: str,
    request: ExportJobStartRequest,
    *,
    auth_data: Optional[Dict[str, Any]] = None,
) -> ExportJobAccepted:
    """Accept an export job and hand it to a worker (JOB-1.14).

    The target and its options are validated **synchronously** so an unknown target or
    invalid options are rejected at submit time (400/422, matching the sibling
    ``/export/document`` route) rather than surfacing as an async failure. Then the request is
    enqueued as one ``export.run`` job and its ``queued`` poll payload written; nothing runs here.

    Args:
        tenant_slug: The tenant slug (job scoping + status path).
        tenant_id: The authenticated tenant id (scopes the source lookup).
        request: The submitted job request.
        auth_data: The submitter's authenticated context — required for the job's
            ``delivery_profiles`` to be delivered on completion (MFX-38.4). Only its identity
            fields go into the job (:func:`job_principal`).

    Returns:
        The 202 acceptance payload (job id + poll path).

    Raises:
        ExportError: When the target is unknown (400) or its options are invalid (422), the
            tenant already runs ``export_max_concurrent_jobs_per_tenant`` jobs (429, X5), the
            request is too large to queue (413), or it or its ``queued`` poll row could not be
            stored (503; the queued job is cancelled again).
    """
    from . import job_submit
    from .document_store import DocumentStoreError, DocumentTooLarge
    from .job_contract import PayloadTooLargeError

    if request.preset is not None:
        # The route expands a preset (MFX-39.3, app.export_presets.apply_preset) before scheduling.
        raise ExportError("Apply the export preset before scheduling the job.", status_code=400)
    # Fail fast on a bad target/options; also warms the emitter registry.
    if request.targets is not None:
        _validate_target_specs(request.targets)
    else:
        resolve_emit_options(request.target, request.options)

    shared_active = await asyncio.to_thread(_shared_active_job_ids, tenant_slug)
    refusal = _concurrency_refusal(tenant_slug, shared_active)
    if refusal is not None:
        raise refusal

    # IXH-6.6: the submitting request's correlation id, carried to the worker in the payload.
    correlation_id = _current_export_correlation_id("")
    payload: Dict[str, Any] = {
        "tenant_slug": tenant_slug,
        "tenant_id": tenant_id,
        "request": request.model_dump(mode="json"),
        "correlation_id": correlation_id or None,
        "principal": job_principal(auth_data),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        job_id = await asyncio.to_thread(_enqueue_export, tenant_id, payload)
    except PayloadTooLargeError as exc:
        raise ExportError(f"The export request is too large to queue: {exc}", status_code=413) from exc
    except DocumentTooLarge as exc:
        raise ExportError(str(exc), status_code=413) from exc
    except DocumentStoreError as exc:
        logger.warning("Could not store the request of an export for %s", tenant_slug, exc_info=True)
        raise ExportError("The export request could not be stored; try again shortly.", status_code=503) from exc
    except ValueError as exc:  # a tenant id that is not a UUID
        raise ExportError(str(exc), status_code=400) from exc

    initial = ExportJobStatus(
        job_id=job_id, state="queued", percent=0, correlation_id=correlation_id or job_id
    )
    # Written before the 202 so the very first poll — on any instance — finds the job. Never
    # overwrites: a worker may already have written a newer row.
    try:
        from .database import db

        await asyncio.to_thread(
            lambda: db.create_async_job(
                job_id=job_id,
                kind=_SHARED_JOB_KIND,
                tenant_slug=tenant_slug,
                state="queued",
                status=initial.model_dump(mode="json"),
                extra=_list_extra(request),
            )
        )
    except Exception as exc:  # noqa: BLE001 - part of the submit: without the row the job cannot be polled
        # Until a worker starts it, a job with no row answers 404 to a poll and a cancel and is not
        # counted against the tenant's cap, so take it back out of the queue and refuse the submit.
        logger.warning("Failed to write the queued row of export job %s", job_id, exc_info=True)
        try:
            await asyncio.to_thread(job_submit.cancel_job, job_id)
        except Exception:  # noqa: BLE001 - nothing more to undo; the caller is told to retry
            logger.warning("Failed to cancel export job %s after its row failed", job_id, exc_info=True)
        raise ExportError("The export job could not be recorded; try again shortly.", status_code=503) from exc
    _after_submit(job_id, payload)
    return ExportJobAccepted(job_id=job_id, status_path=_status_path(tenant_slug, job_id))


async def _fetch_shared_job(tenant_slug: str, job_id: str) -> Optional[Dict[str, Any]]:
    """The job's shared row, or ``None`` when there is none or the store cannot be read."""
    from .database import db

    try:
        return await asyncio.to_thread(db.get_async_job, job_id, tenant_slug, _SHARED_JOB_KIND)
    except Exception:  # noqa: BLE001 - shared store is best-effort; the caller answers 404
        logger.warning("Failed to read export job %s from shared store", job_id, exc_info=True)
        return None


def _write_final_status(job_id: str, tenant_slug: str, status: ExportJobStatus) -> None:
    """Record a final poll payload for a job no run is driving (blocking, best-effort)."""
    try:
        from .database import db

        db.upsert_async_job(
            job_id=job_id,
            kind=_SHARED_JOB_KIND,
            tenant_slug=tenant_slug,
            state=status.state,
            status=status.model_dump(mode="json"),
            extra=None,
        )
    except Exception:  # noqa: BLE001 - the queue's own state still tells the caller
        logger.warning("Failed to record the final state of export job %s", job_id, exc_info=True)


def _lost_job_status(job_id: str, latest: ExportJobStatus, *, cancelled: bool, error: Optional[str]) -> ExportJobStatus:
    """The final poll payload of a job whose worker ended without writing one.

    Args:
        job_id: The job.
        latest: The last payload the worker mirrored.
        cancelled: The queue says the job was cancelled (else it failed).
        error: The queue's error for a failed job.

    Returns:
        ``canceled``, or ``failed`` with an ``EXPORT_WORKER_FAILED`` error.
    """
    if cancelled:
        return ExportJobStatus(
            job_id=job_id,
            state="canceled",
            percent=latest.percent,
            events=latest.events,
            progress=latest.progress,
            correlation_id=latest.correlation_id,
        )
    detail = error or "The export's worker ended without recording a result."
    fields = delivery_error_fields(
        "EXPORT_WORKER_FAILED",
        detail,
        # The queue's error (a time or memory limit) for diagnosis; the message itself is sanitized.
        context={"detail": detail[:500]},
        correlation_id=latest.correlation_id or job_id,
    )
    return ExportJobStatus(
        job_id=job_id,
        state="failed",
        percent=latest.percent,
        events=latest.events,
        progress=latest.progress,
        error=ExportJobError(**fields),
        correlation_id=latest.correlation_id,
    )


async def _settle_lost_job(tenant_slug: str, job_id: str, status: ExportJobStatus) -> ExportJobStatus:
    """Give an unfinished poll payload its final state when the queue says the job is over.

    A worker normally writes the final payload itself. It cannot when it was stopped (cancel,
    time limit, a crash) or when the job was cancelled before any worker took it. The queue
    knows: a ``cancelled`` job becomes ``canceled`` here, a ``failed`` one ``failed`` with the
    queue's error. A queue that cannot be read leaves the payload as it is.

    Args:
        tenant_slug: The job's tenant.
        job_id: The job.
        status: The unfinished payload just read.

    Returns:
        The payload to answer with.
    """
    from . import job_submit
    from .job_contract import JobState

    try:
        job = await asyncio.to_thread(job_submit.get_job, job_id)
    except Exception:  # noqa: BLE001 - the queue is not needed to answer a poll
        logger.debug("Could not read queue job %s", job_id, exc_info=True)
        return status
    if job is None or job.state in (JobState.QUEUED, JobState.RUNNING):
        return status
    # The worker writes its final payload before the queue records the outcome, so a second read
    # now is never older than the queue's state.
    row = await _fetch_shared_job(tenant_slug, job_id)
    if row is None:
        return status
    latest = ExportJobStatus.model_validate(row["status"])
    if latest.state in _SETTLED_STATES:
        return latest
    final = _lost_job_status(
        job_id, latest, cancelled=job.state == JobState.CANCELLED, error=job.last_error
    )
    await asyncio.to_thread(_write_final_status, job_id, tenant_slug, final)
    return final


async def get_export_job_status(tenant_slug: str, job_id: str) -> ExportJobStatus:
    """Return the current poll payload for a job (404 when unknown for this tenant).

    Reads the shared row the worker mirrors every snapshot to, so any instance answers. An
    unfinished row whose queue job has ended (the worker was stopped, or the job was cancelled
    while queued) is settled from the queue's outcome first.

    Args:
        tenant_slug: The job's tenant.
        job_id: The job.

    Returns:
        The poll payload.

    Raises:
        HTTPException: 404 when the tenant has no such job.
    """
    with _jobs_lock:
        # Only a process that runs the job itself (an inline test run) holds its record.
        rec = _jobs.get(job_id)
        if rec is not None and rec.tenant_slug == tenant_slug:
            return rec.status.model_copy(deep=True)
    row = await _fetch_shared_job(tenant_slug, job_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Export job not found")
    status = ExportJobStatus.model_validate(row["status"])
    if status.state not in _SETTLED_STATES:
        status = await _settle_lost_job(tenant_slug, job_id, status)
    return status


async def list_export_jobs(
    tenant_slug: str,
    *,
    limit: int = 50,
    offset: int = 0,
    state: Optional[str] = None,
    created_after: Optional[datetime] = None,
    created_before: Optional[datetime] = None,
    cursor: Optional[Tuple[Any, str]] = None,
    include_total: bool = False,
) -> ExportJobListResponse:
    """List a tenant's export jobs from the shared store (summary rows, no event logs).

    Paginated with stable newest-first ordering (IXH-6.3).

    Args:
        tenant_slug: The tenant whose jobs to list.
        limit: Page size, clamped to ``[1, 200]``.
        offset: Jobs to skip (deprecated; ignored when ``cursor`` is given).
        state: Optional exact state filter.
        created_after: Inclusive lower bound on ``created_at``.
        created_before: Inclusive upper bound on ``created_at``.
        cursor: ``(created_at, job_id)`` of the last job already seen (#7196).
        include_total: Also count the matching jobs (capped); off by default.

    Returns:
        The page, whether another follows, and the total when asked for.

    Raises:
        HTTPException: 503 when the shared store cannot be read (there is no other record).
    """
    from .database import db

    page_limit = max(1, min(int(limit), 200))
    page_offset = 0 if cursor else max(0, int(offset))
    try:
        page = await asyncio.to_thread(
            lambda: db.list_async_jobs(
                tenant_slug,
                _SHARED_JOB_KIND,
                limit=page_limit,
                offset=page_offset,
                state=state,
                created_after=created_after,
                created_before=created_before,
                cursor=cursor,
                include_total=include_total,
            )
        )
    except Exception as exc:  # noqa: BLE001 - the shared store is the only record of a job
        logger.warning("Could not list export jobs for %s", tenant_slug, exc_info=True)
        raise HTTPException(
            status_code=503, detail="Export jobs cannot be listed right now; try again shortly."
        ) from exc
    items: List[ExportJobListItem] = []
    for row in page["jobs"]:
        st = ExportJobStatus.model_validate(row["status"])
        extra = row.get("extra") or {}
        items.append(
            ExportJobListItem(
                job_id=st.job_id,
                state=st.state,
                percent=st.percent,
                status_path=_status_path(tenant_slug, st.job_id),
                artifact=extra.get("artifact"),
                target=extra.get("target"),
                dry_run=extra.get("dry_run"),
                progress=st.progress,
            )
        )
    rows = page["jobs"]
    more = bool(page.get("has_more")) and bool(rows)
    counted = page.get("total")
    return ExportJobListResponse(
        jobs=items,
        total=int(counted) if include_total and counted is not None else None,
        limit=int(page["limit"]),
        offset=int(page["offset"]),
        has_more=more,
        next_cursor=encode_time_id_cursor(rows[-1]["created_at"], rows[-1]["job_id"]) if more else None,
    )


async def cancel_export_job(tenant_slug: str, job_id: str) -> None:
    """Cancel an export: at once when it is still queued, at its next stage when it runs.

    Sets the cancel flag on the job's shared row (the running job reads it at each stage
    boundary and ends ``canceled``) and asks the queue to cancel the job: a job no worker has
    taken yet is cancelled there at once and its poll payload settled here; a running one is
    stopped by its worker. A job already in a terminal state is left unchanged.

    Args:
        tenant_slug: The job's tenant.
        job_id: The job.

    Raises:
        HTTPException: 404 when the tenant has no such job.
    """
    from . import job_submit
    from .database import db
    from .job_contract import JobState

    try:
        matched = await asyncio.to_thread(
            db.request_async_job_cancel, job_id, tenant_slug, _SHARED_JOB_KIND
        )
    except Exception:  # noqa: BLE001 - shared store is best-effort
        logger.warning("Failed to set shared cancel flag for export job %s", job_id, exc_info=True)
        matched = False
    with _jobs_lock:
        # Only a process that runs the job itself (an inline test run) holds its record.
        rec = _jobs.get(job_id)
        owned = rec is not None and rec.tenant_slug == tenant_slug
        if owned and rec.state not in _TERMINAL_STATES:
            rec.cancel_requested = True
    if not matched and not owned:
        raise HTTPException(status_code=404, detail="Export job not found")
    if owned:
        return
    try:
        job = await asyncio.to_thread(job_submit.cancel_job, job_id)
    except Exception:  # noqa: BLE001 - the flag above still stops a running export
        logger.warning("Failed to cancel queue job %s", job_id, exc_info=True)
        return
    if job is not None and job.state == JobState.CANCELLED:
        row = await _fetch_shared_job(tenant_slug, job_id)
        if row is not None and str(row["state"]) not in _SETTLED_STATES:
            latest = ExportJobStatus.model_validate(row["status"])
            final = _lost_job_status(job_id, latest, cancelled=True, error=None)
            await asyncio.to_thread(_write_final_status, job_id, tenant_slug, final)


# ===========================================================================
# The worker side: run one ``export.run`` job (JOB-1.14, #7997)
# ===========================================================================


def _payload_request(payload: Dict[str, Any]) -> ExportJobStartRequest:
    """The job's request: inline in the payload, or read back from the document store.

    Raises:
        JobDocumentMissingError: The stored request is gone.
        ValueError: The request does not validate (a pydantic ``ValidationError``).
    """
    from . import job_submit

    raw = payload.get("request")
    if raw is None:
        raw = json.loads(job_submit.load_job_document(payload.get("request_document") or {}))
    return ExportJobStartRequest.model_validate(raw)


def _created_at(payload: Dict[str, Any]) -> datetime:
    """When the job was submitted, from the payload (now, for a payload without one)."""
    raw = payload.get("created_at")
    try:
        value = datetime.fromisoformat(str(raw)) if raw else None
    except ValueError:
        value = None
    return value or datetime.now(timezone.utc)


def _finished_outcome(job_id: str, tenant_slug: str) -> Dict[str, Any]:
    """The handler's return for a finished job: its state, and its artifact's ``result_ref``."""
    with _jobs_lock:
        rec = _jobs.get(job_id)
        state = rec.state if rec is not None else "failed"
        ref = rec.artifact_ref if rec is not None else None
    outcome: Dict[str, Any] = {"state": state}
    if state == "completed" and ref:
        outcome["result_ref"] = ref
    return outcome


async def run_export_job(job_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Run one queued export to its end. The body of the ``export.run`` job handler.

    Safe to run twice (see :mod:`app.export_jobs`):

    * a job whose shared row already says ``completed`` is not run again; only the deliveries it
      was submitted with that have no attempt yet are made (:func:`_deliver_completed_job`);
    * a job that already ended ``failed`` or ``canceled`` is not run again;
    * a job an earlier run left half-done (``running``) is run again from the start: the artifact
      is stored under the job id (an upsert), the export history row is written once per job,
      and deliveries only start once the job is ``completed``.

    Args:
        job_id: The export job id (the queue job's id).
        payload: The job payload (see :mod:`app.export_jobs`).

    Returns:
        ``{"state": ...}`` — plus ``result_ref`` (the stored artifact) for a completed real export,
        and ``replayed: True`` when the job had already ended and nothing was emitted.
    """
    from .database import db

    tenant_slug = str(payload.get("tenant_slug") or "")
    tenant_id = str(payload.get("tenant_id") or "")
    correlation_id = str(payload.get("correlation_id") or "") or job_id
    row = await asyncio.to_thread(db.get_async_job, job_id, tenant_slug, _SHARED_JOB_KIND)
    earlier = str(row["state"]) if row else ""

    try:
        request = await asyncio.to_thread(_payload_request, payload)
    except Exception as exc:  # noqa: BLE001 - no request, no export
        logger.warning("export job %s has no readable request: %s", job_id, exc)
        fields = delivery_error_fields(
            "EXPORT_REQUEST_UNREADABLE", str(exc), context=None, correlation_id=correlation_id
        )
        await asyncio.to_thread(
            _write_final_status,
            job_id,
            tenant_slug,
            ExportJobStatus(
                job_id=job_id,
                state="failed",
                percent=0,
                error=ExportJobError(**fields),
                correlation_id=correlation_id,
            ),
        )
        return {"state": "failed"}

    previous = ExportJobStatus.model_validate(row["status"]) if row and earlier in _SETTLED_STATES else None
    status = previous or ExportJobStatus(
        job_id=job_id, state="queued", percent=0, correlation_id=correlation_id
    )
    record = _ExportJobRecord(
        tenant_slug=tenant_slug,
        tenant_id=tenant_id,
        job_id=job_id,
        state=status.state,
        status=status,
        request=request,
        # A cancel that arrived while the job was queued.
        cancel_requested=bool(row and row.get("cancel_requested")),
        event_seq=len(status.events),
        correlation_id=correlation_id,
        auth_data=payload.get("principal") or None,
        created_at=_created_at(payload),
        # A finished job's history row was written when it finished.
        ledger_recorded=previous is not None,
    )
    if previous is not None:
        record.artifact_ref = export_artifact_ref(tenant_slug, job_id) if (
            previous.state == "completed" and previous.result is not None and not previous.result.dry_run
        ) else None
    with _jobs_lock:
        _jobs[job_id] = record
    try:
        if previous is not None:
            await _deliver_completed_job(job_id)
            outcome = _finished_outcome(job_id, tenant_slug)
            outcome["replayed"] = True
            return outcome
        await _drive_export_job(job_id)
        return _finished_outcome(job_id, tenant_slug)
    finally:
        with _jobs_lock:
            _jobs.pop(job_id, None)


def _download_filename(path: str) -> str:
    """Derive the download filename from an emitted file's relative path (basename only)."""
    basename = (path or "").replace("\\", "/").rsplit("/", 1)[-1]
    sanitized = basename.translate({ord('"'): None, ord("\r"): None, ord("\n"): None})
    return sanitized or "document"


def _materialize_download_artifact(
    emit_result: "EmitResult",
    *,
    target_format: str,
    bundle_provenance: Optional[Dict[str, Any]] = None,
) -> ExportDownloadArtifact:
    """Build the download filename/media_type/body from a retained EmitResult (no I/O).

    Same shape the delivery route streams: single-file serialized text, or a multi-file zip.
    """
    if len(emit_result.files) > 1:
        return ExportDownloadArtifact(
            filename=_bundle_filename(target_format),
            media_type=BUNDLE_MEDIA_TYPE,
            body=build_export_zip(emit_result, target_format, provenance=bundle_provenance),
        )

    primary = emit_result.files[0]
    default_media = "application/json" if isinstance(primary.content, dict) else "text/plain"
    return ExportDownloadArtifact(
        filename=_download_filename(primary.path),
        media_type=primary.media_type or emit_result.media_type or default_media,
        body=serialize_file_content(primary.content),
    )


def _resolve_download_from_shared_store(tenant_slug: str, job_id: str) -> ExportDownloadArtifact:
    """Serve a download from the shared artifact store + the job's ``async_job`` status."""
    from .database import db
    from .export_artifact_store import (
        ExportArtifactExpired,
        ExportArtifactNotFound,
        get_export_artifact,
    )

    try:
        row = db.get_async_job(job_id, tenant_slug, _SHARED_JOB_KIND)
    except Exception:  # noqa: BLE001 - shared store is best-effort
        logger.warning(
            "Failed to read export job %s from shared store for download", job_id, exc_info=True
        )
        row = None

    if row is None:
        raise HTTPException(status_code=404, detail="Export job not found")

    status = ExportJobStatus.model_validate(row["status"])
    state = status.state
    extra = row.get("extra") or {}
    dry_run = bool(extra.get("dry_run"))
    if status.result is not None:
        dry_run = bool(status.result.dry_run)

    if state == "completed" and dry_run:
        raise HTTPException(
            status_code=409,
            detail="This export job produced no artifact to download (dry-run).",
        )
    if state != "completed":
        raise HTTPException(
            status_code=409,
            detail=f"Export job is not downloadable in state {state!r}; "
            "no artifact has been emitted.",
        )

    try:
        record = get_export_artifact(tenant_slug, job_id)
    except ExportArtifactExpired:
        raise HTTPException(
            status_code=410,
            detail="This export artifact has expired and is no longer available for "
            "download; resubmit the export job to regenerate it.",
        ) from None
    except ExportArtifactNotFound:
        # Completed non-dry-run but no shared bytes: treat as expired/gone (410), not a bare 404.
        expires = status.result.download_expires_at if status.result else None
        if expires is not None and _now_ms() >= expires:
            raise HTTPException(
                status_code=410,
                detail="This export artifact has expired and is no longer available for "
                "download; resubmit the export job to regenerate it.",
            )
        raise HTTPException(
            status_code=409,
            detail="This export job produced no artifact to download (dry-run).",
        ) from None

    # Shared store always holds delivery bytes; serve them as bytes (single-file or zip).
    body: Union[str, bytes] = record.content or b""
    if record.media_type != BUNDLE_MEDIA_TYPE and isinstance(body, (bytes, bytearray)):
        try:
            body = body.decode("utf-8")
        except UnicodeDecodeError:
            body = bytes(body)

    return ExportDownloadArtifact(
        filename=record.filename,
        media_type=record.media_type,
        body=body,
        content_sha256=record.content_sha256,
    )


def resolve_export_download(tenant_slug: str, job_id: str) -> ExportDownloadArtifact:
    """Materialize a completed export job's artifact for download (MFX-4.1 / MFX-4.2 / IXH-6.1).

    Serves the artifact the poller was pointed at via ``result.download_path``, from the shared
    artifact store (``apiome.export_job_artifact`` and, for a large one, object storage): the
    worker that ran the job stored it there, and no process keeps a copy in memory (JOB-1.14).

    Delivery shape:

    * a **single-file** export is served inline (MFX-4.1);
    * a **multi-file** export is served as a zip bundle (MFX-4.2);
    * a **multi-target** or **batch** export is served as its combined zip bundle (MFX-39.1/39.2).

    Blocks on the database: call it from a worker thread.

    Args:
        tenant_slug: The tenant slug the job was submitted under (scopes the lookup).
        job_id: The job id from the 202 acceptance payload.

    Returns:
        The artifact's filename, media type, body, and content hash.

    Raises:
        HTTPException: 404 when the job is unknown for this tenant; 409 when the job has no
            downloadable artifact (not completed, or a dry-run that emitted nothing); 410 when
            the artifact was emitted but its retention window has since elapsed (MFX-4.3).
    """
    return _resolve_download_from_shared_store(tenant_slug, job_id)


# The chunk size the delivery route streams a download body in (MFX-4.3). 64 KiB keeps the
# in-flight slice small for a large bundle while staying well above per-chunk overhead.
DOWNLOAD_CHUNK_SIZE = 64 * 1024


def iter_download_chunks(
    artifact: ExportDownloadArtifact, chunk_size: int = DOWNLOAD_CHUNK_SIZE
) -> Iterator[bytes]:
    """Yield an export download body as fixed-size UTF-8 byte chunks (MFX-4.3, streaming).

    The delivery route feeds this to a :class:`~fastapi.responses.StreamingResponse` so a
    large bundle is written to the socket in slices rather than handed to the response layer
    as one buffer (which would force a second full copy of the bytes). A single-file body is a
    document ``str`` (encoded here); a multi-file bundle is already zip ``bytes``. The
    concatenated chunks are byte-identical to :attr:`ExportDownloadArtifact.body`.

    Args:
        artifact: The resolved download artifact (:func:`resolve_export_download`).
        chunk_size: The maximum size of each yielded chunk in bytes; defaults to
            :data:`DOWNLOAD_CHUNK_SIZE`.

    Yields:
        Successive byte slices of the encoded body, in order. An empty body yields nothing.
    """
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    body = artifact.body
    data = body.encode("utf-8") if isinstance(body, str) else body
    for start in range(0, len(data), chunk_size):
        yield data[start:start + chunk_size]
