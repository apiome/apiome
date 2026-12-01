---
title: "Contracts"
description: "REST endpoints tagged contracts: 1 operation."
sidebar_position: 31
tags: [rest, reference]
generated: apiome-rest/scripts/generate_rest_reference_docs.py
---

<!-- GENERATED FILE — do not edit by hand.
     Regenerate with: cd apiome-rest && uv run python scripts/generate_rest_reference_docs.py -->

Generated from `apiome-rest/openapi.yaml` (API version **1.723.0**) — do not edit by hand. How to authenticate is on the [REST API reference](./index.mdx#authentication).

Tag: `contracts` · 1 operation

## `GET /v1/contracts/exchange-schema` {#get-exchange-schema-v1-contracts-exchange-schema-get}

**Get the exchange document JSON Schema**

The JSON Schema (2020-12) of `apiome.contract.exchange/v1`: a document of HTTP exchanges — a request, a response or both, with ordered headers and a decoded `json`, `text` or `base64` body — that a contract check reads. No credential is needed. The CLI embeds the same schema.

Operation id: `get_exchange_schema_v1_contracts_exchange_schema_get`

**Responses**

| Status | Description | Body |
| --- | --- | --- |
| 200 | The schema document. | `application/schema+json` any |
