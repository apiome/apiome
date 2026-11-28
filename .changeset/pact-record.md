---
"@apiome/cli": minor
---

`apiome pact record --mock <project>/<version> --consumer … [--consumer-app-version …] [--matching exact|type|spec] [--publish] -- <command>` runs a test command against the hosted mock with `APIOME_MOCK_URL`, `APIOME_MOCK_CAPTURE_HEADER` and `APIOME_MOCK_CAPTURE` in its environment (and `APIOME_MOCK_CAPTURE_URL` with `--capture-url`), waits for the mock to store the calls, writes the pact to `pacts/<consumer>-<provider>.json` and, with `--publish` and a passing command, publishes it. The version defaults to the commit and the branch to the CI's or git's. It exits with the command's own code when it failed, and 1 when nothing was recorded or the generation or publish was refused.
