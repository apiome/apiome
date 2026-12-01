"""Unit tests for the exchange document and its parsers — SCT-1.3 (#7376).

The shared golden cases (``test_contract_exchange_golden.py``) cover each source end to end; this
file covers the rules around them: limits, field validation, HAR filters and streaming, curl
options, raw HTTP framing, and that the published schema agrees with the validator.
"""

from __future__ import annotations

import base64
import gzip
import json
from typing import Any, Dict, List

import pytest

from app.contract_exchange import (
    FORMAT,
    MAX_BODY_BYTES,
    MAX_EXCHANGES,
    ExchangeParseError,
    body_bytes,
    build_document,
    exchange_from_body,
    make_body,
    normalize_exchange,
    parse_exchange_json,
)
from app.contract_exchange_curl import parse_curl, render_curl, tokenize
from app.contract_exchange_har import HarFilters, document_to_har, iter_har_exchanges, parse_har
from app.contract_exchange_http import parse_http_messages, render_http_request
from app.contract_exchange_schema import schema_errors
from app.contract_exchange_sources import detect_source, parse_exchange_input


def _error(call, *args, **kwargs) -> ExchangeParseError:
    with pytest.raises(ExchangeParseError) as info:
        call(*args, **kwargs)
    return info.value


def _har(entries: List[Dict[str, Any]]) -> str:
    return json.dumps({"log": {"version": "1.2", "entries": entries}})


def _entry(method: str = "GET", url: str = "https://api.example.com/pets", status: int = 200, **extra: Any) -> Dict:
    entry: Dict[str, Any] = {
        "request": {"method": method, "url": url, "headers": []},
        "response": {"status": status, "headers": [], "content": {"size": 0, "mimeType": ""}},
    }
    entry["request"].update(extra.get("request", {}))
    entry["response"].update(extra.get("response", {}))
    return entry


# ------------------------------------------------------------------------------------------ bodies


class TestBodies:
    def test_json_media_type_that_parses_is_json(self) -> None:
        assert make_body('{"a":1}', "application/vnd.api+json") == {
            "contentType": "application/vnd.api+json",
            "json": {"a": 1},
        }

    def test_declared_json_that_does_not_parse_stays_text(self) -> None:
        assert make_body("{oops", "application/json") == {"contentType": "application/json", "text": "{oops"}

    def test_json_without_a_media_type_is_not_guessed(self) -> None:
        assert make_body('{"a":1}', None) == {"text": '{"a":1}'}

    def test_binary_and_nul_bodies_are_base64(self) -> None:
        assert "base64" in make_body(b"\xff\xfe\x00", "application/octet-stream")
        assert "base64" in make_body("a\x00b", "text/plain")

    def test_body_bytes_inverts_each_form(self) -> None:
        for body in (
            make_body('{"a": [1]}', "application/json"),
            make_body("hé", "text/plain"),
            make_body(b"\x89PNG", None),
        ):
            assert make_body(body_bytes(body), body.get("contentType")) == body

    def test_a_body_over_2_mib_is_refused_with_its_size(self) -> None:
        error = _error(make_body, b"x" * (MAX_BODY_BYTES + 1), "text/plain")
        assert error.code == "LIMIT_EXCEEDED"
        assert f"{MAX_BODY_BYTES + 1:,} bytes" in str(error)

    def test_a_body_of_exactly_2_mib_is_accepted(self) -> None:
        assert len(make_body(b"x" * MAX_BODY_BYTES, "text/plain")["text"]) == MAX_BODY_BYTES

    def test_an_oversized_body_in_a_raw_message_names_the_exchange(self) -> None:
        big = b"x" * (MAX_BODY_BYTES + 1)
        raw = b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(big) + big
        error = _error(parse_http_messages, b"GET /a HTTP/1.1\r\n\r\nHTTP/1.1 204 No Content\r\n\r\n" + raw)
        assert (error.code, error.index, error.line) == ("LIMIT_EXCEEDED", 1, 5)  # the status line


# ---------------------------------------------------------------------------------------- normalize


