"""Single-threaded launcher that sandboxes one tool, then becomes it — REL-14 (#8104).

:mod:`app.toolchain_runner` starts a constrained tool as::

    python -I -S toolchain_launcher.py '<LaunchSpec as JSON>' <tool> <args…>

The launcher applies the resource limits, moves itself into an empty network namespace and
``exec``\\ s the tool, which keeps its PID, pipes, working directory and environment.

Why not a ``preexec_fn``: with one, CPython runs every ``os.register_at_fork`` hook in the forked
child first, and a hook may start a thread (OpenTelemetry's batch processor does, even one that has
been shut down). ``unshare(CLONE_NEWUSER)`` answers ``EINVAL`` to a process with more than one
thread, so whether a tool could be isolated depended on whether that thread had ended yet. A fresh
interpreter has one thread, whatever the service that started it runs.

This file runs as a script without ``site-packages``: **import only the standard library here**.

``python -m app.toolchain_launcher --check`` tries the isolation and starts no tool: it prints one
line and exits 0 when the host can run the converters, 1 when it cannot.
"""

from __future__ import annotations

import errno
import json
import os
import sys
import time
from dataclasses import asdict, dataclass
from typing import Dict, List, NoReturn, Optional, Tuple

# Linux ``unshare`` flags. One call with both creates a user namespace (which permits an
# unprivileged process to create the other) and a network namespace with only a *down* loopback:
# no route to anything off-box.
_CLONE_NEWUSER = 0x10000000
_CLONE_NEWNET = 0x40000000

# ``unshare`` failures that pass by themselves, so they are retried before isolation is given
# up: the kernel is short of memory for the new namespace (``ENOMEM``), is asked to try again
# (``EAGAIN``, ``EINTR``), or the per-user namespace count is at its limit (``ENOSPC``) — the
# kernel frees a finished tool's namespaces a moment *after* the tool exits, so a busy host
# that runs many tools back to back can briefly sit at the limit. Any other error (``EPERM``:
# unprivileged user namespaces are turned off) is a property of the host and is not retried.
_TRANSIENT_UNSHARE_ERRNOS = frozenset({errno.ENOMEM, errno.EAGAIN, errno.EINTR, errno.ENOSPC})

# Pauses between the attempts, in seconds: 0.35 s in all, well under any tool's timeout.
_UNSHARE_RETRY_DELAYS_SECONDS: Tuple[float, ...] = (0.05, 0.1, 0.2)

# What to change on the host, by the errno ``unshare`` failed with.
_REFUSED_ADVICE = (
    "this host refuses unprivileged user namespaces: set sysctl "
    "kernel.apparmor_restrict_unprivileged_userns=0 (Ubuntu) or kernel.unprivileged_userns_clone=1 "
    "(Debian); in a container, also use a seccomp profile that allows unshare"
)
_LIMIT_ADVICE = (
    "this host is at its namespace limit: raise sysctl user.max_user_namespaces and "
    "user.max_net_namespaces"
)
_KERNEL_ADVICE = "this kernel has no user or network namespaces (CONFIG_USER_NS, CONFIG_NET_NS)"
_ADVICE_BY_ERRNO: Dict[int, str] = {
    errno.EPERM: _REFUSED_ADVICE,
    errno.EACCES: _REFUSED_ADVICE,
    errno.ENOSPC: _LIMIT_ADVICE,
    errno.EUSERS: _LIMIT_ADVICE,
    errno.EINVAL: _KERNEL_ADVICE,
    errno.ENOSYS: _KERNEL_ADVICE,
}

# The longest reason reported to the parent, in characters (the report is one pipe write).
_MAX_REASON_CHARS = 600

# Which part of the launch a :class:`LaunchFailure` is about.
STAGE_SANDBOX = "sandbox"
STAGE_EXEC = "exec"

# The launcher's exit status when it could not start the tool (a shell's "cannot execute").
EXIT_NOT_STARTED = 126


@dataclass(frozen=True)
class LaunchSpec:
    """What the launcher does before it becomes the tool.

    Attributes:
        rlimits: ``(resource, soft, hard)`` for each ``setrlimit`` call.
        isolate_network: Whether to move into an empty network namespace.
        strict: Refuse to start the tool when the network cannot be isolated; otherwise start
            it anyway.
        report_fd: The inherited write end of the pipe a :class:`LaunchFailure` is written to.
        lc_ctype: The tool's ``LC_CTYPE``, or ``None`` when it has none. Python may set the
            variable in its own environment at startup (PEP 538); the launcher puts it back.
    """

    rlimits: List[Tuple[int, int, int]]
    isolate_network: bool
    strict: bool
    report_fd: int
    lc_ctype: Optional[str] = None

    def to_json(self) -> str:
        """The spec as the launcher's first argument."""
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, text: str) -> "LaunchSpec":
        """Read a spec written by :meth:`to_json`."""
        return cls(**json.loads(text))


