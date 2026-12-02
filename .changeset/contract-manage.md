---
"@apiome/cli": minor
---

Saved contracts from the terminal: `apiome contract list` (the REST list's filters), `show SLUG` (settings, cases and the latest verdict per version), `push PATH…` (create or update the contract each `<slug>.contract.yaml` names; `--dry-run` prints the settings and case diff, `--message` names the revision), `pull SLUG… --out DIR` (canonical files, cases inline or each as a `$file` with `--format files`; asks before replacing a changed file), `runs SLUG` / `runs show SLUG NUMBER` (`--format junit|md|sarif`), `delete` (asks unless `--yes`) and `restore`. Pulling a contract and pushing it back changes nothing.
