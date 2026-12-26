---
title: "Install the CLI"
description: "Install, upgrade or remove the apiome command with one line."
sidebar_position: 3
tags: [cli]
---

The `apiome` command line installs on Linux and macOS without the rest of the Apiome suite.

**[Download the CLI here](https://get.apiome.dev)**: `https://get.apiome.dev` serves the installer script.
Download it, then run it:

```bash
curl -fsSL https://get.apiome.dev -o get-apiome.sh
sh ./get-apiome.sh
```

Or pipe it straight to `sh`:

```bash
curl -fsSL https://get.apiome.dev | sh
```

When it finishes, run `apiome --version` to check it, then [sign it in](./sign-in-the-cli.mdx) with
`apiome login` and follow the [CLI quick-start](./cli-quickstart.md).

## What the installer does

1. Checks you are on Linux or macOS and, for a system install, that it can get root: it is root already or
   `sudo` is available. `sudo` may ask for your password.
2. Checks that you have `curl` and `git`.
3. Picks the version: the newest release, unless you [name another](#which-version-it-installs).
4. Installs [uv](https://docs.astral.sh/uv/) — the Python tool manager — if it is not there already. It
   uses one fixed version of Astral's installer and runs it only when its SHA-256 checksum matches.
5. Downloads only the CLI's folder of the Apiome repository, at that version, and prints the tag or ref
   and the commit it resolved to.
6. Installs `apiome` in its own environment. It gets its own Python 3.12+ (uv downloads one if your
   machine does not have one) and the exact dependency versions the CLI is tested with. Each downloaded
   dependency must match the hash recorded for it in the CLI's lock file. Your system Python is not
   touched.
7. Runs `apiome --version` to prove the command starts, and tells you if its folder is not on your `PATH`.

## Which version it installs

By default the installer takes the newest release: the highest `cli-vX.Y.Z` tag of the repository.
Release candidates (`cli-vX.Y.Z-rc.N`) are skipped. Work merged since that release is not installed.

To pin a version, name its tag. This is what you want in CI, so that every run gets the same build:

```bash
sh ./get-apiome.sh --version cli-v0.205.4
curl -fsSL https://get.apiome.dev | APIOME_VERSION=cli-v0.205.4 sh
```

Use the tag of a release that exists: see the repository's **Releases** page.

You can also name a branch or a commit, for example `--version main` for unreleased work. The CLI then
says which commit it was built from:

```console
$ apiome --version
apiome 0.205.4 (commit 0123456789ab)
```

If the repository has no release yet, the installer stops and says so. It never falls back to `main`
on its own.

## Where it installs

| Install | `apiome` command | Tool and its Python | Needs |
| --- | --- | --- | --- |
| **System** (default) | `/usr/bin/apiome` on Linux, `/usr/local/bin/apiome` on macOS | `/opt/apiome` | root or `sudo` |
| **User** (`--user`) | `~/.local/bin/apiome` | `~/.local/share/apiome-cli` | nothing extra |

A system install works for every user on the machine. On macOS it goes into `/usr/local/bin` because
macOS keeps `/usr/bin` read-only, even for root. To link the command somewhere else, pass
`--bin-dir`. For example, `--bin-dir /usr/local/bin` on Linux.

Use `--user` when you cannot use `sudo`, or want the CLI for yourself only:

```bash
sh ./get-apiome.sh --user
```

If the installer says `~/.local/bin` is not on your `PATH`, **open a new terminal**, or run the
`export PATH=…` line it prints.

:::tip Read before you run
The script is `apiome-cli/install.sh`
in the Apiome repository. Downloading it first, as at the top of this page, lets you read it before you
run it:

```bash
curl -fsSL https://get.apiome.dev -o get-apiome.sh
less get-apiome.sh
sh ./get-apiome.sh
```
:::

## Options

Pass options after the script name, or after `sh -s --` when you pipe it. You can set the environment
variable instead:

```bash
sh ./get-apiome.sh --version cli-v0.205.4
curl -fsSL https://get.apiome.dev | sh -s -- --user
curl -fsSL https://get.apiome.dev | APIOME_VERSION=main sh
```

| Option | Environment variable | What it does |
| --- | --- | --- |
| `--version <ref>` | `APIOME_VERSION` | Install a tag, branch or commit of the Apiome repository — a released CLI is tagged `cli-vX.Y.Z` (see [Release the CLI](../admin/release-the-cli.md)). Default: the newest release. |
| `--repo <url>` | `APIOME_REPO` | Install from another copy of the repository (an `https://` or `ssh://` URL), such as your own fork. |
| `--user` | `APIOME_USER_INSTALL=1` | Install for your user only, into `~/.local/bin`, without `sudo`. |
| `--bin-dir <dir>` | `APIOME_BIN_DIR` | Where a system install puts the `apiome` command. Default: `/usr/bin`, or `/usr/local/bin` on macOS. |
| `--no-modify-path` | `APIOME_NO_MODIFY_PATH=1` | Stop the uv installer from adding its folder to your shell profile. |
| `--uninstall` | — | Remove the `apiome` command. Add `--user` to remove a user install. |
| `-h`, `--help` | — | Show the options. |

## Upgrade

Run the installer again, with the same `--user` or `--bin-dir` you installed with. It replaces the
installed version with the one you ask for (the newest release unless you pass `--version`). If the new
version fails to install, the old one keeps working. If you pass a different `--bin-dir`, the `apiome`
command in the earlier folder is removed.

An install made by an earlier installer, as a uv tool, is replaced by the new layout on the next run.

## Uninstall

```bash
sh ./get-apiome.sh --uninstall           # a system install
sh ./get-apiome.sh --uninstall --user    # a user install
```

A system uninstall removes the `apiome` command and `/opt/apiome`. Either way, uv stays in place. To
remove uv too, run `uv self uninstall`.

## Install without the script

If you already use uv, you can install the CLI directly, for your user:

```bash
uv tool install --python 3.12 "apiome-cli @ git+https://github.com/apiome/apiome#subdirectory=apiome-cli"
```

This installs the repository's `main` branch with the newest dependency versions the CLI allows,
without hash checks. Prefer the installer when you can.

To work on the CLI itself, clone the repository and use it from source — see the
[CLI quick-start](./cli-quickstart.md#from-a-clone-of-the-repository).

## Troubleshooting

| You see | What to do |
| --- | --- |
| `A system install needs root, and sudo is not available` | Run the installer as root, or install for your user with `--user`. |
| `git is required` | Install git (`sudo apt install git`, or `xcode-select --install` on macOS) and run the installer again. |
| `Windows is not supported by this installer` | Run it inside [WSL](https://learn.microsoft.com/windows/wsl/install), or install uv on Windows and use the `uv tool install` line above. |
| `No cli-vX.Y.Z release is tagged` | No release is published yet. To install unreleased work, pass `--version main`. |
| `The uv installer … does not match its pinned checksum` | Nothing was run. Download the installer again; if it still fails, install uv yourself and rerun, and report it. |
| `sha256sum or shasum is needed` | Install one of them, or install uv yourself and rerun. |
| `has no uv.lock` or `Installation failed` after a `Hash mismatch` | A dependency could not be verified, so it was not installed. Check any package mirror you use, then rerun. |
| `Could not fetch '…'` | The `--version` you passed is not a tag, branch or commit of the repository. |
| `There is no system install in /opt/apiome` | You installed with `--user`; uninstall with `--uninstall --user`. |
| `apiome: command not found` after installing | Open a new terminal, or add the folder the installer named to your `PATH`. |
| `apiome was installed but does not start` | Report it with the output the installer printed. |
