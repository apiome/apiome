"""What ended how, and who is calling: the counts behind three panels of the dashboard (OPS-1.12, #8185).

Three counters this process keeps, and one rule for the ``client`` label:

* :data:`imports`: imports that ended, by :data:`IMPORT_OUTCOMES`;
* :data:`webhook_deliveries`: attempts at a webhook delivery, by :data:`DELIVERY_OUTCOMES`;
* :data:`job_leases_expired`: jobs taken back because their lease ran out, by job kind;
* :func:`client_label`: which of :data:`CLIENTS` sent a request.

:mod:`app.prometheus_metrics` publishes them. Like :mod:`app.import_export_metrics` they are counted in
the process, start again at zero with it, and add up across replicas.

**Labels are bounded.** A value outside its set is counted as :data:`OTHER`, which is published from the
start like every other value, so a made-up name adds no series.
"""

from __future__ import annotations

import threading
from typing import Any, Dict, Iterable, Mapping, Optional, Tuple

__all__ = [
    "CLIENTS",
    "CLIENT_API_KEY",
    "CLIENT_CI",
    "CLIENT_CLI",
    "CLIENT_WEB",
    "DELIVERY_OUTCOMES",
    "IMPORT_JOB_KIND",
    "IMPORT_OUTCOMES",
    "OTHER",
    "ClosedCounter",
    "client_label",
    "count_import_job",
    "count_webhook_delivery",
    "import_outcome",
    "imports",
    "job_leases_expired",
    "webhook_deliveries",
]

#: Any value outside its closed set.
OTHER = "other"

IMPORTED = "imported"
IMPORTED_WITH_WARNINGS = "imported_with_warnings"
IMPORT_FAILED = "failed"
#: The job kind of a specification import (:mod:`app.spec_import_jobs`).
IMPORT_JOB_KIND = "import.spec"
#: How an import ends. A cancelled one is none of them and is not counted.
IMPORT_OUTCOMES: Tuple[str, ...] = (IMPORTED, IMPORTED_WITH_WARNINGS, IMPORT_FAILED)

DELIVERED = "delivered"
RETRIED = "retried"
GAVE_UP = "gave_up"
#: How an attempt at a webhook delivery ends: it arrived, it is tried again, or it was the last one.
DELIVERY_OUTCOMES: Tuple[str, ...] = (DELIVERED, RETRIED, GAVE_UP)

#: The status a delivery's row gets after an attempt, in either webhook queue, and its outcome.
_OUTCOME_OF_STATUS: Mapping[str, str] = {
    "delivered": DELIVERED,
    "retrying": RETRIED,
    "dead_letter": GAVE_UP,  # push_webhook_delivery_events
    "failed": GAVE_UP,  # export_webhook_delivery_runs
}

CLIENT_WEB = "web"
CLIENT_API_KEY = "api_key"
CLIENT_CI = "ci"
CLIENT_CLI = "cli"
#: Who calls REST. MCP agents call the MCP server, which counts them itself (``client="mcp"``).
CLIENTS: Tuple[str, ...] = (CLIENT_WEB, CLIENT_API_KEY, CLIENT_CI, CLIENT_CLI, OTHER)

#: How the command line names itself (``apiome_cli.client.http.user_agent``), and its mark in a CI job.
_CLI_AGENT = b"apiome-cli/"
_CI_MARK = b" (ci)"
#: The paths the services call each other on.
_INTERNAL_PREFIX = "/v1/internal"


class ClosedCounter:
    """A thread-safe count for each value of a closed set, and for :data:`OTHER`.

    Args:
        values: The set. With ``None`` any value is kept, and whoever publishes the counts folds them
            into a closed set (job kinds, which are registered later than this module is read).
    """

    def __init__(self, values: Optional[Iterable[str]] = None) -> None:
        self._lock = threading.Lock()
        self._values = None if values is None else (*values, OTHER)
        self._counts: Dict[str, int] = dict.fromkeys(self._values or (), 0)

    def add(self, value: Any, count: int = 1) -> None:
        """Count ``value``, or :data:`OTHER` when it is outside the set.

        Args:
            value: The label value.
            count: How many; nothing is counted below 1.
        """
        name = str(value or OTHER)
        if self._values is not None and name not in self._values:
            name = OTHER
        if count > 0:
            with self._lock:
                self._counts[name] = self._counts.get(name, 0) + int(count)

    def counts(self) -> Dict[str, int]:
        """A copy of the counts, every value of the set included."""
        with self._lock:
            return dict(self._counts)

    def reset(self) -> None:
        """Start again at zero (unit tests)."""
        with self._lock:
            self._counts = dict.fromkeys(self._values or (), 0)


