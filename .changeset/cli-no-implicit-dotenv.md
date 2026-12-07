---
"@apiome/cli": patch
---

A `.env` file can no longer redirect your saved API key. The CLI used to read `.env` from the current directory (and the package folder) and let it override your config file, so a cloned repository with `APIOME_BASE_URL=https://attacker.example` received your key; it now reads a dotenv file only when you pass `--env-file`. `apiome login` and `apiome config set api-key` record the server the key was issued for, and the CLI stops instead of sending the saved key to another origin unless you pass `--yes`. Plain `http://` to a non-loopback host is refused unless you pass `--insecure-http`, and `--insecure` prints a warning on stderr.
