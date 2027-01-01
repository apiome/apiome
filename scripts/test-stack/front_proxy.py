#!/usr/bin/env python3
"""A stand-in for the public proxy of the test stack (OPS-1.14, #8187).

Production answers the internet through one proxy (``deploy/Caddyfile``). The test stack has none:
its services listen on ports of their own. This gives each a second port that passes every byte on
to the first, so that the outside probe (``deploy/probe/outside_probe.py``) has a proxy to go
through, and stopping this one process makes every address fail at once, as a stopped proxy does.

    python3 scripts/test-stack/front_proxy.py 3900=3000 8900=8000

Each pair is ``listen=target``, both ports on 127.0.0.1. Standard library only.
"""

from __future__ import annotations

import socket
import socketserver
import sys
import threading
from typing import List, Sequence, Tuple

HOST = "127.0.0.1"


def _pass(source: socket.socket, sink: socket.socket) -> None:
    """Copy ``source`` to ``sink`` until either side ends."""
    try:
        while True:
            data = source.recv(65536)
            if not data:
                break
            sink.sendall(data)
    except OSError:
        pass
    finally:
        for side in (sink, source):
            try:
                side.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


class _Pass(socketserver.BaseRequestHandler):
    """One connection: joined to the target, or closed when the target does not answer."""

    def handle(self) -> None:
        try:
            target = socket.create_connection((HOST, self.server.target), timeout=5)  # type: ignore[attr-defined]
        except OSError:
            return
        target.settimeout(None)
        with target:
            back = threading.Thread(target=_pass, args=(target, self.request), daemon=True)
            back.start()
            _pass(self.request, target)
            back.join(5)


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def start(pairs: Sequence[Tuple[int, int]]) -> List[socketserver.ThreadingTCPServer]:
    """Listen on the first port of each pair and pass to the second. Port 0 listens on a free port.

    Returns:
        The servers, each serving on a thread of its own; ``server.server_address[1]`` is its port.
    """
    servers: List[socketserver.ThreadingTCPServer] = []
    for listen, target in pairs:
        server = _Server((HOST, listen), _Pass)
        server.target = target  # type: ignore[attr-defined]
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        servers.append(server)
    return servers


def main(argv: Sequence[str]) -> int:
    pairs: List[Tuple[int, int]] = []
    try:
        for pair in argv:
            listen, _, target = pair.partition("=")
            pairs.append((int(listen), int(target)))
        if not pairs:
            raise ValueError
    except ValueError:
        print("usage: front_proxy.py LISTEN=TARGET [LISTEN=TARGET ...]   (ports on 127.0.0.1)", file=sys.stderr)
        return 2
    try:
        start(pairs)
    except OSError as exc:
        print(f"front_proxy: cannot listen: {exc}", file=sys.stderr)
        return 1
    print("passing " + ", ".join(f"{listen} to {target}" for listen, target in pairs), flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
