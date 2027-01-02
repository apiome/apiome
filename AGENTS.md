# apiome project guidelines

- Bump OpenAPI version in apiome-rest when any changes are made.
- Bump package.json version when changes are made to the appropriate project.
- After bumping `apiome-rest` or `apiome-mcp`, run `uv lock` in `apiome-mock`: its lockfile records their versions, and none of the mock's tests run while it is out of date.
- Mark items complete in their respective ROADMAP files in private-suite where applicable.
- Every change updates the Docusaurus site in `apiome-docs/` in the same PR: the affected pages, regenerated screenshots (`yarn docs:screenshots`), regenerated REST / CLI / MCP reference where relevant, and a release-notes entry. Each issue's **Documentation (Docusaurus)** section (marker `<!-- apiome-docs-tasks:v1 -->`) lists what the PR owes, and the PR body lists the docs pages and screenshot ids touched. `yarn docs:check` must pass — CI runs it on every PR that touches the docs or their sources (pages, generated-reference sources, release notes, app screens) and fails on bad front matter, orphan pages, broken internal links, screenshots missing a theme or an image, stale screenshots and a stale REST reference (see `apiome-docs/docs/admin/contribute-to-the-docs.mdx`). Until `apiome-docs/` is on `main`, write the same content under `docs/guide/` and list it in the PR.
- Keep parallel processes to a minimum and cap memory allocations to local machine limits.
- Order of work: build only tickets in `docs/OOE.md` (one release at a time; Ouroboros reads it). What comes next is in `docs/NEXT_ROADMAPS.md`; a new idea goes there or in an issue, not into the code. A new OOE is written with `/create-ooe` only once every row of the current one is ✅.

## Running Apiome

Read the guide before you diagnose or change a running installation. When a guide is wrong or leaves something out, fix it in the same PR.

- Deploy, upgrade, roll back, first setup and secrets: `docs/runbooks/PRODUCTION_DEPLOY.md`.
- Back up, restore and practise a restore: `docs/runbooks/BACKUP_AND_DR.md`.
- Somebody can see another customer's data: `docs/runbooks/DATA_LEAK.md`. Close first, then look.
- Settings, health checks, limits and what to look at when something is slow or failing: `apiome-docs/docs/admin/operating-apiome.mdx`. Workers and queues: `apiome-docs/docs/admin/background-jobs.mdx`. Sign-in: `apiome-docs/docs/admin/troubleshoot-sign-in.mdx`.
- Not in this repository, on purpose: which machine runs it, who has access, and the keys. Ask the owner. Never write them down here.

## Testing a change

One command starts a seeded stack: `scripts/test-stack.sh up` (Docker, or set `APIOME_TEST_STACK_PG_URL` to a PostgreSQL 16 with pgvector). It prints the addresses when everything answers; `scripts/test-stack.sh status` says what runs, `scripts/test-stack.sh down` removes it all. Guide: `apiome-docs/docs/admin/test-a-change.mdx`.

