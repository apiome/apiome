"""List helpers follow the server's cursors (apiome-rest #7196).

apiome-rest pages every growing list: array bodies report the next page in the ``X-Has-More`` /
``X-Next-Cursor`` headers, envelopes in ``has_more`` / ``next_cursor``. The CLI's helpers keep
returning whole lists by following those cursors, and still work against a server without them.
"""

from __future__ import annotations

from apiome_cli.client.http import RestClient
from apiome_cli.client.list_response import (
    fetch_envelope,
    fetch_list,
    next_cursor_of,
)
from apiome_cli.config import CliSettings

BASE = "http://localhost:8000"
A, B, C = ({"id": "a"}, {"id": "b"}, {"id": "c"})


def _client() -> RestClient:
    return RestClient(CliSettings.model_validate({"base_url": BASE, "api_key": "test-key"}))


class _Response:
    def __init__(self, headers: dict[str, str]) -> None:
        self.headers = headers


# --- next_cursor_of ----------------------------------------------------------------------------


def test_an_array_body_reads_its_cursor_from_the_headers() -> None:
    more = _Response({"X-Has-More": "true", "X-Next-Cursor": "abc"})
    assert next_cursor_of(more, [A]) == "abc"
    assert next_cursor_of(_Response({"X-Has-More": "false", "X-Next-Cursor": "abc"}), [A]) is None
    assert next_cursor_of(_Response({}), [A]) is None


def test_an_envelope_reads_its_cursor_from_the_body_in_either_casing() -> None:
    assert next_cursor_of(_Response({}), {"items": [], "has_more": True, "next_cursor": "n1"}) == "n1"
    assert next_cursor_of(_Response({}), {"items": [], "hasMore": True, "nextCursor": "n2"}) == "n2"
    assert (
        next_cursor_of(_Response({}), {"items": [], "pagination": {"has_more": True, "next_cursor": "n3"}})
        == "n3"
    )
    assert next_cursor_of(_Response({}), {"items": [], "has_more": False, "next_cursor": "n4"}) is None
    assert next_cursor_of(_Response({}), {"items": [], "next_cursor": None}) is None


# --- fetch_list --------------------------------------------------------------------------------


def test_fetch_list_follows_header_cursors_to_the_end(httpx_mock: object) -> None:
    httpx_mock.add_response(
        url=f"{BASE}/v1/projects/acme", json=[A, B], headers={"X-Has-More": "true", "X-Next-Cursor": "c1"}
    )
    httpx_mock.add_response(
        url=f"{BASE}/v1/projects/acme?cursor=c1", json=[C], headers={"X-Has-More": "false"}
    )
    assert fetch_list(_client(), "/v1/projects/acme") == ([A, B, C], 3)


def test_fetch_list_keeps_the_filters_on_every_page(httpx_mock: object) -> None:
    httpx_mock.add_response(
        url=f"{BASE}/v1/classes/acme?version_id=v1",
        json=[A],
        headers={"X-Has-More": "true", "X-Next-Cursor": "c 1"},
    )
    httpx_mock.add_response(url=f"{BASE}/v1/classes/acme?version_id=v1&cursor=c+1", json=[B])
    items, total = fetch_list(_client(), "/v1/classes/acme", params={"version_id": "v1"})
    assert (items, total) == ([A, B], 2)


def test_fetch_list_can_stop_at_the_first_page(httpx_mock: object) -> None:
    httpx_mock.add_response(
        url=f"{BASE}/v1/projects/acme", json=[A], headers={"X-Has-More": "true", "X-Next-Cursor": "c1"}
    )
    assert fetch_list(_client(), "/v1/projects/acme", follow=False) == ([A], 1)


def test_fetch_list_follows_an_envelope_cursor_and_tolerates_a_null_total(httpx_mock: object) -> None:
    httpx_mock.add_response(
        url=f"{BASE}/v1/export/acme/jobs",
        json={"jobs": [A], "total": None, "has_more": True, "next_cursor": "n1"},
    )
    httpx_mock.add_response(
        url=f"{BASE}/v1/export/acme/jobs?cursor=n1",
        json={"jobs": [B], "total": None, "has_more": False, "next_cursor": None},
    )
    assert fetch_list(_client(), "/v1/export/acme/jobs") == ([A, B], 2)