class TestNormalize:
    def test_defaults_and_canonical_order(self) -> None:
        exchange = normalize_exchange({"response": {"status": 204}, "request": {"path": "/a", "method": "delete"}})
        assert list(exchange) == ["protocol", "expect", "request", "response"]
        assert exchange["request"] == {"method": "DELETE", "path": "/a", "headers": []}
        assert exchange["expect"] == "valid"

    @pytest.mark.parametrize(
        "value, fragment",
        [
            ({}, "needs a `request`, a `response` or both"),
            ({"response": {"status": 200}, "extra": 1}, "unknown field `extra`"),
            ({"request": {"method": "GET", "url": "/pets"}}, "absolute http(s) URL"),
            ({"request": {"method": "GET", "url": "https://x/a", "path": "/a"}}, "not both"),
            ({"request": {"method": "GET", "query": []}}, "`query` needs a `path`"),
            ({"request": {"path": "/a"}}, "needs a `method`"),
            ({"request": {"body": {"text": "x"}}}, "needs the exchange's `operation`"),
            ({"request": {"method": "G T", "path": "/a"}}, "not an HTTP method"),
            ({"request": {"method": "GET", "path": "/a", "headers": {"A": "b"}}}, "list of {name, value} pairs"),
            (
                {"request": {"method": "GET", "path": "/a", "headers": [{"name": "A b", "value": "c"}]}},
                "not a valid header name",
            ),
            ({"response": {"status": True}}, "HTTP status code"),
            ({"response": {"status": 200, "body": {"text": "a", "json": 1}}}, "exactly one of"),
            ({"response": {"status": 200, "body": {"base64": "***"}}}, "not valid base64"),
            ({"response": {"status": 200}, "expect": "maybe"}, "`valid` or `invalid`"),
            ({"response": {"status": 200}, "protocol": "grpc"}, "`protocol` must be one of http"),
            (
                {"response": {"status": 200}, "operation": {"operationId": "a", "path": "/a"}},
                "{operationId} or {method, path}",
            ),
            ({"response": {"status": 200}, "operation": {"method": "GET", "path": "pets"}}, "must start with `/`"),
        ],
    )
    def test_invalid_exchanges_are_refused_and_the_schema_agrees(self, value: Dict, fragment: str) -> None:
        error = _error(normalize_exchange, value, where="exchanges[0]", index=0)
        assert fragment in str(error)
        assert error.index == 0 and error.location.startswith("exchanges[0]")
        assert schema_errors({"format": FORMAT, "exchanges": [value]}) != []

    def test_a_request_without_a_method_is_allowed_with_an_operation(self) -> None:
        value = {"operation": {"operationId": "createPet"}, "request": {"body": {"json": {}}}}
        assert normalize_exchange(value)["request"] == {"headers": [], "body": {"json": {}}}
        assert schema_errors({"format": FORMAT, "exchanges": [value]}) == []

    def test_repeated_headers_keep_their_order_and_case(self) -> None:
        headers = [
            {"name": "Set-Cookie", "value": "a=1"},
            {"name": "x-b", "value": ""},
            {"name": "set-cookie", "value": "b=2"},
        ]
        assert normalize_exchange({"response": {"status": 200, "headers": headers}})["response"]["headers"] == headers


# ----------------------------------------------------------------------------------------- documents


