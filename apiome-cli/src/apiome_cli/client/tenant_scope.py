"""Resolve configured tenant scope to ``tenant_slug`` for ``/v1/...`` routes."""

from __future__ import annotations

from uuid import UUID

import typer

from apiome_cli.client import api_paths
from apiome_cli.client.http import RestClient
from apiome_cli.client.list_response import paginate_offset_list
from apiome_cli.config import CliSettings
from apiome_cli.exit_codes import EXIT_USAGE
from apiome_cli.extract.slug import slugify_project_name

_MISSING_TENANT_SCOPE_MESSAGE = (
    "Tenant scope required for this command. "
    "Set --tenant or APIOME_TENANT_ID (UUID or slug)."
)
_MISSING_TENANT_MESSAGE = "Configured tenant was not found on the server."
#: Page size for ``GET /v1/tenants/me``: the server's maximum; a larger one is a 422.
TENANTS_PAGE_LIMIT = 100


def normalize_tenant_ref(value: str) -> str:
    """Validate and normalize a tenant config value (UUID or URL slug)."""
    text = value.strip()
    if not text:
        raise ValueError("tenant cannot be empty")
    try:
        UUID(text)
        return text
    except ValueError:
        return slugify_project_name(text)


def _slug_from_membership(item: dict[str, object]) -> str | None:
    slug = item.get("slug")
    if isinstance(slug, str) and slug.strip():
        return slug.strip()
    return None


def resolve_tenant_ref(ref: str, client: RestClient) -> str:
    """Return the URL slug of a tenant given as a UUID or a slug.

    A slug needs no request. A UUID is matched against the ``id`` of the caller's memberships
    (``GET /v1/tenants/me``); one that matches none exits with the usage code, so a wrong UUID
    never selects another tenant.

    Args:
        ref: Non-blank tenant UUID or slug.
        client: REST client used to list the caller's memberships.

    Returns:
        The tenant's URL slug.
    """
    tenant_ref = normalize_tenant_ref(ref)
    try:
        tenant_uuid = str(UUID(tenant_ref))
    except ValueError:
        return tenant_ref

    items, _total = paginate_offset_list(
        client,
        api_paths.tenants_me(),
        limit=TENANTS_PAGE_LIMIT,
        fetch_all=True,
    )
    for item in items:
        if str(item.get("id")) == tenant_uuid:
            slug = _slug_from_membership(item)
            if slug is not None:
                return slug

    typer.echo(_MISSING_TENANT_MESSAGE, err=True)
    raise typer.Exit(EXIT_USAGE)


def resolve_tenant_slug(settings: CliSettings, client: RestClient) -> str | None:
    """Return the configured tenant's slug, or ``None`` when no tenant is configured."""
    if settings.tenant_id is None or not settings.tenant_id.strip():
        return None
    return resolve_tenant_ref(settings.tenant_id, client)


def require_tenant_slug(settings: CliSettings, client: RestClient) -> str:
    """Return ``tenant_slug`` or exit with usage code when tenant scope is missing."""
    slug = resolve_tenant_slug(settings, client)
    if slug is None:
        typer.echo(_MISSING_TENANT_SCOPE_MESSAGE, err=True)
        raise typer.Exit(EXIT_USAGE)
    return slug
