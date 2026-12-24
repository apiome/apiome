# Dependency advisories left open

The production dependencies are audited before a release, and every critical or high advisory is
either fixed by an upgrade or written down here with the reason Apiome cannot reach it (REL-3, #8083).
A row leaves this page when the package is upgraded past the advisory.

Last audited: **2026-12-24**.

## How to audit

From the repository root, with Yarn 4 (the version `package.json` names in `packageManager`) and
[`uv`](https://docs.astral.sh/uv/):

```bash
# Node: every workspace, production dependencies only
yarn npm audit --all --recursive --environment production

# Python: what each image installs, read from its lockfile
uv export --project apiome-rest --frozen --no-dev --no-hashes --no-emit-project --no-emit-local -o /tmp/rest.txt
pip-audit --no-deps --disable-pip -r /tmp/rest.txt
```

Repeat the Python pair for `apiome-mcp`, `apiome-mock` and `apiome-cli`.

## Node (yarn.lock)

`yarn npm audit --environment production` counts the documentation site's build tools as production
dependencies, because `apiome-docs/package.json` lists Docusaurus under `dependencies`. The
`apiome-docs` image ships only the built HTML, served by nginx (`apiome-docs/Dockerfile`), so none of
those packages runs where a visitor can reach it.

| Package | Locked | Severity | Comes from | Why Apiome cannot reach it |
|---|---|---|---|---|
| `better-auth` | 1.6.25 | critical, high | `apiome-ui` (sign-in) | See [Better Auth](#better-auth) below. |
| `tinypool` | 1.1.1 | critical | `@docusaurus/core`, `vitest` | Runs worker threads while the docs site builds, and in the test runner, with options written in their own code. It is not in any image Apiome serves from. |
| `websocket-driver` | 0.7.5 | critical | `sockjs` ← `webpack-dev-server` ← `@docusaurus/core` | Only `docusaurus start`, the local preview server, opens this socket. The docs image serves static files. |
| `domutils` | 2.8.0, 3.2.2 | high | `cheerio`, `css-select` ← Docusaurus build plugins | Parses the docs site's own pages and CSS at build time. No visitor input reaches it. |
| `parse5` | 7.3.0 | high | `cheerio` ← Docusaurus search plugin; `jsdom` (tests) | The docs build parses the docs site's own pages; `jsdom` runs only in tests. The app's Markdown renderer (`rehype-raw` → `hast-util-raw` 9.2.2) uses parse5 8.1.1, which is fixed. |
| `serialize-javascript` | 6.0.2 | high | `copy-webpack-plugin`, `css-minimizer-webpack-plugin` ← Docusaurus | Serializes webpack options at build time. No visitor input reaches it. |
| `tar` | 7.5.24 | high | `node-gyp` | Unpacks the Node.js headers while native modules (`bcrypt`) compile during `yarn install`. Never runs in a served image, and reads only nodejs.org's own archive. |

### Better Auth

The UI stays on `better-auth` 1.6.25. The advisories against it are fixed only in 1.7.7 and 1.7.16, and
1.7 removes the plugin Apiome signs in with: `genericOAuthClient` is gone, and provider sign-in moves
from `/api/auth/oauth2/callback/:provider` to `/api/auth/callback/:provider`. Moving changes the
callback URL registered with every sign-in provider (GitHub, GitLab, Google, Microsoft and the rest), and the code that resolves accounts
and challenges two-factor after a provider sign-in, so it is its own change. Until then:

| Advisory | Severity | Why Apiome is not affected |
|---|---|---|
| [GHSA-965c-763c-88jm](https://github.com/advisories/GHSA-965c-763c-88jm): OAuth state used as a Magic Link | critical | Needs the Magic Link plugin, which Apiome does not enable (`apiome-ui/lib/auth/auth.ts`). |
| [GHSA-r4xp-prcw-77qf](https://github.com/advisories/GHSA-r4xp-prcw-77qf): OAuth Proxy sign-in as another user | high | Needs the OAuth Proxy plugin, which Apiome does not enable. |
| [GHSA-q84f-53jg-9ppm](https://github.com/advisories/GHSA-q84f-53jg-9ppm): device login approval | high | Needs the device authorization plugin, which Apiome does not enable. |
| [GHSA-q747-mqgr-4gh7](https://github.com/advisories/GHSA-q747-mqgr-4gh7): phone numbers claimed before they are verified | high | The attack ends in a sign-in by phone, and Apiome turns phone sign-in and phone password reset off (`DISABLED_PHONE_NUMBER_PATHS`). Apiome also refuses any request outside the verify step that sets a phone number (`phone-number-guard.ts`), and the profile Apiome builds from a provider sign-in (`getUserInfo` in `better-auth-oauth-providers.ts`) has no phone number. |
| [GHSA-44jh-23m7-hpcf](https://github.com/advisories/GHSA-44jh-23m7-hpcf): concurrent requests can exceed rate limits | low | Below the bar for this page; it goes away with the upgrade. |

## Python (uv.lock)

`apiome-rest`, `apiome-mcp`, `apiome-mock` and `apiome-cli` have no critical or high advisory left.

| Package | Locked | Severity | Comes from | Why Apiome cannot reach it |
|---|---|---|---|---|
| `pillow` | 13.0.0 | moderate, no fix released | `fpdf2` (change-report PDF export) | [CVE-2026-137940](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) crashes `ImageMath` divide or modulo on a crafted mode-`I` image. Apiome never imports Pillow, and `fpdf2` never calls `ImageMath`. |
