"""The signed caller address on the hop to the mock engine (#7736, RMK-12)."""

import json
from typing import Any, Dict, Optional
from unittest.mock import patch

import httpx
import pytest

from app import mock_sandbox
from app.config import settings
from app.mock_client_address import CLIENT_ADDRESS_HEADER, client_address_headers, sign_client_address
from app.mock_sandbox import request_sandbox_serve

SECRET = "k" * 32
#: Also asserted by apiome-browse/lib/tryit/__tests__/clientAddress.test.ts and by apiome-mock.
VECTOR = "1700000000;203.0.113.7;d9aea364519e90f729f331d84990e99c13b6765744bf981b2ce323921967deed"


def test_the_signature_matches_the_shared_vector() -> None:
    assert sign_client_address("203.0.113.7", SECRET, now=1_700_000_000.9) == VECTOR


@pytest.mark.parametrize(
    ("secret", "address"),
    [(None, "203.0.113.7"), ("  ", "203.0.113.7"), (SECRET, "unknown"), (SECRET, ""), (SECRET, None)],
)
def test_nothing_is_signed_without_a_secret_or_an_address(
    monkeypatch: pytest.MonkeyPatch, secret: Optional[str], address: Optional[str]
) -> None:
    monkeypatch.setattr(settings, "mock_client_address_secret", secret)
    assert client_address_headers(address) == {}


@pytest.mark.asyncio
async def test_the_sandbox_hop_names_the_caller(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "mock_internal_base_url", "http://mock:8775")
    monkeypatch.setattr(settings, "mock_internal_token", "sandbox-token")
    monkeypatch.setattr(settings, "mock_client_address_secret", SECRET)
    seen: Dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["header"] = request.headers.get(CLIENT_ADDRESS_HEADER)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"status": 200})

    original = httpx.AsyncClient

    def build(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        return original(*args, **{**kwargs, "transport": httpx.MockTransport(handler)})

    mock_sandbox._shared_client = None
    with patch("app.mock_sandbox.httpx.AsyncClient", side_effect=build):
        await request_sandbox_serve(sandbox_id="s", bundle={}, request={}, client_address="2001:db8::7")
        stamp, address, _signature = seen["header"].split(";")
        assert address == "2001:db8::7"
        assert seen["header"] == sign_client_address(address, SECRET, now=int(stamp))

        await request_sandbox_serve(sandbox_id="s", bundle={}, request={})
        assert seen["header"] is None
    await mock_sandbox.close_sandbox_client()
