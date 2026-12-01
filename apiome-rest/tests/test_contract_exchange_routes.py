"""``GET /v1/contracts/exchange-schema`` — SCT-1.3 (#7376)."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from app.contract_exchange import FORMAT
from app.contract_exchange_routes import router
from app.contract_exchange_schema import exchange_schema


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_the_schema_is_served_without_a_credential() -> None:
    response = _client().get("/v1/contracts/exchange-schema")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/schema+json")
    assert response.headers["cache-control"] == "public, max-age=3600"
    assert response.json() == exchange_schema()


def test_the_schema_is_a_valid_2020_12_schema_for_the_format() -> None:
    schema = exchange_schema()
    Draft202012Validator.check_schema(schema)
    assert schema["properties"]["format"]["const"] == FORMAT
    assert schema["$id"].endswith("/v1/contracts/exchange-schema")


def test_the_route_is_mounted_on_the_app() -> None:
    from app.main import app

    assert "/v1/contracts/exchange-schema" in {getattr(route, "path", "") for route in app.routes}
