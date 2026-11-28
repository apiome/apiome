# Contracts demo: video scripts (Pet Store)

A series of short videos that walk through everything **Contracts** does. They use the data
`seed.py` creates (see `README.md` for the cast). Each video stands alone; together they run about
an hour. Record them in order the first time, because videos 8–10 add data that later videos show.

**For every video**
- Sign in as **ada@example.com** (`apiome-dev`), workspace **Acme Corp**. Browser at 1440 × 900,
  light theme, comfortable density.
- Start each video from **Contracts** in the rail (the **Ship** group).
- "**Click**" lines are actions on screen; "**Say**" lines are narration; "**Point out**" lines
  are things to hover or circle in the edit.
- UI labels are quoted exactly as the product shows them. Where a count depends on how often the
  seed ran, the script says "about".

| # | Video | Length | Screens |
| --- | --- | --- | --- |
| 1 | Contracts at a glance | 4 min | Overview |
| 2 | Who talks to whom | 5 min | Pacticipants, pacticipant, versions, settings, network |
| 3 | Reading a pact | 4 min | Pact detail |
| 4 | Verifying a provider | 7 min | Verification, result, Run a verification, Provider states |
| 5 | Can I deploy? | 4 min | Matrix, Can I deploy |
| 6 | Environments and releases | 5 min | Environments board, environment, deploy simulator |
| 7 | Contracts without a verifier | 5 min | Publish a provider contract, comparisons, message pacts |
| 8 | Publishing a consumer pact | 4 min | Publish a consumer pact |
| 9 | A pact from the mock, recorded live | 7 min | Generate a pact from a mock (Record a session) |
| 10 | More ways to get a pact from the mock | 6 min | Past traffic, scenarios, Keep it current from CI, held pact |
| 11 | Serving pacts as a mock | 3 min | Serve pacts as a mock |
| 12 | Webhooks and secrets | 4 min | Webhooks, webhook, delivery, Settings → Secrets |
| 13 | Health, clean-up and settings | 5 min | Health, pair health, re-publish requests, Settings tabs |
| 14 | Getting started and getting out | 4 min | Set up contracts, Export a contract, Migrate from a broker |

---

## 1. Contracts at a glance (4 min)

**Goal:** what Contracts is, and what needs attention today.

1. **Click** **Contracts** in the rail. **Say:** "Contracts is where services write down what they
   need from each other, and where Apiome tells you whether a version can deploy."
2. **Point out** the header: **Publish a pact** (primary), **Publish provider contract**, and the ⋯
   menu (Run a verification, Derive a pact from a project, Can I deploy?, Set up contracts, Migrate
   from a broker).
