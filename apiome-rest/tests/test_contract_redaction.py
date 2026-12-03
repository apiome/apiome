"""Redaction of stored contract exchanges — SCT-3.7 (#7391).

:mod:`app.contract_redaction` replaces credentials and personal data in an exchange before a saved
contract case stores it, keeps the case valid, and records where it replaced something.
:mod:`app.contract_credentials` is the shared list the stateless check uses to never echo one.
"""

from __future__ import annotations

import copy
import json
from typing import Any, Dict

import pytest

from app import contract_redaction
from app.contract_check_service import CheckSpec, check_exchanges
from app.contract_credentials import (
    CREDENTIAL_PLACEHOLDER,
    is_credential_header,
    is_credential_query,
    mask_target,
)
from app.contract_exchange import normalize_exchange
from app.contract_model import prepare_case
from app.contract_redaction import (
    BASIC_PLACEHOLDER,
    COOKIE_PLACEHOLDER,
    TEXT_PLACEHOLDER,
    TOKEN_PLACEHOLDER,
    ContractRedactionError,
    build_redactor,
    redact_case_exchange,
)

BEARER = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.c2lnbmF0dXJlLXZhbHVl"
SESSION = "s3ss10n-v4lue-0f-the-user"
API_KEY = "sk_live_51Habcdefghijklmnop"
CARD = "4111111111111111"

SPEC: Dict[str, Any] = {
    "openapi": "3.0.3",
    "info": {"title": "Payments", "version": "1.0.0"},
    "servers": [{"url": "https://api.example.com"}],
    "components": {
        "securitySchemes": {
            "bearer": {"type": "http", "scheme": "bearer"},
            "basic": {"type": "http", "scheme": "basic"},
            "queryKey": {"type": "apiKey", "in": "query", "name": "api_key"},
            "tenantKey": {"type": "apiKey", "in": "header", "name": "X-Tenant-Key"},
            "session": {"type": "apiKey", "in": "cookie", "name": "session"},
        }
    },
    "paths": {
        "/payments": {
            "post": {
                "operationId": "createPayment",
                "security": [{"bearer": []}, {"queryKey": []}, {"session": []}, {"basic": []}],
                "parameters": [
                    {"name": "session", "in": "cookie", "schema": {"type": "string"}},
                    {"name": "theme", "in": "cookie", "schema": {"type": "string", "enum": ["light", "dark"]}},
                    {
                        "name": "X-Tenant-Key",
                        "in": "header",
                        "schema": {"type": "string", "pattern": "^tk-[0-9]{4}$", "example": "tk-0000"},
                    },
                    {"name": "code", "in": "query", "schema": {"type": "integer", "example": 7}},
                ],
                "requestBody": {
                    "content": {
                        "application/json": {
                            "schema": {
                                "type": "object",
                                "required": ["card", "amount"],
                                "properties": {
                                    "card": {
                                        "type": "object",
                                        "required": ["number"],
                                        "properties": {
                                            "number": {
                                                "type": "string",
                                                "pattern": "^[0-9]{16}$",
                                                "example": "4000000000000002",
                                            }
                                        },
                                    },
                                    "amount": {"type": "integer", "minimum": 1},
                                    "email": {"type": "string", "format": "email"},
                                    "ssn": {"type": "string", "pattern": "^[0-9]{3}-[0-9]{2}-[0-9]{4}$"},
                                    "note": {"type": "string"},
                                },
                            }
                        }
                    }
                },
                "responses": {
                    "201": {
                        "description": "Created",
                        "headers": {"Set-Cookie": {"schema": {"type": "string", "pattern": "^receipt="}}},
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["id"],
                                    "properties": {
                                        "id": {"type": "string"},
                                        "auth": {
                                            "type": "object",
                                            "required": ["accessToken", "tokenType"],
                                            "properties": {
                                                "accessToken": {"type": "string", "minLength": 8},
                                                "tokenType": {"type": "string", "enum": ["Bearer"]},
                                            },
                                        },
                                    },
                                }
                            }
                        },
                    }
                },
            }
        }
    },
}


def exchange(**overrides: Any) -> Dict[str, Any]:
    """The acceptance fixture: a bearer token, a session cookie, an API key in the query, a card."""
    raw: Dict[str, Any] = {
        "name": "Pay",
        "request": {
            "method": "POST",
            "url": f"https://api.example.com/payments?api_key={API_KEY}",
            "headers": [
                {"name": "Authorization", "value": f"Bearer {BEARER}"},
                {"name": "Cookie", "value": f"session={SESSION}; theme=dark"},
                {"name": "Content-Type", "value": "application/json"},
            ],
            "body": {"contentType": "application/json", "json": {"card": {"number": CARD}, "amount": 25}},
        },
        "response": {
            "status": 201,
            "headers": [
                {"name": "Set-Cookie", "value": "receipt=r-998877; Path=/; HttpOnly"},
                {"name": "Content-Type", "value": "application/json"},
            ],
            "body": {
                "contentType": "application/json",
                "json": {"id": "pay_1", "auth": {"accessToken": "opaque-1234567890", "tokenType": "Bearer"}},
            },
        },
    }
    raw.update(overrides)
    return normalize_exchange(raw)


