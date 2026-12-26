# Pet Store Pacts demo data

Sample data for demonstrating **Pacts** (the Pact Broker, bi-directional contracts and pacts
from mocks) around the Pet Store example. `seed.py` drives the real REST API and hosted mock, so
every verdict, comparison, generated pact and held pact on screen was computed by the product.
`VIDEO_SCRIPTS.md` is the shot-by-shot demo that uses it.

## Run it

You need a stack with the dev seed (tenant `acme-corp`, user `ada@example.com` / `apiome-dev`, the
dev API key), REST and the hosted mock running. With `docker compose up`:

```bash
python3 -m pip install httpx   # or use apiome-rest/.venv/bin/python
python3 scripts/demo/pacts-petstore/seed.py --rest http://localhost:8000 --mock http://localhost:8775
```

- It takes about a minute. Each step prints what it did; it exits non-zero on a hard failure and
  lists any warnings at the end.
- `--only captures,recording` runs some steps; `--fresh-captures` starts the recorded sessions
  again; `--api-key` / `--tenant` target another workspace (the key must be a workspace admin's).
- Run it **once before recording**. It is safe to run again: what exists is left alone. Verification
  results are added again on each run (the health trends read that history).
- **Secrets** need `APIOME_MCP_CREDENTIAL_ENCRYPTION_KEYS` on REST. Without it the secret step is
  skipped with a warning and the CI webhook is saved without an `Authorization` header.
- `--skip-events-import` skips importing the Pet Store Events AsyncAPI project. Use it if that import
  hangs: on macOS outside Docker, REST can deadlock forking the bundled `asyncapi-parser`. The
  message pacts and the AsyncAPI provider contract are still published; only the events mock (WS/SSE
  recording) is missing.

## The cast

| Pacticipant | Role | Owner | Story |
| --- | --- | --- | --- |
| **Pet Store API** | Provider (OpenAPI: `apiome-ui/examples/openapi/30-openapi-3.0-petstore.yaml`, project `petstore-api` 1.0.0, mock on) | Pets Platform | Versions `1.0.0+1a2b3c4` (production, two instances) and `1.1.0+5d2c7aa` (staging, test); provider contract with self-verification evidence; a hosted verification as `1.2.0-rc.1+e6f7a8b` on `release/1.2` |
| **Pet Store Web** | Consumer | Storefront | `2.3.0` (production), `2.4.0` (staging, verified, **can deploy**), `2.5.0-wishlist` on `feature/wishlist` (**pending**), `2.6.0` recorded from the mock in CI, `2.7.0` **held for review** |
| **Pet Store Mobile** | Consumer | Storefront | `5.2.0` released to production (app store); `5.3.0` expects `microchipId` → **verification fails**, **can-i-deploy: no**; `5.4.0` past traffic on the mock |
| **Adoption Service** | Consumer of the API and of the events | Pets Platform | `1.0.0` creates pets (a `POST`), in production |
| **Vet Portal** | Consumer | Storefront | `0.9.0`, judged **bi-directionally** against the provider contract |
| **Pet Store Events** | Message provider (AsyncAPI: `pet-events.asyncapi.yaml`) | Pets Platform | AsyncAPI provider contract `1.0.0` |
| **Notification Service** | Message consumer | Pets Platform | `3.1.0` message pact (`PetAdopted`) in staging |
| **Inventory Service** | Provider consumed **by** Pet Store API | Pets Platform | Never verified (a second hop in the network) |

Labels: `pets`, `backend`, `frontend`, `mobile`, `events`, `partners`. Environments: **Test**,
**Staging** (pacts required), **Production** (production, pacts required).

## What each step creates

| Step | Creates |
| --- | --- |
| `provider` | Imports and publishes the Pet Store OpenAPI as **Pet Store API** (`petstore-api` 1.0.0, public); imports **Pet Store Events** (AsyncAPI, stays a draft: non-OpenAPI imports are catalog items) |
| `mock` | Hosted mock on; scenarios `not-found`, `empty-store`, `store-data` (the last only while Apiome verifies) |
| `people` | Teams **Pets Platform** and **Storefront**; eight pacticipants with display names, repositories, `main`, labels and owners; the two providers bound to their projects |
| `environments` | `test`, `staging`, `production` |
| `contracts` | OpenAPI provider contract for Pet Store API `1.1.0` with a passing Schemathesis JUnit report (self-verification **verified**); AsyncAPI provider contract for Pet Store Events `1.0.0` |
| `pacts` | Nine consumer versions' pacts, with branches, tags and build URLs |
| `verify` | Provider branches; nine hand-reported results (one failure); the provider states `pets exist`, `pet 1 exists`, `pet 999 does not exist`; target **pet-store-staging** (the mock); a **hosted verification** that publishes real results (6 pass, Mobile 5.3.0 fails) |
| `deploy` | Nine deployments and one release; can-i-deploy for Mobile 5.3.0 (**no**) and Web 2.4.0 (**yes**) |
| `webhooks` | Secret `PET_CI_TOKEN`; webhooks *Verify Pet Store API when a pact needs it* and *Tell Storefront when a mobile verification fails* (their demo URLs do not answer, so deliveries show **Retrying** / failed), and *Start the provider build on GitHub (paused)* (disabled) |
| `captures` | A 7-call capture session for **Pet Store Web 2.6.0** (incl. a scenario answer, a `POST` and an off-spec call); a browser field-usage report for it (so **Loose** / **Only what was read** are on); a 3-call session for **Pet Store Mobile 5.4.0** (past traffic) |
| `recording` | Recording policy for Pet Store Web; CI run 440 **published** (owners told it got looser than the hand-written pact); policy switched to **Hold for review**; CI run 441 (only `GET /pets`) **held** |
| `stub` | Pact stub **pet-store-api/main** at `{mock}/acme-corp/~pacts/pet-store-api/main`, falling back to the spec mock |
| `setup` | Tries to mark the guided set-up's *Connect your pipelines* and *Gate deploys* sections done (see below) |

## Known gaps

- **Guided set-up marks are not saved.** `PUT …/pact-setup` answers 200 but its write is rolled back
  (`pact_setup_store._merge_tx` returns `None`, which `_guarded_tx` treats as "roll back"). **Set up
  contracts** therefore shows *Connect your pipelines* as **Next** and *Gate deploys and tell people*
  as **To do**; marking them in the UI does not stick either. The seed warns about it.
- **Re-publish requests and stale pacts** need time to pass (a pact goes stale after the threshold);
  a fresh seed shows the empty states on **Re-publish requests**.
- **Migrate from a broker** needs a reachable Pact Broker or PactFlow; the demo only shows the
  **Connect** step.
- **Health trends** are flat right after seeding (all results land within a minute). Re-running the
  seed on a few days adds history.
- GraphQL and gRPC recording are not seeded (no Pet Store GraphQL / gRPC model); the video script
  covers them with commands you can run if you import one.

## Live commands used in the videos

```bash
MOCK=http://localhost:8775/acme-corp/petstore-api/1.0.0
KEY=sk_devseed00000000000000000000000000000000000000000000000000000000

# Record calls for a new consumer version (video 9); without the key they are answered but not recorded
curl -s -H "X-Api-Key: $KEY" -H "X-Mock-Capture: Pet Store Web@2.9.0" "$MOCK/pets?limit=5" -D - -o /dev/null | grep -i x-mock-capture
curl -s -H "X-Api-Key: $KEY" -H "X-Mock-Capture: Pet Store Web@2.9.0" "$MOCK/pets/1"
curl -s -H "X-Api-Key: $KEY" -H "X-Mock-Capture: Pet Store Web@2.9.0" -H "X-Mock-Scenario: not-found" "$MOCK/pets/42"

# Report which fields the app read (switches "Only what was read" on)
curl -s -X POST -H "X-Api-Key: $KEY" -H "X-Mock-Capture: Pet Store Web@2.9.0" "$MOCK/__capture__/field-usage" \
  -d '{"source":"browser","reports":[{"method":"GET","path":"/pets/1","read":["$.id","$.name"]}]}'

# Call the pact stub (video 11): answered from the pacts, X-Mock-Stub says so
curl -s -D - -H "X-Api-Key: $KEY" http://localhost:8775/acme-corp/~pacts/pet-store-api/main/pets/1 | grep -i x-mock-stub
curl -s -D - -H "X-Api-Key: $KEY" http://localhost:8775/acme-corp/~pacts/pet-store-api/main/pets/7 | grep -i x-mock-stub

# can-i-deploy from a pipeline (video 5)
apiome pact can-i-deploy --pacticipant "Pet Store Mobile" --version 5.3.0 --to-environment production
```
