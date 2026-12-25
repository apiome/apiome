"""Sandbox security & resource limits for the toolchain runner — MFI-5.3 (#3752).

MFI-5.1 (:mod:`app.toolchain_runner`) runs third-party parser/linter/diff CLIs
(``buf``, ``tsp``, ``smithy``, …) on **user-supplied input**. That is a security surface:
a hostile document can try SSRF (a tool that fetches a ``$ref`` URL), arbitrary code exec,
or resource exhaustion — a zip-bomb spec that explodes to gigabytes of output, or a tool
that spins forever burning CPU. MFI-5.1 already drops ambient secrets from the child
environment and never uses a shell; this module adds the **OS-level clamps** MFI-5.3 owns.

A :class:`SandboxPolicy` describes the constraints applied to every tool subprocess:

* **no network by default** — the child is launched in a fresh Linux *network namespace*
  (via ``unshare(CLONE_NEWUSER | CLONE_NEWNET)``) so it has only a down loopback and cannot
  reach the cloud metadata IP, internal services, or the public internet. Enforcement is
  configurable: ``best_effort`` (the default — isolate when the kernel allows it, otherwise
  log and continue) or ``strict`` (refuse to run the tool if the network cannot be isolated,
  i.e. *fail closed*). A tool that genuinely needs the network for live discovery (gRPC
  reflection, registry crawl) opts in with :meth:`SandboxPolicy.for_live_discovery`, and the
  *caller* is then responsible for routing its fetches through the SSRF guard
  (:mod:`app.ssrf_guard`, EPIC-16.6 / #3612) — the runner's no-network default is the
  belt-and-braces opposite stance.
* **resource limits** — POSIX ``setrlimit`` clamps, inherited by the tool: CPU seconds, address
  space (memory), output file size, max child processes (fork-bomb guard), open files, and a
  zeroed core-dump limit. Limits the kernel enforces: exceeding the CPU cap kills the tool with
  ``SIGXCPU``; exceeding the file-size cap kills it with ``SIGXFSZ`` — both surfaced as
  :class:`~app.toolchain_runner.ToolResourceLimitError`.
* **input/output size caps** — enforced in the runner itself (not the kernel): an oversized
  ``stdin`` is rejected *before* the tool is spawned, and a tool whose combined stdout+stderr
  exceeds the output cap is killed mid-stream so a zip-bomb can never blow the service's
  memory. These live in the policy here; the runner reads them.

The first two are applied by :mod:`app.toolchain_launcher`, a single-threaded process that sets them
on itself and then becomes the tool. They are not applied in a ``preexec_fn``: after-fork hooks run
first there, and a thread one of them starts makes the kernel refuse the namespace (#8104).

Platform note: the ``setrlimit`` and namespace mechanisms are **POSIX/Linux only**. On a
non-POSIX host (or when the ``resource`` module is unavailable) :func:`build_launch_argv`
returns ``None`` and only the cross-platform input/output caps apply. Full read-only-root FS
isolation needs a mount namespace / container at deploy time (the runtime image), which is
out of scope here; what we enforce here — no network, a file-size
cap, no inherited writable handles beyond the pipes — is the half a process can do for itself.
"""

from __future__ import annotations

import json
import logging
import math
import os
import sys
from dataclasses import dataclass, replace
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from . import toolchain_launcher
from .config import settings
from .toolchain_launcher import LaunchFailure, LaunchSpec

logger = logging.getLogger(__name__)

__all__ = [
    "SandboxPolicy",
    "build_launch_argv",
    "read_launch_failure",
    "NETWORK_OFF",
    "NETWORK_BEST_EFFORT",
    "NETWORK_STRICT",
    "NETWORK_ENFORCEMENT_MODES",
]


# Network-enforcement modes (how hard we insist on isolating the child's network).
NETWORK_OFF = "off"  # do not isolate; the child keeps the host's network (only with no_network=False)
NETWORK_BEST_EFFORT = "best_effort"  # isolate when the kernel allows it, else log + continue
NETWORK_STRICT = "strict"  # refuse to run the tool if the network cannot be isolated (fail closed)
NETWORK_ENFORCEMENT_MODES = (NETWORK_OFF, NETWORK_BEST_EFFORT, NETWORK_STRICT)

# The launcher script every constrained tool is started through.
_LAUNCHER_PATH = os.path.abspath(toolchain_launcher.__file__)

# More than the launcher ever reports.
_MAX_REPORT_BYTES = 8192


