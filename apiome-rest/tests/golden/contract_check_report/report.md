## Contract check: failed

**Spec:** `project/petstore/1.0.0` (version 1.0.0) · **Profile:** balanced · **Reading:** provider

| Verdict | Exchanges |
| --- | --- |
| passed | 3 |
| failed | 2 |
| unchecked | 1 |

**Coverage:** 2 of 3 operations (67%).

**Expired ignore rules** (no longer ignoring):
- rule 1, expired 2020-01-01: Ids become strings in v2.

### Failed

#### #2 Get a pet with a string id → GET /pets/{petId}

| Severity | Code | Where | Message |
| --- | --- | --- | --- |
| error | `response.body.schema` | `/response/body/json/id` | the response body at /id does not satisfy its schema (type): 'two' is not of type 'integer' |

#### #5 A good pet is refused → POST /pets

This negative case expects the spec to reject the exchange, but no error was found.

### Unchecked

#### #3 GET https://api.example.com/v1/owners/1 → unresolved

no path template fits /v1/owners/1 (tried /owners/1, /v1/owners/1)