class TestDocuments:
    def test_the_exchange_limit_is_refused_with_the_count(self) -> None:
        items = [{"response": {"status": 200}}] * (MAX_EXCHANGES + 7)
        error = _error(parse_exchange_json, json.dumps(items))
        assert error.code == "LIMIT_EXCEEDED"
        assert f"{MAX_EXCHANGES + 7:,} exchanges" in str(error)

    def test_exactly_the_limit_is_accepted(self) -> None:
        document = build_document([normalize_exchange({"response": {"status": 200}})] * MAX_EXCHANGES)
        assert len(document["exchanges"]) == MAX_EXCHANGES

    def test_a_har_over_the_limit_is_refused_with_the_count(self) -> None:
        error = _error(parse_har, _har([_entry()] * (MAX_EXCHANGES + 1)))
        assert error.code == "LIMIT_EXCEEDED" and f"{MAX_EXCHANGES + 1:,}" in str(error)

    def test_another_format_is_a_mismatch(self) -> None:
        assert (
            _error(parse_exchange_json, '{"format": "apiome.contract.exchange/v2", "exchanges": []}').code
            == "FORMAT_MISMATCH"
        )

    def test_an_empty_input_is_refused(self) -> None:
        assert "no exchanges" in str(_error(parse_exchange_json, "[]"))

    def test_a_har_given_as_json_points_at_har(self) -> None:
        assert _error(parse_exchange_json, _har([_entry()])).code == "FORMAT_MISMATCH"

    def test_a_non_utf8_input_is_refused(self) -> None:
        assert _error(parse_exchange_json, b'["\xff"]').code == "INPUT_MALFORMED"


# ------------------------------------------------------------------------------------------------ HAR


class TestHar:
    def test_filters_combine_and_values_alternate(self) -> None:
        text = _har(
            [
                _entry("GET", "https://api.example.com/v1/pets", 200),
                _entry("POST", "https://api.example.com/v1/pets", 201),
                _entry("GET", "https://cdn.example.com/app.js", 200),
                _entry("GET", "https://api.example.com/v1/pets/9", 404),
            ]
        )
        kept = parse_har(text, HarFilters(urls=("api.example.com",), methods=("get",), statuses=("2xx", "404")))
        assert [e["request"]["url"] for e in kept["exchanges"]] == [
            "https://api.example.com/v1/pets",
            "https://api.example.com/v1/pets/9",
        ]
        globbed = parse_har(text, HarFilters(urls=("https://api.example.com/v1/pets",)))
        assert len(globbed["exchanges"]) == 3  # substring
        exact = parse_har(text, HarFilters(urls=("*/v1/pets",)))
        assert len(exact["exchanges"]) == 2  # glob over the whole URL

    def test_a_bad_status_filter_is_an_option_error(self) -> None:
        assert _error(parse_har, _har([_entry()]), HarFilters(statuses=("20x",))).code == "OPTION_INVALID"

    def test_an_entry_with_no_response_never_matches_a_status_filter(self) -> None:
        text = _har([_entry(status=0), _entry(status=200)])
        assert len(parse_har(text, HarFilters(statuses=("2xx",)))["exchanges"]) == 1
        assert "response" not in parse_har(text)["exchanges"][0]

    def test_entries_are_read_one_at_a_time(self) -> None:
        text = _har([_entry(), _entry(url="https://api.example.com/b"), {"request": {}}])
        exchanges = iter_har_exchanges(text)
        assert next(exchanges)["request"]["url"] == "https://api.example.com/pets"
        assert next(exchanges)["request"]["url"] == "https://api.example.com/b"
        error = _error(next, exchanges)
        assert error.index == 2

    def test_members_before_entries_are_skipped(self) -> None:
        text = json.dumps({"log": {"pages": [{"id": "p"}], "creator": {"name": "x"}, "entries": [_entry()]}, "x": 1})
        assert len(parse_har(text)["exchanges"]) == 1

    def test_a_log_without_entries_is_refused(self) -> None:
        assert "no `entries`" in str(_error(parse_har, '{"log": {"version": "1.2"}}'))

    def test_not_a_har_is_a_mismatch(self) -> None:
        assert _error(parse_har, '{"entries": []}').code == "FORMAT_MISMATCH"

    def test_post_data_base64_encoding_is_decoded(self) -> None:
        post = {
            "mimeType": "application/octet-stream",
            "text": base64.b64encode(b"\x00\x01").decode(),
            "encoding": "base64",
        }
        exchange = parse_har(_har([_entry("POST", request={"postData": post})]))["exchanges"][0]
        assert exchange["request"]["body"] == {"contentType": "application/octet-stream", "base64": "AAE="}

    def test_multipart_params_without_a_boundary_get_one(self) -> None:
        post = {"mimeType": "multipart/form-data", "params": [{"name": "a", "value": "1"}]}
        body = parse_har(_har([_entry("POST", request={"postData": post})]))["exchanges"][0]["request"]["body"]
        assert body["contentType"] == "multipart/form-data; boundary=apiome-exchange-boundary"
        assert body["text"].startswith("--apiome-exchange-boundary\r\n")

    def test_a_non_http_url_is_refused_with_its_index(self) -> None:
        error = _error(parse_har, _har([_entry(), _entry(url="data:text/plain,hi")]))
        assert error.index == 1 and error.line == 1

    def test_writing_without_a_url_is_refused(self) -> None:
        document = {"format": FORMAT, "exchanges": [normalize_exchange({"request": {"method": "GET", "path": "/a"}})]}
        with pytest.raises(ValueError):
            document_to_har(document)


