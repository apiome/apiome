# Unreleased guide pages

This folder keeps the user-guide pages of features that exist in the code but are **not released**.
They are withdrawn from the site — not built, routed, searched or listed — and kept here verbatim so
each one comes back unchanged when its feature ships.

## Why

apiome-ui can hold a feature back: an id in `UNRELEASED_FEATURE_IDS`
(`apiome-ui/lib/feature-release.ts`) leaves the navigation, and its route is gated. A guide page for
a screen nobody can open would send readers to a dead end, and the docs gate rejects `draft: true`
and `unlisted: true` (orphan-page rule), so such pages move out of `docs/` into this folder.

Nothing in the build reads this folder: Docusaurus serves `docs/`, `release-notes/`, `src/pages/`
and `static/`; `yarn docs:check` (`scripts/check-docs.mjs`) reads `docs/`, `release-notes/`,
`screens.json`, `static/` and `sidebars.ts`; `yarn docs:screenshots` and the weekly refresh read
`screens.json`; and `scripts/check-loose-docs.sh` skips all of `apiome-docs/`. Keep it that way —
do not point any of them at `unreleased/`.

## What is held back now (RC8)

RC8 is about **API Library and Projects**. Five features were released too early and are withheld again; each
is released on its own when its **Enable project** is complete (completion checklist, documentation and a
demo-video script are in the project). The gate ids live in `UNRELEASED_FEATURE_IDS`
(`apiome-ui/lib/feature-release.ts`, which also names each project in `ENABLE_PROJECTS`).

