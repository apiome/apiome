"""Canonical ``apiome-rest`` URL paths (relative to ``base_url``)."""

from __future__ import annotations

from typing import Optional
from urllib.parse import quote
from uuid import UUID

V1 = "/v1"


def health() -> str:
    return "/health"


def tenants_me() -> str:
    return f"{V1}/tenants/me"


def tenant(tenant_slug: str) -> str:
    return f"{V1}/tenants/{tenant_slug}"


def import_sources() -> str:
    """Registry of import-source adapters (MFI-1.1/1.4); drives ``import --list``."""
    return f"{V1}/import/sources"


def format_matrix() -> str:
    """The format support matrix (FMT-1.5); drives ``apiome formats``.

    Non-tenant reference data: one row per registered format, with its import/export support,
    declared version coverage, file extensions, toolchain gate and capability boundary summary.
    Accepts optional ``paradigm`` and ``direction`` query filters.
    """
    return f"{V1}/formats/matrix"


def export_targets(tenant_slug: str) -> str:
    """Emitter registry targets + per-source fidelity for an artifact (MFX-2.5/9.4).

    Drives ``export targets``: ``GET`` with ``?artifact=&version=`` returns each emitter's
    descriptor, capability profile, options schema, and a cheap fidelity badge (no artifact emitted).
    """
    return f"{V1}/export/{tenant_slug}/targets"


def export_preview(tenant_slug: str) -> str:
    """Dry-run fidelity preview for one (artifact, target) export (MFX-2.5/9.4).

    Drives the ``export openapi`` fidelity surface: ``POST`` a source revision + chosen target and
    receive the full fidelity envelope (tier, per-construct report, advisory) with no artifact emitted.
    """
    return f"{V1}/export/{tenant_slug}/preview"


def export_projection_evidence(tenant_slug: str) -> str:
    """Bounded, cursor-paginated projection evidence for one configured export (EFP-2.1).

    Drives ``export evidence``: ``POST`` a source revision + target + options (+ cursor/limit)
    and receive one page of source→target outcome edges with the snapshot summary the
    preview/verify envelopes reference. No artifact is emitted.
    """
    return f"{V1}/export/{tenant_slug}/projection-evidence"


def export_document(tenant_slug: str) -> str:
    """Emit one (artifact, target) export document through the Emitter SPI (MFX-11.5).

    Drives ``export asyncapi``: ``POST`` a source revision + chosen target and receive the emitted
    document itself — JSON by default, YAML under ``Accept: application/yaml``. The byte source the
    OpenAPI-only browse reconstruction (``GET /v1/schema/…``) cannot supply for non-OpenAPI targets.
    """
    return f"{V1}/export/{tenant_slug}/document"


def export_jobs(tenant_slug: str) -> str:
    """Async export job collection (MFX-3.1 / MFX-8.1).

    ``POST`` submits a job (202 + ``{job_id, status_path}``); ``GET`` lists in-memory jobs for the tenant.
    """
    return f"{V1}/export/{tenant_slug}/jobs"


def export_job(tenant_slug: str, job_id: str) -> str:
    """Poll one async export job's status (MFX-3.1 / MFX-8.1)."""
    return f"{export_jobs(tenant_slug)}/{job_id}"


def export_job_deliveries(tenant_slug: str, job_id: str) -> str:
    """One export job's deliveries across every channel (MFX-38.4).

    ``POST`` ``{profileId}`` delivers the completed job with a delivery profile; ``GET`` lists them.
    """
    return f"{export_job(tenant_slug, job_id)}/deliveries"


def export_presets(tenant_slug: str) -> str:
    """The workspace's export presets (MFX-39.3): ``GET`` lists, ``POST`` creates."""
    return f"{V1}/export/{tenant_slug}/presets"


def export_preset(tenant_slug: str, preset: str) -> str:
    """One export preset, by id or name (MFX-39.3): ``GET`` / ``PATCH`` / ``DELETE``."""
    return f"{export_presets(tenant_slug)}/{quote(preset, safe='')}"


def export_auto_subscriptions(tenant_slug: str) -> str:
    """Auto-export subscriptions — presets run on publish (MFX-39.4): ``GET`` lists, ``POST`` adds."""
    return f"{V1}/export/{tenant_slug}/auto-exports"


def export_auto_subscription(tenant_slug: str, subscription_id: str) -> str:
    """One auto-export subscription (MFX-39.4): ``PATCH`` / ``DELETE``."""
    return f"{export_auto_subscriptions(tenant_slug)}/{quote(subscription_id, safe='')}"


def export_auto_runs(tenant_slug: str) -> str:
    """Auto-export runs, newest first (MFX-39.4)."""
    return f"{V1}/export/{tenant_slug}/auto-export-runs"


def export_auto_run_release(tenant_slug: str, run_id: str) -> str:
    """Deliver a halted auto-export anyway (MFX-39.4)."""
    return f"{export_auto_runs(tenant_slug)}/{quote(run_id, safe='')}/release"


def export_delivery_profiles(tenant_slug: str) -> str:
    """The workspace's export delivery profiles (MFX-38.4): ``GET`` lists, ``POST`` creates."""
    return f"{V1}/export/{tenant_slug}/delivery-profiles"


def export_delivery_profile(tenant_slug: str, profile_id: str) -> str:
    """One export delivery profile (MFX-38.4): ``GET`` / ``PATCH`` / ``DELETE``."""
    return f"{export_delivery_profiles(tenant_slug)}/{quote(profile_id, safe='')}"


def export_delivery_profile_deliveries(tenant_slug: str, profile_id: str) -> str:
    """Every delivery made with one export delivery profile, across jobs (MFX-38.4)."""
    return f"{export_delivery_profile(tenant_slug, profile_id)}/deliveries"


def export_job_download(tenant_slug: str, job_id: str) -> str:
    """Download a completed export job's artifact bytes (MFX-4.1/4.2 / MFX-8.1)."""
    return f"{export_job(tenant_slug, job_id)}/download"


def tenant_imports(tenant_slug: str) -> str:
    return f"{V1}/tenants/{tenant_slug}/imports"


