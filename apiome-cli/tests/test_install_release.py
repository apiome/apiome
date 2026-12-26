"""What ``install.sh`` installs and how it verifies it (#7675).

The whole script runs, for a ``--user`` install, against a local git repository standing in for
GitHub (git's ``url.<path>.insteadOf``) and a stub ``uv`` that records its calls. A system install runs a copy of
the script whose ``/opt/apiome`` is a folder of the sandbox. Nothing touches the network, and
nothing is written outside ``tmp_path``.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "install.sh"
SH = shutil.which("sh")
GIT = shutil.which("git")
REPO_URL = "https://apiome.invalid/apiome"

pytestmark = pytest.mark.skipif(
    SH is None or GIT is None, reason="sh and git are required"
)

# Records every call; `venv` and `pip install` leave behind what the real ones would.
STUB_UV = r"""#!/bin/sh
echo "$*" >>"$STUB_LOG"
for last; do :; done
case "$1 ${2:-}" in
  "--version "*) echo "uv 0.0.0" ;;
  "tool dir")
    if [ "${3:-}" = "--bin" ]; then echo "$HOME/.local/bin"
    else echo "$HOME/.local/share/uv/tools"; fi ;;
  "tool uninstall") rm -rf "$HOME/.local/share/uv/tools/apiome-cli" ;;
  "export "*)
    while [ "$1" != "-o" ]; do shift; done
    echo "dep==1.0 --hash=sha256:abc" >"$2" ;;
  "venv "*) mkdir -p "$last/bin" ;;
  "pip install")
    env_bin="${4%/python}"
    case "$*" in
      *--require-hashes*) [ -z "${STUB_BAD_HASH:-}" ] || exit 1 ;;
      *--no-deps*)
        cp "$last/src/apiome_cli/_build_info.py" "$env_bin/../build_info"
        printf '#!/bin/sh\necho "apiome 1.0"\n' >"$env_bin/apiome"
        chmod +x "$env_bin/apiome" ;;
    esac ;;
