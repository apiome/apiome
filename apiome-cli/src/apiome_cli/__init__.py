"""Apiome command-line client."""

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _package_version

from apiome_cli._build_info import COMMIT

#: Fallback used only when the package is not installed (a source checkout run
#: straight off ``src`` without ``uv sync``). Every installed invocation reads the
#: real distribution metadata instead.
_FALLBACK_VERSION = "0.0.0+unknown"

try:
    # Single source of truth: ``--version`` must never disagree with the package it
    # came from. Hard-coding the string here let it drift five minor versions behind
    # pyproject.toml, which is exactly the failure this avoids.
    __version__ = _package_version("apiome-cli")
except PackageNotFoundError:  # pragma: no cover - only in an uninstalled checkout
    __version__ = _FALLBACK_VERSION



def version_label() -> str:
    """What ``apiome --version`` shows after the program name.

    Returns:
        The package version, followed by the commit it was built from when ``install.sh``
        installed something other than a release tag.
    """
    if not COMMIT:
        return __version__
    return f"{__version__} (commit {COMMIT[:12]})"


__all__ = ["__version__", "version_label"]
