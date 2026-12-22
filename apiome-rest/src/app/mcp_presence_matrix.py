"""MCP capability presence matrix, computed server-side (RCU-50, #7854).

The Insight tab's "Lifespan & presence" view charts every capability ever seen (rows) against
every discovery snapshot (columns), shading each cell ``added`` / ``present`` / ``modified`` /
``absent``. The UI used to rebuild that grid by downloading the full detail of *every* snapshot
at once — up to 200 concurrent requests, each returning a whole capability list. This module
builds the same grid from one version list and one batched item read, so the client receives
only names and cell states.

Classification is **adjacency-based** and keyed exactly as the diff engine keys items
(``(item_type, name)``): a cell is ``added`` when the previous column lacks the capability,
``modified`` when the previous column has it with a different fingerprint projection, and
``present`` when it is unchanged. "Fingerprint projection" is
:meth:`app.mcp_client.normalize.CapabilityItem.fingerprint_projection`, the same allow-listed
fields the surface fingerprint and ``diff_surfaces`` compare, so the matrix agrees with the
recorded ``mcp_version_changes`` history.

Kept pure (rows in, dict out) so it is unit-tested without a database.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .mcp_client.normalize import CapabilityItem

#: Cell states, in the order the UI documents them.
CELL_ADDED = "added"
CELL_PRESENT = "present"
CELL_MODIFIED = "modified"
CELL_ABSENT = "absent"


def _signature(row: Mapping[str, Any]) -> str:
    """Return a key-order-independent serialization of one item's fingerprint projection.

    Args:
        row: One ``mcp_capability_items`` row.

    Returns:
        A canonical JSON string; two rows are "unchanged" exactly when their strings match.
    """
    projection = CapabilityItem.from_row(row).fingerprint_projection()
    return json.dumps(projection, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _iso(value: Any) -> Optional[str]:
    """Render a timestamp column as ISO-8601 text (``None`` stays ``None``)."""
    if value is None:
        return None
    iso = getattr(value, "isoformat", None)
    return iso() if callable(iso) else str(value)


def build_presence_matrix(
    version_rows: Sequence[Mapping[str, Any]],
    items_by_version: Mapping[str, Sequence[Mapping[str, Any]]],
    current_version_id: Optional[str],
) -> Dict[str, Any]:
    """Project an endpoint's snapshots and their capability rows into the presence grid.

    Args:
        version_rows: The snapshots to chart, in any order; each needs ``id``,
            ``version_seq``, and optionally ``version_tag`` / ``discovered_at``.
        items_by_version: ``{version_id: [mcp_capability_items rows]}``; a snapshot with no
            entry is treated as empty.
        current_version_id: The endpoint's current snapshot, flagged ``is_current``.

    Returns:
        ``{"columns": [...], "rows": [...]}``. Columns run oldest→newest. Each row is
        ``{"item_type", "name", "cells"}`` where ``cells`` is parallel to ``columns``. Rows are
        in first-seen order; the UI sorts them for display. Unnamed items are skipped, since
        they have no identity to track across snapshots.
    """
    ordered = sorted(version_rows, key=lambda row: int(row["version_seq"]))
    current = str(current_version_id) if current_version_id else None

    columns: List[Dict[str, Any]] = [
        {
            "version_id": str(row["id"]),
            "version_seq": int(row["version_seq"]),
            "version_tag": row.get("version_tag"),
            "discovered_at": _iso(row.get("discovered_at")),
            "is_current": str(row["id"]) == current,
        }
        for row in ordered
    ]

    # One {identity: signature} index per column, plus every identity in first-seen order.
    indexed: List[Dict[Tuple[str, str], str]] = []
    identities: Dict[Tuple[str, str], None] = {}
    for column in columns:
        signatures: Dict[Tuple[str, str], str] = {}
        for item in items_by_version.get(column["version_id"], ()):
            name = item.get("name")
            if not name:
                continue
            key = (str(item["item_type"]), str(name))
            signatures[key] = _signature(item)
            identities.setdefault(key, None)
        indexed.append(signatures)

    rows: List[Dict[str, Any]] = []
    for key in identities:
        cells: List[str] = []
        for index, signatures in enumerate(indexed):
            signature = signatures.get(key)
            if signature is None:
                cells.append(CELL_ABSENT)
                continue
            previous = indexed[index - 1].get(key) if index > 0 else None
            if previous is None:
                cells.append(CELL_ADDED)
            elif previous != signature:
                cells.append(CELL_MODIFIED)
            else:
                cells.append(CELL_PRESENT)
        rows.append({"item_type": key[0], "name": key[1], "cells": cells})

    return {"columns": columns, "rows": rows}
