## Contract check: failed

**Spec:** `project/petstore/latest-published` (version 1.0.0) · **Profile:** balanced · **Reading:** provider

| Verdict | Exchanges |
| --- | --- |
| passed | 1 |
| failed | 1 |
| unchecked | 1 |

**Coverage:** 1 of 1 operations (100%).

### Failed

#### #2 Wrong id → GET /pets/{id}

| Severity | Code | Where | Message |
| --- | --- | --- | --- |
| error | `response.body.schema` | `/response/body/json/id` | the response body at /id does not satisfy its schema (type): 'two' is not of type 'integer' |

### Unchecked

#### #3 Owners → unresolved

no path template fits /owners/1
