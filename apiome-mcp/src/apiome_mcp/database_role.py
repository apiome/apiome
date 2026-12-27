"""The start-up check of the database role (REL-17, #8107), shared with apiome-mock.

Both services answer calls from the internet, so each should sign in as its own role, which may do
only what the service needs (migration V517), and not as the owner of the database. An installation
that has not set the role's password yet keeps working: it gets one warning at each start.
"""

from __future__ import annotations

from typing import Any

import structlog
from psycopg_pool import AsyncConnectionPool

_log = structlog.get_logger(__name__)

#: The role migration V517 creates for apiome-mcp.
MCP_ROLE = "apiome_mcp"

#: The signed-in role, and whether it is a superuser, owns a table of the schema or may create one.
OWNER_LIKE_SQL = """
    SELECT current_user::text,
           r.rolsuper
           OR has_schema_privilege('apiome', 'CREATE')
           OR EXISTS (SELECT 1 FROM pg_catalog.pg_class c
                       WHERE c.relnamespace = 'apiome'::regnamespace
                         AND c.relkind IN ('r', 'p')
                         AND pg_has_role(c.relowner, 'USAGE'))
      FROM pg_catalog.pg_roles r
     WHERE r.rolname = current_user
"""


async def warn_if_owner_role(pool: AsyncConnectionPool[Any], expected: str) -> None:
    """Log one warning when the service signs in as the owner of the database.

    Never raises: a database that cannot answer yet must not keep the service from starting.

    Args:
        pool: The service's open pool.
        expected: The role the service should use, for the message.
    """
    try:
        async with pool.connection() as conn:
            row = await (await conn.execute(OWNER_LIKE_SQL)).fetchone()
    except Exception as exc:
        _log.warning("database_role_check_failed", error=str(exc))
        return
    if row is not None and row[1]:
        _log.warning(
            "database_role_is_owner",
            role=row[0],
            expected=expected,
            detail=(
                f"This service can read and change every table. Set a password for the database role {expected} "
                "and sign in as it: docs/runbooks/PRODUCTION_DEPLOY.md, section 4.9."
            ),
        )