esac
"""


@dataclass
class Sandbox:
    """A throwaway machine: a home folder, stub commands and a fake GitHub repository."""

    root: Path

    @property
    def home(self) -> Path:
        return self.root / "home"

    @property
    def app_home(self) -> Path:
        return self.home / ".local" / "share" / "apiome-cli"

    @property
    def command(self) -> Path:
        return self.home / ".local" / "bin" / "apiome"

    @property
    def stubs(self) -> Path:
        return self.root / "stubs"

    @property
    def calls(self) -> str:
        log = self.root / "uv.log"
        return log.read_text(encoding="utf-8") if log.exists() else ""

    def envs(self) -> list[Path]:
        return sorted(self.app_home.glob("env.*"))

    def stamped_commit(self) -> str:
        """The ``_build_info.py`` of the source the installed CLI was built from."""
        return (self.envs()[0] / "build_info").read_text(encoding="utf-8")

    def stub(self, name: str, text: str) -> None:
        path = self.stubs / name
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)

    def git(self, *args: str) -> str:
        """Run git in the fake repository and return its output."""
        result = subprocess.run(
            [
                GIT,
                "-C",
                str(self.root / "repo"),
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@example.invalid",
                "-c",
                "commit.gpgsign=false",
                "-c",
                "tag.gpgsign=false",
                *args,
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout.strip()

    def commit(self, name: str, *, lock: bool = True) -> str:
        """Commit an installable ``apiome-cli/`` folder and return the commit's hash."""
        cli = self.root / "repo" / "apiome-cli"
        (cli / "src" / "apiome_cli").mkdir(parents=True, exist_ok=True)
        (cli / "src" / "apiome_cli" / "_build_info.py").write_text('COMMIT = ""\n')
        (cli / "pyproject.toml").write_text(f"# {name}\n")
        if lock:
            (cli / "uv.lock").write_text("# lock\n")
        else:
            (cli / "uv.lock").unlink(missing_ok=True)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", name)
        return self.git("rev-parse", "HEAD")

    def install(
        self, *args: str, path: str | None = None, **env: str
    ) -> subprocess.CompletedProcess[str]:
        """Run the installer with ``--user`` and the given options and environment."""
        return self._run(SCRIPT, "--user", *args, path=path, **env)

    @property
    def system_home(self) -> Path:
        return self.root / "opt" / "apiome"

    def system_install(
        self, *args: str, path: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        """Run a system install as "root", with ``/opt/apiome`` moved into the sandbox."""
        text = SCRIPT.read_text(encoding="utf-8")
        pinned = 'APIOME_SYSTEM_HOME="/opt/apiome"'
        # Without the redirect the script would write to, and remove, the real folder.
        assert pinned in text
        script = self.root / "install-system.sh"
        script.write_text(
            text.replace(pinned, f'APIOME_SYSTEM_HOME="{self.system_home}"'),
            encoding="utf-8",
        )
        self.stub("id", "#!/bin/sh\necho 0\n")
        return self._run(script, *args, path=path)

    def _run(
        self, script: Path, *args: str, path: str | None = None, **env: str
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [SH, str(script), "--repo", REPO_URL, *args],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            env={
                "PATH": path or f"{self.stubs}{os.pathsep}{os.environ['PATH']}",
                "HOME": str(self.home),
                "TMPDIR": str(self.root),
                "NO_COLOR": "1",
                "STUB_LOG": str(self.root / "uv.log"),
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": f"url.{self.root / 'repo'}.insteadOf",
                "GIT_CONFIG_VALUE_0": REPO_URL,
                **env,
            },
        )


@pytest.fixture
def box(tmp_path: Path) -> Sandbox:
    """A sandbox whose repository has releases, a pre-release and newer work on ``main``."""
    sandbox = Sandbox(tmp_path)
    for folder in (sandbox.home, sandbox.stubs, tmp_path / "repo"):
        folder.mkdir()
    sandbox.stub("uv", STUB_UV)
    sandbox.git("init", "-q", "-b", "main")
    sandbox.commit("nine")
    sandbox.git("tag", "cli-v0.9.0")
    sandbox.commit("ten")
    sandbox.git("tag", "-a", "cli-v0.10.0", "-m", "ten")
    sandbox.commit("candidate")
    sandbox.git("tag", "cli-v0.11.0-rc.0")
    sandbox.git("tag", "RC9")
    sandbox.commit("unreleased")
    return sandbox


def test_the_default_is_the_newest_release_not_main(box: Sandbox) -> None:
    result = box.install()

    assert result.returncode == 0, result.stderr
    released = box.git("rev-parse", "cli-v0.10.0^{commit}")
    assert f"Resolved cli-v0.10.0 to commit {released}" in result.stdout
    assert box.command.is_symlink()
    # A release is identified by its version number: nothing is stamped.
    assert box.stamped_commit() == 'COMMIT = ""\n'


@pytest.mark.parametrize("ref", ["main", "RC9"])
def test_anything_but_a_release_tag_records_its_commit(box: Sandbox, ref: str) -> None:
    result = box.install("--version", ref)

    assert result.returncode == 0, result.stderr
    commit = box.git("rev-parse", ref)
    assert f"Resolved {ref} to commit {commit}" in result.stdout
    assert box.stamped_commit() == f'COMMIT = "{commit}"\n'


@pytest.mark.parametrize("ref", ["cli-v0.9.0", "refs/tags/cli-v0.9.0"])
def test_a_release_can_be_pinned(box: Sandbox, ref: str) -> None:
    result = box.install(APIOME_VERSION=ref)

    assert result.returncode == 0, result.stderr
    commit = box.git("rev-parse", "cli-v0.9.0")
    assert f"Resolved cli-v0.9.0 to commit {commit}" in result.stdout
    assert box.stamped_commit() == 'COMMIT = ""\n'


def test_no_release_stops_instead_of_installing_main(box: Sandbox) -> None:
    box.git("tag", "-d", "cli-v0.9.0", "cli-v0.10.0", "cli-v0.11.0-rc.0")

    result = box.install()

    assert result.returncode == 1
    assert "No cli-vX.Y.Z release" in result.stderr
    assert "--version main" in result.stderr
    assert box.calls == ""


def test_dependencies_are_installed_with_their_hashes(box: Sandbox) -> None:
    result = box.install()

    assert result.returncode == 0, result.stderr
    calls = box.calls.splitlines()
    export = next(line for line in calls if line.startswith("export "))
    assert "--no-hashes" not in export
    hashed = next(line for line in calls if "--require-hashes" in line)
    project = next(line for line in calls if "--no-deps" in line)
    assert calls.index(hashed) < calls.index(project)
    # `uv tool install` never checks hashes, so it must not be what installs.
    assert not any(line.startswith("tool install") for line in calls)


def test_a_hash_mismatch_keeps_the_previous_install(box: Sandbox) -> None:
    assert box.install().returncode == 0
    before = os.readlink(box.command)

    result = box.install("--version", "main", STUB_BAD_HASH="1")

    assert result.returncode == 1
    assert "Installation failed" in result.stderr
    assert os.readlink(box.command) == before
    assert len(box.envs()) == 1


def test_a_source_without_a_lockfile_is_refused(box: Sandbox) -> None:
    box.commit("unlocked", lock=False)

    result = box.install("--version", "main")

    assert result.returncode == 1
    assert "uv.lock" in result.stderr
    assert "pip install" not in box.calls


def test_an_upgrade_replaces_the_old_environment_and_uv_tool(box: Sandbox) -> None:
    assert box.install("--version", "cli-v0.9.0").returncode == 0
    (box.home / ".local" / "share" / "uv" / "tools" / "apiome-cli").mkdir(parents=True)
    first = box.envs()

    result = box.install()

    assert result.returncode == 0, result.stderr
    assert "tool uninstall apiome-cli" in box.calls
    assert len(box.envs()) == 1 and box.envs() != first
    assert os.readlink(box.command).startswith(str(box.envs()[0]))


def test_uninstall_removes_the_command_and_its_environment(box: Sandbox) -> None:
    assert box.install().returncode == 0

    result = box.install("--uninstall")

    assert result.returncode == 0, result.stderr
    assert not box.command.is_symlink()
    assert not box.app_home.exists()
    again = box.install("--uninstall")
    assert again.returncode == 1
    assert "does not appear to be installed" in again.stderr


@pytest.mark.parametrize("suffix", ["", "/"])
def test_another_bin_dir_leaves_no_dangling_command(box: Sandbox, suffix: str) -> None:
    first, second = box.root / "bin-one", box.root / "bin-two"
    assert box.system_install("--bin-dir", str(first)).returncode == 0

    result = box.system_install("--bin-dir", f"{second}{suffix}")

    assert result.returncode == 0, result.stderr
    assert not (first / "apiome").is_symlink()
    assert (second / "apiome").exists()
    # The same folder spelled another way must not remove the command just linked.
    again = box.system_install("--bin-dir", f"{second}/")
    assert again.returncode == 0, again.stderr
    assert (second / "apiome").exists()


def test_uninstalling_an_old_layout_without_uv_removes_the_command(
    box: Sandbox,
) -> None:
    tool_bin = box.system_home / "tools" / "apiome-cli" / "bin"
    tool_bin.mkdir(parents=True)
    (tool_bin / "apiome").write_text("#!/bin/sh\n", encoding="utf-8")
    command = box.root / "bin" / "apiome"
    command.parent.mkdir()
    command.symlink_to(tool_bin / "apiome")
    (box.stubs / "uv").unlink()

    result = box.system_install(
        "--uninstall",
        "--bin-dir",
        str(command.parent),
        path=f"{box.stubs}{os.pathsep}/usr/bin{os.pathsep}/bin",
    )

    assert result.returncode == 0, result.stderr
    assert not command.is_symlink()
    assert not box.system_home.exists()


def _without_uv(box: Sandbox, checksum: str) -> subprocess.CompletedProcess[str]:
    """Install on a machine with no uv, where the downloaded installer hashes to ``checksum``."""
    (box.stubs / "uv").unlink()
    box.stub(
        "curl",
        '#!/bin/sh\nwhile [ "$1" != "-o" ]; do shift; done\n'
        f'echo ": >\'{box.root}/installer-ran\'" >"$2"\n',
    )
    box.stub("sha256sum", f'#!/bin/sh\necho "{checksum}  $1"\n')
    return box.install(path=f"{box.stubs}{os.pathsep}/usr/bin{os.pathsep}/bin")


def _pinned(name: str) -> str:
    """The value the script assigns to the constant ``name``."""
    text = SCRIPT.read_text(encoding="utf-8")
    return text.split(f'\n{name}="', 1)[1].split('"', 1)[0]


def test_an_unexpected_uv_installer_is_not_run(box: Sandbox) -> None:
    result = _without_uv(box, "0" * 64)

    assert result.returncode == 1
    assert "does not match its pinned checksum" in result.stderr
    assert not (box.root / "installer-ran").exists()


def test_the_pinned_uv_installer_is_run(box: Sandbox) -> None:
    assert "${UV_VERSION}" in _pinned("UV_INSTALLER_URL")
    assert len(_pinned("UV_INSTALLER_SHA256")) == 64

    _without_uv(box, _pinned("UV_INSTALLER_SHA256"))

    assert (box.root / "installer-ran").exists()
