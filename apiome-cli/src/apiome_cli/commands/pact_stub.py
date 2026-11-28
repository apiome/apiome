"""``apiome pact stub`` — serve a provider's pacts as a hosted mock, PFX-9.7 (#7325).

Saves a pact stub (``PUT /v1/tenants/{t}/pact-stubs/{provider}/{name}``): the hosted mock then answers
``{mock}/{tenant}/~pacts/{provider}/{name}/…`` with the example of the interaction each request matches
in the chosen pacts, each provider state a scenario (``X-Mock-Scenario``). A request no interaction
matches is answered by the spec mock (``--fallback spec`` with ``--fallback-mock``) or with a 501. The
command prints the URL and what the stub serves — every interaction, and everything it does not serve
with the reason. ``--delete`` stops serving it.

Like the rest of ``apiome pact`` the address and key come from ``PACT_BROKER_BASE_URL`` /
``PACT_BROKER_TOKEN`` (or ``-b`` / ``-k``) and any failure exits 1 with the server's message.
"""

from __future__ import annotations

from typing import Optional
from urllib.parse import quote

import typer

from apiome_cli.client.pact_broker_connection import connect
from apiome_cli.commands.pact_broker import (
    BROKER_BASE_URL,
    BROKER_TOKEN,
    OUTPUT,
    _emit,
    _format,
)
from apiome_cli.pact_stub import (
    FALLBACKS,
    check_name,
    default_name,
    fallback_mock,
    parse_sources,
    report_lines,
)

__all__ = ["stub"]

PROVIDER = typer.Option(
    ..., "--provider", help="The provider whose pacts the stub serves (name or handle)."
)
PACTS = typer.Option(
    None,
    "--pacts",
    help=(
        "The pacts to serve, comma-separated or repeated: main (each consumer's latest from its main branch), "
        "deployed, deployed:<environment>, or <consumer>@<version>."
    ),
)
NAME = typer.Option(
    None,
    "--name",
    help="The last segment of the stub's URL (default: from --pacts, as in main-deployed).",
)
FALLBACK = typer.Option(
    "spec",
    "--fallback",
    help="When no interaction matches: spec (the spec mock) or not-implemented (501).",
)
FALLBACK_MOCK = typer.Option(
    None,
    "--fallback-mock",
    help="With --fallback spec: the spec mock to answer from, <project>/<version>.",
)
DELETE = typer.Option(
    False, "--delete", help="Stop serving the stub named by --name (or by --pacts)."
)


def stub(
    ctx: typer.Context,
    provider: str = PROVIDER,
    pacts: Optional[list[str]] = PACTS,
    name: Optional[str] = NAME,
    fallback: str = FALLBACK,
    fallback_mock_ref: Optional[str] = FALLBACK_MOCK,
    delete: bool = DELETE,
    output: str = OUTPUT,
    broker_base_url: Optional[str] = BROKER_BASE_URL,
    broker_token: Optional[str] = BROKER_TOKEN,
) -> None:
    """Serve a provider's pacts as a hosted mock (PUT …/pact-stubs/{provider}/{name}).

    Prints the stub's URL, the pacts and interactions it serves, the provider states to send as
    X-Mock-Scenario, and everything not served with the reason. Re-running with the same name
    replaces the stub. Needs pacts:create (pacts:delete with --delete). Exits 1 on any refusal.
    """
    fmt = _format(ctx, output)
    if fallback not in FALLBACKS:
        raise typer.BadParameter(
            f"use {' or '.join(FALLBACKS)}", param_hint="--fallback"
        )
    try:
        sources = parse_sources(pacts or []) if (pacts or not delete) else []
        stub_name = check_name(name) if name else default_name(sources)
        mock = fallback_mock(fallback_mock_ref)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc
    if delete and not name and not pacts:
        raise typer.BadParameter(
            "name the stub to delete: --name, or the --pacts it was created with"
        )
    if not delete and fallback == "spec" and mock is None:
        raise typer.BadParameter(
            "answering from the spec needs the spec mock: add --fallback-mock <project>/<version>, "
            "or --fallback not-implemented",
            param_hint="--fallback-mock",
        )
    conn = connect(ctx, broker_base_url=broker_base_url, broker_token=broker_token)
    path = conn.api_path(
        f"/pact-stubs/{quote(provider, safe='')}/{stub_name}", command="stub"
    )
    if delete:
        conn.client.delete(path)
        _emit(
            fmt,
            {"deleted": True, "provider": provider, "name": stub_name},
            [f"Deleted stub {stub_name} of {provider}."],
        )
        return
    body: dict[str, object] = {"sources": sources, "fallback": fallback}
    if mock is not None:
        body["fallback_mock"] = mock
    answer = conn.client.put(path, json=body).json()
    _emit(fmt, answer, report_lines(answer, fmt))
