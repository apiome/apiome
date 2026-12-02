---
"@apiome/cli": patch
---

The `apiome contract` command list is now exported to `apiome-cli/contract-commands.json` (`scripts/export_contract_commands.py`), so the UI ↔ CLI parity ledger for Contracts (`docs/contract-parity-ledger.json`) can hold every command to a screen and every Contracts write route to a command. The Pact list shares the new `command_list` reader; no command changes.