@dataclass(frozen=True)
class SandboxPolicy:
    """The OS-level constraints applied to one tool subprocess.

    A field set to ``None`` means *that* clamp is not applied (the kernel default stands).
    The cross-platform input/output caps are read by the runner; the ``setrlimit`` and
    network fields are realised by :mod:`app.toolchain_launcher`, before it becomes the tool.

    Attributes:
        no_network: When ``True`` (default), launch the child in an isolated network
            namespace so it cannot reach any network. ``False`` opts the tool into the host
            network (live discovery) — see :meth:`for_live_discovery`.
        network_enforcement: How hard to insist on isolation when ``no_network`` is set —
            ``"best_effort"`` (default) or ``"strict"`` (fail closed). ``"off"`` disables
            isolation entirely (only meaningful with ``no_network=False``).
        cpu_seconds: ``RLIMIT_CPU`` ceiling (CPU-seconds, not wall-clock). ``None`` → no CPU
            clamp; the runner's wall-clock timeout is the primary time bound.
        memory_bytes: ``RLIMIT_AS`` address-space ceiling. ``None`` by default — an
            address-space cap can break JVM tools (``smithy``/``amf`` reserve large virtual
            space), so memory limiting is opt-in per deployment.
        file_size_bytes: ``RLIMIT_FSIZE`` ceiling on any single file the tool writes (a
            zip-bomb-to-disk guard). Exceeding it kills the tool with ``SIGXFSZ``.
        max_processes: ``RLIMIT_NPROC`` ceiling (fork-bomb guard). ``None`` by default —
            ``RLIMIT_NPROC`` is per-UID, so a low value can interfere with co-tenant
            processes on a shared host; opt in where the runtime is isolated.
        open_files: ``RLIMIT_NOFILE`` ceiling on open file descriptors.
        allow_core_dumps: When ``False`` (default) ``RLIMIT_CORE`` is zeroed so a crashing
            tool cannot litter the disk with core files.
        max_input_bytes: Reject (before spawning) a ``stdin`` payload larger than this.
        max_output_bytes: Kill the tool and raise if its combined stdout+stderr exceeds this.
    """

    no_network: bool = True
    network_enforcement: str = NETWORK_BEST_EFFORT
    cpu_seconds: Optional[float] = None
    memory_bytes: Optional[int] = None
    file_size_bytes: Optional[int] = None
    max_processes: Optional[int] = None
    open_files: Optional[int] = None
    allow_core_dumps: bool = False
    max_input_bytes: Optional[int] = None
    max_output_bytes: Optional[int] = None

    @classmethod
    def from_settings(cls) -> "SandboxPolicy":
        """Build the default policy from :data:`app.config.settings`.

        This backs the shared ``default_runner`` so a deployment tunes the sandbox via
        ``APIOME_TOOLCHAIN_*`` environment variables without code changes.
        """
        mode = str(settings.toolchain_network_enforcement).strip().lower()
        if mode not in NETWORK_ENFORCEMENT_MODES:
            logger.warning(
                "unknown toolchain_network_enforcement %r; falling back to %r",
                settings.toolchain_network_enforcement,
                NETWORK_BEST_EFFORT,
            )
            mode = NETWORK_BEST_EFFORT
        return cls(
            no_network=bool(settings.toolchain_no_network),
            network_enforcement=mode,
            cpu_seconds=settings.toolchain_cpu_seconds,
            memory_bytes=settings.toolchain_memory_bytes,
            file_size_bytes=settings.toolchain_file_size_bytes,
            max_processes=settings.toolchain_max_processes,
            open_files=settings.toolchain_open_files,
            allow_core_dumps=False,
            max_input_bytes=settings.toolchain_max_input_bytes,
            max_output_bytes=settings.toolchain_max_output_bytes,
        )

    @classmethod
    def disabled(cls) -> "SandboxPolicy":
        """A no-op policy: no network isolation, no rlimits, no input/output caps.

        For call sites (or tests) that must run a tool entirely unconstrained.
        """
        return cls(
            no_network=False,
            network_enforcement=NETWORK_OFF,
            allow_core_dumps=True,
        )

    def for_untrusted_code(self) -> "SandboxPolicy":
        """Return a copy for a tool that *executes* user-supplied code (FMT-8.2's Zod reader).

        Every resource and output clamp is kept, and network isolation is forced on and made
        **strict** whatever the deployment's default: a parser that only reads a document can
        degrade to best effort when the kernel refuses a network namespace, but a tool running
        someone else's module must fail closed instead.
        """
        return replace(self, no_network=True, network_enforcement=NETWORK_STRICT)

    def for_live_discovery(self) -> "SandboxPolicy":
        """Return a copy that opts into the host network for explicit live discovery.

        Keeps every resource/output clamp but lifts network isolation (gRPC reflection,
        schema-registry crawl). The **caller** must route the tool's outbound fetches through
        the SSRF guard (:mod:`app.ssrf_guard`) — lifting the no-network default here removes
        the runner's belt; the SSRF guard is the braces.
        """
        return SandboxPolicy(
            no_network=False,
            network_enforcement=NETWORK_OFF,
            cpu_seconds=self.cpu_seconds,
            memory_bytes=self.memory_bytes,
            file_size_bytes=self.file_size_bytes,
            max_processes=self.max_processes,
            open_files=self.open_files,
            allow_core_dumps=self.allow_core_dumps,
            max_input_bytes=self.max_input_bytes,
            max_output_bytes=self.max_output_bytes,
        )

    @property
    def isolates_network(self) -> bool:
        """True when this policy actively isolates the child's network namespace."""
        return self.no_network and self.network_enforcement != NETWORK_OFF

    def describe(self) -> Dict[str, object]:
        """A JSON-serializable summary of the policy (for the ops surface)."""
        return {
            "no_network": self.no_network,
            "network_enforcement": self.network_enforcement,
            "cpu_seconds": self.cpu_seconds,
            "memory_bytes": self.memory_bytes,
            "file_size_bytes": self.file_size_bytes,
            "max_processes": self.max_processes,
            "open_files": self.open_files,
            "core_dumps": self.allow_core_dumps,
            "max_input_bytes": self.max_input_bytes,
            "max_output_bytes": self.max_output_bytes,
            "posix_enforcement": os.name == "posix",
        }