- **App:** `http://localhost:3000`, sign in as `ada@example.com` / `apiome-dev`. **REST API:** `http://localhost:8000/v1`.
- **API key:** `sk_devseed00000000000000000000000000000000000000000000000000000000`, workspace `acme-corp` (id `00000000-0000-4000-8000-000000000002`).
- **Admin console:** `http://localhost:3000/admin`, password `apiome-admin-dev`. **Monitor site:** `http://localhost:3000/monitor`, password `apiome-monitor-dev`.
- **CLI:** `APIOME_BASE_URL=http://localhost:8000 APIOME_API_KEY=sk_devseed00000000000000000000000000000000000000000000000000000000 APIOME_TENANT_ID=00000000-0000-4000-8000-000000000002 uv run --python 3.12 --project apiome-cli apiome projects list`
- **Seeded data:** Acme Corp (`acme-corp`, Ada is Owner): Pet Store (sample, published), Orders API (`orders-api`: 1.0.0 and 1.1.0 published, 2.0.0 draft), Legacy Billing (`legacy-billing`: RAML, a beta format). Globex Inc (`globex`): Ada is only a Viewer; Inventory API. `grace@example.com` / `apiome-dev` is Owner, Editor and Viewer of three more workspaces.
- **Browse, mock, MCP:** `scripts/test-stack.sh up --with browse,mock,mcp` (ports 3001, 8775, 8765). MCP takes the same API key, as `Authorization: Bearer <key>`.
- **Metrics history:** `scripts/test-stack.sh up --with metrics` starts the metrics database on `http://127.0.0.1:8428` with 35 days of seeded history, for the monitor API (`/v1/monitor`), and collects the stack's REST API, app and PostgreSQL from then on, and Browse, the mock and MCP when they run. It needs `victoria-metrics-prod` on the `PATH` or in `VICTORIA_METRICS_BIN`, or Docker. Sign in for a `monitor_session` cookie: `curl -s -c /tmp/monitor.txt -H 'Content-Type: application/json' -H 'Origin: http://localhost:3000' -d '{"password":"apiome-monitor-dev"}' http://localhost:3000/api/monitor/auth`.
- **Backups:** every stack has 30 nights of backup history in `.test-stack/default/backups` (one night missed 12 nights ago, a restore practised 19 days ago), which REST reads as `APIOME_BACKUP_DIR`. Delete a night's `*.manifest.json` there and the monitor site's Safety net marks that night as missed.
- **A worker of its own:** `scripts/test-stack.sh up --with metrics,worker` runs the worker and the scheduler as in production (health and metrics on ports 8001 and 8002). Stop the worker with `kill "$(cat .test-stack/default/worker.pid)"` and the monitor site's Jobs section shows it within a minute.
- **The outside probe:** `scripts/test-stack.sh up --with metrics,probe` puts a stand-in proxy in front of each service that runs (ports from 3900: app 3900, API 3902) and asks each through it once a minute, as production's probe does. Stop the proxy with `kill "$(cat .test-stack/default/proxy.pid)"` and `curl -s -b /tmp/monitor.txt 'http://localhost:8000/v1/monitor/series/outside_reachable?range=1h'` ends in `2` (failed) for each within two minutes. The probe's token is `apiome-probe-dev-token-for-the-test-stack`, sent as `X-Probe-Token` to `POST /v1/admin/probe-readings`.
- **Browser timings:** `APIOME_BROWSER_TIMINGS_SAMPLE_RATE=1 scripts/test-stack.sh up --with metrics,browse` has every page view report its page load and its delay after a click (1 in 10 without the setting, none at `0`) when the page is hidden. `curl -s -b /tmp/monitor.txt 'http://localhost:8000/v1/monitor/series/browser_page_load?range=1h'` has the p75 of the web app and Browse.
- **Product-use counts:** with `--with metrics`, the job `product_use` counts the stack's own workspaces about a minute after the start (and then every hour); before that the history is the seed's. `curl -s -b /tmp/monitor.txt 'http://localhost:8000/v1/monitor/table/product_figures?range=24h'` then has 5 workspaces, 3 projects and 5 versions. The stack sets `APIOME_PRODUCT_USE_MIN_GROUP=1`, so no number is too small to show.
- **Adoption counts:** the same job counts who is active (something done on two different days of the last seven full UTC days). The seed has three weeks of it in `apiome.workspace_activity_day`: `curl -s -b /tmp/monitor.txt 'http://localhost:8000/v1/monitor/series/workspaces_by_last_active?range=24h'` has `latest` 1 this week (Acme Corp), 2 in the last 4 weeks (Globex Inc, Aurora Labs) and 2 quiet for longer. Opening **Projects** or a quality report in the app, or asking over MCP, adds to today's row within 15 seconds.
- **Two at once:** from a second clone, `APIOME_TEST_STACK_NAME=b APIOME_TEST_STACK_PORT_OFFSET=100 scripts/test-stack.sh up` (app 3100, REST 8100).
- **How to test** steps in a pull request use this stack: its command, these URLs, this account and this data, never a placeholder. Data a step needs that the seed lacks goes into `apiome-db/seed/dev/`, in the same pull request.