def tenant_import(tenant_slug: str, job_id: str) -> str:
    return f"{V1}/tenants/{tenant_slug}/imports/{job_id}"


def tenant_imports_upload(tenant_slug: str) -> str:
    return f"{V1}/tenants/{tenant_slug}/imports/upload"


def import_git_fileset(tenant_slug: str) -> str:
    """Fetch a git repository path/glob at a ref as an importable fileset (MFI-29.3).

    Drives ``apiome import git``: ``POST`` the repository selection and receive the
    selected files packed as an archive (``document_base64``), the resolved root
    document, the detected format, and the commit the files were read at — the payload
    the normal import flow (pre-flight, then ``POST …/imports``) already accepts.
    """
    return f"{V1}/tenants/{tenant_slug}/import/git/fileset"


def import_bulk_plan(tenant_slug: str) -> str:
    """Partition one archive/repository into the independent specs it holds (MFI-29.5).

    Drives ``apiome import auto --bulk``: ``POST`` the payload and receive one row per
    independent spec — root document, members, detected adapter, predicted destination,
    and a suggested catalog identity. Nothing is persisted.
    """
    return f"{V1}/tenants/{tenant_slug}/import/bulk/plan"


def import_bulk(tenant_slug: str) -> str:
    """Start one ordinary import job per independent spec in a bulk payload (MFI-29.5).

    The server re-plans the payload and schedules a job per selected item; an item that
    cannot start is a failed row, never a failed batch.
    """
    return f"{V1}/tenants/{tenant_slug}/import/bulk"


def import_bulk_status(tenant_slug: str) -> str:
    """Roll up one batch's jobs into a per-item result list (MFI-29.5)."""
    return f"{V1}/tenants/{tenant_slug}/import/bulk/status"


def import_preflight(tenant_slug: str) -> str:
    """Score a candidate document before importing it (IXH-2.1).

    Drives ``import preflight`` and the ``--min-grade`` / ``--fail-on`` gate on the import
    commands: ``POST`` the same intake payload the import job takes and receive an
    ``ImportPreflightReport`` — detection, counts, the full lint verdict, and the tenant
    quality-policy verdict. Nothing is persisted and no job is created.
    """
    return f"{V1}/tenants/{tenant_slug}/import/preflight"


def export_preflight(tenant_slug: str) -> str:
    """Rank every export target for one source revision before a job exists (IXH-2.4).

    Drives ``export preflight`` and the ``--min-grade`` / ``--fail-on`` gate on the export
    commands: ``POST`` the source coordinates (+ optional target filter) and receive an
    ``ExportPreflightReport`` — the source lint verdict plus every target with its projected
    fidelity, capability verdict, policy verdict, and readiness band. Nothing is emitted.

    Mounted under ``/v1/tenants`` (not the historical ``/v1/export/{tenant}`` prefix) so it
    sits beside :func:`import_preflight`.
    """
    return f"{V1}/tenants/{tenant_slug}/export/preflight"


def catalog_convert(tenant_slug: str, item_id: str, *, dry_run: bool) -> str:
    """Catalog item → OpenAPI conversion (MFI-22.6).

    ``dryRun=true`` returns the fidelity report + would-be document with no side effects; ``false``
    commits the convert-to-project/version job. The query flag is authoritative for the side effect.
    """
    flag = "true" if dry_run else "false"
    return f"{V1}/catalog/{tenant_slug}/{item_id}/convert?dryRun={flag}"


def catalog_projection(tenant_slug: str, item_id: str) -> str:
    """Catalog item conversion projection manifest, page by page (CPDO-1.3).

    Read-only despite the POST verb: the body carries the gap-filling ``defaults``, which are folded
    into the snapshot hash, plus the page window (``scope`` / ``cursor`` / ``limit``).
    """
    return f"{V1}/catalog/{tenant_slug}/{item_id}/projection"


def catalog_refresh(tenant_slug: str, item_id: str) -> str:
    """A catalog item's live-source refresh setting (MFI-31.1): GET / PUT / DELETE."""
    return f"{V1}/catalog/{tenant_slug}/{item_id}/refresh"


def catalog_refresh_check(tenant_slug: str, item_id: str) -> str:
    """Run one live check of a catalog item now (MFI-31.1): POST."""
    return f"{V1}/catalog/{tenant_slug}/{item_id}/refresh/check"


def catalog_drift_alerts(tenant_slug: str) -> str:
    """The workspace's catalog drift alert settings (MFI-31.3): GET / PUT."""
    return f"{V1}/catalog/{tenant_slug}/drift-notifications"


def catalog_drift_events(tenant_slug: str, item_id: str) -> str:
    """A catalog item's drift events (MFI-31.3): GET."""
    return f"{V1}/catalog/{tenant_slug}/{item_id}/drift"


def catalog_drift_dismiss(tenant_slug: str, item_id: str, event_id: str) -> str:
    """Dismiss one drift event's badge and banner (MFI-31.3): POST."""
    return f"{V1}/catalog/{tenant_slug}/{item_id}/drift/{event_id}/dismiss"


def catalog_refresh_policy(tenant_slug: str) -> str:
    """The workspace kill switch for catalog item refresh (MFI-31.1): GET / PUT."""
    return f"{V1}/catalog/{tenant_slug}/refresh-policy"


def tenant_repositories(tenant_slug: str) -> str:
    return f"{V1}/tenants/{tenant_slug}/repositories"


def tenant_repository(tenant_slug: str, repository_id: str | UUID) -> str:
    return f"{V1}/tenants/{tenant_slug}/repositories/{repository_id}"


def tenant_repository_files(tenant_slug: str, repository_id: str | UUID) -> str:
    return f"{tenant_repository(tenant_slug, repository_id)}/files"


def tenant_repository_file_content(
    tenant_slug: str,
    repository_id: str | UUID,
    file_id: str | UUID,
) -> str:
    return f"{tenant_repository_files(tenant_slug, repository_id)}/{file_id}/content"


