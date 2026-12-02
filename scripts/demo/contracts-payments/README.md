# Payments contracts demo data

Sample data for **Contracts**, so every Contracts screen has content. `seed.py` drives the real REST
API, so every verdict, finding, revision and run on screen was computed by the product.

## Run it

You need a stack with the dev seed (tenant `acme-corp`, user `ada@example.com` / `apiome-dev`, the
dev API key) and REST running. With `docker compose up`, from the repository root:

```bash
uv run --project apiome-cli python scripts/demo/contracts-payments/seed.py --rest http://localhost:8000
```

- `--api-key` / `--tenant` target another workspace (the key must be a workspace admin's).
- It is safe to run again: projects, versions, the workflow and teams are found before they are made,
  an unchanged contract file adds no revision, and a contract is run against a version only when its
  latest revision has no run there yet.
- It exits non-zero when a step fails, or when a verdict is not the one the table below says.
- The docs screenshot run does this for you: `yarn docs:screenshots -- --boot`.

## The cast

| What | Detail |
| --- | --- |
| **Payments API** (`payments-api`) | `1.0.0` published (public); `2.0.0` a draft that requires `merchantId` on a new payment and renames the status `captured` to `settled` |
| **Payment Flows** (`payment-flows`) | A project whose `1.0.0` stores the Arazzo workflow `refund-a-payment` |
| Teams | **Payments**, **Mobile** |
| Workspace settings | One ignore rule: `request.header.undeclared` on `GET /payments` |

| Contract | Owner | Cases | `1.0.0` | `2.0.0` |
| --- | --- | --- | --- | --- |
| **Mobile checkout** (`mobile-checkout`) | Mobile | 3 (one expected to be refused), 2 revisions | passed | **failed** |
| **Merchant reporting** (`merchant-reporting`) | Payments | 2, consumer reading | passed | passed |
| **Refund flow** (`refund-flow`) | Payments | 1 workflow trace | passed | passed |

All three follow the latest published version. The runs against `2.0.0` name the draft, so the
**Overview** shows Mobile checkout failing and publishing `2.0.0` shows the **Contracts** card.

## Files to use on screen

| File | Where |
| --- | --- |
| `samples/take-a-payment.json` | **Contracts → Check**, **Paste** tab: passes on `1.0.0`, fails on `2.0.0` |
| `samples/refund.trace.json` | **Contracts → Workflows**: project **Payment Flows** `1.0.0`, workflow `refund-a-payment`; when asked, **API project** Payments API and **API version** `1.0.0` |
| `contracts/` | `apiome contract test scripts/demo/contracts-payments/contracts` |

## Tests

```bash
uv run --project apiome-cli python -m unittest scripts/tests/test_contracts_payments_seed.py
```
