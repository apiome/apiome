"""Search engines are kept out of the REST API (#8244): ``/robots.txt`` and ``X-Robots-Tag``."""

from __future__ import annotations

from urllib.robotparser import RobotFileParser

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.crawler_policy import RobotsTagMiddleware, robots_txt
from app.main import app, unhandled_exception_handler

_TAG = "noindex, nofollow"


@pytest.fixture()
def client() -> TestClient:
    """An anonymous client of the real application."""
    return TestClient(app)


def test_robots_txt_is_served_without_a_key(client: TestClient) -> None:
    response = client.get("/robots.txt")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.text == (
        "User-agent: *\nAllow: /v1/schema/\nAllow: /v1/arazzo/\nAllow: /v1/json/\nDisallow: /\n"
    )


@pytest.mark.parametrize(
    ("path", "allowed"),
    [
        ("/", False),
        ("/docs", False),
        ("/openapi.json", False),
        ("/v1/swagger/acme/pets/1.0.0", False),
        ("/v1/browse/tenants", False),
        ("/v1/schema/acme/pets/1.0.0", True),
        ("/v1/arazzo/acme/pets/1.0.0", True),
        ("/v1/json/acme/pets/1.0.0", True),
    ],
)
def test_only_what_browse_loads_may_be_fetched(path: str, allowed: bool) -> None:
    parser = RobotFileParser()
    parser.parse(robots_txt().splitlines())
    assert parser.can_fetch("Googlebot", path) is allowed


def test_robots_txt_is_not_in_the_openapi_document() -> None:
    assert "/robots.txt" not in app.openapi()["paths"]


@pytest.mark.parametrize(
    ("path", "status"),
    [("/", 200), ("/robots.txt", 200), ("/no-such-path", 404), ("/v1/projects/acme-corp", 401)],
)
def test_every_response_says_noindex(client: TestClient, path: str, status: int) -> None:
    response = client.get(path)
    assert response.status_code == status
    assert response.headers.get_list("x-robots-tag") == [_TAG]


def test_an_unhandled_error_says_noindex() -> None:
    failing = FastAPI()
    failing.add_middleware(RobotsTagMiddleware)
    failing.add_exception_handler(Exception, unhandled_exception_handler)

    @failing.get("/boom")
    def boom() -> None:
        raise RuntimeError("boom")

    response = TestClient(failing, raise_server_exceptions=False).get("/boom")
    assert response.status_code == 500
    assert response.headers.get_list("x-robots-tag") == [_TAG]