def tenant_repository_refresh(tenant_slug: str, repository_id: str | UUID) -> str:
    """One-shot manual "Refresh Now" for a repository or a single file (RAR-5.2).

    ``POST`` with an optional ``{"path": …, "branch": …}`` body: a spec-faithful
    re-import that honours the freshness gate and the divergence guard but bypasses
    the auto-refresh cadence and opt-outs.
    """
    return f"{tenant_repository(tenant_slug, repository_id)}/refresh"


def tenant_repository_branch_refresh_rules(tenant_slug: str, repository_id: str | UUID) -> str:
    """Per-branch refresh rules of a repository (RAR-6.4, #3541).

    ``GET`` reads the rules and each tracked branch's effective settings; ``PUT``
    ``{"rules": [...]}`` replaces the whole set.
    """
    return f"{tenant_repository(tenant_slug, repository_id)}/branch-refresh-rules"


def tenant_repository_refresh_history(tenant_slug: str, repository_id: str | UUID) -> str:
    """Refresh-cycle audit history for a repository (RAR-5.3).

    ``GET`` newest-first, offset-paginated; ``?path=`` narrows it to one file lineage.
    """
    return f"{tenant_repository(tenant_slug, repository_id)}/refresh-history"


def tenant_repository_spec_catalog(tenant_slug: str) -> str:
    """Tenant-wide catalog of discovered specs (REPO-6.4), filterable by repository."""
    return f"{V1}/tenants/{tenant_slug}/repository-files"


def tenant_repository_import_spec(tenant_slug: str, import_id: str | UUID) -> str:
    """Stored import spec and materialized refresh status for one file lineage (RAR-1.5).

    ``import_id`` is the import-spec row id by default; with ``?path=`` it is
    reinterpreted as the *repository* id and the lineage is resolved by path
    (optionally scoped with ``&branch=``).
    """
    return f"{V1}/tenants/{tenant_slug}/repository-imports/{import_id}/spec"


def tenant_mcp_policy(tenant_slug: str) -> str:
    """Tenant MCP governance policy (GET/PUT; MTG-3.1 / MTG-5.3)."""
    return f"{V1}/tenants/{tenant_slug}/mcp-policy"


def tenant_mcp_keys(tenant_slug: str) -> str:
    """MCP API keys collection for a tenant (MTG-3.2)."""
    return f"{V1}/tenants/{tenant_slug}/mcp-keys"


def tenant_mcp_key(tenant_slug: str, key_id: str | UUID) -> str:
    """One MCP API key's public metadata (MTG-3.2)."""
    return f"{tenant_mcp_keys(tenant_slug)}/{key_id}"


def tenant_mcp_key_capabilities(tenant_slug: str, key_id: str | UUID) -> str:
    """Per-key capability grants (PUT; MTG-3.3 / MTG-5.3)."""
    return f"{tenant_mcp_key(tenant_slug, key_id)}/capabilities"


def mcp_endpoints(tenant_slug: str) -> str:
    """MCP catalog endpoints collection (list / register)."""
    return f"{V1}/mcp/{tenant_slug}/endpoints"


def mcp_endpoint(tenant_slug: str, endpoint_id: str | UUID) -> str:
    """A single MCP catalog endpoint by id (show)."""
    return f"{mcp_endpoints(tenant_slug)}/{endpoint_id}"


def mcp_endpoint_credentials(tenant_slug: str, endpoint_id: str | UUID) -> str:
    """Outbound credential resource for one MCP catalog endpoint (set/clear)."""
    return f"{mcp_endpoint(tenant_slug, endpoint_id)}/credentials"


def mcp_endpoint_discover(tenant_slug: str, endpoint_id: str | UUID) -> str:
    """Trigger a discovery run for one MCP catalog endpoint (POST → job)."""
    return f"{mcp_endpoint(tenant_slug, endpoint_id)}/discover"


def mcp_endpoint_test(tenant_slug: str, endpoint_id: str | UUID) -> str:
    """Invoke one cataloged capability against the live MCP server (test harness, POST)."""
    return f"{mcp_endpoint(tenant_slug, endpoint_id)}/test"


def mcp_endpoint_job(
    tenant_slug: str,
    endpoint_id: str | UUID,
    job_id: str | UUID,
) -> str:
    """Poll one discovery job's status snapshot (state, version_id/error)."""
    return f"{mcp_endpoint(tenant_slug, endpoint_id)}/jobs/{job_id}"


def mcp_endpoint_version_lint(
    tenant_slug: str,
    endpoint_id: str | UUID,
    version_id: str | UUID,
) -> str:
    """Stored/recomputed lint score + grade for one version snapshot."""
    return f"{mcp_endpoint(tenant_slug, endpoint_id)}/versions/{version_id}/lint"


def mcp_version_lint_policy(
    tenant_slug: str,
    endpoint_id: str | UUID,
    version_id: str | UUID,
) -> str:
    """Style-guide policy evaluation for one MCP version snapshot."""
    return f"{mcp_endpoint(tenant_slug, endpoint_id)}/versions/{version_id}/lint/policy"


def mcp_endpoint_version_conformance(
    tenant_slug: str,
    endpoint_id: str | UUID,
    version_id: str | UUID,
) -> str:
    """MCP protocol conformance + agent-readiness report for one version snapshot."""
    return f"{mcp_endpoint(tenant_slug, endpoint_id)}/versions/{version_id}/conformance"


def mcp_conformance_rules() -> str:
    """Registry-level MCP conformance rule catalog (no tenant scope)."""
    return f"{V1}/mcp/conformance/rules"


def mcp_registry_servers(tenant_slug: str) -> str:
    """The tenant's MCP Registry API v0.1 server list (AAU-5.3, #5724)."""
    return f"{V1}/tenants/{tenant_slug}/mcp-registry/v0.1/servers"


def agent_toolset_server_json(tenant_slug: str, toolset_id: str | UUID) -> str:
    """One agent toolset as a registry ``server.json`` (AAU-5.1, #5722)."""
    return f"{V1}/tenants/{tenant_slug}/agent-toolsets/{toolset_id}/server.json"