3. **Point out** the **Needs you** strip: **1 failing** (Pet Store Mobile → Pet Store API),
   the **pending** pact (the web app's wishlist branch), and the held pact chip with **Review held
   pacts**. **Say:** "One line tells me what needs me: something is failing, something is pending,
   and one recorded pact is waiting for review."
4. **Point out** the facts line (integrations · verified · pacticipants · environments) and the
   health KPIs.
5. In **Integrations**, **click** the **Failing** chip: only *Pet Store Mobile → Pet Store API*.
   **Click** **All** again. **Click** **Bi-directional**: *Vet Portal → Pet Store API*.
6. **Click** the segmented **Network**. **Say:** "The same integrations as a map." **Click** **Table**.
7. Open the ⋯ on *Pet Store Web → Pet Store API*. **Point out** Open the pact, Verification history,
   Pair health, Can I deploy?, Serve as a mock. Close it.
8. Scroll to **Start something**. **Say:** "Three ways in, by who you are: I consume an API, I
   provide an API, I run the pipeline." **Point out** **Generate a pact from a mock** first.

**Point out at the end:** every number on this page is a link to the screen behind it.

---

## 2. Who talks to whom (5 min)

**Goal:** pacticipants, their versions, branches, environments, owners and labels.

1. **Click** the **Pacticipants** tab. **Say:** "Every application that takes part in a contract is
   a pacticipant." **Point out** the columns (Pacticipant, Main branch, Labels, Repository, Updated).
2. Use the label select: choose **mobile** → only Pet Store Mobile. Back to **All labels**.
3. **Click** **Pet Store API**.
   - **Overview:** the Owner panel says **Pets Platform**. **Say:** "Ownership routes
     notifications to a team, not to whoever published last."
   - **Branches:** `main`, marked **Main**, head `1.1.0+5d2c7aa`.
   - **Environments:** Production runs `1.0.0+1a2b3c4` on **eu-west** and **us-east**; Staging and
     Test run `1.1.0+5d2c7aa`.
   - **Pacts:** four consumers' pacts name it as the provider (Web, Mobile, Adoption, Vet Portal),
     and it is itself the consumer of *Inventory Service*.
     **Point out** the **Network diagram** and **Verification** links.
4. **Click** the **Versions** sub-tab. **Click** the chip **Deployed**. Tick `1.1.0+5d2c7aa`,
   **click** **Add a tag**, type `release-candidate`, save. **Point out** the CLI command the dialog
   shows. **Say:** "Every change here is also a command, for your pipeline."
5. **Click** the **Settings** sub-tab. **Point out** **Labels** (`pets`, `backend`), **Linked
   project** (Pet Store API), and the **Badges** panel: choose **For** → a consumer and copy the
   README Markdown. **Point out** the **Danger zone** but do not use it.
6. Back on **Overview**, **click** **Network diagram**. **Say:** "Pet Store API is in the middle:
   four consumers use it, and it depends on Inventory Service, which nobody has verified yet."

---

## 3. Reading a pact (4 min)

**Goal:** what a pact holds and how it changed.

1. **Overview** → ⋯ on *Pet Store Web → Pet Store API* → **Open the pact**. Title
   **Pet Store Web → Pet Store API**.
2. **Overview** panel: consumer version, branch `main`, published by build 430.
3. **Verification status:** passed against `1.0.0+1a2b3c4` and `1.1.0+5d2c7aa` (How: **Pact
   verifier**) and against `1.2.0-rc.1+e6f7a8b` from Apiome's own run. **Click** **Results and logs**
   later (video 4).
4. In **History**, pick `2.4.0+b7f0a11` (or add `?version=2.4.0%2Bb7f0a11`). **Changes since the
   previous pact:** from 2.3.0, *a request for a pet that does not exist* was **added**. **Say:**
   "Before you read JSON, you read what changed."
5. **Interactions:** expand *a request for pet 1*. **Point out** Request, Response and **Provider
   states** (`pet 1 exists`).
6. **History:** 2.3.0, 2.4.0, the wishlist branch, the recorded 2.6.0, each with its verification.
7. Use `?version=2.5.0-wishlist%2B44ad9e0` in the address bar (or pick it in History). **Point out**
   **Pending**: a new expectation does not break the provider's build until it has passed once.

---

## 4. Verifying a provider (7 min)

**Goal:** results, failures, and Apiome running the verification itself.

1. Pacticipants → **Pet Store API** → **Verification** (title **Pet Store API verification**).
2. **Pacts** panel: the counts strip, then one row per consumer. **Point out** Pet Store Mobile
   **failing**, the others verified. **Point out** per-row **Re-run** and **Verify all stale**.
3. **History** panel: every result, with Trigger, Duration and Build. **Click** the failed
   *Pet Store Mobile 5.3.0* row.
4. On **Result N**: **Interactions** shows *a request for pet 1 with its microchip* **expected**
   `microchipId`, **actual** none. **Say:** "The mobile app started relying on a field the API never
   promised. This is the bug the pact caught." **Point out** **Requests** and **Raw log** (Copy,
   Download).
5. **Click** the **Verification** tab (→ **Run a verification**).
   - **The provider under test:** provider **Pet Store API**, version `1.2.0-rc.1+e6f7a8b`, branch
     `release/1.2`. **Who runs it:** **Apiome runs it**. Target **pet-store-staging**.
   - **Which pacts to verify:** the **Recommended** preset (main branch and what is deployed or
     released), with a pact count per rule.
   - **Getting the provider into the right state:** the three registered states.
   - **Click** **Run verification**. **Point out** per-pact progress in the drawer; Mobile 5.3.0
     fails, the rest pass. **Click** the failing interaction → **Reproduce on the mock**.
6. Open `/ade/dashboard/pacts/provider-states`, pick **Pet Store API**. **Point out** **Before a
   run**: **Ready**, with the states the pacts name and the ones registered.