def _rlimits_for(policy: SandboxPolicy) -> Dict[int, Tuple[int, int]]:
    """Map a policy to the concrete ``resource.RLIMIT_* → (soft, hard)`` tuples to apply.

    Only resources the policy actually clamps are included. Unknown/unsupported resource
    constants on the running kernel are skipped (``getattr`` guarded). Returns an empty dict
    when the ``resource`` module is unavailable (non-POSIX).
    """
    try:
        import resource
    except ImportError:  # pragma: no cover - non-POSIX only
        return {}

    limits: Dict[int, Tuple[int, int]] = {}
    if policy.cpu_seconds is not None:
        # RLIMIT_CPU is whole seconds; round up so a fractional cap never under-shoots to 0.
        # Soft < hard so the kernel sends SIGXCPU (terminate) a CPU-second before it escalates
        # to an unconditional SIGKILL at the hard limit — giving the clean, attributable kill.
        secs = max(1, int(math.ceil(policy.cpu_seconds)))
        limits[resource.RLIMIT_CPU] = (secs, secs + 1)
    if policy.memory_bytes is not None:
        limits[resource.RLIMIT_AS] = (policy.memory_bytes, policy.memory_bytes)
    if policy.file_size_bytes is not None:
        limits[resource.RLIMIT_FSIZE] = (policy.file_size_bytes, policy.file_size_bytes)
    if policy.max_processes is not None and hasattr(resource, "RLIMIT_NPROC"):
        limits[resource.RLIMIT_NPROC] = (policy.max_processes, policy.max_processes)
    if policy.open_files is not None:
        limits[resource.RLIMIT_NOFILE] = (policy.open_files, policy.open_files)
    if not policy.allow_core_dumps:
        limits[resource.RLIMIT_CORE] = (0, 0)
    return limits


def build_launch_argv(
    policy: SandboxPolicy, argv: Sequence[str], env: Mapping[str, str], report_fd: int
) -> Optional[List[str]]:
    """The command that runs ``argv`` under ``policy``, through :mod:`app.toolchain_launcher`.

    The launcher is a fresh, single-threaded interpreter, started without a ``preexec_fn``, so
    no thread of this service (or of one of its after-fork hooks) can make the kernel refuse the
    namespace. ``-I -S`` keeps the tool's environment and ``site-packages`` out of it.

    Args:
        policy: The constraints to apply.
        argv: The tool's own command.
        env: The environment the tool is started with.
        report_fd: Write end of the pipe for :func:`read_launch_failure`. The caller passes it
            to the subprocess (``pass_fds``) and closes its own copy after the spawn.

    Returns:
        The command to spawn, or ``None`` when there is nothing to enforce or the host is not
        POSIX: ``argv`` is then spawned as it is, and only the input/output caps apply.
    """
    if os.name != "posix":
        return None
    rlimits = _rlimits_for(policy)
    if not rlimits and not policy.isolates_network:
        return None
    spec = LaunchSpec(
        rlimits=[(res, soft, hard) for res, (soft, hard) in rlimits.items()],
        isolate_network=policy.isolates_network,
        strict=policy.network_enforcement == NETWORK_STRICT,
        report_fd=report_fd,
        lc_ctype=env.get("LC_CTYPE"),
    )
    return [sys.executable, "-I", "-S", _LAUNCHER_PATH, spec.to_json(), *argv]


def read_launch_failure(report_fd: int) -> Optional[LaunchFailure]:
    """Read why the launcher did not start the tool.

    Never blocks, so call it once the process has ended: ``None`` then means the tool ran.

    Args:
        report_fd: The read end of the pipe given to :func:`build_launch_argv`.
    """
    try:
        os.set_blocking(report_fd, False)
        data = os.read(report_fd, _MAX_REPORT_BYTES)
    except OSError:
        return None
    return LaunchFailure(**json.loads(data)) if data else None
