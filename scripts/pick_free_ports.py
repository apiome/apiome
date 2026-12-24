#!/usr/bin/env python3
"""Print a free TCP port for each name given, as ``NAME=port`` lines (REL-13, #8103).

The end-to-end workflows run on a shared self-hosted runner, sometimes two jobs at once. Every host
port a job's ``docker compose`` publishes must be its own, or the second job's container cannot
start (``port is already allocated``). Each workflow writes this script's output to
``$GITHUB_ENV``, where ``docker-compose.yml`` reads the ``*_PORT`` settings.

Every socket stays bound until all the ports are picked, so the ports printed are distinct.

Usage::

    python3 scripts/pick_free_ports.py POSTGRES_PUBLISH_PORT APIOME_REST_HTTP_PORT

Exit status: 0 on success, 2 when a name is missing or not a valid environment variable name.
"""

from __future__ import annotations

import re
import socket
import sys
from contextlib import ExitStack
from typing import Dict, List, Sequence

_NAME = re.compile(r"^[A-Z_][A-Z0-9_]*$")


def pick_free_ports(names: Sequence[str]) -> Dict[str, int]:
    """Bind one ephemeral port per name and return them, all distinct.

    Args:
        names: Environment variable names, upper case (``[A-Z_][A-Z0-9_]*``), each at most once.

    Returns:
        Each name mapped to a port that was free when picked, in the order given.

    Raises:
        ValueError: When ``names`` is empty, repeats a name, or holds an invalid name.
    """
    if not names:
        raise ValueError("name at least one port")
    bad = [n for n in names if not _NAME.match(n)]
    if bad:
        raise ValueError(f"not an environment variable name: {', '.join(bad)}")
    if len(set(names)) != len(names):
        raise ValueError("each name may be given once")
    ports: Dict[str, int] = {}
    with ExitStack() as stack:
        for name in names:
            sock = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
            sock.bind(("", 0))
            ports[name] = sock.getsockname()[1]
    return ports


def main(argv: List[str]) -> int:
    """Print ``NAME=port`` for each name in ``argv``; see the module docstring."""
    try:
        ports = pick_free_ports(argv)
    except ValueError as exc:
        print(f"pick_free_ports: {exc}", file=sys.stderr)
        return 2
    for name, port in ports.items():
        print(f"{name}={port}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