def agent_access_server_json(tenant_slug: str) -> str:
    """Every enabled agent toolset of the tenant as one ``server.json`` (AAU-5.1, #5722)."""
    return f"{V1}/tenants/{tenant_slug}/agent-access/server.json"


def mcp_endpoint_sources(tenant_slug: str, endpoint_id: str | UUID) -> str:
    """An MCP endpoint's linked source associations (CLX-3.2, #4856)."""
    return f"{mcp_endpoint(tenant_slug, endpoint_id)}/sources"


def mcp_endpoint_source(
    tenant_slug: str, endpoint_id: str | UUID, source_id: str | UUID
) -> str:
    """One linked source association."""
    return f"{mcp_endpoint_sources(tenant_slug, endpoint_id)}/{source_id}"


def mcp_endpoint_source_sbom(
    tenant_slug: str, endpoint_id: str | UUID, source_id: str | UUID
) -> str:
    """Attach an SBOM to a linked source."""
    return f"{mcp_endpoint_source(tenant_slug, endpoint_id, source_id)}/sbom"


def mcp_endpoint_version_trust_posture(
    tenant_slug: str,
    endpoint_id: str | UUID,
    version_id: str | UUID,
) -> str:
    """MCP source / supply-chain / trust-posture report for one version snapshot (CLX-3.2)."""
    return f"{mcp_endpoint(tenant_slug, endpoint_id)}/versions/{version_id}/trust-posture"


def mcp_trust_posture_rules() -> str:
    """Registry-level MCP trust-posture rule catalog (no tenant scope)."""
    return f"{V1}/mcp/trust-posture/rules"


def mcp_probe_catalog() -> str:
    """Registry-level MCP probe catalog: probes, profiles, classification tiers (CLX-3.3, #4857)."""
    return f"{V1}/mcp/probes/catalog"


def mcp_endpoint_probe_targets(tenant_slug: str, endpoint_id: str | UUID) -> str:
    """An MCP endpoint's active-probe allowlist (CLX-3.3, #4857)."""
    return f"{mcp_endpoint(tenant_slug, endpoint_id)}/probe-targets"


def mcp_endpoint_probe_target(
    tenant_slug: str, endpoint_id: str | UUID, target_id: str | UUID
) -> str:
    """One allowlist entry."""
    return f"{mcp_endpoint_probe_targets(tenant_slug, endpoint_id)}/{target_id}"


def mcp_endpoint_version_probe(
    tenant_slug: str, endpoint_id: str | UUID, version_id: str | UUID
) -> str:
    """Run a probe profile against one version snapshot (CLX-3.3, #4857)."""
    return f"{mcp_endpoint(tenant_slug, endpoint_id)}/versions/{version_id}/probe"


def mcp_endpoint_probe_runs(tenant_slug: str, endpoint_id: str | UUID) -> str:
    """An MCP endpoint's probe-run audit trail (CLX-3.3, #4857)."""
    return f"{mcp_endpoint(tenant_slug, endpoint_id)}/probe-runs"


def mcp_endpoint_trust_baseline(tenant_slug: str, endpoint_id: str | UUID) -> str:
    """An MCP endpoint's approved trust baseline: approve (POST) / read (GET) (CLX-3.4, #4858)."""
    return f"{mcp_endpoint(tenant_slug, endpoint_id)}/trust-baseline"


def mcp_endpoint_trust_drift(tenant_slug: str, endpoint_id: str | UUID) -> str:
    """Diff an MCP endpoint's current snapshot against its approved baseline (CLX-3.4, #4858)."""
    return f"{mcp_endpoint(tenant_slug, endpoint_id)}/trust-drift"


def mcp_shadowing(tenant_slug: str) -> str:
    """Shadowed/duplicate tool names across a tenant's enabled host scope (CLX-3.4, #4858)."""
    return f"{V1}/mcp/{tenant_slug}/data-quality/shadowing"


def projects(tenant_slug: str) -> str:
    return f"{V1}/projects/{tenant_slug}"


def project(tenant_slug: str, project_id: str | UUID) -> str:
    return f"{V1}/projects/{tenant_slug}/{project_id}"


def project_deletion_impact(tenant_slug: str, project_id: str | UUID) -> str:
    """What permanently deleting a project would destroy (CLI 3.5)."""
    return f"{V1}/projects/{tenant_slug}/{project_id}/deletion-impact"


def project_by_slug(tenant_slug: str, project_slug: str) -> str:
    return f"{V1}/projects/{tenant_slug}/by-slug/{project_slug}"


def versions(tenant_slug: str, project_id: str | UUID) -> str:
    return f"{V1}/versions/{tenant_slug}/{project_id}"


def version_record(
    tenant_slug: str,
    project_id: str | UUID,
    version_record_id: str | UUID,
) -> str:
    return f"{V1}/versions/{tenant_slug}/{project_id}/{version_record_id}"


def version_by_semver(
    tenant_slug: str,
    project_id: str | UUID,
    version_semver: str,
) -> str:
    return f"{V1}/versions/{tenant_slug}/{project_id}/by-version/{version_semver}"


def version_lint(
    tenant_slug: str,
    project_id: str | UUID,
    version_record_id: str | UUID,
) -> str:
    """Quality-scoring / lint report for a version (GET .../lint)."""
    return f"{version_record(tenant_slug, project_id, version_record_id)}/lint"


def classified_diff(tenant_slug: str) -> str:
    """POST classified OpenAPI diff (CTG-1.2 / CTG-2.1 CI gate).

    Body: ``{base: {project, version}, head: {inline}|{project, version}}``.
    Default JSON; ``Accept: text/markdown`` returns the CTG-1.3 changelog.
    """
    return f"{V1}/diff/{tenant_slug}/classified"


def version_compatibility_evidence(
    tenant_slug: str,
    project_id: str | UUID,
) -> str:
    """POST independent oasdiff compatibility evidence for a revision pair."""
    return f"{V1}/versions/{tenant_slug}/{project_id}/compatibility/evidence"