| Page | Feature | Original path | Gate id | Enable project |
| --- | --- | --- | --- | --- |
| Dependency graph | Dependency graph (and the Dependencies tabs, Blast radius) | `docs/govern/dependency-graph.mdx` | `dependency-graph` | [127](https://github.com/orgs/apiome/projects/127) |
| Schema registry | Schema registry (and the API Library Subjects tab) | `docs/ship/schema-registry.mdx` | `schema-registry` | [128](https://github.com/orgs/apiome/projects/128) |
| API Sources | API Sources, formerly Connectors (with gateway environments) | `docs/bring-in/api-sources.mdx` | `api-sources` | [129](https://github.com/orgs/apiome/projects/129) |
| Shadow APIs | Shadow APIs | `docs/govern/shadow-apis.mdx` | `shadow-apis` | [130](https://github.com/orgs/apiome/projects/130) |
| API products | Products and plans | `docs/ship/api-products.mdx` | `products` | [131](https://github.com/orgs/apiome/projects/131) |

Each page sits at `unreleased/<original path>`; its 22 screenshots and manifest entries are in
`unreleased/static/img/screens/` and `unreleased/screens.json`. Links to these pages from pages that
stayed on the site point at the REST reference (`reference/rest/api-sources.md`, `graph.md`,
`schema-registry.md`, `api-products.md`) or are plain text (Shadow APIs); step 6 of *Restore a feature*
points them back. The REST, CLI and MCP surfaces of all five stay released.

Rollout order: Dependency graph, Schema registry, API Sources, Shadow APIs (needs API Sources), Products.

## What is held back now (1.0): Contract Agreements

Contract Agreements are off for the 1.0 release (SCP-8, #8043; see `docs/SCOPE_BOUNDARY.md`). Gate:
`FEATURE_AGREEMENTS` (server) and the UI hold (#8041, #8042).

**Contract Agreements** (`agreements`) are held back for 1.0 (SCP-7,
[#8042](https://github.com/apiome/apiome/issues/8042)): REST turns them off with one switch,
`FEATURE_AGREEMENTS` (SCP-6, [#8041](https://github.com/apiome/apiome/issues/8041)), and apiome-ui
holds them back with the gate id `agreements`. The rail item is gone, the
`ade/dashboard/agreements/` route has its `layout.tsx` gate, the app's `/api/agreements/…` and
`/api/agreement-templates/…` proxies answer `404` (`apiome-ui/lib/unreleased-api-guard.ts`, from
`src/middleware.ts`), the roles matrix hides the `agreements` resource but keeps its grants, a new
API key can't hold the `agreements:*` scopes, and the Help search leaves out the guides tagged
`feature: 'agreements'`. They come back when the Contract Agreements roadmap
(`docs/ROADMAP_CONTRACT_AGREEMENTS.md`, umbrella [#6966](https://github.com/apiome/apiome/issues/6966))
is finished; that issue stands in for an Enable project in `ENABLE_PROJECTS`. SCP-8
([#8043](https://github.com/apiome/apiome/issues/8043)) moved the guide pages here:

- `unreleased/docs/ship/agreements/`: the 12 guide pages and the section's `_category_.json`.
- `unreleased/release-notes/`: the 12 posts that announced them (2026-12-03 and 2026-12-04).
- `unreleased/screens.json` and `unreleased/static/img/screens/`: their 28 screenshots.
- Sections cut from pages that stayed (Roles, API keys, Access audit, Ship index, Operating Apiome,
  Background jobs, Contract health) and the REST reference page `reference/rest/agreements.md` are
  not kept here: `git log -p` shows them, and `apiome-rest/scripts/generate_rest_reference_docs.py`
  regenerates the REST page once the operations are back in `openapi.yaml`.

## What was held back earlier

Nothing. No feature is held back, so there are no pages, fragments or screenshots in this folder.

When one is withdrawn, its pages sit at `unreleased/docs/<original path>`, sections cut from pages
that stayed on the site at `unreleased/fragments/` (each with a comment saying where it goes back),
its manifest entries in `unreleased/screens.json` (same `{"screens": [...]}` shape as
`../screens.json`) and its images in `unreleased/static/img/screens/`. List them here, by rail item
id.

**Never withdrawn**, on purpose: the MCP rule lists (`docs/govern/mcp-*-rules.md`, generated by
`apiome-rest/scripts/generate_lint_rule_docs.py`, linked from the generated MCP reference and
returned as `docs_page` by the REST rule endpoints) and everything under `docs/reference/` — the
REST, CLI and MCP surfaces exist whether or not a screen is released.

## Removed

The **Data browser** (`/ade/database`) and the **Migrations** canvas (`/ade/migration`) were removed
from apiome-ui on 2026-11-18 rather than released: working with stored records belongs to Api-DB, a
separate product. Their two guide pages, eight screenshots and help entries were deleted with them;
git history has them.

## Restored

**Export studio** (`export-studio`) came back in RC7 (X7,
[#6228](https://github.com/apiome/apiome/issues/6228)): its page, fragments, screenshots and help
entry.

**MCP servers** (`mcp`, with Agent access) is restored in RC8: its two pages, the import-wizard
fragment, its 14 screenshots and its help entries are back on the site, the route gate is gone, and
the legacy-docs `MCP` rule points at `bring-in/mcp-servers` again.

**Primitives & types** (`primitives`) is restored in RC8 (#3482): its page, its 12 screenshots and
its help entry are back on the site, the route gate is gone, and the legacy-docs `PRIMITIVE` rule
points at `build/primitives-and-types` again.

**Everything else the MVP focus and RC6 held back** is restored in RC8 (2026-11-18): **SDK
settings** (`sdk-settings`, with the Terraform provider and MCP server kit pages), **Style guides**
(`style-guides`, with style-guide revisions), **Access audit** (`audit`), **Connectors**
(`connectors`), **Shadow APIs** (`shadow-apis`), the **Dependency graph** (`dependency-graph`),
**Teams** and ownership (`teams`), the **Schema registry** (`schema-registry`), the API Library entity
kinds (`catalog-entities`: Agents and models, Migrate from Backstage or Compass, Scorecards) and
consumer contracts (`consumers`). Their 14 pages, all eight fragments, their 49 screenshots and
manifest entries, and the links the withdrawals took out are back on the site. The Access audit
page was merged with the REST-only page written while the screen was withheld. The Export studio
page describes the **SDK & branding** tab and gateway push-back again.

## Restore a feature

Do all of it in the pull request that releases the feature. `<id>` is its rail item id.

1. **Move its pages back**, keeping history:
   `git mv apiome-docs/unreleased/docs/<group>/<page> apiome-docs/docs/<group>/<page>`.
2. **Put back its fragments** (table above) where their comments say, then delete the fragment
   files.
3. **Restore its screenshots**: move each of its entries from `unreleased/screens.json` back into
   `../screens.json`, and `git mv` each `unreleased/static/img/screens/<id>.{light,dark}.png` back to
   `static/img/screens/`. Delete `unreleased/screens.json` once it is empty.
4. **Restore its help-catalog entries** in apiome-ui: move them from `UNRELEASED_GUIDE_ENTRIES` to
   `GUIDE_ENTRIES` in `apiome-ui/src/app/components/ade/help/helpCatalog.ts`
   (`apiome-ui/tests/help-catalog.test.ts` checks the API Library against `docs/`). Check
   `apiome-ui/src/app/utils/docsLinks.ts` too.
5. **Release it in the UI**: remove `<id>` from `UNRELEASED_FEATURE_IDS` in
   `apiome-ui/lib/feature-release.ts`.
6. **Re-add the links** the withdrawal took out. The pages edited were the section indexes
   (`build/`, `bring-in/`, `ship/`, `govern/` `index.mdx`), `getting-started/index.mdx`,
   `getting-started/launcher-and-home.mdx` (the coming-soon sentence and the *Register an MCP server*
   quick action), `getting-started/browse-and-export.mdx`, `build/versions.mdx`,
   `build/version-dialogs.mdx`, `build/lint-and-quality.md`, `bring-in/import-wizard.mdx`,
   `bring-in/import-a-spec.md`, `ship/mock-try-out.mdx`, `ship/export-a-spec.md`,
   `ship/export-fidelity.md`, `govern/reviews.mdx`, `govern/lint-posture.mdx`,
   `workspace/index.mdx`, `workspace/members.mdx`, `workspace/roles.mdx`, `workspace/api-keys.mdx`,
   `workspace/tenants.mdx`, `workspace/help.mdx`, and the 2026-10-07 release-notes posts for Build,
   Bring in, Ship and Govern.
   The RC6 withdrawal (`connectors` … `consumers`) also edited `build/projects.mdx`,
   `bring-in/api-library.mdx`, `bring-in/repositories.mdx`, `bring-in/index.mdx`, `ship/index.mdx`,
   `ship/published.mdx`, `ship/publish-a-version.md`, `govern/index.mdx`, `workspace/index.mdx` and
   `getting-started/index.mdx` by hand, and pointed links into withdrawn pages at their REST
   reference instead (`reference/rest/api-sources.md`, `graph.md`, `teams.md`, `owners.md`,
   `schema-registry.md`, `catalog-agents.md`, `catalog-migrations.md`, `catalog-entities.md`,
   `consumer-contracts.md`) in the format-import pages, `govern/lint-posture.mdx`,
   `govern/runtime-usage.mdx`, `ship/export-fidelity.md`, `ship/export-to-a-gateway.md`,
   `ship/sunset-timeline.mdx`, `workspace/api-keys.mdx`, `workspace/notifications.mdx`,
   `workspace/roles.mdx` and the 2026-10-17 … 2026-10-20 release-notes posts. Point them back at the
   guide page (and its anchor) that the restored feature brings back. `git log -p --follow` on any of them shows what changed;
   `grep -rn "not yet available" apiome-docs/docs` finds the placeholders.
   For `primitives`, also point the legacy-docs area rule back at the restored page:
   the `PRIMITIVE|…` entry of `AREA_PAGES` in `scripts/legacy_docs_inventory.py` (now
   `build/edit-classes-and-properties`), and the matching
   links in `docs/archive/INVENTORY.md`; `python3 -m unittest scripts/tests/test_loose_docs.py`
   fails if a rule names a page that is not on the site.
7. **Recapture its screenshots** — the route is gated, so re-open it for the run:
   `NEXT_PUBLIC_APIOME_PREVIEW_FEATURES=<id> yarn docs:screenshots -- --id <screenshot-id>` (or
   without the variable once step 5 is in the build), and update any copy that changed meanwhile.
8. **Add a release-notes post** under `release-notes/` saying the feature and its guide are back.
9. **Run `yarn docs:check`** from the repository root.