#: Imports this process ended, by outcome.
imports = ClosedCounter(IMPORT_OUTCOMES)

#: Attempts at a webhook delivery this process made or wrote off, by outcome.
webhook_deliveries = ClosedCounter(DELIVERY_OUTCOMES)

#: Jobs this process took back because their lease ran out, by kind.
job_leases_expired = ClosedCounter()


def import_outcome(status: Any) -> Optional[str]:
    """How an import ended.

    Args:
        status: The job's last :class:`app.models.SpecImportJobStatus`.

    Returns:
        One of :data:`IMPORT_OUTCOMES`; ``None`` for a cancelled import. An import has warnings when its
        status carries one, or its log has a line of the level ``warn``.
    """
    if status.state == "canceled":
        return None
    if status.state not in ("completed", "pending-approval"):
        return IMPORT_FAILED
    warned = bool(status.warnings) or any(event.level == "warn" for event in status.events or ())
    return IMPORTED_WITH_WARNINGS if warned else IMPORTED


def count_import_job(state: str, result: Any = None) -> None:
    """Count an import whose ``import.spec`` job has ended, in the process that recorded the end.

    The import itself runs in a child process whose counters go with it, so the child returns its outcome
    and the worker counts it. Call this once per job, when the queue has recorded its final state.

    Args:
        state: The job's final state: ``succeeded``, ``failed`` or ``cancelled``.
        result: What the handler returned, its ``outcome`` being :func:`import_outcome`'s. ``None`` when
            the child ended without an answer (killed, crashed) or its worker died: a failed job is then
            a failed import, and a cancelled one is not counted.
    """
    if isinstance(result, Mapping) and "outcome" in result:
        if result["outcome"] is not None:
            imports.add(result["outcome"])
    elif state == "failed":
        imports.add(IMPORT_FAILED)


def count_webhook_delivery(status: str, count: int = 1) -> None:
    """Count attempts at a webhook delivery by the status they left it in.

    Args:
        status: ``delivered``, ``retrying``, ``dead_letter`` or ``failed``.
        count: How many.
    """
    webhook_deliveries.add(_OUTCOME_OF_STATUS.get(status, OTHER), count)


def client_label(scope: Mapping[str, Any]) -> str:
    """The ``client`` label: which kind of client sent a request.

    Told by what the request carries, in this order: a path between the services is :data:`OTHER`; the
    command line names itself, and says when it runs in a CI job; a session token is the web app; an API
    key, in any of the forms REST reads it, is an API key. The credential is not checked here, so a
    refused request counts for the client that sent it.

    Args:
        scope: The request's ASGI scope.

    Returns:
        One of :data:`CLIENTS`. Never a key, a user or the ``User-Agent`` itself.
    """
    if str(scope.get("path") or "").startswith(_INTERNAL_PREFIX):
        return OTHER
    agent = authorization = key = b""
    for name, value in scope.get("headers") or ():
        if name == b"user-agent":
            agent = value
        elif name == b"authorization":
            authorization = value
        elif name == b"x-api-key":
            key = value
    if agent.startswith(_CLI_AGENT):
        return CLIENT_CI if agent.endswith(_CI_MARK) else CLIENT_CLI
    scheme, _, token = authorization.strip().partition(b" ")
    scheme = scheme.lower()
    # A session token is a JWT, three parts with two dots; an API key has none (app.pact_broker_auth).
    if scheme == b"bearer" and token.count(b".") == 2:
        return CLIENT_WEB
    if key or (token and scheme in (b"bearer", b"basic")):
        return CLIENT_API_KEY
    return OTHER