def contract_suite(tenant_slug: str, version_ref: str) -> str:
    """POST a contract-suite compilation for one version (ECA-1.1).

    ``version_ref`` is the path-shaped reference the schema surface uses without a trailing
    type segment — ``project/{slug}/{version}`` or ``catalog/{item}/{version}`` — and is
    carried as multiple path segments, which is why it is interpolated rather than escaped.
    """
    return f"{V1}/tenants/{tenant_slug}/contracts/{version_ref}/suite"


def contract_check(tenant_slug: str) -> str:
    """POST recorded exchanges to check against a version; stores nothing (SCT-2.5, #7382).

    The version reference travels in the body (``spec``), not the path.
    """
    return f"{V1}/tenants/{tenant_slug}/contracts/check"


def contract_check_trace(tenant_slug: str) -> str:
    """POST a workflow trace to check against a stored Arazzo workflow; stores nothing (SCT-4.3)."""
    return f"{V1}/tenants/{tenant_slug}/contracts/check-trace"


def saved_contracts(tenant_slug: str) -> str:
    """GET (list) the workspace's saved contracts (SCT-3.2); filters go in the query string."""
    return f"{V1}/tenants/{tenant_slug}/contracts"


def saved_contract(tenant_slug: str, slug: str) -> str:
    """One saved contract by handle (SCT-3.2)."""
    return f"{saved_contracts(tenant_slug)}/{quote(slug, safe='')}"


def saved_contract_cases(tenant_slug: str, slug: str) -> str:
    """GET a saved contract's cases, in order (SCT-3.2)."""
    return f"{saved_contract(tenant_slug, slug)}/cases"


def saved_contract_file(tenant_slug: str, slug: str) -> str:
    """GET (``?format=json``) or PUT a saved contract as an ``apiome.contract/v1`` file (SCT-3.5)."""
    return f"{saved_contract(tenant_slug, slug)}/file"


def saved_contract_status(tenant_slug: str, slug: str) -> str:
    """GET a saved contract's latest verdict per version its policy names (SCT-3.3)."""
    return f"{saved_contract(tenant_slug, slug)}/status"


def saved_contract_restore(tenant_slug: str, ref: str) -> str:
    """POST to restore a deleted contract, named by its id or the handle it had (SCT-3.2)."""
    return f"{saved_contract(tenant_slug, ref)}/restore"


def saved_contract_runs(tenant_slug: str, slug: str) -> str:
    """POST (start) or GET (list) a saved contract's runs (SCT-3.3)."""
    return f"{saved_contract(tenant_slug, slug)}/runs"


def saved_contract_run(tenant_slug: str, slug: str, number: int) -> str:
    """GET one run of a saved contract, with its report once finished (SCT-3.3)."""
    return f"{saved_contract_runs(tenant_slug, slug)}/{int(number)}"


def contract_run(tenant_slug: str, version_ref: str) -> str:
    """POST a contract-suite execution against a verification target (ECA-2.1 / ECA-2.2).

    Compiles the suite, resolves the target, runs cases, and always records ECA-1.3 evidence.
    ``version_ref`` uses the same path-shaped grammar as :func:`contract_suite`.
    """
    return f"{V1}/tenants/{tenant_slug}/contracts/{version_ref}/run"


def check_suite(tenant_slug: str, project: str, version: str) -> str:
    """POST (run) or GET (latest evaluation of) the API change check suite (GNC-3.1).

    ``project`` is a slug or id and ``version`` a label or revision id; both are path segments.
    """
    return f"{V1}/tenants/{tenant_slug}/projects/{project}/versions/{version}/check-suite"


def check_suite_run(tenant_slug: str, project: str, run_id: str) -> str:
    """GET one API change check suite evaluation by id — the drill-down (GNC-3.1)."""
    return f"{V1}/tenants/{tenant_slug}/projects/{project}/check-suite/runs/{run_id}"


def schema_validate(tenant_slug: str, schema_ref: str) -> str:
    """POST one payload for validation against a cataloged schema (IXH-5.1).

    ``schema_ref`` is the path-shaped schema reference — ``project/{slug}/{version}[/{type}]``,
    ``catalog/{item}/{version}[/{type}]``, or ``registry/{namespace}/{name}`` — carried as
    multiple path segments, which is why it is interpolated rather than escaped (the server
    route uses a ``:path`` converter; a ``%2F``-encoded reference would be split apart again
    by the ASGI server before routing).
    """
    return f"{V1}/tenants/{tenant_slug}/schemas/{schema_ref}/validate"


def schema_validate_local(tenant_slug: str, name: Optional[str]) -> str:
    """POST one payload for validation against a spec sent with the request (SCT-9.4).

    The reference is ``local``, or ``local/{name}`` with the name percent-encoded: a definition of a
    JSON Schema file may hold any character.
    """
    return schema_validate(tenant_slug, f"local/{quote(name, safe='')}" if name else "local")


def schema_synthesize(tenant_slug: str, schema_ref: str) -> str:
    """POST a sample-payload synthesis request for a cataloged schema (IXH-5.2).

    ``schema_ref`` uses the same path-shaped grammar as :func:`schema_validate`, so a
    payload can be generated and then validated against the very same reference.
    """
    return f"{V1}/tenants/{tenant_slug}/schemas/{schema_ref}/synthesize"


def verification_run_export(tenant_slug: str, run_id: str) -> str:
    """GET one verification run as JSON or JUnit (ECA-1.3 export; used by ECA-2.2 CLI).

    Callers append ``?format=json`` or ``?format=junit``. The server reproduces stored counts
    rather than re-tallying, so the artifact cannot disagree with the evidence record.
    """
    return f"{V1}/tenants/{tenant_slug}/verification-runs/{run_id}/export"


def version_compatibility_evidence_list(
    tenant_slug: str,
    project_id: str | UUID,
    version_record_id: str | UUID,
) -> str:
    """GET persisted oasdiff compatibility evidence for one revision."""
    return (
        f"{version_record(tenant_slug, project_id, version_record_id)}"
        "/compatibility/evidence"
    )


def version_lint_policy(
    tenant_slug: str,
    project_id: str | UUID,
    version_id: str | UUID,
) -> str:
    """Style-guide policy evaluation for a catalog revision (GET .../lint/policy)."""
    return f"{version_record(tenant_slug, project_id, version_id)}/lint/policy"


