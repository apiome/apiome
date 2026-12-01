"""``GET /v1/contracts/exchange-schema`` — SCT-1.3 (#7376).

Publishes the JSON Schema of the ``apiome.contract.exchange/v1`` document (the shape every
Contracts check reads; see :mod:`app.contract_exchange`), so editors and other tools can validate
an exchange file before sending it. The schema is the same for everyone and holds no tenant data,
so the route needs no credential, like ``/types/*``; its ``$id`` is this route's URL.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Response

from .contract_exchange_schema import exchange_schema

router = APIRouter(prefix="/v1/contracts", tags=["contracts"])

#: JSON Schema's own media type; generic JSON clients still parse it.
SCHEMA_MEDIA_TYPE = "application/schema+json"

#: The schema changes only with a release, so clients and proxies may cache it for an hour.
CACHE_CONTROL = "public, max-age=3600"


@router.get(
    "/exchange-schema",
    summary="Get the exchange document JSON Schema",
    description=(
        "The JSON Schema (2020-12) of `apiome.contract.exchange/v1`: a document of HTTP exchanges — "
        "a request, a response or both, with ordered headers and a decoded `json`, `text` or `base64` "
        "body — that a contract check reads. No credential is needed. The CLI embeds the same schema."
    ),
    response_class=Response,
    responses={
        200: {
            "content": {SCHEMA_MEDIA_TYPE: {}},
            "description": "The schema document.",
        }
    },
)
def get_exchange_schema() -> Response:
    """Serve the exchange document schema.

    Returns:
        The schema as ``application/schema+json``, cacheable for an hour.
    """
    return Response(
        content=json.dumps(exchange_schema(), indent=2),
        media_type=SCHEMA_MEDIA_TYPE,
        headers={"Cache-Control": CACHE_CONTROL},
    )
