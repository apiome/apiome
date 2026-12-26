"""Who may record into a consumer's capture session — RMK-6 (#7730).

Anyone who could reach a public mock could tag a call ``X-Mock-Capture: <consumer>@<version>`` and
write into that consumer's session, fill it, or use up the workspace's sessions. A tag now counts
only with an API key of the mock's workspace, or from an address on the workspace's allow-list,
which is empty unless somebody fills it.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import secrets
from collections import Counter
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import pytest
from app.mock_client_address import CLIENT_ADDRESS_HEADER, sign_client_address
from app.pact_capture import MAX_NEW_SESSIONS_PER_CALLER, CaptureHeaderProblem, ConsumerTag
from fastapi.responses import Response
from fastapi.testclient import TestClient
from google.protobuf.empty_pb2 import Empty

from apiome_mock.api_key import ValidatedApiKey
from apiome_mock.canonical_loader import LoadedCanonicalSpec
from apiome_mock.capture_access import CaptureCaller
from apiome_mock.protocol_capture import consumer_for
from test_consumer_capture import (  # noqa: F401
    KEY,
    TAGGED,
    CaptureWorld,
    _link,
    _pending,
    _recorder,
    _run_app,
    app_env,
)
from test_graphql_transport import _api as graphql_api
from test_protocol_capture import UsageWorld, _GrpcContext
from test_request_path_no_db import TENANT_ID, CountingPool
from test_request_path_no_db import rest_compiled as _rest_compiled

PETS = "/demo/petstore/1.0.0/pets"
FIELD_USAGE = "/demo/petstore/1.0.0/__capture__/field-usage"
TAG = {"X-Mock-Capture": "orders-ui@3.4.0"}
REFUSED = "refused; reason=not-allowed"
#: The seeded key of these tests belongs to the workspace; this one is a key of another workspace.
OTHER_TENANTS_KEY = {"X-Api-Key": "sk_" + "cd" * 32}
LISTED = ("203.0.113.7", 5000)
UNLISTED = ("198.51.100.9", 5000)
RELAY_SECRET = secrets.token_hex()


def _world(*cidrs: str, world: CaptureWorld | None = None) -> CaptureWorld:
    world = world or CaptureWorld()
    world.allowed_cidrs = list(cidrs)
    return world


def _get(world: CaptureWorld, headers: dict[str, str], *, address: tuple[str, int] = LISTED, url: str = PETS) -> Any:
    """One GET through the real app from ``address``."""
    _, (response,) = _run_app(world, lambda client, pool: [client.get(url, headers=headers)], client=address)
    return response


# ---------------------------------------------------------------------------------------------
# REST
# ---------------------------------------------------------------------------------------------


def test_a_tag_without_a_key_records_nothing_when_the_allow_list_is_empty(app_env: None) -> None:  # noqa: F811
    world = CaptureWorld()

    def calls(client: TestClient, pool: CountingPool) -> list[Any]:
        return [client.get(PETS), client.get(PETS, headers=TAG)]

    _, (plain, tagged) = _run_app(world, calls)
    assert tagged.status_code == 200 and tagged.content == plain.content
    assert tagged.headers["x-mock-capture"] == REFUSED
    assert "API key" in tagged.headers["x-mock-capture-reason"]
    assert "x-mock-capture-session" not in tagged.headers
    assert world.calls == [] and world.sessions == {}


def test_a_tag_with_the_workspaces_key_is_recorded_from_any_address(app_env: None) -> None:  # noqa: F811
    world = _world()
    assert _get(world, TAGGED, address=UNLISTED).headers["x-mock-capture"] == "queued"
    assert len(world.calls) == 1


@pytest.mark.parametrize(
    "cidr, address, recorded",
    [
        ("203.0.113.0/24", "203.0.113.7", True),
        ("203.0.113.7/32", "203.0.113.7", True),
        ("203.0.113.7/32", "203.0.113.8", False),
        ("203.0.113.0/24", "::ffff:203.0.113.7", True),
        ("2001:db8:1::/48", "2001:db8:1::5", True),
        ("2001:db8:1::/48", "2001:db8:2::5", False),
        ("0.0.0.0/0", "testclient", False),
    ],
)
def test_without_a_key_only_a_listed_address_is_recorded(
    app_env: None,  # noqa: F811
    cidr: str,
    address: str,
    recorded: bool,
) -> None:
    world = _world(cidr)
    response = _get(world, TAG, address=(address, 5000))
    assert response.status_code == 200
    assert response.headers["x-mock-capture"] == ("queued" if recorded else REFUSED)
    assert len(world.calls) == int(recorded)


def test_another_workspaces_key_is_refused_even_from_a_listed_address(app_env: None) -> None:  # noqa: F811
    world = _world("203.0.113.0/24")
    response = _get(world, {**TAG, **OTHER_TENANTS_KEY})
    assert response.status_code == 401
    assert response.headers.get("x-mock-capture") != "queued"
    assert world.calls == [] and world.sessions == {}


@pytest.mark.parametrize("signed", [True, False])
def test_a_relayed_call_never_matches_the_allow_list(
    app_env: None,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    signed: bool,
) -> None:
    from apiome_mock.settings import get_settings

    if signed:
        monkeypatch.setenv("APIOME_MOCK_CLIENT_ADDRESS_SECRET", RELAY_SECRET)
        get_settings.cache_clear()
    value = sign_client_address(LISTED[0], RELAY_SECRET) if signed else "unsigned"
    world = _world("203.0.113.0/24")
    assert _get(world, {**TAG, CLIENT_ADDRESS_HEADER: value}).headers["x-mock-capture"] == REFUSED
    assert world.calls == []


def test_a_capture_url_needs_neither_a_key_nor_a_listed_address(app_env: None) -> None:  # noqa: F811
    world = _world()
    token, _ = _link(world)
    response = _get(world, {}, address=UNLISTED, url=f"/demo/petstore/1.0.0/~capture/{token}/pets")
    assert response.headers["x-mock-capture"] == "queued"
    assert [call["via"] for call in world.calls] == ["url"]


def test_an_unreadable_tag_keeps_its_own_reason(app_env: None) -> None:  # noqa: F811
    response = _get(_world(), {"X-Mock-Capture": "orders-ui"})
    assert response.headers["x-mock-capture"] == "not-recorded"


def test_the_allow_list_is_read_with_the_limits_and_a_change_applies_at_once(app_env: None) -> None:  # noqa: F811
    world = _world()
    heard: dict[str, Any] = {}

    async def listener(*_args: Any, on_invalidate: Any, **_kwargs: Any) -> None:
        heard["on_invalidate"] = on_invalidate

    def calls(client: TestClient, pool: CountingPool) -> list[Any]:
        before = [client.get(PETS, headers=TAG) for _ in range(5)]
        reads = sum("capture_allowed_cidrs" in sql for sql, _ in pool.statements)
        world.allowed_cidrs = ["203.0.113.0/24"]
        cached = client.get(PETS, headers=TAG)
        # What V511's trigger sends when the settings row changes.
        heard["on_invalidate"]("demo", "~capture", "settings")
        return [before, reads, cached, client.get(PETS, headers=TAG)]

    with patch("apiome_mock.server.run_notify_listener", listener):
        _, (before, reads, cached, after) = _run_app(world, calls, client=LISTED)
    assert {response.headers["x-mock-capture"] for response in before} == {REFUSED}
    assert reads == 1
    assert cached.headers["x-mock-capture"] == REFUSED
    assert after.headers["x-mock-capture"] == "queued"


# ---------------------------------------------------------------------------------------------
# GraphQL, events, gRPC and field usage follow the same rule
# ---------------------------------------------------------------------------------------------

#: headers, allow-list, whether the call is recorded
RULES = [
    ({}, [], False),
    ({}, ["203.0.113.0/24"], True),
    (KEY, [], True),
    (OTHER_TENANTS_KEY, ["203.0.113.0/24"], False),
]


@pytest.mark.parametrize("headers, cidrs, recorded", RULES)
def test_graphql_follows_the_rule(app_env: None, headers: Any, cidrs: list[str], recorded: bool) -> None:  # noqa: F811
    world = _world(*cidrs)
    world.source_format = "graphql"
    loaded = LoadedCanonicalSpec(
        revision_id=next(iter(world.versions)),
        tenant_slug="demo",
        project_slug="people",
        version_label="1.0.0",
        updated_at=_rest_compiled().updated_at,
        api=graphql_api(),
        source_format="graphql",
    )

    def calls(client: TestClient, pool: CountingPool) -> list[Any]:
        return [client.post("/demo/people/1.0.0/graphql", json={"query": "{ greeting }"}, headers={**TAG, **headers})]

    with patch("apiome_mock.graphql_transport.load_canonical_spec", return_value=loaded):
        _, (response,) = _run_app(world, calls, client=LISTED)
    assert response.status_code == 200
    assert response.headers["x-mock-capture"] == ("queued" if recorded else REFUSED)
    assert len(world.calls) == int(recorded)


@pytest.mark.parametrize("transport", ["sse", "ws"])
@pytest.mark.parametrize("headers, cidrs, recorded", RULES)
def test_event_subscriptions_follow_the_rule(
    app_env: None,  # noqa: F811
    headers: Any,
    cidrs: list[str],
    recorded: bool,
    transport: str,
) -> None:
    seen: list[Any] = []

    async def sse(*_args: Any, capture: Any, **_kwargs: Any) -> Response:
        seen.append(capture)
        return Response()

    async def websocket(socket: Any, *_args: Any, capture: Any, **_kwargs: Any) -> None:
        seen.append(capture)
        await socket.accept()
        await socket.close()

    def calls(client: TestClient, pool: CountingPool) -> list[Any]:
        sent = {**TAG, **headers}
        if transport == "sse":
            client.get("/demo/events/1.0.0/events/sse/created", headers=sent)
        else:
            with client.websocket_connect("/demo/events/1.0.0/events/ws/created", headers=sent):
                pass
        return []

    with (
        patch("apiome_mock.server.handle_event_sse", sse),
        patch("apiome_mock.server.handle_event_websocket", websocket),
    ):
        _run_app(_world(*cidrs), calls, client=LISTED)
    [capture] = seen
    if recorded:
        assert capture == ConsumerTag("orders-ui", "3.4.0")
    else:
        assert isinstance(capture, CaptureHeaderProblem) and capture.code == "not-allowed"


@pytest.mark.parametrize("headers, cidrs, recorded", RULES)
def test_field_usage_reports_follow_the_rule(app_env: None, headers: Any, cidrs: list[str], recorded: bool) -> None:  # noqa: F811
    report = {"reports": [{"operation": "GET /pets", "read": ["$[0].id"]}]}

    def calls(client: TestClient, pool: CountingPool) -> list[Any]:
        return [
            client.post(FIELD_USAGE, content=json.dumps({**report, "capture": "orders-ui@3.4.0"}), headers=headers),
            client.post(FIELD_USAGE, json=report, headers={**TAG, **headers}),
        ]

    _, responses = _run_app(_world(*cidrs, world=UsageWorld()), calls, client=LISTED)
    for response in responses:
        assert response.headers["access-control-allow-origin"] == "*"
        if recorded:
            assert response.status_code == 202
        else:
            assert response.status_code == 403
            assert response.headers["x-mock-capture"] == REFUSED
            assert response.json()["status"] == "refused"


@pytest.mark.parametrize(
    "with_key, sent, cidr, peer, status",
    [
        (False, {}, None, "ipv4:203.0.113.7:5000", REFUSED),
        (False, {}, "203.0.113.0/24", "ipv4:203.0.113.7:5000", "queued"),
        (False, {}, "2001:db8::/32", "ipv6:%5B2001:db8::1%5D:5000", "queued"),
        (False, {}, "0.0.0.0/0", "unix:/tmp/mock.sock", REFUSED),
        (False, {"x-api-key": OTHER_TENANTS_KEY["X-Api-Key"]}, "203.0.113.0/24", "ipv4:203.0.113.7:5000", REFUSED),
        (True, {}, None, "ipv4:203.0.113.7:5000", "queued"),
    ],
)
def test_grpc_calls_follow_the_rule(with_key: bool, sent: Any, cidr: str | None, peer: str, status: str) -> None:
    from apiome_mock.canonical_compiler import compile_canonical_spec
    from apiome_mock.grpc_transport import GrpcMockRuntime
    from apiome_mock.tenant_limits import TenantLimits
    from test_grpc_transport import _rpc_loaded

    compiled = compile_canonical_spec(_rpc_loaded())
    recorder, _ = _recorder(CaptureWorld())
    runtime = GrpcMockRuntime(pool=None, cache=None, settings=None, capture_recorder=recorder)  # type: ignore[arg-type]
    route = compiled.grpc_methods[0]
    context = _GrpcContext({"x-mock-capture": "orders-ui@3.4.0", **sent}, peer)
    networks = (ipaddress.ip_network(cidr),) if cidr else ()
    runtime._capture(
        context,  # type: ignore[arg-type]
        compiled,
        route,
        runtime._descriptor_pool(compiled),
        b"",
        Empty(),
        route.service_name,
        route.method_name,
        ValidatedApiKey(id=uuid4(), tenant_id=TENANT_ID, tenant_slug="demo") if with_key else None,
        TenantLimits(tenant_id=TENANT_ID, mock_rps=1, mock_requests_per_month=0, capture_allowed=networks),
    )
    assert dict(context.trailing)["x-mock-capture"] == status
    assert recorder.pending() == int(status == "queued")


def test_no_caller_may_record_by_tag() -> None:
    refused = consumer_for("orders-ui@3.4.0", caller=None)
    assert isinstance(refused, CaptureHeaderProblem) and refused.code == "not-allowed"
    assert not CaptureCaller().may_record


# ---------------------------------------------------------------------------------------------
# One caller cannot open a workspace's sessions in one flush
# ---------------------------------------------------------------------------------------------


def _flush(world: CaptureWorld, calls: list[Any]) -> None:
    recorder, _ = _recorder(world)

    async def scenario() -> None:
        for call in calls:
            assert recorder.submit(call)
        await recorder.flush()

    asyncio.run(scenario())


def _call(consumer: str, *, key: Any = None, address: str | None = None, via: str = "header") -> Any:
    call = _pending(consumer)
    call.api_key_id, call.client_address, call.via = key, address, via
    return call


@pytest.mark.parametrize("by", ["key", "address"])
def test_one_caller_opens_a_bounded_number_of_sessions_per_flush(by: str) -> None:
    world = CaptureWorld()
    flooder = {"key": uuid4()} if by == "key" else {"address": "203.0.113.7"}
    other = {"key": uuid4()} if by == "key" else {"address": "203.0.113.8"}
    flood = [_call(f"flood-{i:03}", **flooder) for i in range(MAX_NEW_SESSIONS_PER_CALLER + 5)]
    _flush(world, [*flood, _call("orders-ui", **other)])
    consumers = Counter(consumer.split("-")[0] for _, consumer, _ in world.sessions)
    assert consumers == {"flood": MAX_NEW_SESSIONS_PER_CALLER, "orders": 1}
    assert world.tenant_refusals == [(TENANT_ID, 5, "too-many-new-sessions")]


def test_a_flooders_use_of_a_tag_does_not_keep_its_real_consumer_out() -> None:
    world = CaptureWorld()
    key = uuid4()
    calls = [_call(f"a-{i:03}", key=key) for i in range(MAX_NEW_SESSIONS_PER_CALLER)]
    _flush(world, [*calls, _call("orders-ui", key=key), _call("orders-ui", key=uuid4())])
    assert len(world.sessions) == MAX_NEW_SESSIONS_PER_CALLER + 1
    assert world.tenant_refusals == []


def test_capture_urls_are_not_counted_against_a_caller() -> None:
    world = CaptureWorld()
    count = MAX_NEW_SESSIONS_PER_CALLER + 5
    _flush(world, [_call(f"ui-{i}", address="203.0.113.7", via="url") for i in range(count)])
    assert len(world.sessions) == count and world.tenant_refusals == []


def test_calls_to_sessions_already_open_are_not_limited() -> None:
    world = CaptureWorld()
    key = uuid4()
    calls = [_call(f"ui-{i}", key=key) for i in range(MAX_NEW_SESSIONS_PER_CALLER)]
    _flush(world, calls)
    _flush(world, [*calls, _call("one-more", key=key)])
    assert len(world.sessions) == MAX_NEW_SESSIONS_PER_CALLER + 1
    assert world.tenant_refusals == []