def version_lint_gate(
    tenant_slug: str,
    project_id: str | UUID,
    version_id: str | UUID,
) -> str:
    """Lint CI gate evaluation + artifact emission for a revision (GET .../lint/gate)."""
    return f"{version_record(tenant_slug, project_id, version_id)}/lint/gate"


def version_lint_fixes(
    tenant_slug: str,
    project_id: str | UUID,
    version_id: str | UUID,
) -> str:
    """Lint-fix plan over a stored revision (GET .../lint/fixes, GVM-3.2)."""
    return f"{version_record(tenant_slug, project_id, version_id)}/lint/fixes"


def version_lint_fixes_apply(
    tenant_slug: str,
    project_id: str | UUID,
    version_id: str | UUID,
) -> str:
    """Apply lint fixes as a new revision (POST .../lint/fixes/apply, GVM-3.2)."""
    return f"{version_lint_fixes(tenant_slug, project_id, version_id)}/apply"


def version_lint_evidence(
    tenant_slug: str,
    project_id: str | UUID,
    version_id: str | UUID,
) -> str:
    """Immutable lint evidence runs for a revision (GET .../lint/evidence)."""
    return f"{version_record(tenant_slug, project_id, version_id)}/lint/evidence"


def mcp_endpoint_version_lint_gate(
    tenant_slug: str,
    endpoint_id: str | UUID,
    version_id: str | UUID,
) -> str:
    """Lint CI gate evaluation for an MCP endpoint snapshot (GET .../lint/gate)."""
    return f"{mcp_endpoint(tenant_slug, endpoint_id)}/versions/{version_id}/lint/gate"


def version_publish(
    tenant_slug: str,
    project_id: str | UUID,
    version_record_id: str | UUID,
) -> str:
    return f"{version_record(tenant_slug, project_id, version_record_id)}/publish"


def version_unpublish(
    tenant_slug: str,
    project_id: str | UUID,
    version_record_id: str | UUID,
) -> str:
    return f"{version_record(tenant_slug, project_id, version_record_id)}/unpublish"


def version_original(
    tenant_slug: str,
    project_id: str | UUID,
    version_record_id: str | UUID,
    part: str | None = None,
) -> str:
    """``…/original`` (or ``…/original/{part}``): GET downloads the stored original (COA-5.7)."""
    from apiome_cli.version_original import original_suffix

    return f"{version_record(tenant_slug, project_id, version_record_id)}{original_suffix(part)}"


def version_freeze(
    tenant_slug: str,
    project_id: str | UUID,
    version_record_id: str | UUID,
) -> str:
    """``…/freeze-schema``: POST freezes, GET reports, DELETE unfreezes (#3214)."""
    return f"{version_record(tenant_slug, project_id, version_record_id)}/freeze-schema"


def version_mock(
    tenant_slug: str,
    project_id: str | UUID,
    version_record_id: str | UUID,
) -> str:
    """Hosted-mock toggle for a published version (``PUT …/mock``, SIM-2.1/#4422)."""
    return f"{version_record(tenant_slug, project_id, version_record_id)}/mock"


def version_mock_scenarios(
    tenant_slug: str,
    project_id: UUID,
    version_record_id: UUID,
) -> str:
    """Scenario definitions and version-level chaos (``GET|PUT …/mock/scenarios``, SIM-4.2/4.3)."""
    return f"{version_record(tenant_slug, project_id, version_record_id)}/mock/scenarios"


def version_mock_correlation(
    tenant_slug: str,
    project_id: UUID,
    version_record_id: UUID,
) -> str:
    """Response-correlation settings (``GET|PUT …/mock/correlation``, MSC-1.1/#5527)."""
    return f"{version_record(tenant_slug, project_id, version_record_id)}/mock/correlation"


def version_mock_fixture_packs(
    tenant_slug: str,
    project_id: UUID,
    version_record_id: UUID,
) -> str:
    """Fixture packs and their content digests (``GET|PUT …/mock/fixture-packs``, PMR-2.2/#4745)."""
    return f"{version_record(tenant_slug, project_id, version_record_id)}/mock/fixture-packs"


def version_mock_preview(
    tenant_slug: str,
    project_id: UUID,
    version_record_id: UUID,
) -> str:
    """Dry-run mock render (``POST …/mock/preview``, MSC-1.2/#5528).

    Renders one synthetic request against the version's mock — optionally against an unsaved
    settings override — and returns the status, headers, body and decision trace.
    """
    return f"{version_record(tenant_slug, project_id, version_record_id)}/mock/preview"


def mock_usage(tenant_slug: str) -> str:
    """Tenant mock usage counters and daily rollups (``GET /v1/mocks/{tenant}/usage``, SIM-1.5)."""
    return f"{V1}/mocks/{tenant_slug}/usage"


def classes(tenant_slug: str) -> str:
    return f"{V1}/classes/{tenant_slug}"


def class_record(tenant_slug: str, class_id: str | UUID) -> str:
    return f"{V1}/classes/{tenant_slug}/{class_id}"


def class_properties(tenant_slug: str, class_id: str | UUID) -> str:
    """``POST`` attaches a property to a class; ``GET`` lists them."""
    return f"{V1}/classes/{tenant_slug}/{class_id}/properties"


def class_tags(tenant_slug: str, class_id: str | UUID) -> str:
    """``POST {tag_id}`` assigns a project tag to a class; ``GET`` lists them."""
    return f"{V1}/project-tags/{tenant_slug}/classes/{class_id}"


def primitives(tenant_slug: str) -> str:
    return f"{V1}/primitives/{tenant_slug}"


def primitive(tenant_slug: str, primitive_id: str | UUID) -> str:
    return f"{V1}/primitives/{tenant_slug}/{primitive_id}"


def primitives_import(tenant_slug: str) -> str:
    return f"{V1}/primitives/{tenant_slug}/import"


def primitives_import_review(tenant_slug: str) -> str:
    """``POST`` classifies an import's types (new / identical / conflict) without writing."""
    return f"{V1}/primitives/{tenant_slug}/import/review"


