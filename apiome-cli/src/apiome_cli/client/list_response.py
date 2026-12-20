"""Normalize list responses from ``apiome-rest`` (array or paginated envelope)."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import Any
from urllib.parse import urlencode

from apiome_cli.client.http import RestClient


#: Response header of bare-array lists: ``true`` when another page exists (apiome-rest #7196).
HAS_MORE_HEADER = "X-Has-More"
#: Response header of bare-array lists: the cursor of the next page.
NEXT_CURSOR_HEADER = "X-Next-Cursor"
#: Envelope keys that hold a list's rows, in the order they are tried.
_ROW_KEYS = ("items", "jobs", "repositories", "teams", "presets", "profiles", "subscriptions")
#: Envelope keys that say whether, and where, the list goes on.
_PAGING_KEYS = ("has_more", "hasMore", "next_cursor", "nextCursor")
#: The most pages one call follows, so a server that never ends its list cannot hang the CLI.
MAX_FOLLOWED_PAGES = 1000


def _with_params(
    path: str, params: Mapping[str, str] | Sequence[tuple[str, str]] | None
) -> str:
    """Append query parameters to a path that may already carry a query string."""
    if not params:
        return path
    encoded = urlencode(params)
    return f"{path}?{encoded}" if "?" not in path else f"{path}&{encoded}"


def _rows_and_total(payload: Any) -> tuple[list[dict[str, Any]], int | None]:
    """Pull the rows and the server-reported total (when there is one) out of a list body."""
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)], None
    if isinstance(payload, dict):
        for key in _ROW_KEYS:
            raw = payload.get(key)
            if isinstance(raw, list):
                rows = [row for row in raw if isinstance(row, dict)]
                total = payload.get("total")
                if total is None and isinstance(payload.get("pagination"), dict):
                    total = payload["pagination"].get("total")
                return rows, int(total) if isinstance(total, int) else None
    return [], None


def next_cursor_of(response: Any, payload: Any) -> str | None:
    """The cursor of the page after this one, or ``None`` on the last page.

    apiome-rest reports it in the ``X-Next-Cursor`` header for array bodies and as
    ``next_cursor`` (``nextCursor`` on camelCase envelopes, sometimes under ``pagination``) for
    object bodies. A server that predates cursors reports neither, so the list ends here.
    """
    if isinstance(payload, dict):
        holders = [payload]
        if isinstance(payload.get("pagination"), dict):
            holders.append(payload["pagination"])
        for holder in holders:
            for key in ("next_cursor", "nextCursor"):
                value = holder.get(key)
                if isinstance(value, str) and value:
                    has_more = holder.get("has_more", holder.get("hasMore", True))
                    return value if has_more else None
        return None
    headers = getattr(response, "headers", None) or {}
    if str(headers.get(HAS_MORE_HEADER, "")).lower() != "true":
        return None
    cursor = headers.get(NEXT_CURSOR_HEADER)
    return cursor if isinstance(cursor, str) and cursor else None


def _pages(get: Callable[[str], Any], base: str) -> Iterator[Any]:
    """Yield the body of every page of the list at ``base``, following the server's cursor.

    Args:
        get: Reads one path and returns its successful response (it handles refusals).
        base: The list's path, with its filters: they are sent again with every cursor.

    Yields:
        The decoded body of each page, first page first.
    """
    response = get(base)
    for page in range(1, MAX_FOLLOWED_PAGES + 1):
        payload = response.json()
        yield payload
        cursor = next_cursor_of(response, payload)
        if cursor is None or page == MAX_FOLLOWED_PAGES:
            return
        response = get(_with_params(base, [("cursor", cursor)]))


def fetch_list(
    client: RestClient,
    path: str,
    *,
    params: Mapping[str, str] | Sequence[tuple[str, str]] | None = None,
    follow: bool = True,
) -> tuple[list[dict[str, Any]], int]:
    """GET ``path`` and return ``(items, total)`` for array or ``{items,total}`` bodies.

    Lists are paged by the server (#7196). With ``follow`` (the default) every further page is
    fetched through its cursor, so callers keep receiving the whole list; pass ``follow=False``
    for the first page only. ``total`` is the server's total when it sends one, else the number
    of rows returned.
    """
    rows: list[dict[str, Any]] = []
    total: int | None = None
    for number, payload in enumerate(_pages(client.get, _with_params(path, params))):
        page_rows, page_total = _rows_and_total(payload)
        if number and not page_rows:
            break
        rows.extend(page_rows)
        total = page_total if page_total is not None else total
        if not follow:
            break
    return rows, total if total is not None else len(rows)


def fetch_envelope(get: Callable[[str], Any], path: str, key: str) -> Any:
    """GET an object-bodied list and return its body with every page's rows under ``key``.

    For commands that print the API's own envelope (``teams list``, ``mcp list``, …), where
    :func:`fetch_list` would drop the fields beside the rows. Those fields come from the first
    page; ``count`` (when the API sends one) becomes the number of rows returned, and the paging
    fields are the last page's, so a complete list says there is nothing more.

    Args:
        get: Reads one path and returns its successful response: ``client.get``, or a command's
            own wrapper around ``client.get_raw`` when it words refusals itself.
        path: The list's path, with any query string.
        key: The envelope key that holds the rows, e.g. ``"teams"``.

    Returns:
        The merged body; a body that is not an object with a list under ``key`` as it came.
    """
    merged: Any = None
    for payload in _pages(get, path):
        rows = payload.get(key) if isinstance(payload, dict) else None
        if merged is None:
            if not isinstance(rows, list):
                return payload
            merged = {**payload, key: list(rows)}
            continue
        if not isinstance(rows, list) or not rows:
            break
        merged[key].extend(rows)
        merged.update({name: payload[name] for name in _PAGING_KEYS if name in payload})
    if "count" in merged:
        merged["count"] = len(merged[key])
    return merged
