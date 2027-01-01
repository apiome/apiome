#!/usr/bin/env python3
"""When each certificate the proxy holds expires, for the metrics database (OPS-1.4, #8175).

Caddy has a metrics page, and certificates are not on it. It keeps each one as a file on its data
volume, customers' domains included: ``<data>/caddy/certificates/<issuer>/<hostname>/<hostname>.crt``.
This reads the expiry from those files and serves it in the Prometheus text format, on any path:

* ``apiome_certificate_expiry_timestamp_seconds{hostname}``: when the hostname's certificate ends, in
  epoch seconds. With certificates of several issuers, the one that lasts longest;
* ``apiome_certificate_files_unreadable``: certificate files that could not be read.

Only ``*.crt`` files are opened: a private key lies beside each one, and is never read. Certificates
of Caddy's own authority (``local``, for names such as ``browse.localhost``) are left out: no visitor
sees them, and they last 12 hours. Runs as ``certificate-exporter`` in docker-compose.prod.yml, on a
network only the metrics database shares. Standard library only.

    python3 deploy/metrics/certificate_exporter.py --data /data --port 9466
"""

from __future__ import annotations

import argparse
import http.server
import ssl
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterator, List, Tuple

#: Caddy's own authority; its certificates are for names only this machine knows.
INTERNAL_ISSUER = "local"
_END = "-----END CERTIFICATE-----"
#: DER tags of the parts read here.
_VERSION, _UTC_TIME, _GENERALIZED_TIME = 0xA0, 0x17, 0x18


def _parts(der: bytes) -> Iterator[Tuple[int, bytes]]:
    """The tag and the content of each DER element in ``der``, in order."""
    at = 0
    while at < len(der):
        tag, size = der[at], der[at + 1]
        at += 2
        if size & 0x80:
            octets = size & 0x7F
            size = int.from_bytes(der[at : at + octets], "big")
            at += octets
        if at + size > len(der):
            raise ValueError("truncated certificate")
        yield tag, der[at : at + size]
        at += size


def expiry(pem: str) -> float:
    """When the first certificate of a PEM file ends (``notAfter``), in epoch seconds.

    A file holds the hostname's own certificate first, then its issuers'.

    Raises:
        ValueError: The text holds no certificate that can be read.
    """
    first, found, _ = pem.partition(_END)
    if not found:
        raise ValueError("no certificate")
    try:
        ((_, certificate),) = _parts(ssl.PEM_cert_to_DER_cert(first[first.index("-----BEGIN") :] + _END))
        fields = [part for part in _parts(next(_parts(certificate))[1]) if part[0] != _VERSION]
        # serial number, signature algorithm, issuer, validity, subject, ...
        tag, moment = list(_parts(fields[3][1]))[1]
        text = moment.decode("ascii")
    except (IndexError, StopIteration) as exc:
        raise ValueError("not a certificate") from exc
    if tag == _UTC_TIME:  # two digits of the year: 50 to 99 are 1950 to 1999 (RFC 5280)
        text = ("19" if int(text[:2]) >= 50 else "20") + text
    elif tag != _GENERALIZED_TIME:
        raise ValueError("no end date")
    return datetime.strptime(text, "%Y%m%d%H%M%SZ").replace(tzinfo=timezone.utc).timestamp()


class Certificates:
    """The certificates on the proxy's data volume. A file is read again only when it changed."""

    def __init__(self, data: Path) -> None:
        self._root = data / "caddy" / "certificates"
        self._read: Dict[Path, Tuple[Tuple[int, int], float]] = {}

    def expiries(self) -> Tuple[Dict[str, float], int]:
        """The end of each hostname's certificate, and how many files could not be read."""
        ends: Dict[str, float] = {}
        unreadable = 0
        seen: Dict[Path, Tuple[Tuple[int, int], float]] = {}
        for path in sorted(self._root.glob("*/*/*.crt")):
            if path.parent.parent.name == INTERNAL_ISSUER:
                continue
            try:
                state = path.stat()
                stamp = (state.st_mtime_ns, state.st_size)
                known = self._read.get(path)
                end = known[1] if known and known[0] == stamp else expiry(path.read_text("ascii"))
            except (OSError, ValueError) as exc:
                unreadable += 1
                print(f"certificate not read: {path.name}: {type(exc).__name__}", file=sys.stderr, flush=True)
                continue
            seen[path] = (stamp, end)
            hostname = path.stem.replace("wildcard_", "*", 1)
            ends[hostname] = max(end, ends.get(hostname, 0.0))
        self._read = seen
        return ends, unreadable

    def render(self) -> str:
        """The metrics, in the Prometheus text format."""
        ends, unreadable = self.expiries()
        lines: List[str] = [
            "# HELP apiome_certificate_expiry_timestamp_seconds When the hostname's certificate ends.",
            "# TYPE apiome_certificate_expiry_timestamp_seconds gauge",
        ]
        for hostname, end in sorted(ends.items()):
            label = hostname.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
            lines.append(f'apiome_certificate_expiry_timestamp_seconds{{hostname="{label}"}} {end:.0f}')
        lines += [
            "# HELP apiome_certificate_files_unreadable Certificate files that could not be read.",
            "# TYPE apiome_certificate_files_unreadable gauge",
            f"apiome_certificate_files_unreadable {unreadable}",
        ]
        return "\n".join(lines) + "\n"


def server(certificates: Certificates, port: int, host: str = "") -> http.server.HTTPServer:
    """An HTTP server that answers every GET with the metrics; one request at a time."""

    class Handler(http.server.BaseHTTPRequestHandler):
        timeout = 10

        def do_GET(self) -> None:  # noqa: N802 - the http.server name
            body = certificates.render().encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            """No line for each collection."""

    return http.server.HTTPServer((host, port), Handler)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--data", type=Path, default=Path("/data"), help="Caddy's data directory (default /data)")
    parser.add_argument("--port", type=int, default=9466, help="the port to serve on (default 9466)")
    args = parser.parse_args()
    server(Certificates(args.data), args.port).serve_forever()


if __name__ == "__main__":
    main()