def properties(tenant_slug: str, project_id: str | UUID) -> str:
    return f"{V1}/properties/{tenant_slug}/{project_id}"


def property_record(
    tenant_slug: str,
    project_id: str | UUID,
    property_id: str | UUID,
) -> str:
    return f"{V1}/properties/{tenant_slug}/{project_id}/{property_id}"


def classes_with_properties_tags(tenant_slug: str, version_record_id: str | UUID) -> str:
    """Every class of a version with its properties and class tags inline (one call)."""
    return f"{V1}/classes/{tenant_slug}/version/{version_record_id}/with-properties-tags"


def version_fork(tenant_slug: str, target_project_id: str | UUID) -> str:
    """Fork a revision of another project into ``target_project_id`` (CLI 4.4)."""
    return f"{V1}/versions/{tenant_slug}/{target_project_id}/fork"


def project_tags(tenant_slug: str, project_id: str | UUID) -> str:
    """The project's class-tag library (``apiome.tags``)."""
    return f"{V1}/project-tags/{tenant_slug}/{project_id}"


def version_compatibility(tenant_slug: str, project_id: str | UUID) -> str:
    """Native compatibility check of two revisions (POST; CLI 4.8, #3215)."""
    return f"{V1}/versions/{tenant_slug}/{project_id}/compatibility"


def version_branches(tenant_slug: str, project_id: str | UUID) -> str:
    """``GET`` a project's named version branches (each with its ``tip_version_id``)."""
    return f"{versions(tenant_slug, project_id)}/version-branches"


def version_tags(tenant_slug: str, project_id: str | UUID) -> str:
    """The project's version tags (named refs to revisions)."""
    return f"{V1}/version-tags/{tenant_slug}/{project_id}"


def version_tag_record(tenant_slug: str, project_id: str | UUID, tag_id: str) -> str:
    """One version tag (DELETE removes it)."""
    return f"{version_tags(tenant_slug, project_id)}/{tag_id}"


def paths(tenant_slug: str, version_record_id: str | UUID) -> str:
    return f"{V1}/paths/{tenant_slug}/{version_record_id}"


def path_record(
    tenant_slug: str,
    version_record_id: str | UUID,
    path_id: str | UUID,
) -> str:
    return f"{paths(tenant_slug, version_record_id)}/{path_id}"


def path_operations(
    tenant_slug: str,
    version_record_id: str | UUID,
    path_id: str | UUID,
) -> str:
    return f"{path_record(tenant_slug, version_record_id, path_id)}/operations"


def path_operation(
    tenant_slug: str,
    version_record_id: str | UUID,
    path_id: str | UUID,
    operation_id: str | UUID,
) -> str:
    return f"{path_operations(tenant_slug, version_record_id, path_id)}/{operation_id}"


def path_full(
    tenant_slug: str,
    version_record_id: str | UUID,
    path_id: str | UUID,
) -> str:
    return f"{path_record(tenant_slug, version_record_id, path_id)}/full"


def browse_tenants() -> str:
    return f"{V1}/browse/tenants"


def browse_projects(tenant_slug: str) -> str:
    return f"{V1}/browse/tenants/{tenant_slug}/projects"


def browse_versions(tenant_slug: str, project_slug: str) -> str:
    return f"{V1}/browse/tenants/{tenant_slug}/projects/{project_slug}/versions"


def schema_export(tenant_slug: str, project_slug: str, version_slug: str) -> str:
    return f"{V1}/schema/{tenant_slug}/{project_slug}/{version_slug}"


def swagger_export(tenant_slug: str, project_slug: str, version_slug: str) -> str:
    return f"{V1}/swagger/{tenant_slug}/{project_slug}/{version_slug}"


def arazzo_export(tenant_slug: str, project_slug: str, version_slug: str) -> str:
    return f"{V1}/arazzo/{tenant_slug}/{project_slug}/{version_slug}"


def json_export(tenant_slug: str, project_slug: str, version_slug: str) -> str:
    return f"{V1}/json/{tenant_slug}/{project_slug}/{version_slug}"


def shadow_report(tenant_slug: str) -> str:
    """GET the shadow-API report: gateway inventory against the catalog (CDG-1.6)."""
    return f"{V1}/tenants/{tenant_slug}/shadow-report"


def connectors(tenant_slug: str) -> str:
    """GET / POST the tenant's catalog connectors (CDG-1.1, CDG-1.7)."""
    return f"{V1}/tenants/{tenant_slug}/connectors"


def connector(tenant_slug: str, connector_id: str) -> str:
    """GET / PATCH / DELETE one connector."""
    return f"{connectors(tenant_slug)}/{quote(connector_id, safe='')}"


def connector_dry_run(tenant_slug: str) -> str:
    """POST a connector dry run: ask the provider once, store nothing (CDG-1.7)."""
    return f"{connectors(tenant_slug)}/dry-run"


def connector_credentials(tenant_slug: str, connector_id: str) -> str:
    """PUT a connector's credential (replaced as a whole, never returned)."""
    return f"{connector(tenant_slug, connector_id)}/credentials"


def connector_sync(tenant_slug: str, connector_id: str) -> str:
    """POST to sync a connector now; answers with the finished run."""
    return f"{connector(tenant_slug, connector_id)}/sync"


def connector_items(tenant_slug: str, connector_id: str) -> str:
    """GET a connector's inventory (the remote APIs it has seen)."""
    return f"{connector(tenant_slug, connector_id)}/items"


def connector_runs(tenant_slug: str, connector_id: str) -> str:
    """GET a connector's own sync runs, newest first."""
    return f"{connector(tenant_slug, connector_id)}/runs"


def refresh_runs(tenant_slug: str) -> str:
    """GET the refresh ledger: Git refresh jobs and connector runs, interleaved (CDG-1.7)."""
    return f"{V1}/tenants/{tenant_slug}/refresh-runs"


def teams(tenant_slug: str) -> str:
    """GET / POST the tenant's teams (CDG-2.1, CDG-2.4)."""
    return f"{V1}/tenants/{tenant_slug}/teams"


