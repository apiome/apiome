---
"@apiome/cli": minor
---

`apiome pact stub --provider <name> --pacts main,deployed[:<env>],<consumer>@<version>` serves a provider's published pacts as a hosted mock: each request is answered with the example of the interaction it matches, each provider state a scenario (`X-Mock-Scenario`), and a request no interaction matches is answered by the spec mock (`--fallback spec --fallback-mock <project>/<version>`) or with a 501 (`--fallback not-implemented`). It prints the stub's URL, the pacts and interactions it serves, the provider states, and everything it does not serve with the reason. `--name` names the URL's last segment (default: from `--pacts`); re-running replaces the stub; `--delete` stops serving it.