def verdict(case: Dict[str, Any], spec: Dict[str, Any] = SPEC) -> str:
    """The stateless check's verdict for one exchange."""
    return check_exchanges(CheckSpec(ref="test", document=spec), [case])["exchanges"][0]["verdict"]


# ------------------------------------------------------------------------------------- acceptance


def test_the_acceptance_fixture_stores_none_of_its_secrets() -> None:
    result = redact_case_exchange(exchange(), document=SPEC)
    stored = json.dumps(result.exchange)
    for secret in (BEARER, SESSION, API_KEY, CARD, "opaque-1234567890", "r-998877"):
        assert secret not in stored


def test_the_redacted_case_passes_where_the_original_passed() -> None:
    original = exchange()
    assert verdict(original) == "passed"
    assert verdict(redact_case_exchange(original, document=SPEC).exchange) == "passed"


def test_the_redaction_list_names_every_replaced_location_in_order() -> None:
    result = redact_case_exchange(exchange(), document=SPEC)
    assert result.pointers == [
        "/request/url",
        "/request/headers/0/value",
        "/request/headers/1/value",
        "/request/body/json/card/number",
        "/response/headers/0/value",
        "/response/body/json/auth/accessToken",
        "/response/body/json/auth/tokenType",
    ]
    rules = {item.pointer: item.rule for item in result.redactions}
    assert rules["/request/url"] == "security-scheme"
    assert rules["/request/body/json/card/number"] == "pattern:creditCard"
    assert rules["/response/body/json/auth/accessToken"] == "credential-field"
    assert all(item.reason for item in result.redactions)


def test_the_redaction_list_is_kept_on_the_stored_case() -> None:
    case = prepare_case(exchange(), redact=build_redactor(document=SPEC))
    assert "/request/headers/0/value" in case.redactions
    assert case.snapshot()["redactions"] == list(case.redactions)
    assert BEARER not in json.dumps(case.exchange)
    assert verdict(case.as_exchange()) == "passed"


# ------------------------------------------------------------------------------------- placeholders


def test_credentials_become_typed_placeholders_that_keep_presence() -> None:
    stored = redact_case_exchange(exchange(), document=SPEC).exchange
    headers = stored["request"]["headers"]
    assert headers[0]["value"] == f"Bearer {TOKEN_PLACEHOLDER}"
    # Every cookie value goes; ``theme`` only accepts light / dark, so it takes the enum's first value.
    assert headers[1]["value"] == f"session={COOKIE_PLACEHOLDER}; theme=light"
    assert stored["request"]["url"] == f"https://api.example.com/payments?api_key={CREDENTIAL_PLACEHOLDER}"
    assert stored["response"]["headers"][0]["value"] == f"receipt={COOKIE_PLACEHOLDER}; Path=/; HttpOnly"


def test_an_undeclared_cookie_takes_the_placeholder() -> None:
    case = exchange()
    case["request"]["headers"][1]["value"] = "session=abc; tracking=xyz"
    stored = redact_case_exchange(case, document=SPEC).exchange
    assert stored["request"]["headers"][1]["value"] == "session=redacted; tracking=redacted"


def test_basic_authorization_keeps_a_well_formed_credential() -> None:
    case = exchange()
    case["request"]["headers"][0]["value"] = "Basic dXNlcjpodW50ZXIy"
    stored = redact_case_exchange(case, document=SPEC).exchange
    assert stored["request"]["headers"][0]["value"] == f"Basic {BASIC_PLACEHOLDER}"
    assert verdict(stored) == "passed"


def test_an_authorization_without_a_scheme_word_is_replaced_whole() -> None:
    case = exchange()
    case["request"]["headers"][0]["value"] = "rawtoken123"
    stored = redact_case_exchange(case, document=SPEC).exchange
    assert stored["request"]["headers"][0]["value"] == TOKEN_PLACEHOLDER


def test_a_security_scheme_header_takes_the_schema_example_when_the_placeholder_fails_it() -> None:
    case = exchange()
    case["request"]["headers"].append({"name": "X-Tenant-Key", "value": "tk-4821"})
    result = redact_case_exchange(case, document=SPEC)
    assert result.exchange["request"]["headers"][3]["value"] == "tk-0000"
    assert {item.pointer: item.rule for item in result.redactions}["/request/headers/3/value"] == "security-scheme"
    assert verdict(result.exchange) == "passed"