# ------------------------------------------------------------------------------------------- raw HTTP


class TestRawHttp:
    def test_lf_only_messages_and_absolute_targets(self) -> None:
        exchange = parse_http_messages("GET https://api.example.com/pets?a=1 HTTP/1.1\nAccept: */*\n")["exchanges"][0]
        assert exchange["request"]["url"] == "https://api.example.com/pets?a=1"

    def test_a_request_line_without_a_version_is_read(self) -> None:
        assert parse_http_messages("GET /pets\n")["exchanges"][0]["request"]["path"] == "/pets"

    def test_gzip_then_identity_codings_are_undone(self) -> None:
        packed = gzip.compress(b"hello", mtime=0)
        raw = (
            b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Encoding: identity, gzip\r\n"
            b"Content-Length: %d\r\n\r\n" % len(packed)
        )
        assert parse_http_messages(raw + packed)["exchanges"][0]["response"]["body"]["text"] == "hello"

    def test_corrupt_gzip_is_refused_with_the_header_line(self) -> None:
        raw = b"HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\nContent-Length: 3\r\n\r\nabc"
        error = _error(parse_http_messages, raw)
        assert error.line == 2 and "gzip" in str(error)

    def test_a_chunk_longer_than_its_size_is_refused(self) -> None:
        raw = "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\nabc\r\n0\r\n\r\n"
        assert "longer than its size" in str(_error(parse_http_messages, raw))

    def test_a_chunked_body_without_its_last_chunk_is_refused(self) -> None:
        raw = "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n"
        assert "last (0-size) chunk" in str(_error(parse_http_messages, raw))

    def test_garbage_is_refused_with_its_line(self) -> None:
        error = _error(parse_http_messages, "\n\nhello there\n")
        assert error.line == 3

    def test_a_folded_header_before_any_header_is_refused(self) -> None:
        assert _error(parse_http_messages, "GET /a HTTP/1.1\n folded\n\n").line == 2

    def test_rendering_rewrites_content_length_to_the_body(self) -> None:
        request = normalize_exchange(
            {
                "request": {
                    "method": "POST",
                    "path": "/a",
                    "headers": [{"name": "Content-Length", "value": "999"}],
                    "body": {"text": "abc"},
                }
            }
        )["request"]
        message, unframed = render_http_request(request)
        assert b"Content-Length: 3\r\n" in message and not unframed


# ----------------------------------------------------------------------------------------------- curl