@dataclass(frozen=True)
class LaunchFailure:
    """Why the launcher did not become the tool.

    Attributes:
        stage: :data:`STAGE_SANDBOX` (isolation refused) or :data:`STAGE_EXEC` (the tool's
            executable could not be started).
        reason: What failed, for a person.
        errno: The system error number, when there is one.
    """

    stage: str
    reason: str
    errno: Optional[int] = None


def _reset_resource_signals() -> None:
    """Give the resource-limit signals (and ``SIGPIPE``) their default, terminating disposition.

    Python ignores ``SIGXFSZ`` and ``SIGPIPE`` at startup, and an ignored signal stays ignored
    across ``exec``: without this a breach of the file-size limit would not kill the tool.
    """
    import signal

    for name in ("SIGXCPU", "SIGXFSZ", "SIGPIPE"):
        sig = getattr(signal, name, None)
        if sig is not None:
            signal.signal(sig, signal.SIG_DFL)


def _apply_rlimits(rlimits: List[Tuple[int, int, int]]) -> None:
    """Apply each limit; one this kernel does not support must not stop the others."""
    if not rlimits:
        return
    import resource

    for res, soft, hard in rlimits:
        try:
            resource.setrlimit(res, (soft, hard))
        except (ValueError, OSError):
            pass


def _unshare_network() -> None:
    """Move this process into a fresh user namespace and an empty network namespace.

    Raises:
        OSError: ``unshare`` is unavailable, or the kernel refused.
    """
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    if not hasattr(libc, "unshare"):
        raise OSError("unshare() is not available on this platform")
    if libc.unshare(_CLONE_NEWUSER | _CLONE_NEWNET) != 0:
        code = ctypes.get_errno()
        raise OSError(code, f"unshare(CLONE_NEWUSER|CLONE_NEWNET) failed: {os.strerror(code)}")


def _unshare_network_with_retry() -> None:
    """Isolate the network, retrying a failure that passes by itself.

    Raises:
        OSError: the last failure, when the attempts are used up or the error is not one of
            :data:`_TRANSIENT_UNSHARE_ERRNOS`.
    """
    for delay in _UNSHARE_RETRY_DELAYS_SECONDS:
        try:
            _unshare_network()
            return
        except OSError as exc:
            if exc.errno not in _TRANSIENT_UNSHARE_ERRNOS:
                raise
        time.sleep(delay)
    _unshare_network()


def _isolation_failure_reason(exc: OSError) -> str:
    """One line that says what failed and, when known, which host setting to change."""
    reason = f"could not isolate tool network namespace: {exc}"
    advice = _ADVICE_BY_ERRNO.get(exc.errno) if exc.errno is not None else None
    return f"{reason} ({advice})" if advice else reason


def _give_up(report_fd: int, failure: LaunchFailure) -> NoReturn:
    """Report why the tool was not started, and exit."""
    short = LaunchFailure(failure.stage, failure.reason[:_MAX_REASON_CHARS], failure.errno)
    try:
        os.write(report_fd, json.dumps(asdict(short)).encode("ascii"))
    except OSError:
        pass
    os._exit(EXIT_NOT_STARTED)


def launch(spec: LaunchSpec, argv: List[str]) -> NoReturn:
    """Apply ``spec`` to this process, then become ``argv``. Never returns."""
    # Close-on-exec: the tool must not be able to write a report of its own.
    os.set_inheritable(spec.report_fd, False)
    if spec.lc_ctype is None:
        os.environ.pop("LC_CTYPE", None)
    else:
        os.environ["LC_CTYPE"] = spec.lc_ctype
    _reset_resource_signals()
    _apply_rlimits(spec.rlimits)
    if spec.isolate_network:
        try:
            _unshare_network_with_retry()
        except OSError as exc:
            if spec.strict:
                # Fail closed: never start the tool with a network we could not remove.
                _give_up(
                    spec.report_fd,
                    LaunchFailure(STAGE_SANDBOX, _isolation_failure_reason(exc), exc.errno),
                )
    try:
        os.execvp(argv[0], argv)
    except OSError as exc:
        _give_up(spec.report_fd, LaunchFailure(STAGE_EXEC, exc.strerror or str(exc), exc.errno))


def check() -> int:
    """Try the isolation without starting a tool; print one line.

    Returns:
        The exit status: 0 when this host can isolate a tool, 1 when it cannot.
    """
    try:
        _unshare_network_with_retry()
    except OSError as exc:
        print(f"Converter sandbox unavailable: {_isolation_failure_reason(exc)}", file=sys.stderr)
        return 1
    print("Converter sandbox available: tools run in their own network namespace.")
    return 0


def main(args: List[str]) -> int:
    """Run the launcher with its command-line arguments (without the program name)."""
    if args == ["--check"]:
        return check()
    if len(args) < 2:
        print("usage: toolchain_launcher.py --check | <spec-json> <tool> [args…]", file=sys.stderr)
        return 2
    launch(LaunchSpec.from_json(args[0]), args[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