def test_a_credential_query_value_the_schema_types_takes_its_example() -> None:
    case = exchange()
    case["request"]["url"] = f"https://api.example.com/payments?api_key={API_KEY}&code=12"
    result = redact_case_exchange(case, document=SPEC)
    assert result.exchange["request"]["url"].endswith("&code=7")
    assert verdict(result.exchange) == "passed"


def test_listed_query_pairs_are_redacted_in_place() -> None:
    case = exchange()
    del case["request"]["url"]
    case["request"]["path"] = "/payments"
    case["request"]["query"] = [{"name": "api_key", "value": API_KEY}, {"name": "page", "value": "2"}]
    result = redact_case_exchange(case, document=SPEC)
    assert result.exchange["request"]["query"] == [
        {"name": "api_key", "value": CREDENTIAL_PLACEHOLDER},
        {"name": "page", "value": "2"},
    ]
    assert "/request/query/0/value" in result.pointers


def test_url_user_information_is_masked() -> None:
    case = exchange()
    case["request"]["url"] = "https://bob:hunter2@api.example.com/payments"
    result = redact_case_exchange(case, document=SPEC)
    assert "hunter2" not in result.exchange["request"]["url"]
    assert result.exchange["request"]["url"] == f"https://bob:{CREDENTIAL_PLACEHOLDER}@api.example.com/payments"


# ------------------------------------------------------------------------------------- mock rules


def test_the_versions_mock_redaction_rules_apply_and_fields_are_restored_from_the_schema() -> None:
    settings = {"proxyCapture": {"redaction": {"bodyFields": ["ssn"], "patterns": ["email"]}}}
    case = exchange()
    case["request"]["body"]["json"].update({"email": "jane@corp.example", "ssn": "123-45-6789"})
    result = redact_case_exchange(case, document=SPEC, mock_settings=settings)
    body = result.exchange["request"]["body"]["json"]
    assert body["email"] == "user@example.com"  # format: email
    assert body["ssn"] != "123-45-6789"
    rules = {item.pointer: item.rule for item in result.redactions}
    assert rules["/request/body/json/email"] == "pattern:email"
    assert rules["/request/body/json/ssn"] == "policy-field"
    assert verdict(result.exchange) == "passed"


def test_mock_settings_as_json_text_are_read() -> None:
    settings = json.dumps({"proxyCapture": {"redaction": {"bodyFields": ["/note"]}}})
    case = exchange()
    case["request"]["body"]["json"]["note"] = "call me"
    result = redact_case_exchange(case, document=SPEC, mock_settings=settings)
    assert result.exchange["request"]["body"]["json"]["note"] == "string"


def test_a_long_number_that_fails_the_luhn_check_is_not_a_card() -> None:
    case = exchange()
    case["request"]["body"]["json"]["note"] = "1234567890123456"
    result = redact_case_exchange(case, document=SPEC)
    assert result.exchange["request"]["body"]["json"]["note"] == "1234567890123456"


def test_a_version_that_chose_the_card_pattern_redacts_every_match() -> None:
    settings = {"proxyCapture": {"redaction": {"patterns": ["creditCard"]}}}
    case = exchange()
    case["request"]["body"]["json"]["note"] = "1234567890123456"
    result = redact_case_exchange(case, document=SPEC, mock_settings=settings)
    assert result.exchange["request"]["body"]["json"]["note"] == "string"


# ------------------------------------------------------------------------------------- secret scanner


def test_the_secret_scanner_catches_a_key_under_an_innocent_name() -> None:
    case = exchange()
    case["request"]["body"]["json"]["note"] = "AKIAQWERTYUIOPASDFGH"
    result = redact_case_exchange(case, document=SPEC)
    assert result.exchange["request"]["body"]["json"]["note"] == "string"
    assert {item.pointer: item.rule for item in result.redactions}[
        "/request/body/json/note"
    ] == "secret-scanner:aws-access-key-id"


def test_the_secret_scanner_reads_query_values() -> None:
    case = exchange()
    case["request"]["url"] = "https://api.example.com/payments?ref=AKIAQWERTYUIOPASDFGH"
    result = redact_case_exchange(case, document=SPEC)
    assert "AKIA" not in result.exchange["request"]["url"]
    assert result.exchange["request"]["url"].endswith(f"ref={TEXT_PLACEHOLDER}")


def test_a_text_body_is_scrubbed_in_place() -> None:
    case = exchange()
    case["request"]["body"] = {"contentType": "application/x-www-form-urlencoded", "text": "user=bob&password=hunter2"}
    result = redact_case_exchange(case, document=SPEC)
    assert result.exchange["request"]["body"]["text"] == "user=bob&password=«redacted»"
    assert "/request/body/text" in result.pointers


