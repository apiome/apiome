"""Unit test for the shared page-size default (client/pagination.py)."""

from __future__ import annotations

from apiome_cli.client.pagination import DEFAULT_PAGE_LIMIT


def test_default_page_limit_is_positive() -> None:
    """DEFAULT_PAGE_LIMIT must be a positive integer."""
    assert isinstance(DEFAULT_PAGE_LIMIT, int)
    assert DEFAULT_PAGE_LIMIT > 0