class TestCurl:
    def test_tokenizer_handles_bash_quoting(self) -> None:
        words = [w for w, _ in tokenize("curl 'a b' \"c \\\"d\\\"\" $'e\\nf' g\\ h \\\n  i")]
        assert words == ["curl", "a b", 'c "d"', "e\nf", "g h", "i"]

    def test_clustered_and_attached_short_options(self) -> None:
        request = parse_curl("curl -sSLXPUT -H'X-A: 1' https://api.example.com/a")["exchanges"][0]["request"]
        assert request["method"] == "PUT" and request["headers"] == [{"name": "X-A", "value": "1"}]

    def test_head_and_get_flags(self) -> None:
        assert parse_curl("curl -I https://x.example/a")["exchanges"][0]["request"]["method"] == "HEAD"
        request = parse_curl("curl -G -d a=1 -d b=2 https://x.example/a?z=0")["exchanges"][0]["request"]
        assert request["url"] == "https://x.example/a?z=0&a=1&b=2" and "body" not in request

    def test_a_url_without_a_scheme_is_http(self) -> None:
        assert parse_curl("curl example.com/a")["exchanges"][0]["request"]["url"] == "http://example.com/a"

    def test_explicit_headers_win_over_implicit_ones(self) -> None:
        headers = parse_curl("curl -d a=1 -H 'content-type: text/plain' https://x.example/a")["exchanges"][0][
            "request"
        ]["headers"]
        assert headers == [{"name": "content-type", "value": "text/plain"}]

    def test_an_empty_header_and_a_removed_header(self) -> None:
        headers = parse_curl("curl -H 'X-Empty;' -H 'Accept:' https://x.example/a")["exchanges"][0]["request"][
            "headers"
        ]
        assert headers == [{"name": "X-Empty", "value": ""}]

    @pytest.mark.parametrize(
        "command, fragment",
        [
            ("curl -F a=@x.png https://x.example", "-F is not supported"),
            ("curl --data-urlencode name@file.txt https://x.example", "reads a file"),
            ("curl -b cookies.txt https://x.example", "cookie file"),
            ("curl --frobnicate https://x.example", "--frobnicate is not supported"),
            ("curl https://a.example https://b.example", "more than one URL"),
            ("curl --json '{}' -d a=1 https://x.example", "cannot be mixed"),
        ],
    )
    def test_unsupported_commands_are_refused(self, command: str, fragment: str) -> None:
        error = _error(parse_curl, command)
        assert fragment in str(error) and error.line == 1

    def test_no_url_and_not_curl(self) -> None:
        assert "no URL" in str(_error(parse_curl, "curl -s"))
        assert _error(parse_curl, "wget https://x.example").code == "FORMAT_MISMATCH"
        assert _error(parse_curl, "curl -X").code == "INPUT_MALFORMED"

    def test_a_binary_body_cannot_be_rendered(self) -> None:
        request = {"method": "POST", "url": "https://x.example", "headers": [], "body": {"base64": "AAE="}}
        with pytest.raises(ValueError):
            render_curl(request)


# ----------------------------------------------------------------------------------- body only, sources


class TestBodyOnlyAndSources:
    def test_a_response_body_needs_a_status(self) -> None:
        assert (
            _error(exchange_from_body, "{}", direction="response", operation={"operationId": "a"}).code
            == "OPTION_INVALID"
        )

    def test_a_body_needs_an_operation_and_a_direction(self) -> None:
        assert _error(exchange_from_body, "{}", direction="request", operation={}).code == "OPTION_INVALID"
        assert (
            _error(exchange_from_body, "{}", direction="sideways", operation={"operationId": "a"}).code
            == "OPTION_INVALID"
        )

    def test_a_negative_body_case(self) -> None:
        exchange = exchange_from_body(
            '{"tag": 1}', direction="request", operation={"operationId": "createPet"}, expect="invalid"
        )
        assert exchange["expect"] == "invalid" and exchange["request"]["body"]["contentType"] == "application/json"

    @pytest.mark.parametrize(
        "text, source",
        [
            ('{"log": {"entries": []}}', "har"),
            ('[{"response": {"status": 200}}]', "json"),
            ("$ curl https://x.example", "curl"),
            ("\nHTTP/1.1 200 OK\n\n", "http"),
            ("POST /a HTTP/1.1\n", "http"),
        ],
    )
    def test_detection(self, text: str, source: str) -> None:
        assert detect_source(text) == source

    def test_undetectable_input_and_bad_options(self) -> None:
        assert _error(detect_source, "just some words").code == "FORMAT_MISMATCH"
        assert _error(parse_exchange_input, "[]", source="yaml").code == "OPTION_INVALID"
        assert _error(parse_exchange_input, "curl x", har_filters=HarFilters()).code == "OPTION_INVALID"
