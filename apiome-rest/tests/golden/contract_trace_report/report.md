## Trace check: failed

**Workflow:** `checkout-flow` (`project/checkout-flows/1.0.0`) · **Spec:** `project/shop/1.0.0` (version 1.0.0) · **Profile:** balanced · **Reading:** provider

5 calls, 3 checked steps: 1 passed, 2 failed, 0 unchecked, 1 superseded by a retry.

| Call | Step | Operation | Verdict | Operation check | Criteria | Data flow | Outputs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | `createCart` | POST /carts | superseded | passed | failed | — | failed |
| 2 | `createCart` (attempt 2) | POST /carts | passed | passed | passed | — | passed |
| 3 | `addItem` | POST /carts/{id}/items | failed | passed | passed | failed | — |
| 4 | `checkout` | POST /checkout | failed | passed | failed | passed | failed |

### Order and completeness: passed

| Severity | Code | Where | Message |
| --- | --- | --- | --- |
| warning | `workflow.order.extra-call` | `/steps/4` | POST /checkout came after the workflow ended |

### Failed steps

#### #3 addItem → POST /carts/{id}/items

| Severity | Code | Where | Message |
| --- | --- | --- | --- |
| error | `workflow.dataflow.mismatch` | `/request/path` | Step `addItem`: path parameter `id` was sent as `8`, but the workflow passes `7` |

#### #4 checkout → POST /checkout

| Severity | Code | Where | Message |
| --- | --- | --- | --- |
| error | `workflow.criteria.failed` | `/response` | Step `checkout`: `$.order` does not hold: $response.body does not match jsonpath '$.order' |
| error | `workflow.outputs.unresolved` | `/response` | Step `checkout`: output `order` cannot be read from the recorded exchange: $response.body#/order: JSON Pointer '/order': no member 'order' |
