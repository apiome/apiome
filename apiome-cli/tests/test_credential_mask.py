"""Client-side masking of credential headers — RCC-7 (#7672)."""

from __future__ import annotations

import copy

import pytest

from apiome_cli.credential_mask import (
    BASIC_PLACEHOLDER,
    is_credential_header,
    mask_exchanges,
    mask_header_pairs,
    mask_header_value,
)


@pytest.mark.parametrize(
    "name, value, masked",
    [
        ("Authorization", "Bearer eyJ.secret.sig", "Bearer redacted-token"),
        ("authorization", "Basic dXNlcjpwYXNz", f"Basic {BASIC_PLACEHOLDER}"),
        ("Authorization", "opaque-token", "redacted-token"),
        ("Proxy-Authorization", "Digest abc", "Digest redacted-token"),
        ("Cookie", "a=1; b=2", "a=redacted; b=redacted"),
        ("Cookie", "orphan", "redacted"),
        ("Set-Cookie", "sid=xyz; Path=/; Secure", "sid=redacted; Path=/; Secure"),
        ("Set-Cookie", "garbage", "redacted"),
        ("X-API-Key", "k-123", "redacted-credential"),
        ("x_api_key", "k-123", "redacted-credential"),
        ("X-Amz-Security-Token", "t", "redacted-credential"),
        ("Content-Type", "application/json", "application/json"),
        ("X-Request-Id", "abc", "abc"),
    ],
)
def test_mask_header_value(name: str, value: str, masked: str) -> None:
    assert mask_header_value(name, value) == masked


def test_is_credential_header_ignores_case_and_separators() -> None:
    assert is_credential_header("X-Api-Key")
    assert is_credential_header("SET_COOKIE")
    assert not is_credential_header("Accept")


def test_mask_header_pairs_keeps_order_and_names() -> None:
    pairs = [("Accept", "*/*"), ("Cookie", "s=1"), ("Cookie", "t=2")]
    assert mask_header_pairs(pairs) == [
        ("Accept", "*/*"),
        ("Cookie", "s=redacted"),
        ("Cookie", "t=redacted"),
    ]


def test_mask_exchanges_masks_request_response_and_message_headers_without_changing_input() -> None:
    exchanges = [
        {
            "request": {
                "method": "GET",
                "url": "https://api.example.com/pets",
                "headers": [
                    {"name": "Authorization", "value": "Bearer live"},
                    {"name": "Accept", "value": "application/json"},
                ],
                "body": {"json": {"note": "kept-as-is"}},
            },
            "response": {
                "status": 200,
                "headers": [{"name": "Set-Cookie", "value": "sid=live; Path=/"}],
            },
        },
        {"protocol": "message", "message": {"channel": "c", "headers": [{"name": "x-auth-token", "value": "live"}]}},
        {"request": {"method": "GET", "url": "https://api.example.com/"}},
    ]
    before = copy.deepcopy(exchanges)

    masked, count = mask_exchanges(exchanges)

    assert exchanges == before
    assert count == 3
    assert "live" not in repr(masked)
    assert masked[0]["request"]["headers"][0] == {"name": "Authorization", "value": "Bearer redacted-token"}
    assert masked[0]["request"]["headers"][1] == {"name": "Accept", "value": "application/json"}
    assert masked[0]["request"]["body"] == {"json": {"note": "kept-as-is"}}
    assert masked[0]["response"]["headers"][0]["value"] == "sid=redacted; Path=/"
    assert masked[1]["message"]["headers"][0]["value"] == "redacted-credential"
    assert masked[2] == exchanges[2]
