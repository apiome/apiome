# Dependency advisories left open

Every critical or high advisory in a production dependency is either fixed by an upgrade or accepted
for a time in [`.github/dependency-allowlist.toml`](../../.github/dependency-allowlist.toml), with
the reason Apiome cannot be reached through it and the day the entry expires (REL-3, #8083; REL-4,
#8084). That file is the only list. The *Dependency Audit* workflow enforces it on pull requests and
every night.

How the audit works, how to run it, and who acts on an alert:
[`ci-workflow-security.mdx`](../../apiome-docs/docs/admin/ci-workflow-security.mdx#dependency-advisories).

## Why the documentation site's build tools are listed

The audit counts them as production dependencies, because `apiome-docs/package.json` lists Docusaurus
under `dependencies`. The `apiome-docs` image ships only the built HTML, served by nginx
(`apiome-docs/Dockerfile`), so none of those packages runs where a visitor can reach it.

## Better Auth

The UI stays on `better-auth` 1.6.25. The advisories against it are fixed only in 1.7.7 and 1.7.16, and
1.7 removes the plugin Apiome signs in with: `genericOAuthClient` is gone, and provider sign-in moves
from `/api/auth/oauth2/callback/:provider` to `/api/auth/callback/:provider`. Moving changes the
callback URL registered with every sign-in provider (GitHub, GitLab, Google, Microsoft and the rest), and the code that resolves accounts
and challenges two-factor after a provider sign-in, so it is its own change. Until then, the
allowlist says for each advisory why it does not reach Apiome.

## Below the bar

The audit passes low and moderate advisories. One is recorded because no fixed release exists:
`pillow` 13.0.0, [CVE-2026-137940](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) (moderate), which
comes with `fpdf2` (change-report PDF export). It crashes `ImageMath` divide or modulo on a crafted
mode-`I` image. Apiome never imports Pillow, and `fpdf2` never calls `ImageMath`.
