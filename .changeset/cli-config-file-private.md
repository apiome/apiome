---
"@apiome/cli": patch
---

The saved credentials file is now private and safe to rewrite. `apiome login` and `apiome config set/unset` create `~/.config/apiome` with mode 0700 and replace `config.toml` atomically with mode 0600 (a file that was readable by others is tightened, with a one-time warning), so an interrupted write no longer loses your settings. Keys, comments and tables you added by hand are kept instead of being dropped. `apiome config set api-key|session-token` takes `--from-file PATH` (or `-` for stdin) so a secret stays out of shell history, and `--api-key-file` no longer reads a whole oversized file or crashes on a non-UTF-8 one.
