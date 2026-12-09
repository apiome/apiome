"""Entry point for running apiome-rest: ``python -m app [api|worker|scheduler|all]``.

The role (JOB-1.3, #7901) comes from the first argument, else ``APIOME_ROLE``, else ``all``:

* ``api`` / ``all`` — the REST API on ``settings.port`` (``all`` also runs every background sweep).
* ``worker`` / ``scheduler`` — background work only, with health and metrics on
  ``APIOME_ROLE_HEALTH_PORT`` (see :mod:`app.role_runner`).
"""

import os
import sys
from typing import List, Optional

from app.config import settings
from app.process_role import BACKGROUND_ROLES, ROLES

USAGE = "usage: python -m app [api|worker|scheduler|all]"


def resolve_role(argv: List[str], env_role: Optional[str]) -> str:
    """Pick the role from the command line, then the environment, then ``all``.

    Args:
        argv: Arguments after the module name.
        env_role: ``settings.role`` (from ``APIOME_ROLE``).

    Returns:
        One of ``api``, ``worker``, ``scheduler``, ``all``.

    Raises:
        SystemExit: An unknown role or extra arguments (exit code 2, with the usage line).
    """
    if len(argv) > 1:
        raise SystemExit(f"{USAGE}\nunexpected arguments: {' '.join(argv[1:])}")
    role = (argv[0] if argv else (env_role or "all")).strip().lower()
    if role not in ROLES:
        raise SystemExit(f"{USAGE}\nunknown role: {role!r}")
    return role


def main(argv: Optional[List[str]] = None) -> None:
    """Start apiome-rest in the chosen role (blocks until the process stops)."""
    role = resolve_role(sys.argv[1:] if argv is None else argv, settings.role)
    settings.role = role  # type: ignore[assignment]
    # A reloader or worker subprocess re-reads the environment, so the role must be there too.
    os.environ["APIOME_ROLE"] = role
    if role in BACKGROUND_ROLES:
        from app.role_runner import run_background_role

        run_background_role(role)
        return

    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.reload,
    )


if __name__ == "__main__":
    main()