**Say at the end:** "With a provider in a language Pact doesn't support, Apiome is the verifier."

---

## 5. Can I deploy? (4 min)

**Goal:** the matrix and the question every deploy job asks.

1. **Click** the **Matrix** tab. In **Query**, set Pacticipant **Pet Store Mobile**, then **Add
   selector** → **Pet Store API**. **Click** **Show matrix**.
2. **Verdict:** **Blocking** — 5.3.0 failed against the API. **Point out** the **Grid**
   (consumer ↓, provider →) and the **Rows** table; **click** **Open pact** on the failed row.
3. **Click** the **Can I deploy** tab. **Question:** Pacticipant **Pet Store Mobile**, Version
   `5.3.0`, **Deploy to** **Environment** → **Production**. **Click** **Check** → **No**, with the
   reason. **Point out** "Rows the verdict was reached from".
4. Change to **Pet Store Web** `2.4.0+b7f0a11` → **Check** → **Yes**. **Say:** "It is verified
   against what runs in production, so it can go."
5. **Point out** **Ask from a pipeline**: the same question as `apiome pact can-i-deploy` (and the
   `pact-broker` CLI, unchanged). Optional terminal cut:
   `apiome pact can-i-deploy --pacticipant "Pet Store Mobile" --version 5.3.0 --to-environment production`.

---

## 6. Environments and releases (5 min)

**Goal:** what runs where, and recording a deployment with the gate in the loop.

1. **Click** the **Environments** tab. **Board** ("What is running where"): Test, Staging,
   Production as columns; services as rows. **Point out** Pet Store API in production on two
   instances, the verdict dots, and Pet Store Mobile 5.2.0 under **Released and supported**.
2. **Click** **Record a deployment**: Service **Pet Store Web**, Version `2.4.0+b7f0a11`, Environment
   **Production**. **Point out** the can-i-deploy answer inside the dialog (**Yes**). **Click**
   **Record deployment**. The board moves 2.4.0 into Production.
3. **Click** **Record a deployment** again: **Pet Store Mobile** `5.3.0` to **Production**. The dialog
   shows **No** and asks for the record-anyway tick. **Cancel**. **Say:** "The gate is in the same
   place you record the deploy."
4. **Click** **History**: the timeline, newest first.
5. **Click** the **Production** column heading → the environment page. **Point out** **Contract
   required: Yes**, **Deployed now**, **Released and supported**, **Deployment history**.
6. **Click** **Simulate a deployment**: deploy **Pet Store API** `1.1.0+5d2c7aa`. **Click**
   **Simulate**. **Point out** "What else changes": every consumer and whether it still passes.

---

## 7. Contracts without a verifier (5 min)

**Goal:** bi-directional contracts and message pacts — no provider test suite needed.

1. **Overview** → **Publish provider contract**. **Say:** "Pet Store API publishes its OpenAPI
   document as its contract, with evidence that it really behaves that way."
2. **The contract:** choose the project version **Pet Store API 1.0.0** (or upload
   `30-openapi-3.0-petstore.yaml`). **Whose version this is:** `1.1.0+5d2c7aa`, branch `main`.
