### Contract tests: failed

2 contracts · 4 cases: 3 passed · 1 failed · 0 unchecked

| Contract | Version | Verdict | Passed | Failed | Unchecked | Disabled |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| `contracts/checkout.contract.yaml` Checkout | 1.0.0 | **passed** | 2 | 0 | 0 | 0 |
| `contracts/pets.contract.yaml` Pets | 1.0.0 | **failed** | 1 | 1 | 0 | 0 |

**Failures**

- `contracts/pets.contract.yaml` › #2 get one pet › response.body.schema: expected integer but got "two" at /response/body/json/id
