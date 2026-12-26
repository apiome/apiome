"""``apiome pact capture-settings show|set`` — who may record mock calls, and for how long (RMK-6, #7730).

The settings of the Pacts **Settings → Mock capture** tab (``/v1/tenants/{t}/pact-captures/settings``):

* ``show`` — the addresses that may record without an API key, how many days captured calls are kept,
  and how many calls found no session (``pacts:view``);
* ``set`` — change only what is given (``pacts:delete``). ``--allow`` replaces the whole address list.

A mock call tagged ``X-Mock-Capture: <consumer>@<version>`` is recorded when it carries an API key of the
workspace, or comes from a listed address. The list is empty until somebody fills it.

Like the rest of ``apiome pact`` the address and key come from ``PACT_BROKER_BASE_URL`` /
``PACT_BROKER_TOKEN`` (or ``-b`` / ``-k``) and any failure exits 1 with the server's message.
"""

from __future__ import annotations

from typing import Any, Optional

import typer

from apiome_cli.client.pact_broker_connection import connect
from apiome_cli.commands.pact_broker import BROKER_BASE_URL, BROKER_TOKEN, OUTPUT, _emit, _format
from apiome_cli.pact_capture_settings_output import settings_lines

__all__ = ["app"]

app = typer.Typer(
    name="capture-settings",
    help="Mock capture: who may record without an API key, and how long captured calls are kept.",
    context_settings={"help_option_names": ["-h", "--help"]},
    no_args_is_help=True,
)

_SETTINGS = "/pact-captures/settings"


@app.command("show")
def show(
    ctx: typer.Context,
    output: str = OUTPUT,
    broker_base_url: Optional[str] = BROKER_BASE_URL,
    broker_token: Optional[str] = BROKER_TOKEN,
) -> None:
    """Show the addresses that may record without an API key, and the retention (GET …/pact-captures/settings).

    Needs pacts:view. Exits 1 on any refusal.
    """
    fmt = _format(ctx, output)
    conn = connect(ctx, broker_base_url=broker_base_url, broker_token=broker_token)
    settings = conn.client.get(conn.api_path(_SETTINGS, command="capture-settings show")).json()
    _emit(fmt, settings, settings_lines(settings, fmt))


@app.command("set")
def set_settings(
    ctx: typer.Context,
    allow: Optional[list[str]] = typer.Option(
        None,
        "--allow",
        help="An address or network (CIDR) that may record without an API key "
        "(repeat for several; replaces the saved list).",
    ),
    no_allowed: bool = typer.Option(False, "--no-allowed", help="Let no address record without an API key."),
    confirm_any_address: bool = typer.Option(
        False, "--confirm-any-address", help="Needed for a list that covers every address (0.0.0.0/0 or ::/0)."
    ),
    retention_days: Optional[int] = typer.Option(
        None, "--retention-days", min=1, max=30, help="Days to keep calls captured from now on."
    ),
    output: str = OUTPUT,
    broker_base_url: Optional[str] = BROKER_BASE_URL,
    broker_token: Optional[str] = BROKER_TOKEN,
) -> None:
    """Change the mock capture settings; the ones not given stay as saved (PUT …/pact-captures/settings).

    Calls with an API key of the workspace are always recorded. Needs pacts:delete. Exits 1 on any refusal.
    """
    fmt = _format(ctx, output)
    if allow and no_allowed:
        raise typer.BadParameter("--allow and --no-allowed contradict each other; give one")
    if confirm_any_address and not allow:
        raise typer.BadParameter("--confirm-any-address goes with --allow")
    body: dict[str, Any] = {}
    if allow or no_allowed:
        body["allowed_cidrs"] = list(allow or [])
    if confirm_any_address:
        body["confirm_any_address"] = True
    if retention_days is not None:
        body["retention_days"] = retention_days
    if not body:
        raise typer.BadParameter("nothing to change: give --allow, --no-allowed or --retention-days (see --help)")
    conn = connect(ctx, broker_base_url=broker_base_url, broker_token=broker_token)
    settings = conn.client.put(conn.api_path(_SETTINGS, command="capture-settings set"), json=body).json()
    _emit(fmt, settings, settings_lines(settings, fmt, saved=True))
