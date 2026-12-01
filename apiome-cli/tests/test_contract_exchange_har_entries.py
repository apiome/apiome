"""``iter_har_entries``: every HAR entry with its exchange or why it was skipped — SCT-3.6 (#7390).

The reader that seeds contract cases from a browser capture must count what it cannot read and go
on; ``iter_har_exchanges`` stops at the first unreadable entry.
"""

from __future__ import annotations

import json

import pytest

from apiome_cli.contract_exchange import MAX_BODY_BYTES, ExchangeParseError
from apiome_cli.contract_exchange_har import (
    HarFilters,
    iter_har_entries,
    iter_har_exchanges,
)


def _entry(url: str, status: int = 200, text: str = "{}") -> dict:
    return {
        "request": {"method": "GET", "url": url, "headers": []},
        "response": {
            "status": status,
            "headers": [],
            "content": {"mimeType": "application/json", "text": text},
        },
    }


CAPTURE = json.dumps(
    {
        "log": {
            "entries": [
                _entry("https://api.example.com/pets"),
                _entry("data:image/png;base64,AAAA"),
                _entry("https://api.example.com/big", text="x" * (MAX_BODY_BYTES + 1)),
                {"request": {"method": "GET"}},
                _entry("https://api.example.com/pets/1", status=404),
            ]
        }
    }
)


def test_every_entry_is_yielded_with_its_exchange_or_its_reason() -> None:
    entries = list(iter_har_entries(CAPTURE))
    assert [entry.index for entry in entries] == [0, 1, 2, 3, 4]
    assert [entry.skipped for entry in entries] == [
        None,
        "unreadable",
        "too-large",
        "unreadable",
        None,
    ]
    assert entries[0].exchange["request"]["url"] == "https://api.example.com/pets"
    assert entries[4].exchange["response"]["status"] == 404
    assert "http(s)" in entries[1].message and entries[2].message


def test_the_strict_reader_still_stops_at_the_first_unreadable_entry() -> None:
    with pytest.raises(ExchangeParseError):
        list(iter_har_exchanges(CAPTURE))


def test_a_filter_is_applied_before_an_entry_is_read() -> None:
    entries = list(iter_har_entries(CAPTURE, HarFilters(statuses=("4xx",))))
    assert [entry.skipped for entry in entries] == [
        "filtered",
        "filtered",
        "filtered",
        "unreadable",
        None,
    ]


def test_a_syntax_error_or_a_file_that_is_not_a_har_ends_the_walk() -> None:
    with pytest.raises(ExchangeParseError) as caught:
        list(iter_har_entries('{"log": {"entries": [{"request": '))
    assert caught.value.line == 1
    with pytest.raises(ExchangeParseError) as mismatch:
        list(iter_har_entries("[]"))
    assert mismatch.value.code == "FORMAT_MISMATCH"
    with pytest.raises(ExchangeParseError):
        list(iter_har_entries(CAPTURE, HarFilters(statuses=("ok",))))