def test_entropy_detection_can_be_turned_off() -> None:
    case = exchange()
    case["request"]["body"]["json"]["note"] = "ghp_0123456789abcdefABCDEFghijklmnopqr"
    on = redact_case_exchange(case, document=SPEC)
    off = redact_case_exchange(case, document=SPEC, entropy_detection=False)
    assert on.exchange["request"]["body"]["json"]["note"] == "string"
    assert off.exchange["request"]["body"]["json"]["note"] == "ghp_0123456789abcdefABCDEFghijklmnopqr"


# ------------------------------------------------------------------------------------- edges


def test_without_a_spec_values_are_restored_by_type() -> None:
    case = exchange()
    case["response"]["body"]["json"]["password"] = {"hash": "x"}
    case["response"]["body"]["json"]["count"] = 3
    result = redact_case_exchange(case)
    body = result.exchange["response"]["body"]["json"]
    assert body["auth"] == {"accessToken": TEXT_PLACEHOLDER, "tokenType": TEXT_PLACEHOLDER}
    assert body["password"] == {}
    assert body["count"] == 3
    assert result.exchange["request"]["body"]["json"]["card"]["number"] == TEXT_PLACEHOLDER


def test_a_swagger_2_document_is_read() -> None:
    swagger = {
        "swagger": "2.0",
        "info": {"title": "t", "version": "1"},
        "securityDefinitions": {"key": {"type": "apiKey", "in": "header", "name": "X-Tenant-Key"}},
        "paths": {"/payments": {"post": {"responses": {"201": {"description": "ok"}}}}},
    }
    case = exchange()
    case["request"]["headers"].append({"name": "X-Tenant-Key", "value": "tk-4821"})
    result = redact_case_exchange(case, document=swagger)
    assert result.exchange["request"]["headers"][3]["value"] == CREDENTIAL_PLACEHOLDER


def test_a_clean_exchange_is_stored_as_sent() -> None:
    case = normalize_exchange(
        {
            "request": {
                "method": "GET",
                "path": "/payments",
                "headers": [{"name": "Accept", "value": "application/json"}],
            }
        }
    )
    result = redact_case_exchange(case, document=SPEC)
    assert result.exchange == case
    assert result.pointers == []


def test_the_input_is_never_changed_and_redaction_is_idempotent() -> None:
    case = exchange()
    before = copy.deepcopy(case)
    first = redact_case_exchange(case, document=SPEC)
    assert case == before
    second = redact_case_exchange(first.exchange, document=SPEC)
    assert second.exchange == first.exchange


def test_a_value_left_behind_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(contract_redaction._ContractRedactor, "apply", lambda self, exchange, hits, **_: [])
    with pytest.raises(ContractRedactionError) as caught:
        redact_case_exchange(exchange(), document=SPEC)
    assert caught.value.code == "contracts-redaction-incomplete"
    assert BEARER not in str(caught.value)


# ------------------------------------------------------------------------------------- stateless checks


def test_credential_names_come_from_the_mock_lists() -> None:
    assert is_credential_header("X-API-Key") and is_credential_header("set-cookie")
    assert not is_credential_header("Accept")
    assert is_credential_query("access_token") and is_credential_query("API-KEY")
    assert not is_credential_query("page")


def test_mask_target_hides_credential_query_values_and_url_passwords() -> None:
    assert mask_target("/pets?token=abc&page=2") == f"/pets?token={CREDENTIAL_PLACEHOLDER}&page=2"
    assert mask_target("https://u:p@h.example/x") == f"https://u:{CREDENTIAL_PLACEHOLDER}@h.example/x"
    assert mask_target("/pets") == "/pets"
    assert mask_target(None) is None


def test_the_stateless_check_never_echoes_a_credential() -> None:
    case = exchange()
    case["request"]["url"] = f"https://api.example.com/payments?api_key={API_KEY}&code=oops"
    case["request"]["headers"][1]["value"] = "session=abc; theme=sepia-secret"
    case["request"]["headers"].append({"name": "X-Tenant-Key", "value": "leaked-tenant-key"})
    case["response"]["headers"][0]["value"] = "sid=leaked-session-cookie; Path=/"
    report = check_exchanges(CheckSpec(ref="test", document=SPEC), [case])
    text = json.dumps(report)
    entry = report["exchanges"][0]
    assert entry["verdict"] == "failed"
    codes = {finding["code"] for finding in entry["findings"]}
    assert {"request.cookie.schema", "request.header.schema", "response.header.schema"} <= codes
    for secret in (API_KEY, "oops", "sepia-secret", "leaked-tenant-key", "leaked-session-cookie"):
        assert secret not in text
