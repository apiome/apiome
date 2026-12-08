"""Page-size default shared by the list commands.

Paging itself lives in :mod:`apiome_cli.client.list_response`.
"""

from __future__ import annotations

# Default page size used when no --limit is specified.
DEFAULT_PAGE_LIMIT = 50
