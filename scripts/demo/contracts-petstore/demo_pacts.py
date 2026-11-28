"""The Pet Store demo's cast and its hand-written consumer pacts (pure: no I/O).

Every pact is an ordinary Pact v4 document a consumer's Pact tests could have written. Each
consumer version gets a fixed document, so re-running the seed republishes identical content (a
no-op on the broker, which refuses *different* content for an existing version).

The cast — chosen so every Contracts screen has something to show:

* **Pet Store API** — the provider. Its OpenAPI is the UI's Pet Store example; its hosted mock is
  where consumers record pacts.
* **Pet Store Web** — a well-behaved consumer: verified on main, a feature branch whose new
  expectation comes back *pending*.
* **Pet Store Mobile** — 5.2.0 is verified and released; 5.3.0 expects a ``microchipId`` field the
  provider does not return, so verification fails and can-i-deploy says **no**.
* **Adoption Service** — creates pets (a ``POST``) and listens to Pet Store Events.
* **Vet Portal** — no Pact verification on the provider side: it is judged **bi-directionally**
  against the provider contract (the OpenAPI document with self-verification evidence).
* **Pet Store Events** — a message provider (AsyncAPI); **Notification Service** consumes it.
* **Inventory Service** — consumed *by* Pet Store API, so the network has depth; never verified.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

PROVIDER = "Pet Store API"
EVENTS_PROVIDER = "Pet Store Events"
INVENTORY = "Inventory Service"

WEB = "Pet Store Web"
MOBILE = "Pet Store Mobile"
ADOPTION = "Adoption Service"
VET = "Vet Portal"
NOTIFY = "Notification Service"

#: Pacticipant settings: name → (display name, repository, main branch, labels).
PACTICIPANTS: Dict[str, Dict[str, Any]] = {
    PROVIDER: {
        "display_name": "Pet Store",
        "repository_url": "https://github.com/acme-pets/pet-store-api",
        "labels": ["pets", "backend"],
        "team": "pets-platform",
    },
    EVENTS_PROVIDER: {
        "display_name": "Pet Store events",
        "repository_url": "https://github.com/acme-pets/pet-store-api",
        "labels": ["pets", "events"],
        "team": "pets-platform",
    },
    INVENTORY: {
        "display_name": "Inventory",
        "repository_url": "https://github.com/acme-pets/inventory",
        "labels": ["backend"],
        "team": "pets-platform",
    },
    WEB: {
        "display_name": "Pet Store web app",
        "repository_url": "https://github.com/acme-pets/pet-store-web",
        "labels": ["pets", "frontend"],
        "team": "storefront",
    },
    MOBILE: {
        "display_name": "Pet Store mobile app",
        "repository_url": "https://github.com/acme-pets/pet-store-mobile",
        "labels": ["pets", "mobile"],
        "team": "storefront",
    },
    ADOPTION: {
        "display_name": "Adoptions",
        "repository_url": "https://github.com/acme-pets/adoption-service",
        "labels": ["backend"],
        "team": "pets-platform",
    },
    VET: {
        "display_name": "Vet portal",
        "repository_url": "https://github.com/acme-pets/vet-portal",
        "labels": ["partners"],
        "team": "storefront",
    },
    NOTIFY: {
        "display_name": "Notifications",
        "repository_url": "https://github.com/acme-pets/notifications",
        "labels": ["events"],
        "team": "pets-platform",
    },
}

#: Teams that own the pacticipants: slug → (name, description).
TEAMS: Dict[str, Dict[str, str]] = {
    "pets-platform": {
        "name": "Pets Platform",
        "description": "Owns the Pet Store API, its events and the services behind them.",
        "contact_email": "pets-platform@acme.test",
    },
    "storefront": {
        "name": "Storefront",
        "description": "Owns the web and mobile apps and the vet partner portal.",
        "contact_email": "storefront@acme.test",
    },
}

_PET = {"id": 1, "name": "Rex", "tag": "dog", "age": 3, "category": {"id": 1, "name": "Dogs"}}
_TYPE = {"match": "type"}


def _rules(*paths: str) -> Dict[str, Any]:
    """Type matchers on ``$`` and the given body paths (Pact v4 ``matchingRules.body``)."""
    rules = {"$": {"combine": "AND", "matchers": [dict(_TYPE)]}}
    for path in paths:
        rules[path] = {"combine": "AND", "matchers": [dict(_TYPE)]}
    return {"body": rules}


def _json(content: Any) -> Dict[str, Any]:
    return {"content": content, "contentType": "application/json", "encoded": False}


def http(
    description: str,
    method: str,
    path: str,
    status: int,
    body: Any = None,
    *,
    request_body: Any = None,
    state: Optional[str] = None,
    query: Optional[Dict[str, List[str]]] = None,
) -> Dict[str, Any]:
    """One ``Synchronous/HTTP`` interaction with type matching on the response body."""
    request: Dict[str, Any] = {"method": method, "path": path}
    if query:
        request["query"] = query
    if request_body is not None:
        request["headers"] = {"Content-Type": ["application/json"]}
        request["body"] = _json(request_body)
    response: Dict[str, Any] = {"status": status}
    if body is not None:
        response["headers"] = {"Content-Type": ["application/json"]}
        response["body"] = _json(body)
        response["matchingRules"] = _rules()
    interaction: Dict[str, Any] = {
        "type": "Synchronous/HTTP",
        "description": description,
        "request": request,
        "response": response,
    }
    if state:
        interaction["providerStates"] = [{"name": state}]
    return interaction


def message(description: str, channel: str, content: Dict[str, Any], *, state: Optional[str] = None) -> Dict[str, Any]:
    """One ``Asynchronous/Messages`` interaction (a message the provider sends on ``channel``)."""
    interaction: Dict[str, Any] = {
        "type": "Asynchronous/Messages",
        "description": description,
        "contents": _json(content),
        "metadata": {"contentType": "application/json", "channel": channel},
        "matchingRules": {"content": _rules()["body"]},
    }
    if state:
        interaction["providerStates"] = [{"name": state}]
    return interaction


def pact(consumer: str, provider: str, interactions: List[Dict[str, Any]]) -> Dict[str, Any]:
    """A Pact v4 document."""
    return {
        "consumer": {"name": consumer},
        "provider": {"name": provider},
        "interactions": interactions,
        "metadata": {"pactSpecification": {"version": "4.0"}, "apiome": {"demo": "contracts-petstore"}},
    }


# -------------------------------------------------------------------------------------------------
# The interactions
# -------------------------------------------------------------------------------------------------

LIST_PETS = http("a request for the pets in the store", "GET", "/pets", 200, [_PET], state="pets exist")
GET_PET = http("a request for pet 1", "GET", "/pets/1", 200, _PET, state="pet 1 exists")
PET_MISSING = http(
    "a request for a pet that does not exist",
    "GET",
    "/pets/999",
    404,
    {"code": "not_found", "message": "No pet 999"},
    state="pet 999 does not exist",
)
CREATE_PET = http(
    "a request to add a pet",
    "POST",
    "/pets",
    201,
    _PET,
    request_body={"id": 1, "name": "Rex", "tag": "dog"},
)
SEARCH_BY_TAG = http(
    "a search for dogs",
    "GET",
    "/pets",
    200,
    [_PET],
    state="pets exist",
    query={"tags": ["dog"], "limit": ["10"]},
)
#: The Mobile 5.3.0 expectation the provider does not meet: a ``microchipId`` on every pet.
GET_PET_WITH_CHIP = http(
    "a request for pet 1 with its microchip",
    "GET",
    "/pets/1",
    200,
    {**_PET, "microchipId": "985112003456789"},
    state="pet 1 exists",
)


def consumer_pacts() -> List[Dict[str, Any]]:
    """Every consumer version the seed publishes, oldest first.

    Returns:
        ``{"consumer", "version", "branch", "tags", "build", "pacts"}`` rows; ``pacts`` holds the
        documents that version publishes (one per provider).
    """
    rows: List[Dict[str, Any]] = [
        {
            "consumer": WEB,
            "version": "2.3.0+8c1d2e4",
            "branch": "main",
            "tags": ["main"],
            "build": "https://ci.acme.test/pet-store-web/412",
            "pacts": [pact(WEB, PROVIDER, [LIST_PETS, GET_PET])],
        },
        {
            "consumer": WEB,
            "version": "2.4.0+b7f0a11",
            "branch": "main",
            "tags": ["main"],
            "build": "https://ci.acme.test/pet-store-web/430",
            "pacts": [pact(WEB, PROVIDER, [LIST_PETS, GET_PET, PET_MISSING])],
        },
        {
            # A new expectation on a feature branch: verified as *pending*, so it cannot fail the
            # provider's build, and listed as work in progress.
            "consumer": WEB,
            "version": "2.5.0-wishlist+44ad9e0",
            "branch": "feature/wishlist",
            "tags": ["feature"],
            "build": "https://ci.acme.test/pet-store-web/433",
            "pacts": [pact(WEB, PROVIDER, [LIST_PETS, GET_PET, PET_MISSING, SEARCH_BY_TAG])],
        },
        {
            "consumer": MOBILE,
            "version": "5.2.0",
            "branch": "main",
            "tags": ["main", "app-store"],
            "build": "https://ci.acme.test/pet-store-mobile/88",
            "pacts": [pact(MOBILE, PROVIDER, [LIST_PETS, GET_PET])],
        },
        {
            "consumer": MOBILE,
            "version": "5.3.0",
            "branch": "main",
            "tags": ["main"],
            "build": "https://ci.acme.test/pet-store-mobile/97",
            "pacts": [pact(MOBILE, PROVIDER, [LIST_PETS, GET_PET_WITH_CHIP])],
        },
        {
            "consumer": ADOPTION,
            "version": "1.0.0+3e5b9c2",
            "branch": "main",
            "tags": ["main"],
            "build": "https://ci.acme.test/adoption-service/57",
            "pacts": [
                pact(ADOPTION, PROVIDER, [GET_PET, CREATE_PET]),
                pact(
                    ADOPTION,
                    EVENTS_PROVIDER,
                    [message("PetAdded", "pet/added", {"petId": 1, "name": "Rex", "category": "Dogs"})],
                ),
            ],
        },
        {
            "consumer": VET,
            "version": "0.9.0",
            "branch": "main",
            "tags": ["main"],
            "build": "https://ci.acme.test/vet-portal/12",
            "pacts": [pact(VET, PROVIDER, [GET_PET, PET_MISSING])],
        },
        {
            "consumer": NOTIFY,
            "version": "3.1.0",
            "branch": "main",
            "tags": ["main"],
            "build": "https://ci.acme.test/notifications/204",
            "pacts": [
                pact(
                    NOTIFY,
                    EVENTS_PROVIDER,
                    [
                        message(
                            "PetAdopted",
                            "pet/adopted",
                            {"petId": 1, "adopterEmail": "ada@example.com", "adoptedAt": "2026-11-20T10:00:00Z"},
                        )
                    ],
                )
            ],
        },
        {
            # Pet Store API as a consumer: gives the network a second hop. Never verified.
            "consumer": PROVIDER,
            "version": "1.1.0+5d2c7aa",
            "branch": "main",
            "tags": ["main"],
            "build": "https://ci.acme.test/pet-store-api/310",
            "pacts": [
                pact(
                    PROVIDER,
                    INVENTORY,
                    [http("a stock check for pet 1", "GET", "/stock/1", 200, {"petId": 1, "inStock": True})],
                )
            ],
        },
    ]
    return rows


#: Provider versions of Pet Store API, oldest first: (version, branch, build).
PROVIDER_VERSIONS = [
    ("1.0.0+1a2b3c4", "main", "https://ci.acme.test/pet-store-api/290"),
    ("1.1.0+5d2c7aa", "main", "https://ci.acme.test/pet-store-api/310"),
]

#: Hand-reported verification results: (consumer, consumer version, provider version, success,
#: failing interaction description or None). The hosted verification adds real ones on top.
VERIFICATIONS = [
    (WEB, "2.3.0+8c1d2e4", "1.0.0+1a2b3c4", True, None),
    (WEB, "2.3.0+8c1d2e4", "1.1.0+5d2c7aa", True, None),
    (WEB, "2.4.0+b7f0a11", "1.0.0+1a2b3c4", True, None),
    (WEB, "2.4.0+b7f0a11", "1.1.0+5d2c7aa", True, None),
    (MOBILE, "5.2.0", "1.0.0+1a2b3c4", True, None),
    (MOBILE, "5.2.0", "1.1.0+5d2c7aa", True, None),
    (MOBILE, "5.3.0", "1.0.0+1a2b3c4", False, "a request for pet 1 with its microchip"),
    (ADOPTION, "1.0.0+3e5b9c2", "1.0.0+1a2b3c4", True, None),
    (ADOPTION, "1.0.0+3e5b9c2", "1.1.0+5d2c7aa", True, None),
]

#: Environments: name → (display name, production, contract required).
ENVIRONMENTS = {
    "test": ("Test", False, False),
    "staging": ("Staging", False, True),
    "production": ("Production", True, True),
}

#: Deployments: (pacticipant, version, environment, application instance or None).
DEPLOYMENTS = [
    (PROVIDER, "1.0.0+1a2b3c4", "production", "eu-west"),
    (PROVIDER, "1.0.0+1a2b3c4", "production", "us-east"),
    (PROVIDER, "1.1.0+5d2c7aa", "staging", None),
    (PROVIDER, "1.1.0+5d2c7aa", "test", None),
    (WEB, "2.3.0+8c1d2e4", "production", None),
    (WEB, "2.4.0+b7f0a11", "staging", None),
    (ADOPTION, "1.0.0+3e5b9c2", "production", None),
    (ADOPTION, "1.0.0+3e5b9c2", "staging", None),
    (NOTIFY, "3.1.0", "staging", None),
]

#: Releases (an app store build stays supported until its support is ended).
RELEASES = [(MOBILE, "5.2.0", "production")]

#: JUnit evidence for the provider contract: the provider's own tests against its OpenAPI document.
SELF_VERIFICATION_JUNIT = """<?xml version="1.0" encoding="UTF-8"?>
<testsuite name="schemathesis pet-store-api" tests="5" failures="0" errors="0" time="4.2">
  <testcase classname="GET /pets" name="conforms to schema" time="0.8"/>
  <testcase classname="POST /pets" name="conforms to schema" time="0.9"/>
  <testcase classname="GET /pets/{petId}" name="conforms to schema" time="0.7"/>
  <testcase classname="PUT /pets/{petId}" name="conforms to schema" time="0.9"/>
  <testcase classname="DELETE /pets/{petId}" name="conforms to schema" time="0.9"/>
</testsuite>
"""