def team(tenant_slug: str, team_slug: str) -> str:
    """GET / PATCH / DELETE one team, by slug."""
    return f"{teams(tenant_slug)}/{quote(team_slug, safe='')}"


def team_members(tenant_slug: str, team_slug: str) -> str:
    """PUT a team's complete membership (replaces every member)."""
    return f"{team(tenant_slug, team_slug)}/members"


def entity_owner(tenant_slug: str, kind: str, entity_id: str) -> str:
    """GET / PUT / DELETE the owner team of one catalog entity (CDG-2.2)."""
    return (
        f"{V1}/tenants/{tenant_slug}/owners/{quote(kind, safe='')}/"
        f"{quote(entity_id, safe='')}"
    )


def graph_dependencies(tenant_slug: str, kind: str, entity: str) -> str:
    """GET / PUT an entity's declared dependencies (CDG-3.2); ``entity`` is an id or a slug."""
    return f"{V1}/graph/{tenant_slug}/entities/{quote(kind, safe='')}/{quote(entity, safe='')}/dependencies"


def graph_blast_radius(tenant_slug: str) -> str:
    """POST a blast-radius question (CDG-3.3)."""
    return f"{V1}/graph/{tenant_slug}/blast-radius"


def graph_export(tenant_slug: str) -> str:
    """GET the dependency graph as JSON or DOT (CDG-3.6); filters go in the query string."""
    return f"{V1}/graph/{tenant_slug}/export"


def schema_registry(tenant_slug: str) -> str:
    """The Apiome schema registry routes of a tenant (CDG-4.2); ``…/config``, ``…/subjects``."""
    return f"{V1}/tenants/{tenant_slug}/schema-registry"


def schema_subject(tenant_slug: str, subject: str) -> str:
    """GET / PUT / DELETE one schema subject (CDG-4.2); ``…/versions`` lists or registers."""
    return f"{schema_registry(tenant_slug)}/subjects/{quote(subject, safe='')}"


def confluent_compatibility(tenant_slug: str, subject: str, version: str | None = None) -> str:
    """POST a compatibility check on the Confluent-compatible API (CDG-4.3).

    Without ``version`` the schema is tested against the versions the subject's level selects.
    """
    path = f"/registry/schema/{quote(tenant_slug, safe='')}/compatibility/subjects/{quote(subject, safe='')}/versions"
    return f"{path}/{quote(version, safe='')}" if version else path


def cli_login() -> str:
    """Start a browser-approved ``apiome login`` (#5501); anonymous."""
    return f"{V1}/cli/login"


def cli_login_token() -> str:
    """Poll a started login with its device code; anonymous."""
    return f"{V1}/cli/login/token"


def cli_login_key() -> str:
    """``DELETE`` revokes the presenting CLI login key (``apiome logout``)."""
    return f"{V1}/cli/login/key"


def sdk_compatibility(tenant_slug: str, project: str) -> str:
    """``GET`` the SGD-2.1 (#4735) generator compatibility manifest for a project's revision.

    Pass ``?version=`` (a revision id or label) for a revision other than the latest.
    """
    return f"{V1}/tenants/{quote(tenant_slug, safe='')}/projects/{quote(project, safe='')}/sdk-compatibility"


def usage_ingest(tenant_slug: str) -> str:
    """``POST`` a batch of ``apiome.usage.event/v1`` events — the RDG-1.2 (#5760) ingest door.

    The tenant is the API key's; the slug only names the route.
    """
    return f"{V1}/tenants/{quote(tenant_slug, safe='')}/usage/ingest"


def usage_har_source(tenant_slug: str) -> str:
    """``POST`` find, check or create a project's ``har`` usage source — RDG-1.4 (#5762)."""
    return f"{V1}/tenants/{quote(tenant_slug, safe='')}/usage/sources/har"


def agent_invocations_export(tenant_slug: str) -> str:
    """One finalized UTC day of the agent invocation audit, JSON Lines or CSV (ATQ-4.5, #5847)."""
    return f"{V1}/tenants/{quote(tenant_slug, safe='')}/agent-invocations/export"


def arazzo_version_workflows(tenant_slug: str, version_id: str | UUID) -> str:
    """The Arazzo workflows persisted for one revision (COA-1.3/1.5, #7039/#7041)."""
    return f"{V1}/workflows/{tenant_slug}/versions/{version_id}"


def arazzo_version_workflow(tenant_slug: str, version_id: str | UUID, workflow_id: str) -> str:
    """One persisted Arazzo workflow of a revision, by its ``workflowId`` (COA-1.5, #7041)."""
    return f"{arazzo_version_workflows(tenant_slug, version_id)}/workflows/{quote(workflow_id, safe='')}"


def arazzo_version_workflow_run(
    tenant_slug: str, version_id: str | UUID, workflow_id: str
) -> str:
    """Run one persisted Arazzo workflow against a verification target (COA-1.7, #7043)."""
    return f"{arazzo_version_workflow(tenant_slug, version_id, workflow_id)}/run"


def arazzo_catalog_workflows(
    tenant_slug: str, item_id: str | UUID, revision_id: str | UUID | None = None
) -> str:
    """A catalog item's Arazzo workflows: its latest revision, or ``revision_id`` when given."""
    base = f"{V1}/workflows/{tenant_slug}/catalog/{item_id}"
    return base if revision_id is None else f"{base}/revisions/{revision_id}"


def openapi_upgrade_plan(tenant_slug: str) -> str:
    """Plan an OpenAPI version upgrade of a document or a version, with no write (COA-2.6)."""
    return f"{V1}/openapi-upgrade/{tenant_slug}/plan"


def openapi_upgrade_apply(tenant_slug: str) -> str:
    """Apply a reviewed OpenAPI upgrade plan as a new version of the project (COA-2.6)."""
    return f"{V1}/openapi-upgrade/{tenant_slug}/apply"


def lint_fixes_plan() -> str:
    """Lint-fix plan over a posted document — file mode (POST /v1/lint/fixes/plan, GVM-3.2)."""
    return f"{V1}/lint/fixes/plan"