def test_fetch_list_reports_the_servers_total_when_it_sends_one(httpx_mock: object) -> None:
    httpx_mock.add_response(url=f"{BASE}/things", json={"items": [A], "total": 40})
    assert fetch_list(_client(), "/things") == ([A], 40)


def test_fetch_list_against_a_server_without_cursors_is_one_request(httpx_mock: object) -> None:
    httpx_mock.add_response(url=f"{BASE}/v1/projects/acme", json=[A, B])
    assert fetch_list(_client(), "/v1/projects/acme") == ([A, B], 2)


def test_fetch_list_stops_when_a_cursor_leads_to_an_empty_page(httpx_mock: object) -> None:
    httpx_mock.add_response(
        url=f"{BASE}/v1/projects/acme", json=[A], headers={"X-Has-More": "true", "X-Next-Cursor": "c1"}
    )
    httpx_mock.add_response(
        url=f"{BASE}/v1/projects/acme?cursor=c1", json=[], headers={"X-Has-More": "true", "X-Next-Cursor": "c1"}
    )
    assert fetch_list(_client(), "/v1/projects/acme") == ([A], 1)


def test_fetch_list_reads_the_rows_of_every_known_envelope(httpx_mock: object) -> None:
    for key in ("items", "jobs", "repositories", "teams", "presets", "profiles", "subscriptions"):
        httpx_mock.add_response(url=f"{BASE}/{key}", json={key: [A]})  # type: ignore[attr-defined]
        assert fetch_list(_client(), f"/{key}") == ([A], 1)


# --- fetch_envelope ----------------------------------------------------------------------------


def test_fetch_envelope_merges_the_pages_and_keeps_the_other_fields(httpx_mock: object) -> None:
    httpx_mock.add_response(  # type: ignore[attr-defined]
        url=f"{BASE}/teams?x=1",
        json={"teams": [A, B], "count": 2, "kinds": ["k"], "has_more": True, "next_cursor": "c 1"},
    )
    httpx_mock.add_response(  # type: ignore[attr-defined]
        url=f"{BASE}/teams?x=1&cursor=c+1",
        json={"teams": [C], "count": 1, "kinds": [], "has_more": False, "next_cursor": None},
    )
    assert fetch_envelope(_client().get, "/teams?x=1", "teams") == {
        "teams": [A, B, C],
        "count": 3,
        "kinds": ["k"],
        "has_more": False,
        "next_cursor": None,
    }


def test_fetch_envelope_leaves_other_bodies_and_absent_fields_alone(httpx_mock: object) -> None:
    for path, body in (("/one", {"teams": [A]}), ("/two", {"detail": "x"}), ("/three", [A])):
        httpx_mock.add_response(url=f"{BASE}{path}", json=body)  # type: ignore[attr-defined]
        assert fetch_envelope(_client().get, path, "teams") == body


def test_fetch_envelope_stops_when_a_cursor_leads_to_an_empty_page(httpx_mock: object) -> None:
    more = {"has_more": True, "next_cursor": "c1"}
    httpx_mock.add_response(url=f"{BASE}/teams", json={"teams": [A], **more})  # type: ignore[attr-defined]
    httpx_mock.add_response(url=f"{BASE}/teams?cursor=c1", json={"teams": [], **more})  # type: ignore[attr-defined]
    # The server still claims more, and the body says so.
    assert fetch_envelope(_client().get, "/teams", "teams") == {"teams": [A], **more}


def test_a_list_that_never_ends_stops_at_the_page_cap(httpx_mock: object, monkeypatch: object) -> None:
    monkeypatch.setattr("apiome_cli.client.list_response.MAX_FOLLOWED_PAGES", 3)  # type: ignore[attr-defined]
    httpx_mock.add_response(  # type: ignore[attr-defined]
        json=[A], headers={"X-Has-More": "true", "X-Next-Cursor": "c"}, is_reusable=True
    )
    assert fetch_list(_client(), "/v1/projects/acme") == ([A, A, A], 3)
    assert len(httpx_mock.get_requests()) == 3  # type: ignore[attr-defined]
