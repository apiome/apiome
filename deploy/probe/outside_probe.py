#!/usr/bin/env python3
"""Ask each public address of Apiome once, from outside, and report what happened (OPS-1.14, #8187).

Every other number of the Operations dashboard is measured inside the stack. When the proxy, a
certificate or the network is the problem, the inside looks healthy while nobody reaches Apiome.
This runs on **another machine**. Once a minute it makes one request to each address it is given
(``app``, ``browse``, ``api``, ``mcp``, ``mock``, ``docs``) and measures where the time went:

* ``lookup``: finding the address of the name;
* ``connect``: opening the connection;
* ``handshake``: the secure handshake, certificate checked (``https`` only);
* ``wait``: from the request sent to the first byte of the answer.

It then sends the readings to Apiome (``POST /v1/admin/probe-readings``, header ``X-Probe-Token``),
which decides *answered in time*, *answered slowly* or *failed* and writes them to the metrics
database. The probe never reaches that database itself.

* **One request a minute per address, and no more.** One connection, one ``GET``; no retry, and a
  redirect is not followed. In ``--loop`` a run that overran its minute skips the next one; two
  probes started on one machine are refused by a lock on the spool file.
* **What could not be sent is kept** in the spool (``--spool``), at most a day of it, and sent with
  its own times when Apiome answers again. In production the report travels through the proxy the
  probe checks: while the proxy is down the dashboard has no reading, and the missed minutes arrive
  as *failed* afterwards.
* **The token** is read from ``APIOME_PROBE_TOKEN`` or from the file ``--token-file`` names, never
  from the command line, and is sent to the report address only.

Standard library only (Python 3.9 or newer). Installing it: ``docs/runbooks/PRODUCTION_DEPLOY.md`` §4.12.

    APIOME_PROBE_TOKEN=... python3 deploy/probe/outside_probe.py --loop \\
        --report-url https://api.example.com/v1/admin/probe-readings \\
        --address app=https://app.example.com/login --address api=https://api.example.com/livez
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

try:  # Not on Windows; there the spool has no lock.
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

#: The addresses a reading may be about, in the dashboard's order.
ADDRESSES = ("app", "browse", "api", "mcp", "mock", "docs")
#: The steps of a request, in order.
STEPS = ("lookup", "connect", "handshake", "wait")
#: Seconds between two runs. The ticket's whole point: one request a minute per address.
INTERVAL_SECONDS = 60
#: Seconds one request may take, all steps together, before it counts as failed.
DEFAULT_TIMEOUT_SECONDS = 10.0
#: The oldest reading worth sending: Apiome refuses older ones.
MAX_AGE_SECONDS = 24 * 3600
#: The most readings kept for later: a day of six addresses.
MAX_SPOOLED = 24 * 60 * len(ADDRESSES)
#: The most readings in one report (the route accepts 1,000).
MAX_PER_REPORT = 600
USER_AGENT = "apiome-outside-probe/1"

Reading = Dict[str, object]


class ConfigError(Exception):
    """The probe was started with something it cannot use; the text says what."""


def parse_address(text: str) -> Tuple[str, str]:
    """``name=url`` as the pair, checked.

    Raises:
        ConfigError: The name is not one of :data:`ADDRESSES`, or the URL is not http(s) with a host.
    """
    name, _, url = text.strip().partition("=")
    name, url = name.strip(), url.strip()
    if name not in ADDRESSES:
        raise ConfigError(f'unknown address "{name}": choose from {", ".join(ADDRESSES)}')
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ConfigError(f'the address of {name} must be an http or https URL, not "{url}"')
    return name, url


def _lookup(host: str, port: int, seconds: float) -> list:
    """The addresses of ``host``, found within ``seconds``.

    The system's lookup has no time limit of its own, so it runs on a thread that is left behind
    when it takes too long.
    """
    found: List[object] = []

    def run() -> None:
        try:
            found.append(socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
        except OSError as exc:
            found.append(exc)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(max(0.0, seconds))
    if not found:
        raise TimeoutError("name lookup timed out")
    if isinstance(found[0], BaseException):
        raise found[0]
    return found[0]  # type: ignore[return-value]


def probe(
    name: str,
    url: str,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    context: Optional[ssl.SSLContext] = None,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], float] = time.time,
) -> Reading:
    """Make one request to ``url`` and say how it went.

    Args:
        name: Which address this is (one of :data:`ADDRESSES`).
        url: What to ask for. One ``GET``; a redirect is an answer, and is not followed.
        timeout: Seconds for all steps together.
        context: The TLS settings for ``https`` (the system's certificates by default).
        clock: A monotonic clock (tests).
        now: The wall clock (tests).

    Returns:
        ``address``, ``at`` (epoch seconds, when the request began), ``status`` (the HTTP status,
        or ``None`` without an answer), ``failed_at`` (the step that failed, or ``None``) and the
        seconds of each step that finished, as ``<step>_seconds``.
    """
    parts = urllib.parse.urlsplit(url)
    secure = parts.scheme == "https"
    host = parts.hostname or ""
    port = parts.port or (443 if secure else 80)
    target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    reading: Reading = {"address": name, "at": int(now()), "status": None, "failed_at": None}
    deadline = clock() + timeout
    step = "lookup"
    began = clock()
    connection: Optional[socket.socket] = None

    def done(next_step: str) -> None:
        nonlocal step, began
        reading[f"{step}_seconds"] = round(max(0.0, clock() - began), 6)
        step, began = next_step, clock()

    def left() -> float:
        remaining = deadline - clock()
        if remaining <= 0:
            raise TimeoutError(f"{step} timed out")
        return remaining

    try:
        infos = _lookup(host, port, left())
        done("connect")
        failure: Optional[BaseException] = None
        for family, kind, protocol, _, address in infos:
            remaining = left()
            candidate = socket.socket(family, kind, protocol)
            try:
                candidate.settimeout(remaining)
                candidate.connect(address)
                connection = candidate
                break
            except OSError as exc:
                candidate.close()
                failure = exc
        if connection is None:
            raise failure or OSError("the name has no address")
        done("handshake" if secure else "wait")
        if secure:
            connection.settimeout(left())
            connection = (context or ssl.create_default_context()).wrap_socket(connection, server_hostname=host)
            done("wait")
        default_port = 443 if secure else 80
        host_header = host if port == default_port else f"{host}:{port}"
        if ":" in host:  # An IPv6 address.
            host_header = f"[{host}]" if port == default_port else f"[{host}]:{port}"
        request = (
            f"GET {target} HTTP/1.1\r\nHost: {host_header}\r\nUser-Agent: {USER_AGENT}\r\n"
            "Accept: */*\r\nConnection: close\r\n\r\n"
        )
        connection.settimeout(left())
        connection.sendall(request.encode("ascii", "replace"))
        head = b""
        while b"\n" not in head and len(head) < 4096:
            connection.settimeout(left())
            chunk = connection.recv(1024)
            if not chunk:
                break
            if not head:
                done("answer")  # The first byte: the wait is over.
            head += chunk
        words = head.split(b"\n", 1)[0].split()
        if len(words) < 2 or not words[0].startswith(b"HTTP/") or not words[1].isdigit():
            if "wait_seconds" not in reading:
                raise OSError("the connection closed without an answer")
            reading["failed_at"] = "wait"  # Something answered, and it was not HTTP.
        else:
            reading["status"] = int(words[1])
    except (OSError, ssl.SSLError, ValueError) as exc:  # TimeoutError is an OSError.
        reading["failed_at"] = step if step in STEPS else "wait"
        reading["error"] = type(exc).__name__
    finally:
        if connection is not None:
            try:
                connection.close()
            except OSError:
                pass
    return reading


def probe_all(
    addresses: Sequence[Tuple[str, str]],
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    context: Optional[ssl.SSLContext] = None,
) -> List[Reading]:
    """One request to each address, all at the same time, so a run takes one timeout at most."""
    readings: List[Optional[Reading]] = [None] * len(addresses)

    def run(index: int, name: str, url: str) -> None:
        readings[index] = probe(name, url, timeout, context)

    threads = [
        threading.Thread(target=run, args=(index, name, url), daemon=True)
        for index, (name, url) in enumerate(addresses)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout + 5)
    return [reading for reading in readings if reading is not None]


class Spool:
    """The readings not sent yet, oldest first: in memory, and in a file when one is named.

    The file is one JSON reading per line. It is held locked while the probe runs, so a second
    probe started with the same spool stops instead of doubling the requests.

    Raises:
        ConfigError: Another probe holds the file.
    """

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path
        self.readings: List[Reading] = []
        self._lock = None
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = open(path.with_name(path.name + ".lock"), "w")
        if fcntl is not None:
            try:
                fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                self._lock.close()
                raise ConfigError(f"another probe is running with the spool {path}") from exc
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    reading = json.loads(line)
                except ValueError:
                    continue
                if isinstance(reading, dict) and isinstance(reading.get("at"), int):
                    self.readings.append(reading)

    def add(self, readings: Sequence[Reading]) -> None:
        """Keep ``readings`` for sending."""
        self.readings.extend(readings)

    def trim(self, now: float) -> None:
        """Forget what is too old to be accepted, and the oldest of what is over the limit."""
        oldest = now - MAX_AGE_SECONDS
        kept = [reading for reading in self.readings if int(reading["at"]) >= oldest]  # type: ignore[call-overload]
        self.readings = kept[-MAX_SPOOLED:]

    def save(self) -> None:
        """Write what is left to the file, replacing it whole."""
        if self.path is None:
            return
        temporary = self.path.with_name(self.path.name + ".tmp")
        temporary.write_text("".join(json.dumps(reading) + "\n" for reading in self.readings), encoding="utf-8")
        os.replace(temporary, self.path)

    def close(self) -> None:
        """Let go of the lock."""
        if self._lock is not None:
            self._lock.close()
            self._lock = None


def post(report_url: str, token: str, readings: Sequence[Reading], timeout: float) -> int:
    """Send ``readings`` to Apiome; the HTTP status, or 0 when nothing answered.

    A redirect is not followed: the token goes to the address it was given for, and nowhere else.
    """

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):  # type: ignore[no-untyped-def]
            return None

    request = urllib.request.Request(
        report_url,
        data=json.dumps({"readings": list(readings)}).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json", "X-Probe-Token": token, "User-Agent": USER_AGENT},
    )
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout) as response:
            return int(response.status)
    except urllib.error.HTTPError as exc:
        exc.close()
        return int(exc.code)
    except (OSError, ValueError, http.client.HTTPException):
        return 0


def report(
    spool: Spool,
    report_url: str,
    token: str,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    send: Callable[[str, str, Sequence[Reading], float], int] = post,
) -> Tuple[int, int]:
    """Send the spool, oldest first, until it is empty or Apiome does not take a report.

    A report Apiome says it cannot read (``400``, ``413``, ``422``) is dropped: sent again, it would
    be refused again. Anything else that is not a success (no answer, a refused token, ``5xx``) keeps
    the readings for the next run.

    Returns:
        How many readings were sent, and the status that stopped the sending (200 when none did).
    """
    sent = 0
    while spool.readings:
        batch = spool.readings[:MAX_PER_REPORT]
        status = send(report_url, token, batch, timeout)
        if 200 <= status < 300:
            sent += len(batch)
        elif status not in (400, 413, 422):
            return sent, status
        del spool.readings[: len(batch)]
    return sent, 200


def run_once(
    addresses: Sequence[Tuple[str, str]],
    spool: Spool,
    report_url: str,
    token: str,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    context: Optional[ssl.SSLContext] = None,
    out=None,
) -> bool:
    """One round: a request to each address, then the report. True when everything was sent."""
    readings = probe_all(addresses, timeout, context)
    spool.add(readings)
    spool.trim(time.time())
    sent, status = report(spool, report_url, token, timeout)
    spool.save()
    words = []
    for reading in readings:
        if reading["failed_at"]:
            words.append(f"{reading['address']}=failed at {reading['failed_at']}")
        else:
            total = sum(float(reading.get(f"{step}_seconds", 0.0)) for step in STEPS)  # type: ignore[arg-type]
            words.append(f"{reading['address']}={reading['status']} in {total * 1000:.0f} ms")
    kept = f"; {len(spool.readings)} kept for later (the report was answered {status or 'by nobody'})"
    print(f"{' '.join(words)}; sent {sent}{kept if spool.readings else ''}", file=out or sys.stdout, flush=True)
    return not spool.readings


def read_token(token_file: Optional[str]) -> str:
    """The probe's token, from the file or the environment.

    Raises:
        ConfigError: There is none.
    """
    if token_file:
        try:
            token = Path(token_file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ConfigError(f"cannot read the token file {token_file}: {exc.strerror}") from exc
    else:
        token = os.environ.get("APIOME_PROBE_TOKEN", "").strip()
    if not token:
        raise ConfigError("no token: set APIOME_PROBE_TOKEN, or name a file with --token-file")
    return token


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    parser.add_argument(
        "--address",
        action="append",
        default=[],
        metavar="NAME=URL",
        help=f"an address to ask, NAME one of {', '.join(ADDRESSES)}; repeat it. "
        "Default: APIOME_PROBE_ADDRESSES, the same pairs separated by spaces or commas",
    )
    parser.add_argument(
        "--report-url",
        default=os.environ.get("APIOME_PROBE_REPORT_URL", ""),
        help="where the readings go: https://<api>/v1/admin/probe-readings (default: APIOME_PROBE_REPORT_URL)",
    )
    parser.add_argument("--token-file", default=os.environ.get("APIOME_PROBE_TOKEN_FILE"), help="a file that holds the token")
    parser.add_argument(
        "--spool",
        default=os.environ.get("APIOME_PROBE_SPOOL"),
        help="a file that keeps the readings not sent yet (default: in memory, lost when the probe stops)",
    )
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS, help="seconds one request may take")
    parser.add_argument("--ca-file", help="certificates to trust instead of the system's (a proxy with its own authority)")
    parser.add_argument("--loop", action="store_true", help="keep running, one round a minute; without it, one round")
    parser.add_argument("--for", dest="run_for", type=float, default=0.0, help="with --loop: stop after this many seconds")
    args = parser.parse_args(argv)

    spool: Optional[Spool] = None
    try:
        pairs = args.address or os.environ.get("APIOME_PROBE_ADDRESSES", "").replace(",", " ").split()
        addresses = [parse_address(pair) for pair in pairs]
        if not addresses:
            raise ConfigError("no address: give --address NAME=URL, or set APIOME_PROBE_ADDRESSES")
        names = [name for name, _ in addresses]
        if len(set(names)) != len(names):
            raise ConfigError("an address is named twice: each would be asked twice a minute")
        report_parts = urllib.parse.urlsplit(args.report_url)
        if report_parts.scheme not in ("http", "https") or not report_parts.hostname:
            raise ConfigError("no report address: give --report-url, or set APIOME_PROBE_REPORT_URL")
        if not 1 <= args.timeout <= 30:
            raise ConfigError("--timeout must be from 1 to 30 seconds")
        token = read_token(args.token_file)
        context = ssl.create_default_context(cafile=args.ca_file) if args.ca_file else None
        spool = Spool(Path(args.spool) if args.spool else None)
    except (ConfigError, OSError, ssl.SSLError) as exc:
        print(f"outside_probe: {exc}", file=sys.stderr)
        return 2

    try:
        if not args.loop:
            return 0 if run_once(addresses, spool, args.report_url, token, args.timeout, context) else 1
        started = time.monotonic()
        round_number = 0
        while True:
            run_once(addresses, spool, args.report_url, token, args.timeout, context)
            # The next minute that has not begun: a round that overran skips one, and never catches up.
            round_number = max(round_number + 1, int((time.monotonic() - started) // INTERVAL_SECONDS) + 1)
            wake = started + round_number * INTERVAL_SECONDS
            if args.run_for and wake - started >= args.run_for:
                return 0
            time.sleep(max(0.0, wake - time.monotonic()))
    except KeyboardInterrupt:
        return 0
    finally:
        spool.close()


if __name__ == "__main__":
    sys.exit(main())
