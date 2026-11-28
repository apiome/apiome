"""``apiome pact stub`` — the parts with no I/O, PFX-9.7 (#7325).

A pact stub is a hosted mock answering with what a provider's published pacts promise. The command
saves one through ``PUT /v1/tenants/{t}/pact-stubs/{provider}/{name}`` and prints what it serves.
This module reads the ``--pacts`` sources, names the stub when ``--name`` is not given, and renders
the server's report (the same words the **Serve pacts as a mock** dialog uses). The server checks
everything again; reading the sources here only lets a typo fail before any request.
"""

from __future__ import annotations

import re
from typing import Any, Mapping, Optional, Sequence

__all__ = [
    "FALLBACKS",
    "MAX_SOURCES",
    "default_name",
    "fallback_mock",
    "parse_sources",
    "report_lines",
]

#: What answers a request no interaction matches (the REST route's values).
FALLBACKS = ("spec", "not-implemented")
#: How many sources one stub combines.
MAX_SOURCES = 10

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_NON_SLUG = re.compile(r"[^a-z0-9]+")


def _token(token: str) -> dict[str, Any]:
    text = token.strip()
    if text == "main":
        return {"kind": "main"}
    if text == "deployed":
        return {"kind": "deployed"}
    if text.startswith("deployed:"):
        environment = text[len("deployed:") :].strip()
        if not environment:
            raise ValueError(
                "deployed: needs an environment, as in deployed:production"
            )
        return {"kind": "deployed", "environment": environment}
    consumer, at, version = text.rpartition("@")
    if not at or not consumer.strip() or not version.strip():
        raise ValueError(
            f"'{token}' is not a source: use main, deployed, deployed:<environment> or <consumer>@<version>"
        )
    return {"kind": "version", "consumer": consumer.strip(), "version": version.strip()}


def parse_sources(values: Sequence[str]) -> list[dict[str, Any]]:
    """Read every ``--pacts`` value (each may hold several, comma-separated).

    Args:
        values: The option's values, as in ``["main,deployed", "Orders UI@3.4.0"]``.

    Returns:
        The sources, in order, as the route takes them.

    Raises:
        ValueError: For an empty list, an unreadable or repeated source, or more than ten.
    """
    sources: list[dict[str, Any]] = []
    for value in values:
        for token in value.split(","):
            if not token.strip():
                continue
            source = _token(token)
            if source in sources:
                raise ValueError(f"'{token.strip()}' is given twice")
            sources.append(source)
    if not sources:
        raise ValueError(
            "give the pacts to serve: --pacts main, deployed, deployed:<env> or <consumer>@<version>"
        )
    if len(sources) > MAX_SOURCES:
        raise ValueError(f"a stub serves at most {MAX_SOURCES} sources")
    return sources


def _spelled(source: Mapping[str, Any]) -> str:
    if source["kind"] == "main":
        return "main"
    if source["kind"] == "deployed":
        return (
            f"deployed-{source['environment']}"
            if source.get("environment")
            else "deployed"
        )
    return f"{source['consumer']}-{source['version']}"


def default_name(sources: Sequence[Mapping[str, Any]]) -> str:
    """The stub's name when ``--name`` is not given: its sources as a URL segment (``main-deployed``)."""
    name = "-".join(
        _NON_SLUG.sub("-", _spelled(s).lower()).strip("-") for s in sources
    )[:63].strip("-")
    return name or "stub"


def check_name(name: str) -> str:
    """The name, or :class:`ValueError` when it cannot be a URL segment."""
    if not _NAME_RE.match(name):
        raise ValueError(
            "a stub name is 1-63 lowercase letters, digits and dashes, starting with a letter or digit"
        )
    return name


def fallback_mock(value: Optional[str]) -> Optional[dict[str, str]]:
    """Read ``--fallback-mock <project>/<version>``.

    Raises:
        ValueError: When it is not a project and a version.
    """
    if value is None:
        return None
    project, slash, version = value.partition("/")
    if not slash or not project.strip() or not version.strip():
        raise ValueError(
            "--fallback-mock is <project>/<version>, as in billing-api/2.7.0"
        )
    return {"project": project.strip(), "version": version.strip()}


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" + ("" if count == 1 else "s")


def report_lines(stub: Mapping[str, Any], fmt: str) -> list[str]:
    """What the stub serves, as the dialog says it.

    Args:
        stub: The route's answer (the stub and its ``report``).
        fmt: ``table`` or ``markdown``.

    Returns:
        The lines to print.
    """
    report = stub.get("report") or {}
    interactions = report.get("interactions") or []
    pacts = report.get("pacts") or []
    skipped = report.get("skipped") or []
    bullet = "- " if fmt == "markdown" else "  "
    verb = (
        "Created"
        if stub.get("created")
        else "Updated"
        if stub.get("created") is False
        else "Stub"
    )
    lines = [
        f"{verb} stub {stub.get('name')} for {stub.get('provider')}: "
        f"{_plural(len(interactions), 'interaction')} from {_plural(len(pacts), 'pact')}.",
        f"URL: {stub.get('url')}",
    ]
    for pact in pacts:
        lines.append(
            f"{bullet}{pact['consumer']} {pact['consumer_version']} — "
            f"{_plural(int(pact['interactions']), 'interaction')} ({', '.join(pact.get('sources') or [])})"
        )
    if stub.get("fallback") == "spec" and stub.get("fallback_mock"):
        mock = stub["fallback_mock"]
        lines.append(
            f"No match: answered by the spec mock of {mock['project']} {mock['version']}."
        )
    elif stub.get("fallback") == "spec":
        lines.append("No match: 501 — the spec mock it fell back to no longer exists.")
    else:
        lines.append("No match: 501.")
    scenarios = report.get("scenarios") or []
    if scenarios:
        lines.append("Provider states (send one as X-Mock-Scenario):")
        lines.extend(f"{bullet}{state}" for state in scenarios)
    if skipped:
        lines.append(f"Not served ({len(skipped)}):")
        for item in skipped:
            where = item.get("source") or " ".join(
                part
                for part in (item.get("consumer"), item.get("consumer_version"))
                if part
            )
            what = (
                f"{where}: {item['description']}" if item.get("description") else where
            )
            lines.append(f"{bullet}{what} — {item['reason']}")
    for note in report.get("notes") or []:
        lines.append(f"Note: {note}")
    lines.append(
        "Every answer carries X-Mock-Stub: pact, fallback-spec or no-match. Send X-Api-Key."
    )
    return lines
