"""Tests for the product wording of the generated OpenAPI document (SCP-2, #8021)."""

from __future__ import annotations

import re
from typing import Any, Iterator, Tuple

import pytest
import yaml

from app.openapi_enrichment import enrich_openapi_spec
from app.openapi_wording import apply_product_wording, product_wording

#: "catalog" as a word of prose, the same shape :mod:`app.openapi_wording` rewrites.
_PROSE_CATALOG = re.compile(
    r"(?<![\w/.\-`'\"_{\[=$@#])catalog(?:ue)?s?(?![\w/\-`'\"_}\]=(]|\.\w)", re.IGNORECASE
)
_THIRD_PARTY = re.compile(r"(Backstage|Compass)(?:'s)? (?:software )?catalogs?|Software Catalog", re.IGNORECASE)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Get Catalog Item", "Get Library Item"),
        ("List Catalog Items", "List Library Items"),
        ("Catalog Item Detail schema.", "Library Item Detail schema."),
        ("Response payload for catalog refresh.", "Response payload for API Library refresh."),
        ("Successful response for put catalog drift settings.", "Successful response for put API Library drift settings."),
        ("Search Mcp Catalog", "Search Mcp Library"),
        ("List a tenant's cataloged MCP servers.", "List a tenant's imported MCP servers."),
        ("Cataloging a server stores its tools.", "Importing a server stores its tools."),
        ("A catalog-wide activity stream.", "A library-wide activity stream."),
        ("Faceted MCP Catalog Search", "Faceted MCP Library Search"),
        ("List Tenant Repository Spec Catalog", "List Tenant Repository Spec List"),
        ("Return the trust-posture rule catalog.", "Return the trust-posture rule list."),
        ("The mock-authoring catalogue for this version.", "The mock-authoring list for this version."),
        ("Stored in a catalog.", "Stored in an API Library."),
        ("Every tenant's catalogs.", "Every tenant's API Libraries."),
    ],
)
def test_catalog_is_named_as_the_product_names_it(text: str, expected: str) -> None:
    assert product_wording(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "GET /v1/catalog/{tenant}/entities",
        "The `catalog` kind key.",
        "One of 'catalog', 'types' or 'project'.",
        "Stored on catalog_item_id.",
        "Reads a Backstage catalog and its catalog-info.yaml files.",
        "Tagged mcp-catalog.",
        "No such word here.",
    ],
)
def test_identifiers_paths_and_third_party_names_are_kept(text: str) -> None:
    assert product_wording(text) == text


def test_only_summaries_and_descriptions_are_rewritten() -> None:
    spec = {
        "paths": {
            "/v1/catalog/{tenant}": {
                "get": {
                    "operationId": "list_catalog_items",
                    "summary": "List Catalog Items",
                    "tags": ["catalog"],
                    "responses": {"200": {"description": "The catalog items."}},
                }
            }
        },
        "components": {"schemas": {"CatalogItem": {"title": "CatalogItem", "description": "A catalog item."}}},
    }
    apply_product_wording(spec)
    operation = spec["paths"]["/v1/catalog/{tenant}"]["get"]
    assert operation["summary"] == "List Library Items"
    assert operation["operationId"] == "list_catalog_items"
    assert operation["tags"] == ["catalog"]
    assert operation["responses"]["200"]["description"] == "The library items."
    assert spec["components"]["schemas"]["CatalogItem"] == {"title": "CatalogItem", "description": "A library item."}


def _prose(node: Any, path: str = "") -> Iterator[Tuple[str, str]]:
    """Yield ``(path, text)`` for every summary and description under ``node``."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("summary", "description") and isinstance(value, str):
                yield f"{path}/{key}", value
            else:
                yield from _prose(value, f"{path}/{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _prose(value, f"{path}/{index}")


def test_the_committed_document_does_not_name_the_catalog() -> None:
    """``openapi.yaml`` is user-facing: its summaries and descriptions say "API Library"."""
    with open("openapi.yaml", encoding="utf-8") as handle:
        spec = yaml.safe_load(handle)
    left = [
        f"{path}: {text[:120]}"
        for path, text in _prose(spec)
        if _PROSE_CATALOG.search(_THIRD_PARTY.sub("", text))
    ]
    assert left == []


def test_enrichment_applies_the_wording() -> None:
    spec = {
        "openapi": "3.1.0",
        "info": {"title": "t", "version": "1"},
        "paths": {
            "/v1/catalog/{tenant}": {
                "get": {"summary": "List Catalog Items", "responses": {"200": {"description": "Successful Response"}}}
            }
        },
    }
    enriched = enrich_openapi_spec(spec)
    operation = enriched["paths"]["/v1/catalog/{tenant}"]["get"]
    assert operation["summary"] == "List Library Items"
    assert operation["responses"]["200"]["description"] == "Successful response for list library items."