3. **Evidence the provider really behaves this way:** point at the five choices; the seed attached a
   Schemathesis report (**Attach a verifier's report**, *Strong*).
4. **Aside — If you publish now:** one verdict per consumer. **Point out** Vet Portal: judged
   **bi-directionally**, no verifier ever ran. **Click** **Compare only** (it is already published:
   "Already published — nothing changed").
5. Open `/ade/dashboard/pacts/comparisons`. **Point out** **Recent comparisons** and **Comparison
   fidelity** (what could not be compared, and why).
6. Messages: **Overview** → *Notification Service → Pet Store Events* → **Open the pact**. The
   interaction is a message, `PetAdopted` on `pet/adopted`. **Say:** "Events get contracts too. The
   events team published its AsyncAPI document; this pact is checked against it."

---

## 8. Publishing a consumer pact (4 min)

**Goal:** the Publish page: a pact, its version, and a check before it counts.

1. **Overview** → **Publish a pact**. **The pact** → **Write interactions**.
2. Consumer **Pet Store Web**, provider **Pet Store API**. Add an interaction: `GET /pets/1` →
   `200`, **Fill from the spec**. **Say:** "The editor knows the provider's spec, so the example is
   right first time."
3. **Whose version this is:** version `2.8.0`, branch `main`, tag `main`.
4. **Check it before it counts:** **Compare now** → compatible with the provider contract; **See the
   difference** shows what changed since the last published pact (2.6.0; 2.7.0 is still held).
5. **Click** **Check only** first (nothing stored), then **Publish pact**. In the dialog, **click**
   **See it in the matrix**.
6. Mention the other tabs: **Upload**, **Paste**, **Derive from a project**, **Record from a mock**
   (next video).

---

## 9. A pact from the mock, recorded live (7 min)

**Goal:** a consumer pact with no Pact library — recorded from real calls to the hosted mock.

**Before you record:** have a terminal ready with the `MOCK` variable from `README.md`.

1. **Overview** → **Start something** → **Generate a pact from a mock**.
2. **Where the interactions come from:** mock **Pet Store API · 1.0.0**, consumer **Pet Store Web**,
   consumer version `2.9.0`. **Point out** the mock's address.
3. **Record a session** → **Start recording**. **Point out** the snippet: the mock URL and the
   `X-Mock-Capture: Pet Store Web@2.9.0` header.
4. Cut to the terminal and run the three `curl` calls from `README.md` (list, pet 1, pet 42 with
   `X-Mock-Scenario: not-found`). **Point out** `X-Mock-Capture: queued` in the answer.
5. Back in the app: the live counter goes to 3; the **Captured calls** table groups them, each with a
   reason (*state from scenario*, *paths merged*).
6. **How strict the pact should be:** **Balanced** (by type). **Point out** **Loose** is switched off:
   **Only what was read** needs a field-usage report.
7. Run the `field-usage` `curl` from `README.md`. Within a few seconds **Loose** switches on. **Click**
   **Loose**: the pact for `GET /pets/{petId}` now expects only `id` and `name`. **Say:** "The app
   reported which fields it actually reads, so the provider is free to change the rest."
8. **The pact so far** (aside): operations used of the spec; the check against the provider's
   versions.
9. **Click** **Review pact**: **Changes since the previous pact** first, then the JSON. **Click**
   **Publish pact**.
10. **Point out** **Create a capture URL** (under *No way to add a header?*) and the browser recorder
    (`…/__capture__/recorder.js`) for apps that cannot add a header or report fields themselves.

---

## 10. More ways to get a pact from the mock (6 min)

**Goal:** past traffic, scenarios, and a pact kept current by CI — with a review gate.

1. Same page. Source **Use past traffic**: consumer **Pet Store Mobile**, version `5.4.0`, window
   **Last 7 days**, caller **Anyone**. **Point out** how many calls the range holds; the table fills
   without a new run.
2. Source **Build from scenarios**: consumer **Vet Portal**. Tick `GET /pets/{petId}` ×
   **not-found** and `GET /pets` × **empty-store**. **Say:** "No traffic at all: each tick is an
   interaction whose provider state is the scenario."
3. Source **Keep it current from CI**: consumer **Pet Store Web**. **Point out** the pipeline step
   (`apiome pact record … --publish -- npm test`), **Publish when: The tests pass**, **If the pact got
   looser: Hold for review**, and **Last run**.
4. **Held for review:** one pact from Pet Store Web `2.7.0+d4e5f60`. **Click** **Review**: it no
   longer expects the interactions run 440 had. **Say:** "A build that tests less doesn't silently
   loosen the contract." **Click** **Publish pact** (or **Discard** with a note).
5. Optional terminal cut: `apiome pact record --mock petstore-api/1.0.0 --consumer "Pet Store Web" --publish -- npm test`
   and the GitHub Action's `command: record` (shown in **The same, from anywhere**).
6. Mention: the mock records **GraphQL**, **gRPC** (`x-mock-capture` metadata) and **event** subscriptions
   the same way; each becomes the matching pact kind.

---

## 11. Serving pacts as a mock (3 min)

**Goal:** the reverse direction — a stub that only answers what the pacts promise.

1. **Generate a pact from a mock** → header **Serve pacts as a mock**. Provider **Pet Store API**,
   **Pacts served:** *All consumers · latest on main*, **When no interaction matches:** **Answer from
   the spec**. **Point out** the stub URL (`…/~pacts/pet-store-api/main`). **Click** **Create stub**
   (it already exists: **Update stub**).
2. **Point out** the answer: the pacts served, the provider states to send as `X-Mock-Scenario`, a
   `curl`, and everything not served (messages, other consumers' duplicates) with the reason.
3. Terminal: run the two stub `curl`s from `README.md`. `/pets/1` → `X-Mock-Stub: pact` with the
   interaction it matched; `/pets/7` → `X-Mock-Stub: fallback-spec`. **Say:** "Consumer teams develop
   against what the contract guarantees, never a dead end."

---

## 12. Webhooks and secrets (4 min)

**Goal:** starting CI when a pact needs verifying, and keeping its token safe.

1. **Click** the **Webhooks** tab. Three webhooks: *Verify Pet Store API when a pact needs it*,
   *Tell Storefront when a mobile verification fails*, *Start the provider build on GitHub (paused)*
   (**State** disabled).
2. **Recent deliveries:** **Retrying** / failed rows (the demo URLs do not answer). **Click** one →
   the delivery's **Execution log** per attempt. **Point out** **Redeliver**.
3. Back, **click** the first webhook. **Point out** the request with `Authorization: Bearer
   ${user.PET_CI_TOKEN}`, the signing (**X-Apiome-Signature (HMAC-SHA256)**), **Test**, **Edit**,
   **Disable**.
4. **Click** **New webhook** to show the form: Events, **Sends to** → **GitHub Actions** (Repository,
   Event type, GitHub token). Cancel.
5. **Settings** tab → **Secrets**: `PET_CI_TOKEN`, **Used by** the webhook. **Say:** "The token is
   stored once, sealed, and never shown again."

---

## 13. Health, clean-up and settings (5 min)

**Goal:** how healthy each pair is, and the workspace's contract settings.

1. **Click** the **Health** tab (**Contract health**). KPI strip, then **Pairs**: Pet Store Mobile →
   Pet Store API **Failing**, the others **Healthy**. Switch **Window** 7d / 30d.
2. **Click** *Pet Store Web → Pet Store API*: **Signals** (OK / Warning / Failing / No evidence) and
   **Trends**. (Trends fill in as the seed is re-run over days.)
3. **Re-publish requests** (from the pair page or Settings → Verification schedule): the empty state
   "No open re-publish requests" — **Say:** "When a pact goes stale, Apiome asks its consumer to
   re-publish it and tracks the answer here."
4. **Settings** tab:
   - **Clean-up** (default): "What to keep", **If it ran now** preview, **Recently deleted** with
     **Restore**.
   - **CI and commit statuses** (`?tab=ci`): pipeline recipes for GitHub Actions, GitLab CI, Jenkins,
     Azure Pipelines; the commit status switches; the broker address.
   - **Verification schedule** (`?tab=verification`): cadence, stale threshold, overrides.
   - **Agents** (`?tab=agents`): what an AI agent may do with contracts.

---

## 14. Getting started and getting out (4 min)

**Goal:** the guided set-up, exporting, and moving in from another broker.

1. ⋯ → **Set up contracts**. Six sections with Done / Next / To do; **Who talks to whom**, **Where
   things run**, **The first consumer pact** and **The provider's side** are **Done** from the seeded
   data. **Point out** **The same, from anywhere** in the side panel.
   > Known gap: marking **Connect your pipelines** / **Gate deploys and tell people** done does not
   > persist yet (see `README.md`). Show them, don't mark them.
2. **Overview** → **Start something** → … → **Export a contract** (or a pacticipant's **Export**).
   Kind **A Postman collection**: pick Pet Store Web → Pet Store API, **Export collection**. Kind
   **Provider test scaffolding**: **Write tests** for the provider's language.
3. ⋯ → **Migrate from a broker**. **Connect**: Broker URL and **Sign in with Token**. **Say:** "Point
   it at your Pact Broker or PactFlow; Apiome copies it, then helps you switch every client over."
   Stop at **Test connection** unless you have a broker to copy from.

**Close:** "Every screen you saw has a command, and every command has a screen — **The same, from
anywhere** is on every page that changes something."
